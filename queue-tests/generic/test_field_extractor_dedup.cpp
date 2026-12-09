#include <gtest/gtest.h>

#include <rfl.hpp>
#include <rfl/from_generic.hpp>
#include <rfl/to_generic.hpp>
#include <string>
#include <type_traits>

namespace test_field_extractor_dedup {

struct Small {
  int alpha = 1;
  double beta = 2.5;
  std::string gamma = "ok";
  bool operator==(const Small&) const = default;
};

struct Wide32 {
  int f00 = 0, f01 = 1, f02 = 2, f03 = 3, f04 = 4, f05 = 5, f06 = 6, f07 = 7;
  int f08 = 8, f09 = 9, f10 = 10, f11 = 11, f12 = 12, f13 = 13, f14 = 14, f15 = 15;
  int f16 = 16, f17 = 17, f18 = 18, f19 = 19, f20 = 20, f21 = 21, f22 = 22, f23 = 23;
  int f24 = 24, f25 = 25, f26 = 26, f27 = 27, f28 = 28, f29 = 29, f30 = 30, f31 = 31;
  bool operator==(const Wide32&) const = default;
};

#ifndef REFLECTCPP_USE_CPP26_REFLECTION
static_assert([]() consteval {
  constexpr auto p0 = rfl::internal::cpp20::get_ith_field_from_fake_object<Small, 0>();
  constexpr auto p1 = rfl::internal::cpp20::get_ith_field_from_fake_object<Small, 1>();
  constexpr auto p2 = rfl::internal::cpp20::get_ith_field_from_fake_object<Small, 2>();
  static_assert(std::is_same_v<decltype(p0), const int* const>);
  static_assert(std::is_same_v<decltype(p1), const double* const>);
  static_assert(std::is_same_v<decltype(p2), const std::string* const>);

  constexpr auto w0 = rfl::internal::cpp20::get_ith_field_from_fake_object<Wide32, 0>();
  constexpr auto w15 = rfl::internal::cpp20::get_ith_field_from_fake_object<Wide32, 15>();
  constexpr auto w31 = rfl::internal::cpp20::get_ith_field_from_fake_object<Wide32, 31>();
  return w0 != w15 && w15 != w31;
}());
#endif

TEST(generic, test_field_extractor_dedup_names_and_roundtrip) {
  const Small s{};
  const auto sg = rfl::to_generic(s);
  const auto s_back = rfl::from_generic<Small>(sg);
  ASSERT_TRUE(s_back.has_value()) << s_back.error().what();
  EXPECT_EQ(*s_back, s);

  const Wide32 w{};
  const auto wg = rfl::to_generic(w);
  const auto w_back = rfl::from_generic<Wide32>(wg);
  ASSERT_TRUE(w_back.has_value()) << w_back.error().what();
  EXPECT_EQ(*w_back, w);
}

}  // namespace test_field_extractor_dedup
