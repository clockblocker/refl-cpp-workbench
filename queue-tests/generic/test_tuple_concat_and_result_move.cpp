#include <gtest/gtest.h>

#include <rfl/Tuple.hpp>
#include <rfl/get.hpp>
#include <rfl/internal/cpp20/Result.hpp>
#include <rfl/tuple_cat.hpp>
#include <string>
#include <type_traits>
#include <utility>

namespace test_tuple_concat_and_result_move {

TEST(generic, test_tuple_cat_const_lvalues_returns_tuple) {
  const rfl::Tuple<int, double> t1(7, 3.25);
  const rfl::Tuple<std::string> t2("const_cat");
  const auto combined = rfl::tuple_cat(t1, t2);
  static_assert(
      std::is_same_v<std::remove_cvref_t<decltype(combined)>,
                     rfl::Tuple<int, double, std::string>>);
  EXPECT_EQ(rfl::get<0>(combined), 7);
  EXPECT_DOUBLE_EQ(rfl::get<1>(combined), 3.25);
  EXPECT_EQ(rfl::get<2>(combined), "const_cat");
}

TEST(generic, test_cpp20_result_move_assign_unexpected_moves_error) {
  rfl::internal::cpp20::Result<int> res(123);
  const std::string long_msg =
      "heap_allocated_error_message_to_verify_move_instead_of_copy_1234567890";
  rfl::internal::cpp20::Unexpected<rfl::internal::Error> unexp{
      rfl::internal::Error(long_msg)};
  const char* const original_buf = unexp.error().what().data();

  res = std::move(unexp);
  ASSERT_FALSE(res.has_value());
  EXPECT_EQ(res.error().what(), long_msg);
  EXPECT_EQ(res.error().what().data(), original_buf);
}

}  // namespace test_tuple_concat_and_result_move
