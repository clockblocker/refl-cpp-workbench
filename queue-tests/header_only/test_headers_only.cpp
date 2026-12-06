#include <gtest/gtest.h>

#include <array>
#include <cstddef>
#include <rfl/Field.hpp>
#include <rfl/Literal.hpp>
#include <rfl/NamedTuple.hpp>
#include <rfl/Result.hpp>
#include <rfl/StringLiteral.hpp>
#include <rfl/Tuple.hpp>
#include <rfl/Variant.hpp>
#include <rfl/fields.hpp>
#include <rfl/from_named_tuple.hpp>
#include <rfl/get.hpp>
#include <rfl/make_named_tuple.hpp>
#include <rfl/num_fields.hpp>
#include <rfl/to_named_tuple.hpp>
#include <rfl/to_view.hpp>
#include <rfl/tuple_cat.hpp>
#include <rfl/type_name.hpp>
#include <rfl/type_name_t.hpp>
#include <rfl/visit.hpp>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace test_headers_only {

struct Point {
  int x;
  double y;
  std::string label;
};

struct EmptyRecord {};

TEST(header_only, field_named_tuple_and_tuple) {
  auto f1 = rfl::Field<"id", int>(42);
  auto f2 = rfl::Field<"name", std::string>("alice");
  EXPECT_EQ(f1.value(), 42);
  EXPECT_EQ(f2.value(), "alice");

  auto nt = rfl::make_named_tuple(f1, f2);
  EXPECT_EQ(rfl::get<"id">(nt), 42);
  EXPECT_EQ(rfl::get<"name">(nt), "alice");

  rfl::NamedTuple<rfl::Field<"a", int>, rfl::Field<"b", std::string>> explicit_nt(
      7, "seven");
  EXPECT_EQ(rfl::get<0>(explicit_nt), 7);
  EXPECT_EQ(rfl::get<"b">(explicit_nt), "seven");

  rfl::Tuple<int, std::string> t1(1, "one");
  rfl::Tuple<double, bool> t2(2.5, true);
  auto t_all = rfl::tuple_cat(t1, t2);
  EXPECT_EQ(rfl::get<0>(t_all), 1);
  EXPECT_EQ(rfl::get<1>(t_all), "one");
  EXPECT_DOUBLE_EQ(rfl::get<2>(t_all), 2.5);
  EXPECT_TRUE(rfl::get<3>(t_all));
}

TEST(header_only, literal_and_variant) {
  using Color = rfl::Literal<"red", "green", "blue">;
  const auto red = Color::make<"red">();
  EXPECT_EQ(red.str(), "red");
  EXPECT_EQ(red.name(), "red");
  EXPECT_EQ(red.value(), Color::value_of<"red">());

  const auto parsed = Color::from_string("blue");
  ASSERT_TRUE(parsed.has_value());
  EXPECT_EQ(parsed->str(), "blue");

  const auto bad = Color::from_string("purple");
  EXPECT_FALSE(bad.has_value());

  const auto names = Color::strings();
  ASSERT_EQ(names.size(), 3u);
  EXPECT_EQ(names[0], "red");
  EXPECT_EQ(names[1], "green");
  EXPECT_EQ(names[2], "blue");

  using Var = rfl::Variant<int, std::string, double>;
  Var v1(123);
  EXPECT_EQ(v1.index(), 0u);
  ASSERT_TRUE(rfl::holds_alternative<int>(v1));
  EXPECT_EQ(*rfl::get_if<int>(&v1), 123);

  Var v2(std::string("hello"));
  EXPECT_EQ(v2.index(), 1u);
  const auto visited = rfl::visit(
      [](const auto& _val) -> std::string {
        using T = std::remove_cvref_t<decltype(_val)>;
        if constexpr (std::is_same_v<T, std::string>) {
          return "str:" + _val;
        } else {
          return "num:" + std::to_string(_val);
        }
      },
      v2);
  EXPECT_EQ(visited, "str:hello");

  Var v3 = v2;
  Var v4 = std::move(v3);
  ASSERT_TRUE(rfl::holds_alternative<std::string>(v4));
  EXPECT_EQ(*rfl::get_if<std::string>(&v4), "hello");
}

TEST(header_only, result_and_error_contract) {
  // Value path and monadic combinators.
  rfl::Result<int> ok(10);
  ASSERT_TRUE(ok.has_value());
  EXPECT_EQ(ok.value(), 10);

  const auto doubled = ok.transform([](int v) { return v * 2; });
  ASSERT_TRUE(doubled.has_value());
  EXPECT_EQ(*doubled, 20);

  const auto chained = doubled.and_then([](int v) -> rfl::Result<int> {
    if (v > 15) {
      return v + 1;
    }
    return rfl::error("too small");
  });
  ASSERT_TRUE(chained.has_value());
  EXPECT_EQ(*chained, 21);

  // Error constructed from message (copy & move), default ctor, copy/move ops.
  rfl::Error empty_err;
  EXPECT_TRUE(empty_err.what().empty());
  ASSERT_EQ(empty_err.details().size(), 1u);
  EXPECT_TRUE(empty_err.details()[0].path.empty());

  const std::string msg = "parse failed";
  rfl::Error msg_err(msg);
  EXPECT_EQ(msg_err.what(), "parse failed");
  const auto root_details = msg_err.details();
  ASSERT_EQ(root_details.size(), 1u);
  EXPECT_TRUE(root_details[0].path.empty());
  EXPECT_EQ(root_details[0].message, "parse failed");

  rfl::Error moved_msg_err(std::string("moved message"));
  EXPECT_EQ(std::move(moved_msg_err).what(), "moved message");

  // Error constructed with structured details.
  using Path = std::vector<rfl::ErrorDetail::PathSegment>;
  std::vector<rfl::ErrorDetail> details{
      rfl::ErrorDetail{.path = Path{"items", size_t{2}, "price"},
                       .message = "must be non-negative"},
      rfl::ErrorDetail{.path = Path{"customer"}, .message = "missing"},
  };
  rfl::Error detailed("Found 2 errors", details);
  EXPECT_EQ(detailed.what(), "Found 2 errors");
  EXPECT_EQ(detailed.details(), details);

  // Copy constructor and copy assignment on details-bearing Error.
  rfl::Error copied(detailed);
  EXPECT_EQ(copied.what(), "Found 2 errors");
  EXPECT_EQ(copied.details(), details);

  rfl::Error copy_assigned("placeholder");
  copy_assigned = detailed;
  EXPECT_EQ(copy_assigned.what(), "Found 2 errors");
  EXPECT_EQ(copy_assigned.details(), details);

  // Move constructor, move assignment, and rvalue .details().
  rfl::Error moved_ctor(std::move(copied));
  rfl::Error move_assigned;
  move_assigned = std::move(moved_ctor);
  EXPECT_EQ(move_assigned.what(), "Found 2 errors");
  const auto extracted = std::move(move_assigned).details();
  EXPECT_EQ(extracted, details);

  // Error with explicitly empty details vector falls back to root detail.
  rfl::Error empty_details_err("root failure", std::vector<rfl::ErrorDetail>{});
  ASSERT_EQ(empty_details_err.details().size(), 1u);
  EXPECT_TRUE(empty_details_err.details()[0].path.empty());
  EXPECT_EQ(empty_details_err.details()[0].message, "root failure");

  // Result<int> error path via rfl::error().
  rfl::Result<int> fail = rfl::error(detailed);
  ASSERT_FALSE(fail.has_value());
  EXPECT_EQ(fail.error().what(), "Found 2 errors");
  EXPECT_EQ(fail.error().details(), details);
  EXPECT_EQ(fail.value_or(-1), -1);

  const auto recovered = fail.or_else(
      [](const rfl::Error&) -> rfl::Result<int> { return 99; });
  ASSERT_TRUE(recovered.has_value());
  EXPECT_EQ(*recovered, 99);
}

TEST(header_only, string_literal_type_name_and_reflection_helpers) {
  constexpr rfl::StringLiteral lit_a("hello_");
  constexpr rfl::StringLiteral lit_b("world");
  constexpr auto combined = lit_a + lit_b;
  static_assert(combined.length == 11u);
  static_assert(combined == rfl::StringLiteral("hello_world"));
  static_assert(lit_a != lit_b);
  EXPECT_EQ(combined.string_view(), "hello_world");
  EXPECT_EQ(combined.str(), "hello_world");

  // rfl::type_name_v / rfl::type_name / rfl::type_name_t
  constexpr std::string_view point_name = rfl::type_name_v<Point>;
  static_assert(!point_name.empty());
  EXPECT_EQ(rfl::type_name<Point>(), point_name);
  EXPECT_NE(point_name.find("Point"), std::string_view::npos);
  EXPECT_EQ(rfl::type_name_t<Point>().str(), std::string(point_name));

  // rfl::num_fields
  static_assert(rfl::num_fields<Point> == 3u);
  static_assert(rfl::num_fields<EmptyRecord> == 0u);

  // rfl::to_named_tuple & rfl::from_named_tuple
  Point p{.x = 3, .y = 4.5, .label = "origin"};
  const auto nt = rfl::to_named_tuple(p);
  EXPECT_EQ(rfl::get<"x">(nt), 3);
  EXPECT_DOUBLE_EQ(rfl::get<"y">(nt), 4.5);
  EXPECT_EQ(rfl::get<"label">(nt), "origin");

  const auto rebuilt = rfl::from_named_tuple<Point>(nt);
  EXPECT_EQ(rebuilt.x, 3);
  EXPECT_DOUBLE_EQ(rebuilt.y, 4.5);
  EXPECT_EQ(rebuilt.label, "origin");

  // rfl::to_view mutation reflects back into the struct.
  auto view = rfl::to_view(p);
  *rfl::get<"x">(view) = 10;
  *rfl::get<"label">(view) = "moved";
  EXPECT_EQ(p.x, 10);
  EXPECT_EQ(p.label, "moved");

  // rfl::fields<T>() metadata.
  const auto meta = rfl::fields<Point>();
  ASSERT_EQ(meta.size(), 3u);
  EXPECT_EQ(meta[0].name(), "x");
  EXPECT_EQ(meta[1].name(), "y");
  EXPECT_EQ(meta[2].name(), "label");
  EXPECT_FALSE(meta[0].type().empty());
  EXPECT_FALSE(meta[1].type().empty());
  EXPECT_FALSE(meta[2].type().empty());
}

}  // namespace test_headers_only
