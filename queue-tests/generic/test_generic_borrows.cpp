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
    requires(T&& x) { std::move(x).as_string(); };

static_assert(!CanBorrowTemporary<G> && !CanBorrowTemporary<const G>);
static_assert(std::same_as<decltype(std::declval<G&>().as_object()),
                           G::Object*>);
static_assert(std::same_as<decltype(std::declval<G&>().as_array()),
                           G::Array*>);
static_assert(std::same_as<decltype(std::declval<G&>().as_string()),
                           std::string*>);
static_assert(std::same_as<decltype(std::declval<const G&>().as_object()),
                           const G::Object*>);
static_assert(std::same_as<decltype(std::declval<const G&>().as_array()),
                           const G::Array*>);
static_assert(std::same_as<decltype(std::declval<const G&>().as_string()),
                           const std::string*>);
static_assert(noexcept(std::declval<G&>().as_object()));
static_assert(noexcept(std::declval<const G&>().as_object()));
static_assert(noexcept(std::declval<G&>().as_array()));
static_assert(noexcept(std::declval<const G&>().as_array()));
static_assert(noexcept(std::declval<G&>().as_string()));
static_assert(noexcept(std::declval<const G&>().as_string()));

TEST(GenericBorrows, DistinguishesAbsentAndEmpty) {
  G value;
  EXPECT_EQ(value.as_array(), nullptr);
  EXPECT_EQ(value.as_object(), nullptr);
  EXPECT_EQ(value.as_string(), nullptr);
  value = std::string{};
  ASSERT_NE(value.as_string(), nullptr);
  EXPECT_TRUE(value.as_string()->empty());
  EXPECT_EQ(value.as_object(), nullptr);
  EXPECT_EQ(value.as_array(), nullptr);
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
  ASSERT_NE(str.as_string(), nullptr);
  EXPECT_EQ(std::string_view(*str.as_string()), std::string_view("a\0b", 3));
  auto copy = str.to_string();
  ASSERT_TRUE(copy);
  array->front().as_string()->append("!");
  EXPECT_EQ(copy.value(), std::string("a\0b", 3));
  EXPECT_EQ(str.as_string()->size(), 4U);
}
}  // namespace generic_borrows
