#include <gtest/gtest.h>

#include <memory>
#include <rfl.hpp>
#include <rfl/ExtraFields.hpp>
#include <rfl/Generic.hpp>
#include <rfl/Object.hpp>
#include <rfl/json.hpp>
#include <stdexcept>
#include <string>
#include <string_view>
#include <type_traits>
#include <utility>
#include <vector>

namespace test_object_deterministic_lookup {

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

struct ExtraHolder {
  int id = 0;
  rfl::ExtraFields<rfl::Generic> extra;
};

TEST(ObjectDeterministicLookup, LayoutAndSpecialMemberTraits) {
  static_assert(sizeof(rfl::Object<int>) ==
                sizeof(std::vector<std::pair<std::string, int>>) +
                    sizeof(std::size_t));
  static_assert(alignof(rfl::Object<int>) ==
                alignof(std::vector<std::pair<std::string, int>>));
  static_assert(sizeof(rfl::ExtraFields<int>) == sizeof(rfl::Object<int>));
  static_assert(alignof(rfl::ExtraFields<int>) == alignof(rfl::Object<int>));
  static_assert(sizeof(rfl::Object<rfl::Generic>) ==
                sizeof(std::vector<std::pair<std::string, rfl::Generic>>) +
                    sizeof(std::size_t));
  static_assert(alignof(rfl::Object<rfl::Generic>) ==
                alignof(std::vector<std::pair<std::string, rfl::Generic>>));
  static_assert(sizeof(rfl::Generic) == sizeof(rfl::Generic::VariantType));
  static_assert(alignof(rfl::Generic) == alignof(rfl::Generic::VariantType));
  static_assert(std::is_nothrow_default_constructible_v<rfl::Object<int>>);
  static_assert(std::is_nothrow_move_constructible_v<rfl::Object<int>>);
  static_assert(std::is_nothrow_move_assignable_v<rfl::Object<int>>);
  SUCCEED();
}

TEST(ObjectDeterministicLookup, DuplicateKeysAlwaysReturnFirstMatch) {
  rfl::Object<std::string> obj;
  obj.insert(std::string("role"), std::string("user"));
  obj.insert(std::string("x"), std::string("0"));
  obj.insert(std::string("role"), std::string("admin"));
  obj.insert(std::string("role"), std::string("superadmin"));

  const auto& cobj = std::as_const(obj);

  // Repeated interleaved calls across every lookup method agree on first match.
  for (int rep = 0; rep < 5; ++rep) {
    EXPECT_EQ(cobj.at("role"), "user");
    EXPECT_EQ(obj.at("role"), "user");
    EXPECT_EQ(cobj.at(std::string("role")), "user");
    EXPECT_EQ(cobj.at(std::string_view("role")), "user");
    EXPECT_EQ(cobj.get("role").value(), "user");
    EXPECT_EQ(cobj.get(std::string("role")).value(), "user");
    EXPECT_EQ(cobj.get(std::string_view("role")).value(), "user");
    EXPECT_EQ(obj["role"], "user");
    EXPECT_EQ(obj[std::string("role")], "user");
    EXPECT_EQ(obj[std::string_view("role")], "user");
    ASSERT_NE(cobj.try_get("role"), nullptr);
    EXPECT_EQ(*cobj.try_get("role"), "user");
    EXPECT_EQ(obj.try_get("role"), &obj.begin()->second);
    EXPECT_TRUE(cobj.contains("role"));
    EXPECT_EQ(cobj.count("role"), 3U);
    EXPECT_EQ(cobj.at("x"), "0");
  }

  // Preserves duplicate iteration order and positional equality.
  std::vector<std::pair<std::string, std::string>> seen(cobj.begin(),
                                                        cobj.end());
  ASSERT_EQ(seen.size(), 4U);
  EXPECT_EQ(seen[0], (std::pair<std::string, std::string>{"role", "user"}));
  EXPECT_EQ(seen[2], (std::pair<std::string, std::string>{"role", "admin"}));
  EXPECT_EQ(seen[3],
            (std::pair<std::string, std::string>{"role", "superadmin"}));
  rfl::Object<std::string> copy_same = cobj;
  EXPECT_TRUE(cobj == copy_same);
  rfl::Object<std::string> reordered;
  reordered.insert(std::string("role"), std::string("admin"));
  reordered.insert(std::string("x"), std::string("0"));
  reordered.insert(std::string("role"), std::string("user"));
  reordered.insert(std::string("role"), std::string("superadmin"));
  EXPECT_FALSE(cobj == reordered);

  // Owning rvalue std::string lookup and subscript hit/miss.
  EXPECT_EQ(obj[std::string("role")], "user");
  EXPECT_EQ(cobj.at(std::string("role")), "user");
  EXPECT_EQ(cobj.get(std::string("role")).value(), "user");

  // Mutating via operator[] updates only the first matching entry.
  obj["role"] = "guest";
  EXPECT_EQ(cobj.at("role"), "guest");
  EXPECT_EQ(cobj.get("role").value(), "guest");
  EXPECT_EQ(*cobj.try_get("role"), "guest");
  EXPECT_EQ((cobj.begin() + 2)->second, "admin");

  // erase() still removes ALL matching duplicates and preserves survivors.
  EXPECT_EQ(obj.erase("role"), 3U);
  EXPECT_EQ(obj.size(), 1U);
  EXPECT_FALSE(cobj.contains("role"));
  EXPECT_EQ(cobj.try_get("role"), nullptr);
  EXPECT_EQ(cobj.at("x"), "0");
}

TEST(ObjectDeterministicLookup, IteratorKeyMutationUpdatesLookupImmediately) {
  rfl::Object<int> obj;
  obj.insert(std::string("k"), 1);
  obj.insert(std::string("mid"), 2);
  obj.insert(std::string("k"), 3);

  EXPECT_EQ(obj.at("k"), 1);

  // Rename first "k" via mutable iterator -> next lookup immediately sees 3.
  obj.begin()->first = "k_renamed";
  EXPECT_EQ(obj.at("k"), 3);
  EXPECT_EQ(obj.get("k").value(), 3);
  EXPECT_EQ(obj["k"], 3);
  ASSERT_NE(obj.try_get("k"), nullptr);
  EXPECT_EQ(*obj.try_get("k"), 3);
  EXPECT_EQ(obj.count("k"), 1U);
  EXPECT_EQ(obj.at("k_renamed"), 1);

  // Rename "mid" to "k" -> becomes the new first match ahead of index 2.
  (obj.begin() + 1)->first = "k";
  EXPECT_EQ(obj.at("k"), 2);
  EXPECT_EQ(obj.get("k").value(), 2);
  EXPECT_EQ(*obj.try_get("k"), 2);
  EXPECT_EQ(obj.count("k"), 2U);
}

TEST(ObjectDeterministicLookup, MissExceptionAliasAndMoveReuseSemantics) {
  rfl::Object<std::string> obj;
  obj["alpha"] = "one";
  obj["beta"] = "two";

  // Misses across all overloads.
  EXPECT_THROW((void)obj.at("missing"), std::runtime_error);
  EXPECT_THROW((void)std::as_const(obj).at(std::string_view("missing")),
               std::runtime_error);
  const auto res = obj.get("missing");
  ASSERT_FALSE(res.has_value());
  EXPECT_EQ(res.error().what(), "Key named 'missing' not found.");
  EXPECT_EQ(obj.try_get("missing"), nullptr);
  EXPECT_FALSE(obj.contains("missing"));
  EXPECT_EQ(obj.erase("missing"), 0U);
  EXPECT_EQ(obj.size(), 2U);

  // operator[] inserts missing key at end.
  obj[std::string("gamma")] = "three";
  EXPECT_EQ(obj.size(), 3U);
  EXPECT_EQ(obj.rbegin()->first, "gamma");
  EXPECT_EQ(obj.at("gamma"), "three");

  // Alias-safe lookup and subscript (hit & miss from interior storage).
  EXPECT_EQ(obj[obj.begin()->first], "one");
  EXPECT_EQ(obj[std::string_view(obj.begin()->first)], "one");
  const std::string long_val(64, 'v');
  obj["long"] = long_val;
  EXPECT_EQ(obj[std::string_view(obj.at("long"))], "");
  EXPECT_TRUE(obj.contains(long_val));

  // Move construction, moved-from reuse, and self-move.
  rfl::Object<std::string> moved(std::move(obj));
  EXPECT_TRUE(obj.empty());
  EXPECT_FALSE(obj.get("alpha").has_value());
  EXPECT_THROW((void)obj.at("alpha"), std::runtime_error);
  obj["reused"] = "ok";
  EXPECT_EQ(obj.at("reused"), "ok");

  rfl::Object<std::string>* alias = &moved;
  moved = std::move(*alias);
  EXPECT_EQ(moved.at("alpha"), "one");

  // Nested move-assignment (child Object owned inside ancestor Object<Generic>).
  rfl::Object<rfl::Generic> outer;
  rfl::Object<rfl::Generic> inner;
  inner.insert(std::string("dup"), rfl::Generic(std::string("first")));
  inner.insert(std::string("dup"), rfl::Generic(std::string("second")));
  outer["child"] = rfl::Generic(std::move(inner));
  outer["other"] = rfl::Generic(std::string("drop"));
  outer = std::move(std::get<rfl::Generic::Object>(outer.at("child").variant()));
  ASSERT_EQ(outer.size(), 2U);
  EXPECT_EQ(outer.at("dup").to_string().value(), "first");
  EXPECT_EQ(outer.at("dup").to_string().value(), "first");
}

TEST(ObjectDeterministicLookup, HeterogeneousKeysAndJsonDuplicateIntegration) {
  rfl::Object<int> obj;
  obj[""] = 7;
  obj["str_key"] = 11;
  obj["sv_key"] = 22;
  const std::string bin_key("a\0b", 3);
  obj[bin_key] = 33;

  const OnlyStringKey sk{"str_key"};
  const DivergentDualKey dk{};
  MutLvalStringDualKey mut_dk{};

  // Dual-key precedence on try_get/contains/erase (always available on #425+)
  // and on at/get/operator[] when revised #310 is present.
  EXPECT_EQ(obj.at({}), 7);
  EXPECT_EQ(obj.at(sk), 11);
  ASSERT_NE(obj.try_get(dk), nullptr);
  EXPECT_EQ(*obj.try_get(dk), 11);
  ASSERT_NE(obj.try_get(RvalOnlyStringDualKey{}), nullptr);
  EXPECT_EQ(*obj.try_get(RvalOnlyStringDualKey{}), 11);
  ASSERT_NE(obj.try_get(mut_dk), nullptr);
  EXPECT_EQ(*obj.try_get(mut_dk), 11);
  EXPECT_EQ(obj.get(bin_key).value(), 33);
  EXPECT_EQ(obj.at(std::string_view(bin_key)), 33);

  // Parsed JSON duplicate keys via Generic and ExtraFields.
  const std::string dup_json =
      R"({"id":42,"role":"user","pad":1,"role":"admin"})";
  const auto generic = rfl::json::read<rfl::Generic>(dup_json).value();
  const auto* gobj = std::get_if<rfl::Generic::Object>(&generic.variant());
  ASSERT_NE(gobj, nullptr);
  EXPECT_EQ(gobj->at("role").to_string().value(), "user");
  EXPECT_EQ(gobj->at("role").to_string().value(), "user");
  EXPECT_EQ(gobj->get("role").value().to_string().value(), "user");
  EXPECT_EQ(gobj->count("role"), 2U);

  const auto holder = rfl::json::read<ExtraHolder>(dup_json).value();
  EXPECT_EQ(holder.id, 42);
  EXPECT_EQ(holder.extra.at("role").to_string().value(), "user");
  EXPECT_EQ(holder.extra.at("role").to_string().value(), "user");
  EXPECT_EQ(holder.extra.count("role"), 2U);
}

}  // namespace test_object_deterministic_lookup
