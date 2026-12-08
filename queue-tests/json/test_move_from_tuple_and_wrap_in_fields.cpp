#include <gtest/gtest.h>

#include <memory>
#include <optional>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <string>
#include <tuple>
#include <utility>

namespace test_move_and_wrap {

struct EmptyStruct {};

struct MoveCounter {
  static inline int moves = 0;
  int val = 0;

  MoveCounter() = default;
  explicit MoveCounter(int _v) : val(_v) {}
  MoveCounter(const MoveCounter&) = delete;
  MoveCounter& operator=(const MoveCounter&) = delete;
  MoveCounter(MoveCounter&& _o) noexcept : val(_o.val) { ++moves; }
  MoveCounter& operator=(MoveCounter&& _o) noexcept {
    val = _o.val;
    ++moves;
    return *this;
  }
};

struct MoveOnlyPlain8 {
  MoveCounter m0;
  MoveCounter m1;
  MoveCounter m2;
  MoveCounter m3;
  MoveCounter m4;
  MoveCounter m5;
  MoveCounter m6;
  MoveCounter m7;
};

struct MoveOnlyPlain16 {
  MoveCounter m0;
  MoveCounter m1;
  MoveCounter m2;
  MoveCounter m3;
  MoveCounter m4;
  MoveCounter m5;
  MoveCounter m6;
  MoveCounter m7;
  MoveCounter m8;
  MoveCounter m9;
  MoveCounter m10;
  MoveCounter m11;
  MoveCounter m12;
  MoveCounter m13;
  MoveCounter m14;
  MoveCounter m15;
};

TEST(WrapInFieldsAndMoveFromTuple, linear_move_count_no_quadratic_moves) {
  MoveOnlyPlain8 s8{MoveCounter(0), MoveCounter(1), MoveCounter(2),
                    MoveCounter(3), MoveCounter(4), MoveCounter(5),
                    MoveCounter(6), MoveCounter(7)};

  MoveCounter::moves = 0;
  auto nt8 = rfl::to_named_tuple(std::move(s8));
  const int to_moves_8 = MoveCounter::moves;

  MoveCounter::moves = 0;
  auto rebuilt8 = rfl::from_named_tuple<MoveOnlyPlain8>(std::move(nt8));
  EXPECT_EQ(MoveCounter::moves, 8);
  EXPECT_EQ(rebuilt8.m0.val, 0);
  EXPECT_EQ(rebuilt8.m7.val, 7);

  MoveOnlyPlain16 s16{MoveCounter(0),  MoveCounter(1),  MoveCounter(2),
                      MoveCounter(3),  MoveCounter(4),  MoveCounter(5),
                      MoveCounter(6),  MoveCounter(7),  MoveCounter(8),
                      MoveCounter(9),  MoveCounter(10), MoveCounter(11),
                      MoveCounter(12), MoveCounter(13), MoveCounter(14),
                      MoveCounter(15)};

  MoveCounter::moves = 0;
  auto nt16 = rfl::to_named_tuple(std::move(s16));
  const int to_moves_16 = MoveCounter::moves;
  // Exact linear scaling proves zero quadratic moves in wrap_in_fields.
  EXPECT_EQ(to_moves_16, 2 * to_moves_8);

  MoveCounter::moves = 0;
  auto rebuilt16 = rfl::from_named_tuple<MoveOnlyPlain16>(std::move(nt16));
  EXPECT_EQ(MoveCounter::moves, 16);
  EXPECT_EQ(rebuilt16.m0.val, 0);
  EXPECT_EQ(rebuilt16.m15.val, 15);
}

struct WithConstField {
  const int id;
  std::string name;
};

struct InnerConst {
  const int inner_id;
  std::string tag;
};

struct OuterWithConstFlatten {
  rfl::Flatten<InnerConst> inner;
  const double score;
};

TEST(MoveFromTuple, const_fields_plain_and_flattened) {
  WithConstField orig{.id = 42, .name = "const-ok"};
  auto nt = rfl::to_named_tuple(std::move(orig));
  const auto rebuilt = rfl::from_named_tuple<WithConstField>(std::move(nt));
  EXPECT_EQ(rebuilt.id, 42);
  EXPECT_EQ(rebuilt.name, "const-ok");

  OuterWithConstFlatten flat_orig{
      .inner = InnerConst{.inner_id = 7, .tag = "tag"}, .score = 9.5};
  auto fnt = rfl::to_named_tuple(std::move(flat_orig));
  const auto frebuilt =
      rfl::from_named_tuple<OuterWithConstFlatten>(std::move(fnt));
  EXPECT_EQ(frebuilt.inner.get().inner_id, 7);
  EXPECT_EQ(frebuilt.inner.get().tag, "tag");
  EXPECT_DOUBLE_EQ(frebuilt.score, 9.5);
}

struct ConvertibleLeaf {
  int a;
  std::string b;
};

struct ConvertibleOuter {
  rfl::Flatten<ConvertibleLeaf> leaf;
  double c;
};

TEST(MoveFromTuple, convertible_types_and_std_tuple_fallback) {
  // Convertible element types (short -> int, const char* -> std::string)
  auto tup = rfl::make_tuple(static_cast<short>(12), "hello");
  const auto leaf = rfl::internal::move_from_tuple<ConvertibleLeaf>(std::move(tup));
  EXPECT_EQ(leaf.a, 12);
  EXPECT_EQ(leaf.b, "hello");

  // Flattened struct with convertible types hits the non-matching fallback.
  auto ftup = rfl::make_tuple(static_cast<short>(34), "world", 1.5f);
  const auto outer =
      rfl::internal::move_from_tuple<ConvertibleOuter>(std::move(ftup));
  EXPECT_EQ(outer.leaf.get().a, 34);
  EXPECT_EQ(outer.leaf.get().b, "world");
  EXPECT_DOUBLE_EQ(outer.c, 1.5);

  // std::tuple input for plain and flattened structs.
  auto st_plain = std::make_tuple(55, std::string("std-plain"));
  const auto leaf_st =
      rfl::internal::move_from_tuple<ConvertibleLeaf>(std::move(st_plain));
  EXPECT_EQ(leaf_st.a, 55);
  EXPECT_EQ(leaf_st.b, "std-plain");

  auto st_flat = std::make_tuple(66, std::string("std-flat"), 2.25);
  const auto outer_st =
      rfl::internal::move_from_tuple<ConvertibleOuter>(std::move(st_flat));
  EXPECT_EQ(outer_st.leaf.get().a, 66);
  EXPECT_EQ(outer_st.leaf.get().b, "std-flat");
  EXPECT_DOUBLE_EQ(outer_st.c, 2.25);

  // wrap_in_fields with std::tuple fallback.
  auto st_wrap = std::make_tuple(7, std::string("w"));
  auto wrapped =
      rfl::internal::wrap_in_fields<rfl::Literal<"a", "b">>(std::move(st_wrap));
  EXPECT_EQ(rfl::get<0>(wrapped).value(), 7);
  EXPECT_EQ(rfl::get<1>(wrapped).value(), "w");
}

struct AnnotatedInner {
  rfl::Field<"firstName", std::string> first_name;
  rfl::Field<"age", int> age;
};

struct AnnotatedMoveOnly {
  rfl::Field<"ptr", std::unique_ptr<int>> ptr;
  rfl::Field<"tag", std::string> tag;
};

using SubNT = rfl::NamedTuple<rfl::Field<"nt_x", int>,
                              rfl::Field<"nt_y", std::string>>;

struct AnnotatedOuter {
  rfl::Flatten<AnnotatedInner> person;
  rfl::Flatten<SubNT> sub_nt;
  rfl::Flatten<rfl::NamedTuple<>> empty_nt;
  rfl::Field<"salary", double> salary;
};

TEST(MoveFromNamedTuple, annotated_plain_move_only_reordered_and_flatten_nt) {
  // Move-only annotated struct
  AnnotatedMoveOnly amo{.ptr = std::make_unique<int>(88), .tag = "amo"};
  auto amo_nt = rfl::to_named_tuple(std::move(amo));
  auto amo_rebuilt =
      rfl::from_named_tuple<AnnotatedMoveOnly>(std::move(amo_nt));
  ASSERT_NE(amo_rebuilt.ptr.value(), nullptr);
  EXPECT_EQ(*amo_rebuilt.ptr.value(), 88);
  EXPECT_EQ(amo_rebuilt.tag.value(), "amo");

  // Reordered NamedTuple conversion -> AnnotatedInner
  auto reordered = rfl::make_named_tuple(
      rfl::make_field<"age">(33),
      rfl::make_field<"firstName">(std::string("Ada")));
  const auto inner = rfl::from_named_tuple<AnnotatedInner>(std::move(reordered));
  EXPECT_EQ(inner.first_name.value(), "Ada");
  EXPECT_EQ(inner.age.value(), 33);

  // Annotated struct with Flatten<AnnotatedInner> + Flatten<NamedTuple> + Flatten<NamedTuple<>>
  AnnotatedOuter orig{
      .person = AnnotatedInner{.first_name = "Grace", .age = 40},
      .sub_nt = SubNT(11, std::string("eleven")),
      .empty_nt = rfl::NamedTuple<>(),
      .salary = 120000.0};

  const auto json_str = rfl::json::write(orig);
  EXPECT_EQ(
      json_str,
      R"({"firstName":"Grace","age":40,"nt_x":11,"nt_y":"eleven","salary":120000.0})");

  // Const lvalue copy path (use a const copy so orig remains intact for move test)
  const auto orig_const = orig;
  const auto orig_nt = rfl::to_named_tuple(orig_const);
  const auto from_const = rfl::from_named_tuple<AnnotatedOuter>(orig_nt);
  EXPECT_EQ(from_const.person.get().first_name.value(), "Grace");
  EXPECT_EQ(from_const.person.get().age.value(), 40);
  EXPECT_EQ(rfl::get<"nt_x">(from_const.sub_nt.get()), 11);
  EXPECT_EQ(rfl::get<"nt_y">(from_const.sub_nt.get()), "eleven");
  EXPECT_DOUBLE_EQ(from_const.salary.value(), 120000.0);

  // Rvalue move + replace path
  auto replaced = rfl::replace(
      std::move(orig), rfl::make_field<"nt_x">(22),
      rfl::make_field<"salary">(150000.0));
  EXPECT_EQ(rfl::get<"nt_x">(replaced.sub_nt.get()), 22);
  EXPECT_DOUBLE_EQ(replaced.salary.value(), 150000.0);
  EXPECT_EQ(replaced.person.get().first_name.value(), "Grace");
}

struct RenamedAndFlat {
  rfl::Rename<"renamed_id", int> id;
  rfl::Flatten<ConvertibleLeaf> leaf;
  std::optional<double> opt;
};

TEST(GetMetaFields, empty_plain_annotated_and_flattened_parity) {
  const auto empty_meta = rfl::fields<EmptyStruct>();
  EXPECT_EQ(empty_meta.size(), 0u);

  const auto rf_meta = rfl::fields<RenamedAndFlat>();
  ASSERT_EQ(rf_meta.size(), 4u);
  EXPECT_EQ(rf_meta[0].name(), "renamed_id");
  EXPECT_EQ(rf_meta[0].type(),
            (rfl::type_name_t<rfl::Rename<"renamed_id", int>>().str()));
  EXPECT_EQ(rf_meta[1].name(), "a");
  EXPECT_EQ(rf_meta[1].type(), rfl::type_name_t<int>().str());
  EXPECT_EQ(rf_meta[2].name(), "b");
  EXPECT_EQ(rf_meta[2].type(), rfl::type_name_t<std::string>().str());
  EXPECT_EQ(rf_meta[3].name(), "opt");
  EXPECT_EQ(rf_meta[3].type(), rfl::type_name_t<std::optional<double>>().str());

  const auto ann_meta = rfl::fields<AnnotatedOuter>();
  ASSERT_EQ(ann_meta.size(), 5u);
  EXPECT_EQ(ann_meta[0].name(), "firstName");
  EXPECT_EQ(ann_meta[1].name(), "age");
  EXPECT_EQ(ann_meta[2].name(), "nt_x");
  EXPECT_EQ(ann_meta[3].name(), "nt_y");
  EXPECT_EQ(ann_meta[4].name(), "salary");
  EXPECT_EQ(ann_meta[4].type(), rfl::type_name_t<double>().str());
}

TEST(FromNamedTupleConstRvalue, all_four_struct_categories_and_empty) {
  // 1. Plain struct
  const auto plain_nt =
      rfl::to_named_tuple(ConvertibleLeaf{.a = 10, .b = "plain"});
  const auto plain_rebuilt =
      rfl::from_named_tuple<ConvertibleLeaf>(std::move(plain_nt));
  EXPECT_EQ(plain_rebuilt.a, 10);
  EXPECT_EQ(plain_rebuilt.b, "plain");

  const auto make_const_plain = []() -> const rfl::named_tuple_t<ConvertibleLeaf> {
    return rfl::to_named_tuple(ConvertibleLeaf{.a = 11, .b = "prvalue"});
  };
  const auto plain_pr =
      rfl::from_named_tuple<ConvertibleLeaf>(make_const_plain());
  EXPECT_EQ(plain_pr.a, 11);
  EXPECT_EQ(plain_pr.b, "prvalue");

  // 2. Flattened plain struct
  const auto flat_nt = rfl::to_named_tuple(ConvertibleOuter{
      .leaf = ConvertibleLeaf{.a = 20, .b = "flat"}, .c = 2.5});
  const auto flat_rebuilt =
      rfl::from_named_tuple<ConvertibleOuter>(std::move(flat_nt));
  EXPECT_EQ(flat_rebuilt.leaf.get().a, 20);
  EXPECT_EQ(flat_rebuilt.leaf.get().b, "flat");
  EXPECT_DOUBLE_EQ(flat_rebuilt.c, 2.5);

  // 3. Annotated plain struct
  const auto ann_plain_nt = rfl::to_named_tuple(
      AnnotatedInner{.first_name = "Alan", .age = 41});
  const auto ann_plain_rebuilt =
      rfl::from_named_tuple<AnnotatedInner>(std::move(ann_plain_nt));
  EXPECT_EQ(ann_plain_rebuilt.first_name.value(), "Alan");
  EXPECT_EQ(ann_plain_rebuilt.age.value(), 41);

  // 4. Annotated flattened struct (with Flatten<AnnotatedInner> + Flatten<NamedTuple>)
  const auto ann_flat_nt = rfl::to_named_tuple(AnnotatedOuter{
      .person = AnnotatedInner{.first_name = "Ada", .age = 36},
      .sub_nt = SubNT(7, std::string("seven")),
      .empty_nt = rfl::NamedTuple<>(),
      .salary = 99999.5});
  const auto ann_flat_rebuilt =
      rfl::from_named_tuple<AnnotatedOuter>(std::move(ann_flat_nt));
  EXPECT_EQ(ann_flat_rebuilt.person.get().first_name.value(), "Ada");
  EXPECT_EQ(ann_flat_rebuilt.person.get().age.value(), 36);
  EXPECT_EQ(rfl::get<"nt_x">(ann_flat_rebuilt.sub_nt.get()), 7);
  EXPECT_EQ(rfl::get<"nt_y">(ann_flat_rebuilt.sub_nt.get()), "seven");
  EXPECT_DOUBLE_EQ(ann_flat_rebuilt.salary.value(), 99999.5);

  // 5. Empty struct
  const auto empty_nt = rfl::to_named_tuple(EmptyStruct{});
  const auto empty_rebuilt =
      rfl::from_named_tuple<EmptyStruct>(std::move(empty_nt));
  static_cast<void>(empty_rebuilt);
}

TEST(WrapInFieldsConstAndMixed, const_tuple_and_const_flatten_with_move_only) {
  // const rfl::Tuple (plain)
  const auto const_tup = rfl::make_tuple(1, std::string("hi"));
  const auto wrapped_plain =
      rfl::internal::wrap_in_fields<rfl::Literal<"a", "b">>(const_tup);
  EXPECT_EQ(rfl::get<0>(wrapped_plain).value(), 1);
  EXPECT_EQ(rfl::get<1>(wrapped_plain).value(), "hi");

  // const rfl::Tuple (empty)
  const auto const_empty = rfl::Tuple<>();
  const auto wrapped_empty =
      rfl::internal::wrap_in_fields<rfl::Literal<>>(const_empty);
  static_assert(rfl::tuple_size_v<decltype(wrapped_empty)> == 0);

  // const rfl::Tuple (with rfl::Flatten)
  const auto const_flat_tup = rfl::make_tuple(
      rfl::Flatten<ConvertibleLeaf>(ConvertibleLeaf{.a = 5, .b = "cf"}), 9.25);
  const auto wrapped_const_flat =
      rfl::internal::wrap_in_fields<rfl::Literal<"a", "b", "c">>(
          const_flat_tup);
  EXPECT_EQ(rfl::get<0>(wrapped_const_flat).get().a, 5);
  EXPECT_EQ(rfl::get<0>(wrapped_const_flat).get().b, "cf");
  EXPECT_DOUBLE_EQ(rfl::get<1>(wrapped_const_flat).value(), 9.25);

  // rfl::Tuple<const rfl::Flatten<...>, MoveOnly>
  rfl::Tuple<const rfl::Flatten<ConvertibleLeaf>, MoveCounter> mixed_tup(
      rfl::Flatten<ConvertibleLeaf>(ConvertibleLeaf{.a = 1, .b = "i"}),
      MoveCounter(9));
  const auto wrapped_mixed =
      rfl::internal::wrap_in_fields<rfl::Literal<"a", "b", "m">>(
          std::move(mixed_tup));
  EXPECT_EQ(rfl::get<0>(wrapped_mixed).get().a, 1);
  EXPECT_EQ(rfl::get<0>(wrapped_mixed).get().b, "i");
  EXPECT_EQ(rfl::get<1>(wrapped_mixed).value().val, 9);

  // rfl::Tuple<const int, MoveOnly> (direct non-flatten path)
  rfl::Tuple<const int, MoveCounter> mixed_direct(42, MoveCounter(7));
  const auto wrapped_mixed_direct =
      rfl::internal::wrap_in_fields<rfl::Literal<"k", "m">>(
          std::move(mixed_direct));
  EXPECT_EQ(rfl::get<0>(wrapped_mixed_direct).value(), 42);
  EXPECT_EQ(rfl::get<1>(wrapped_mixed_direct).value().val, 7);

  // const std::tuple fallback
  const auto const_std = std::make_tuple(17, std::string("cstd"));
  const auto wrapped_cstd =
      rfl::internal::wrap_in_fields<rfl::Literal<"p", "q">>(const_std);
  EXPECT_EQ(rfl::get<0>(wrapped_cstd).value(), 17);
  EXPECT_EQ(rfl::get<1>(wrapped_cstd).value(), "cstd");
}

TEST(MoveFromTupleAndWrap, FromNamedTupleRvalueMovesNamedTuple) {
  // #298 regression: rfl::from_named_tuple<NT>(std::move(nt)) must move
  // (not copy) for both move-only and copyable NamedTuple targets.
  using MoveOnlyNT = rfl::NamedTuple<rfl::Field<"p", std::unique_ptr<int>>>;
  MoveOnlyNT nt(rfl::make_field<"p">(std::make_unique<int>(42)));
  auto nt2 = rfl::from_named_tuple<MoveOnlyNT>(std::move(nt));
  ASSERT_NE(nt2.get<"p">(), nullptr);
  EXPECT_EQ(*nt2.get<"p">(), 42);

  struct CopyProbe {
    int val = 0;
    int copies = 0;
    CopyProbe() = default;
    explicit CopyProbe(int v) : val(v) {}
    CopyProbe(const CopyProbe& o) : val(o.val), copies(o.copies + 1) {}
    CopyProbe(CopyProbe&& o) noexcept : val(o.val), copies(o.copies) {}
    CopyProbe& operator=(const CopyProbe&) = default;
    CopyProbe& operator=(CopyProbe&&) noexcept = default;
  };
  using CopyableNT = rfl::NamedTuple<rfl::Field<"x", CopyProbe>>;
  CopyableNT cnt(rfl::make_field<"x">(CopyProbe(7)));
  auto cnt2 = rfl::from_named_tuple<CopyableNT>(std::move(cnt));
  EXPECT_EQ(cnt2.get<"x">().val, 7);
  EXPECT_EQ(cnt2.get<"x">().copies, 0);
}

}  // namespace test_move_and_wrap
