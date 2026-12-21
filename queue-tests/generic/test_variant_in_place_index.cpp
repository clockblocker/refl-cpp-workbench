#include <gtest/gtest.h>

#include <cstddef>
#include <new>
#include <rfl/Variant.hpp>
#include <stdexcept>
#include <string>
#include <type_traits>
#include <utility>

namespace test_variant_in_place_index {

struct NonMovable {
  int a;
  std::string b;
  NonMovable(int x, std::string y) : a(x), b(std::move(y)) {}
  NonMovable(const NonMovable&) = delete;
  NonMovable(NonMovable&&) = delete;
};

struct WithClassNew {
  int v;
  explicit WithClassNew(int x) noexcept : v(x) {}
  static void* operator new(std::size_t) = delete;
  static void* operator new(std::size_t, void*) = delete;
};

struct ThrowsOnConstruct {
  ThrowsOnConstruct() { throw std::runtime_error("boom"); }
};

TEST(generic, test_variant_in_place_index_basic_and_duplicate) {
  using V = rfl::Variant<int, std::string, int>;
  V v0(std::in_place_index<0>, 42);
  EXPECT_EQ(v0.index(), 0u);
  EXPECT_EQ(rfl::get<0>(v0), 42);

  V v1(std::in_place_index<1>, 5u, 'a');
  EXPECT_EQ(v1.index(), 1u);
  EXPECT_EQ(rfl::get<1>(v1), "aaaaa");

  V v2(std::in_place_index<2>, 99);
  EXPECT_EQ(v2.index(), 2u);
  EXPECT_EQ(rfl::get<2>(v2), 99);
}

TEST(generic, test_variant_in_place_index_non_movable_and_class_new) {
  using V = rfl::Variant<int, NonMovable, WithClassNew>;
  V v1(std::in_place_index<1>, 7, "hello");
  EXPECT_EQ(v1.index(), 1u);
  EXPECT_EQ(rfl::get<1>(v1).a, 7);
  EXPECT_EQ(rfl::get<1>(v1).b, "hello");

  V v2(std::in_place_index<2>, 123);
  EXPECT_EQ(v2.index(), 2u);
  EXPECT_EQ(rfl::get<2>(v2).v, 123);

  static_assert(std::is_nothrow_constructible_v<V, std::in_place_index_t<2>, int>);
  static_assert(!std::is_constructible_v<V, std::in_place_index_t<3>, int>);
  static_assert(!std::is_convertible_v<std::in_place_index_t<0>, V>);
}

TEST(generic, test_variant_in_place_index_throwing_ctor) {
  using V = rfl::Variant<int, ThrowsOnConstruct>;
  static_assert(!std::is_nothrow_constructible_v<V, std::in_place_index_t<1>>);
  EXPECT_THROW((void)V(std::in_place_index<1>), std::runtime_error);
}

}  // namespace test_variant_in_place_index
