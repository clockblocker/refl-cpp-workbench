#include <gtest/gtest.h>

#include <concepts>
#include <memory>
#include <rfl/Object.hpp>
#include <string>
#include <string_view>
#include <utility>

namespace object_lookup_erase {
using Object = rfl::Object<int>;

template <class T>
concept TemporaryLookup = requires(T&& x) { std::move(x).try_get("a"); };
static_assert(!TemporaryLookup<Object> && !TemporaryLookup<const Object>);
static_assert(std::same_as<decltype(std::declval<const Object&>().try_get("a")),
                           const int*>);

TEST(ObjectLookup, MissingDoesNotInsertAndDuplicateOrderIsStable) {
  Object obj;
  obj.insert(std::make_pair(std::string("a"), 1),
             std::make_pair(std::string("b"), 2),
             std::make_pair(std::string("a"), 3),
             std::make_pair(std::string("c"), 4));
  const auto& c = std::as_const(obj);
  EXPECT_EQ(c.at("a"), 1);
  EXPECT_EQ(c.try_get("a"), &obj.begin()->second);
  EXPECT_TRUE(c.contains("a"));
  EXPECT_EQ(obj.try_get("missing"), nullptr);
  EXPECT_FALSE(c.contains("missing"));
  EXPECT_EQ(obj.erase("missing"), 0U);
  EXPECT_EQ(obj.size(), 4U);
  EXPECT_EQ(c.at("a"), 3);
  *obj.try_get("a") = 9;
  EXPECT_EQ(c.begin()->second, 9);
  EXPECT_EQ(obj.erase(obj.begin()->first), 2U);
  EXPECT_FALSE(c.contains("a"));
  ASSERT_EQ(obj.size(), 2U);
  EXPECT_EQ(obj.begin()->first, "b");
  EXPECT_EQ(obj.rbegin()->first, "c");
  EXPECT_EQ(obj.at("b"), 2);
}

TEST(ObjectLookup, BinaryKeysAndMoveOnlyValues) {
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
}
}  // namespace object_lookup_erase
