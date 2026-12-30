#include <gtest/gtest.h>

#include <concepts>
#include <memory>
#include <rfl/Object.hpp>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>

namespace object_lookup_erase {
using Object = rfl::Object<int>;

struct OnlyStringKey {
  std::string s;
  operator std::string() const { return s; }
};

struct DivergentDualKey {
  operator std::string() const { return "str_key"; }
  operator std::string_view() const { return "sv_key"; }
};

struct RvalOnlyStringDualKey {
  operator std::string() && { return "str_key"; }
  operator std::string_view() const noexcept { return "sv_key"; }
};

struct MutLvalStringDualKey {
  operator std::string() & { return "str_key"; }
  operator std::string_view() const noexcept { return "sv_key"; }
};

struct RefAndValDualKey {
  std::string store = "str_key";
  operator const std::string&() const noexcept { return store; }
  operator std::string() const { return store; }
  operator std::string_view() const noexcept { return "sv_key"; }
};

struct RvalRefStringDualKey {
  std::string store = "str_key";
  operator std::string&&() && noexcept { return std::move(store); }
  operator std::string_view() const noexcept { return "sv_key"; }
};

struct ThrowingViewKey {
  operator std::string_view() const { throw std::runtime_error("boom"); }
};

struct OverloadedAmpersand {
  int value = 0;
  OverloadedAmpersand* operator&() { return nullptr; }
  const OverloadedAmpersand* operator&() const { return nullptr; }
};

template <class T>
concept TemporaryLookup =
    requires(T&& x) { std::move(x).try_get("a"); } ||
    requires(T&& x) { std::move(x).try_get(std::string("a")); } ||
    requires(T&& x) { std::move(x).try_get(OnlyStringKey{"a"}); } ||
    requires(T&& x) { std::move(x).try_get({}); };

static_assert(!TemporaryLookup<Object> && !TemporaryLookup<const Object>);
static_assert(std::same_as<decltype(std::declval<Object&>().try_get("a")),
                           int*>);
static_assert(std::same_as<decltype(std::declval<const Object&>().try_get("a")),
                           const int*>);
static_assert(noexcept(std::declval<const Object&>().try_get("a")));
static_assert(noexcept(std::declval<const Object&>().contains("a")));
static_assert(!noexcept(
    std::declval<const Object&>().try_get(std::declval<ThrowingViewKey>())));

TEST(ObjectLookup, MissingDoesNotInsertAndDuplicateOrderIsStable) {
  Object obj;
  obj.insert(std::make_pair(std::string("a"), 1),
             std::make_pair(std::string("b"), 2),
             std::make_pair(std::string("a"), 3),
             std::make_pair(std::string("b"), 4),
             std::make_pair(std::string("c"), 5));
  const auto& c = std::as_const(obj);
  EXPECT_EQ(c.at("a"), 1);
  EXPECT_EQ(c.try_get("a"), &obj.begin()->second);
  EXPECT_TRUE(c.contains("a"));
  EXPECT_EQ(obj.try_get("missing"), nullptr);
  EXPECT_FALSE(c.contains("missing"));
  EXPECT_EQ(obj.erase("missing"), 0U);
  EXPECT_EQ(obj.size(), 5U);
  // Line above left i_ == 1 (try_get/contains/missing-erase do not advance i_).
  // Removing "a" leaves ["b":2, "b":4, "c":5] (size 3). A stale i_ == 1 would
  // not be clamped and would select "b":4 instead of "b":2.
  *obj.try_get("a") = 9;
  EXPECT_EQ(c.begin()->second, 9);
  EXPECT_EQ(obj.erase(obj.begin()->first), 2U);
  EXPECT_FALSE(c.contains("a"));
  ASSERT_EQ(obj.size(), 3U);
  EXPECT_EQ(obj.begin()->first, "b");
  EXPECT_EQ(obj.rbegin()->first, "c");
  EXPECT_EQ(obj.at("b"), 2);
  EXPECT_EQ(obj.erase("b"), 2U);
  EXPECT_EQ(obj.erase("c"), 1U);
  EXPECT_TRUE(obj.empty());

  // All entries match and are erased at once.
  Object all_dups;
  all_dups.insert(std::make_pair(std::string("dup"), 1),
                  std::make_pair(std::string("dup"), 2),
                  std::make_pair(std::string("dup"), 3));
  EXPECT_EQ(all_dups.erase("dup"), 3U);
  EXPECT_TRUE(all_dups.empty());
}

TEST(ObjectLookup, BinaryKeysMoveOnlyValuesAndAliasedValueSubstring) {
  rfl::Object<std::unique_ptr<int>> obj;
  const std::string key("a\0b", 3);
  obj[key] = std::make_unique<int>(13);
  obj["a"] = nullptr;
  EXPECT_TRUE(obj.contains("a"));
  ASSERT_NE(obj.try_get(key), nullptr);
  EXPECT_EQ(**obj.try_get(key), 13);
  EXPECT_EQ(obj.erase(std::string_view(key)), 1U);
  EXPECT_EQ(obj.size(), 1U);
  EXPECT_TRUE(obj.contains("a"));

  // Key view points into a mapped string value relocated during compaction.
  rfl::Object<std::string> str_obj;
  const std::string long_key(64, 'k');
  str_obj.insert(long_key, std::string("first_hit"));
  str_obj.insert(std::string("survivor"), std::string("prefix_") + long_key + "_suffix");
  str_obj.insert(long_key, std::string("second_hit"));
  const std::string_view aliased_from_value(
      str_obj.try_get("survivor")->data() + 7, long_key.size());
  EXPECT_EQ(str_obj.erase(aliased_from_value), 2U);
  ASSERT_EQ(str_obj.size(), 1U);
  EXPECT_EQ(str_obj.begin()->first, "survivor");
  // Key view points into a mapped string value of an erased entry itself.
  rfl::Object<std::string> str_obj2;
  str_obj2.insert(long_key, std::string("erased_") + long_key + "_tail");
  str_obj2.insert(std::string("keep"), std::string("ok"));
  str_obj2.insert(long_key, std::string("erased2"));
  const std::string_view aliased_from_erased(
      str_obj2.try_get(long_key)->data() + 7, long_key.size());
  EXPECT_EQ(str_obj2.erase(aliased_from_erased), 2U);
  ASSERT_EQ(str_obj2.size(), 1U);
  EXPECT_EQ(str_obj2.begin()->first, "keep");
}

TEST(ObjectLookup, KeyConversionsAndOverloadedAddressOf) {
  Object obj;
  obj[""] = 7;
  obj["str_key"] = 11;
  obj["sv_key"] = 22;

  const OnlyStringKey sk{"str_key"};
  const DivergentDualKey dk{};
  MutLvalStringDualKey mut_dk{};
  EXPECT_TRUE(obj.contains({}));
  ASSERT_NE(obj.try_get({}), nullptr);
  EXPECT_EQ(*obj.try_get({}), 7);
  EXPECT_TRUE(obj.contains(sk));
  ASSERT_NE(obj.try_get(sk), nullptr);
  EXPECT_EQ(*obj.try_get(sk), 11);
  // Dual-convertible keys (const, rvalue-only, mutable-lvalue-only, ref+val,
  // and rvalue-ref) preserve base const std::string& precedence.
  ASSERT_NE(obj.try_get(dk), nullptr);
  EXPECT_EQ(*obj.try_get(dk), 11);
  ASSERT_NE(obj.try_get(RvalOnlyStringDualKey{}), nullptr);
  EXPECT_EQ(*obj.try_get(RvalOnlyStringDualKey{}), 11);
  ASSERT_NE(obj.try_get(mut_dk), nullptr);
  EXPECT_EQ(*obj.try_get(mut_dk), 11);
  const RefAndValDualKey ref_val_dk{};
  ASSERT_NE(obj.try_get(ref_val_dk), nullptr);
  EXPECT_EQ(*obj.try_get(ref_val_dk), 11);
  EXPECT_TRUE(obj.contains(ref_val_dk));
  ASSERT_NE(obj.try_get(RvalRefStringDualKey{}), nullptr);
  EXPECT_EQ(*obj.try_get(RvalRefStringDualKey{}), 11);
  // Erasing via RefAndValDualKey must remove "str_key", leaving "sv_key".
  EXPECT_EQ(obj.erase(ref_val_dk), 1U);
  EXPECT_FALSE(obj.contains("str_key"));
  EXPECT_TRUE(obj.contains("sv_key"));
  obj["str_key"] = 11;
  EXPECT_EQ(obj.erase(sk), 1U);
  EXPECT_FALSE(obj.contains(sk));

  EXPECT_THROW((void)obj.try_get(ThrowingViewKey{}), std::runtime_error);
  EXPECT_THROW((void)obj.contains(ThrowingViewKey{}), std::runtime_error);

  rfl::Object<OverloadedAmpersand> tricky;
  tricky["x"] = OverloadedAmpersand{99};
  ASSERT_NE(tricky.try_get("x"), nullptr);
  EXPECT_EQ(tricky.try_get("x")->value, 99);
}
}  // namespace object_lookup_erase
