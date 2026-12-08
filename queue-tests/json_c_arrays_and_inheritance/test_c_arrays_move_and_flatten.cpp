#include <gtest/gtest.h>

#include <rfl.hpp>
#include <rfl/json.hpp>
#include <string>
#include <utility>

namespace test_c_arrays_move_and_flatten {

struct EmptyStruct {};

struct PlainArr {
  int a[3];
  int mat[2][2];
  std::string label;
};

struct InnerArr {
  int arr[3];
  int mat[2][2];
};

struct FlatBeforeArr {
  rfl::Flatten<InnerArr> inner;
  int tail[2];
};

struct ArrBeforeFlat {
  int head[2];
  rfl::Flatten<InnerArr> inner;
  int tail[2];
};

struct ArrWithEmptyFlat {
  int head[2];
  rfl::Flatten<EmptyStruct> empty;
  int tail[3];
};

struct AnnotatedArrInner {
  rfl::Field<"innerArr", std::array<int, 2>> inner_arr;
};

struct AnnotatedArrOuter {
  rfl::Field<"headArr", std::array<int, 2>> head_arr;
  rfl::Flatten<AnnotatedArrInner> inner;
  rfl::Field<"val", int> val;
};

TEST(CArraysMoveFromTuple, plain_c_arrays_roundtrip) {
  PlainArr obj = {.a = {1, 2, 3}, .mat = {{4, 5}, {6, 7}}, .label = "ok"};
  auto nt = rfl::to_named_tuple(std::move(obj));
  const auto rebuilt = rfl::from_named_tuple<PlainArr>(std::move(nt));
  EXPECT_EQ(rebuilt.a[0], 1);
  EXPECT_EQ(rebuilt.a[2], 3);
  EXPECT_EQ(rebuilt.mat[1][0], 6);
  EXPECT_EQ(rebuilt.mat[1][1], 7);
  EXPECT_EQ(rebuilt.label, "ok");

  const auto json = rfl::json::write(rebuilt);
  EXPECT_EQ(json, R"({"a":[1,2,3],"mat":[[4,5],[6,7]],"label":"ok"})");
  const auto parsed = rfl::json::read<PlainArr>(json);
  ASSERT_TRUE(parsed.has_value()) << parsed.error().what();
  EXPECT_EQ(parsed.value().mat[0][1], 5);
}

TEST(CArraysMoveFromTuple, flatten_with_c_arrays_before_inside_and_after) {
  FlatBeforeArr fba = {
      .inner = InnerArr{.arr = {1, 2, 3}, .mat = {{4, 5}, {6, 7}}},
      .tail = {8, 9}};
  auto fba_nt = rfl::to_named_tuple(std::move(fba));
  const auto fba_rebuilt =
      rfl::from_named_tuple<FlatBeforeArr>(std::move(fba_nt));
  EXPECT_EQ(fba_rebuilt.inner.get().arr[2], 3);
  EXPECT_EQ(fba_rebuilt.inner.get().mat[1][1], 7);
  EXPECT_EQ(fba_rebuilt.tail[0], 8);
  EXPECT_EQ(fba_rebuilt.tail[1], 9);

  // C-array preceding rfl::Flatten (previously broken by shifted indices).
  ArrBeforeFlat abf = {
      .head = {10, 20},
      .inner = InnerArr{.arr = {1, 2, 3}, .mat = {{4, 5}, {6, 7}}},
      .tail = {30, 40}};
  auto abf_nt = rfl::to_named_tuple(std::move(abf));
  const auto abf_rebuilt =
      rfl::from_named_tuple<ArrBeforeFlat>(std::move(abf_nt));
  EXPECT_EQ(abf_rebuilt.head[0], 10);
  EXPECT_EQ(abf_rebuilt.head[1], 20);
  EXPECT_EQ(abf_rebuilt.inner.get().arr[0], 1);
  EXPECT_EQ(abf_rebuilt.inner.get().arr[2], 3);
  EXPECT_EQ(abf_rebuilt.inner.get().mat[1][0], 6);
  EXPECT_EQ(abf_rebuilt.tail[0], 30);
  EXPECT_EQ(abf_rebuilt.tail[1], 40);

  // Also test const rvalue NamedTuple with C-arrays + Flatten!
  const auto const_abf_nt = rfl::to_named_tuple(ArrBeforeFlat{
      .head = {11, 21},
      .inner = InnerArr{.arr = {2, 3, 4}, .mat = {{5, 6}, {7, 8}}},
      .tail = {31, 41}});
  const auto const_abf_rebuilt =
      rfl::from_named_tuple<ArrBeforeFlat>(std::move(const_abf_nt));
  EXPECT_EQ(const_abf_rebuilt.head[0], 11);
  EXPECT_EQ(const_abf_rebuilt.inner.get().arr[2], 4);
  EXPECT_EQ(const_abf_rebuilt.inner.get().mat[1][1], 8);
  EXPECT_EQ(const_abf_rebuilt.tail[1], 41);

  const auto abf_json = rfl::json::write(abf_rebuilt);
  EXPECT_EQ(
      abf_json,
      R"({"head":[10,20],"arr":[1,2,3],"mat":[[4,5],[6,7]],"tail":[30,40]})");

  // C-array preceding empty Flatten.
  ArrWithEmptyFlat awef = {
      .head = {5, 6}, .empty = EmptyStruct{}, .tail = {7, 8, 9}};
  auto awef_nt = rfl::to_named_tuple(std::move(awef));
  const auto awef_rebuilt =
      rfl::from_named_tuple<ArrWithEmptyFlat>(std::move(awef_nt));
  EXPECT_EQ(awef_rebuilt.head[1], 6);
  EXPECT_EQ(awef_rebuilt.tail[2], 9);
}

TEST(CArraysMoveFromTuple, annotated_fields_with_c_arrays_and_flatten) {
  AnnotatedArrOuter aao{
      .head_arr = std::array<int, 2>{1, 2},
      .inner = AnnotatedArrInner{.inner_arr = std::array<int, 2>{3, 4}},
      .val = 5};
  auto nt = rfl::to_named_tuple(std::move(aao));
  const auto rebuilt =
      rfl::from_named_tuple<AnnotatedArrOuter>(std::move(nt));
  EXPECT_EQ(rebuilt.head_arr.value()[0], 1);
  EXPECT_EQ(rebuilt.head_arr.value()[1], 2);
  EXPECT_EQ(rebuilt.inner.get().inner_arr.value()[0], 3);
  EXPECT_EQ(rebuilt.inner.get().inner_arr.value()[1], 4);
  EXPECT_EQ(rebuilt.val.value(), 5);
}

}  // namespace test_c_arrays_move_and_flatten
