#include <gtest/gtest.h>

#include <concepts>
#include <rfl/Generic.hpp>
#include <string>
#include <string_view>
#include <utility>
#include <variant>

namespace generic_borrows {
using G = rfl::Generic;

template <class T>
concept CanBorrowTemporary =
    requires(T&& x) { std::move(x).as_object(); } ||
    requires(T&& x) { std::move(x).as_array(); } ||
    requires(T&& x) { std::move(x).as_string(); } ||
    requires(T&& x) { std::move(x).as_string_view(); };

static_assert(!CanBorrowTemporary<G> && !CanBorrowTemporary<const G>);
static_assert(std::same_as<decltype(std::declval<const G&>().as_object()),
                           const G::Object*>);
static_assert(std::same_as<decltype(std::declval<const G&>().as_array()),
                           const G::Array*>);
static_assert(std::same_as<decltype(std::declval<const G&>().as_string()),
                           const std::string*>);

TEST(GenericBorrows, DistinguishesAbsentAndEmpty) {
  G value;
  EXPECT_EQ(value.as_array(), nullptr);
  EXPECT_EQ(value.as_object(), nullptr);
  EXPECT_EQ(value.as_string(), nullptr);
  EXPECT_FALSE(value.as_string_view());
  value = std::string{};
  ASSERT_TRUE(value.as_string_view());
  EXPECT_TRUE(value.as_string_view()->empty());
  EXPECT_EQ(value.as_object(), nullptr);
}

TEST(GenericBorrows, RefersToOwnedStorageAndKeepsCopiesIndependent) {
  G value(G::Object{});
  auto* obj = value.as_object();
  ASSERT_NE(obj, nullptr);
  (*obj)["tools"] = G::Array{};
  auto* array = obj->at("tools").as_array();
  ASSERT_NE(array, nullptr);
  array->emplace_back(std::string("a\0b", 3));
  const auto& view = std::as_const(value);
  ASSERT_EQ(view.as_object(), obj);
  ASSERT_EQ(view.as_object()->at("tools").as_array(), array);
  const auto& str = std::as_const(array->front());
  ASSERT_TRUE(str.as_string_view());
  EXPECT_EQ(str.as_string_view()->data(), str.as_string()->data());
  EXPECT_EQ(*str.as_string_view(), std::string_view("a\0b", 3));
  auto copy = str.to_string();
  ASSERT_TRUE(copy);
  array->front().as_string()->append("!");
  EXPECT_EQ(copy.value(), std::string("a\0b", 3));
  EXPECT_EQ(str.as_string()->size(), 4U);
}
}  // namespace generic_borrows
