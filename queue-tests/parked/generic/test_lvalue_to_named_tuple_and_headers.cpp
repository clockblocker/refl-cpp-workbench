// Suggested target path: queue-tests/header_only/test_lvalue_to_named_tuple_and_headers.cpp
#include <gtest/gtest.h>

// Verify swapped include guards are fixed before any other rfl header runs:
// including ptr_field_tuple_t.hpp must define its own guard and NOT
// ptr_named_tuple_t.hpp's guard (this fails to compile on unpatched 2a0ec2e7).
#include <rfl/internal/ptr_field_tuple_t.hpp>
#if !defined(RFL_INTERNAL_PTR_FIELD_TUPLE_T_HPP_) || \
    defined(RFL_INTERNAL_PTR_NAMED_TUPLE_T_HPP_)
#error "ptr_field_tuple_t.hpp defined the wrong include guard"
#endif

#include <rfl/internal/ptr_named_tuple_t.hpp>
#ifndef RFL_INTERNAL_PTR_NAMED_TUPLE_T_HPP_
#error "ptr_named_tuple_t.hpp did not define RFL_INTERNAL_PTR_NAMED_TUPLE_T_HPP_"
#endif

#include <memory>
#include <rfl/Field.hpp>
#include <rfl/NamedTuple.hpp>
#include <rfl/Tuple.hpp>
#include <rfl/get.hpp>
#include <rfl/internal/cpp20/Result.hpp>
#include <rfl/replace.hpp>
#include <rfl/to_named_tuple.hpp>
#include <rfl/tuple_cat.hpp>
#include <string>
#include <type_traits>
#include <utility>
#include <vector>

namespace test_lvalue_to_named_tuple_and_headers {

struct Record {
  std::string title;
  std::vector<int> values;
};

struct FieldRecord {
  rfl::Field<"title", std::string> title;
  rfl::Field<"count", int> count;
};

struct MoveOnlyRecord {
  std::unique_ptr<std::string> payload;
};

// Verify swapped include guards are fixed: both aliases are simultaneously visible.
static_assert(!std::is_same_v<rfl::internal::ptr_named_tuple_t<Record>, void>);
static_assert(
    !std::is_same_v<rfl::internal::ptr_field_tuple_t<FieldRecord>, void>);

TEST(header_only, test_to_named_tuple_preserves_lvalues_and_moves_rvalues) {
  const std::string long_title =
      "a_heap_allocated_title_that_exceeds_small_string_optimization_buffer";
  Record lval{.title = long_title, .values = {1, 2, 3, 4}};

  // Non-const lvalue must copy, not silently move out of lval.
  const auto nt_from_lval = rfl::to_named_tuple(lval);
  EXPECT_EQ(lval.title, long_title);
  EXPECT_EQ(lval.values, (std::vector<int>{1, 2, 3, 4}));
  EXPECT_EQ(rfl::get<"title">(nt_from_lval), long_title);
  EXPECT_EQ(rfl::get<"values">(nt_from_lval), (std::vector<int>{1, 2, 3, 4}));

  // Non-const rfl::Field lvalue must also copy, not move.
  auto field_lval = rfl::Field<"note", std::string>(long_title);
  const auto nt_from_field = rfl::to_named_tuple(field_lval);
  EXPECT_EQ(field_lval.value(), long_title);
  EXPECT_EQ(rfl::get<"note">(nt_from_field), long_title);

  // rfl::replace on non-const lvalue must preserve source lvalue.
  const auto replaced = rfl::replace(
      lval, rfl::make_field<"values">(std::vector<int>{9, 10}));
  EXPECT_EQ(lval.title, long_title);
  EXPECT_EQ(lval.values, (std::vector<int>{1, 2, 3, 4}));
  EXPECT_EQ(replaced.title, long_title);
  EXPECT_EQ(replaced.values, (std::vector<int>{9, 10}));

  // Rvalue path still moves (supports move-only structs).
  MoveOnlyRecord mo{.payload = std::make_unique<std::string>(long_title)};
  auto nt_mo = rfl::to_named_tuple(std::move(mo));
  EXPECT_EQ(mo.payload, nullptr);
  ASSERT_NE(rfl::get<"payload">(nt_mo), nullptr);
  EXPECT_EQ(*rfl::get<"payload">(nt_mo), long_title);

  // Passing rvalue NamedTuple moves through without copying.
  auto nt_mo2 = rfl::to_named_tuple(std::move(nt_mo));
  ASSERT_NE(rfl::get<"payload">(nt_mo2), nullptr);
  EXPECT_EQ(*rfl::get<"payload">(nt_mo2), long_title);
}

TEST(header_only, test_tuple_cat_const_lvalues_returns_tuple) {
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

TEST(header_only, test_cpp20_result_move_assign_unexpected_moves_error) {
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

}  // namespace test_lvalue_to_named_tuple_and_headers
