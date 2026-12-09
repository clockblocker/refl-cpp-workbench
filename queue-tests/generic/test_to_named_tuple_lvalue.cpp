#include <gtest/gtest.h>

#include <memory>
#include <rfl/Field.hpp>
#include <rfl/NamedTuple.hpp>
#include <rfl/get.hpp>
#include <rfl/replace.hpp>
#include <rfl/to_named_tuple.hpp>
#include <string>
#include <utility>
#include <vector>

namespace test_to_named_tuple_lvalue {

struct Record {
  std::string title;
  std::vector<int> values;
};

struct MoveOnlyRecord {
  std::unique_ptr<std::string> payload;
};

TEST(generic, test_to_named_tuple_preserves_lvalues_and_moves_rvalues) {
  const std::string long_title =
      "a_heap_allocated_title_that_exceeds_small_string_optimization_buffer";
  Record lval{.title = long_title, .values = {1, 2, 3, 4}};

  const auto nt_from_lval = rfl::to_named_tuple(lval);
  EXPECT_EQ(lval.title, long_title);
  EXPECT_EQ(lval.values, (std::vector<int>{1, 2, 3, 4}));
  EXPECT_EQ(rfl::get<"title">(nt_from_lval), long_title);
  EXPECT_EQ(rfl::get<"values">(nt_from_lval), (std::vector<int>{1, 2, 3, 4}));

  auto field_lval = rfl::Field<"note", std::string>(long_title);
  const auto nt_from_field = rfl::to_named_tuple(field_lval);
  EXPECT_EQ(field_lval.value(), long_title);
  EXPECT_EQ(rfl::get<"note">(nt_from_field), long_title);

  const auto replaced = rfl::replace(
      lval, rfl::make_field<"values">(std::vector<int>{9, 10}));
  EXPECT_EQ(lval.title, long_title);
  EXPECT_EQ(lval.values, (std::vector<int>{1, 2, 3, 4}));
  EXPECT_EQ(replaced.title, long_title);
  EXPECT_EQ(replaced.values, (std::vector<int>{9, 10}));

  MoveOnlyRecord mo{.payload = std::make_unique<std::string>(long_title)};
  auto nt_mo = rfl::to_named_tuple(std::move(mo));
  EXPECT_EQ(mo.payload, nullptr);
  ASSERT_NE(rfl::get<"payload">(nt_mo), nullptr);
  EXPECT_EQ(*rfl::get<"payload">(nt_mo), long_title);

  auto nt_mo2 = rfl::to_named_tuple(std::move(nt_mo));
  ASSERT_NE(rfl::get<"payload">(nt_mo2), nullptr);
  EXPECT_EQ(*rfl::get<"payload">(nt_mo2), long_title);
}

}  // namespace test_to_named_tuple_lvalue
