#include <gtest/gtest.h>

#include <functional>
#include <memory>
#include <rfl.hpp>
#include <rfl/internal/concat_literals.hpp>
#include <rfl/json.hpp>
#include <string>
#include <tuple>
#include <type_traits>
#include <utility>

namespace adl_poison {

struct Poisoned {
  int value = 0;
};

template <std::size_t, class T>
void get_ref(T&) = delete;

template <std::size_t, class T>
void get_ref(const T&) = delete;

template <std::size_t, std::size_t, bool, class T>
void extract_concat_element(T&) = delete;

template <bool, class T, class S1, class S2>
void concat_impl(T&, S1, S2) = delete;

template <class T>
void mutable_data_or_null(T&) = delete;

template <class T, bool, class P1, class P2>
void extract_mixed_element(P1, P2, std::size_t) = delete;

template <bool, bool, class T, class S, class... Ts>
void concat_rfl_impl(T*, S, Ts&&...) = delete;

template <class T>
void element_at(unsigned char*, std::size_t) = delete;

template <class T>
void element_at(const unsigned char*, std::size_t) = delete;

template <bool, class Outer, class Recurse>
void splice_flattened_tuple(Outer&, Recurse&&) = delete;

template <class... Ts>
void calc_splice_plan(Ts&&...) = delete;

template <bool, class... Ts>
void splice_flattened_build(Ts&&...) = delete;

template <bool, class... Ts>
void splice_flattened_with_subs(Ts&&...) = delete;

template <bool, class... Ts>
void splice_flattened_eval(Ts&&...) = delete;

template <bool, class... Ts>
void splice_flattened_dispatch(Ts&&...) = delete;

template <class... Ts>
void move_rfl_field_tuple_to_named_tuple(Ts&&...) = delete;

}  // namespace adl_poison

namespace test_tuple_cat {

struct CountedMoveOnly {
  static inline int moves = 0;
  int value = 0;

  explicit CountedMoveOnly(int _v) : value(_v) {}
  CountedMoveOnly(const CountedMoveOnly&) = delete;
  CountedMoveOnly& operator=(const CountedMoveOnly&) = delete;
  CountedMoveOnly(CountedMoveOnly&& _other) noexcept : value(_other.value) {
    ++moves;
  }
  CountedMoveOnly& operator=(CountedMoveOnly&& _other) noexcept {
    value = _other.value;
    ++moves;
    return *this;
  }
};

struct CountedCopyable {
  static inline int copies = 0;
  static inline int moves = 0;
  int value = 0;

  explicit CountedCopyable(int _v) : value(_v) {}
  CountedCopyable(const CountedCopyable& _other) : value(_other.value) {
    ++copies;
  }
  CountedCopyable& operator=(const CountedCopyable& _other) {
    value = _other.value;
    ++copies;
    return *this;
  }
  CountedCopyable(CountedCopyable&& _other) noexcept : value(_other.value) {
    ++moves;
  }
  CountedCopyable& operator=(CountedCopyable&& _other) noexcept {
    value = _other.value;
    ++moves;
    return *this;
  }
};

TEST(TupleCat, zero_and_empty_tuples) {
  const auto empty0 = rfl::tuple_cat();
  static_assert(std::is_same_v<std::remove_cvref_t<decltype(empty0)>,
                               rfl::Tuple<>>);

  const auto empty1 = rfl::tuple_cat(rfl::Tuple<>());
  static_assert(std::is_same_v<std::remove_cvref_t<decltype(empty1)>,
                               rfl::Tuple<>>);

  const auto empty2 =
      rfl::tuple_cat(rfl::Tuple<>(), rfl::Tuple<>(), rfl::Tuple<>());
  static_assert(std::is_same_v<std::remove_cvref_t<decltype(empty2)>,
                               rfl::Tuple<>>);

  const auto empty_std = rfl::tuple_cat(std::tuple<>(), rfl::Tuple<>());
  static_assert(std::is_same_v<std::remove_cvref_t<decltype(empty_std)>,
                               rfl::Tuple<>>);

  SUCCEED();
}

TEST(TupleCat, const_and_lvalue_tuples_copy_once) {
  const auto t1 = rfl::Tuple<CountedCopyable, int>(CountedCopyable(10), 20);
  const auto t2 = rfl::Tuple<CountedCopyable, std::string>(CountedCopyable(30),
                                                           std::string("ok"));

  CountedCopyable::copies = 0;
  CountedCopyable::moves = 0;

  const auto res = rfl::tuple_cat(t1, t2);
  static_assert(std::is_same_v<std::remove_cvref_t<decltype(res)>,
                               rfl::Tuple<CountedCopyable, int, CountedCopyable,
                                          std::string>>);

  EXPECT_EQ(CountedCopyable::copies, 2);
  EXPECT_EQ(CountedCopyable::moves, 0);
  EXPECT_EQ(rfl::get<0>(res).value, 10);
  EXPECT_EQ(rfl::get<1>(res), 20);
  EXPECT_EQ(rfl::get<2>(res).value, 30);
  EXPECT_EQ(rfl::get<3>(res), "ok");

  // Direct internal::tuple::concat(const&, const&) must return rfl::Tuple,
  // not a wrapper struct.
  CountedCopyable::copies = 0;
  CountedCopyable::moves = 0;
  const auto direct_const = rfl::internal::tuple::concat(t1, t2);
  static_assert(std::is_same_v<std::remove_cvref_t<decltype(direct_const)>,
                               rfl::Tuple<CountedCopyable, int, CountedCopyable,
                                          std::string>>);
  EXPECT_EQ(CountedCopyable::copies, 2);
  EXPECT_EQ(CountedCopyable::moves, 0);

  auto m1 = rfl::Tuple<CountedCopyable>(CountedCopyable(1));
  auto m2 = rfl::Tuple<CountedCopyable>(CountedCopyable(2));
  CountedCopyable::copies = 0;
  CountedCopyable::moves = 0;
  const auto res_mut = rfl::tuple_cat(m1, m2);
  EXPECT_EQ(CountedCopyable::copies, 2);
  EXPECT_EQ(CountedCopyable::moves, 0);
  EXPECT_EQ(rfl::get<0>(res_mut).value, 1);
  EXPECT_EQ(rfl::get<1>(res_mut).value, 2);
}

TEST(TupleCat, single_tuple_lvalue_and_rvalue) {
  const auto t_const = rfl::Tuple<int, std::string>(42, "hello");
  const auto c_copy = rfl::tuple_cat(t_const);
  static_assert(std::is_same_v<std::remove_cvref_t<decltype(c_copy)>,
                               rfl::Tuple<int, std::string>>);
  EXPECT_EQ(rfl::get<0>(c_copy), 42);
  EXPECT_EQ(rfl::get<1>(c_copy), "hello");

  auto t_move = rfl::Tuple<CountedMoveOnly>(CountedMoveOnly(7));
  CountedMoveOnly::moves = 0;
  const auto c_move = rfl::tuple_cat(std::move(t_move));
  EXPECT_EQ(CountedMoveOnly::moves, 1);
  EXPECT_EQ(rfl::get<0>(c_move).value, 7);
}

TEST(TupleCat, mixed_lvalue_rvalue_and_empty_tuples) {
  const auto lval = rfl::Tuple<int, std::string>(3, "mix");
  auto rval = rfl::Tuple<CountedMoveOnly>(CountedMoveOnly(99));

  CountedMoveOnly::moves = 0;
  const auto res =
      rfl::tuple_cat(rfl::Tuple<>(), lval, rfl::Tuple<>(), std::move(rval),
                     rfl::Tuple<>());
  static_assert(std::is_same_v<std::remove_cvref_t<decltype(res)>,
                               rfl::Tuple<int, std::string, CountedMoveOnly>>);

  EXPECT_EQ(CountedMoveOnly::moves, 1);
  EXPECT_EQ(rfl::get<0>(res), 3);
  EXPECT_EQ(rfl::get<1>(res), "mix");
  EXPECT_EQ(rfl::get<2>(res).value, 99);
}

TEST(TupleCat, std_tuple_and_mixed_rfl_std_tuple_and_references) {
  const auto st1 = std::make_tuple(10, std::string("std"));
  auto rt1 = rfl::Tuple<CountedMoveOnly>(CountedMoveOnly(55));
  auto st2 = std::make_tuple(3.25);

  CountedMoveOnly::moves = 0;
  const auto mixed = rfl::tuple_cat(st1, std::move(rt1), std::move(st2));
  static_assert(
      std::is_same_v<std::remove_cvref_t<decltype(mixed)>,
                     rfl::Tuple<int, std::string, CountedMoveOnly, double>>);
  EXPECT_EQ(CountedMoveOnly::moves, 1);
  EXPECT_EQ(rfl::get<0>(mixed), 10);
  EXPECT_EQ(rfl::get<1>(mixed), "std");
  EXPECT_EQ(rfl::get<2>(mixed).value, 55);
  EXPECT_DOUBLE_EQ(rfl::get<3>(mixed), 3.25);

  // Reference wrappers and pointers stay bound to original targets.
  int x = 1;
  int y = 2;
  auto ref_t1 = rfl::Tuple<std::reference_wrapper<int>>(std::ref(x));
  auto ref_t2 = rfl::Tuple<int*, const int*>(&y, &x);
  auto ref_cat = rfl::tuple_cat(ref_t1, std::move(ref_t2));
  rfl::get<0>(ref_cat).get() = 11;
  *rfl::get<1>(ref_cat) = 22;
  EXPECT_EQ(x, 11);
  EXPECT_EQ(y, 22);
  EXPECT_EQ(*rfl::get<2>(ref_cat), 11);

  // Const-qualified element types inside rfl::Tuple.
  const auto ct = rfl::Tuple<const int>(42);
  auto rt = rfl::Tuple<const int>(99);
  const auto c_res = rfl::tuple_cat(ct, std::move(rt));
  EXPECT_EQ(rfl::get<0>(c_res), 42);
  EXPECT_EQ(rfl::get<1>(c_res), 99);
}

TEST(TupleCat, exactly_one_move_per_element_across_many_tuples) {
  auto t0 = rfl::Tuple<CountedMoveOnly>(CountedMoveOnly(0));
  auto t1 = rfl::Tuple<CountedMoveOnly>(CountedMoveOnly(1));
  auto t2 = rfl::Tuple<CountedMoveOnly>(CountedMoveOnly(2));
  auto t3 = rfl::Tuple<CountedMoveOnly>(CountedMoveOnly(3));
  auto t4 = rfl::Tuple<CountedMoveOnly, CountedMoveOnly>(CountedMoveOnly(4),
                                                         CountedMoveOnly(5));
  auto t5 = rfl::Tuple<CountedMoveOnly>(CountedMoveOnly(6));
  auto t6 = rfl::Tuple<CountedMoveOnly>(CountedMoveOnly(7));
  auto t7 = rfl::Tuple<CountedMoveOnly>(CountedMoveOnly(8));
  auto t8 = rfl::Tuple<CountedMoveOnly>(CountedMoveOnly(9));
  auto t9 = rfl::Tuple<CountedMoveOnly>(CountedMoveOnly(10));
  auto t10 = rfl::Tuple<CountedMoveOnly>(CountedMoveOnly(11));
  auto t11 = rfl::Tuple<CountedMoveOnly>(CountedMoveOnly(12));
  auto t12 = rfl::Tuple<CountedMoveOnly>(CountedMoveOnly(13));
  auto t13 = rfl::Tuple<CountedMoveOnly>(CountedMoveOnly(14));
  auto t14 = rfl::Tuple<CountedMoveOnly>(CountedMoveOnly(15));
  auto t15 = rfl::Tuple<CountedMoveOnly, CountedMoveOnly>(CountedMoveOnly(16),
                                                          CountedMoveOnly(17));
  auto t16 = rfl::Tuple<CountedMoveOnly>(CountedMoveOnly(18));
  auto t17 = rfl::Tuple<CountedMoveOnly>(CountedMoveOnly(19));

  CountedMoveOnly::moves = 0;
  const auto combined = rfl::tuple_cat(
      rfl::Tuple<>(), std::move(t0), std::move(t1), std::move(t2),
      std::move(t3), std::move(t4), rfl::Tuple<>(), std::move(t5),
      std::move(t6), std::move(t7), std::move(t8), std::move(t9),
      std::move(t10), std::move(t11), std::move(t12), std::move(t13),
      std::move(t14), std::move(t15), std::move(t16), std::move(t17),
      rfl::Tuple<>());

  static_assert(rfl::tuple_size_v<decltype(combined)> == 20);
  EXPECT_EQ(CountedMoveOnly::moves, 20);
  EXPECT_EQ(rfl::get<0>(combined).value, 0);
  EXPECT_EQ(rfl::get<5>(combined).value, 5);
  EXPECT_EQ(rfl::get<17>(combined).value, 17);
  EXPECT_EQ(rfl::get<19>(combined).value, 19);
}

TEST(TupleCat, arity_boundaries_7_8_9_and_65) {
  const auto c7 = rfl::tuple_cat(rfl::make_tuple(0), rfl::make_tuple(1),
                                 rfl::make_tuple(2), rfl::make_tuple(3),
                                 rfl::make_tuple(4), rfl::make_tuple(5),
                                 rfl::make_tuple(6));
  static_assert(rfl::tuple_size_v<decltype(c7)> == 7);
  EXPECT_EQ(rfl::get<6>(c7), 6);

  const auto c8 = rfl::tuple_cat(rfl::make_tuple(0), rfl::make_tuple(1),
                                 rfl::make_tuple(2), rfl::make_tuple(3),
                                 rfl::make_tuple(4), rfl::make_tuple(5),
                                 rfl::make_tuple(6), rfl::make_tuple(7));
  static_assert(rfl::tuple_size_v<decltype(c8)> == 8);
  EXPECT_EQ(rfl::get<7>(c8), 7);

  const auto c9 = rfl::tuple_cat(
      rfl::make_tuple(0), rfl::make_tuple(1), rfl::make_tuple(2),
      rfl::make_tuple(3), rfl::make_tuple(4), rfl::make_tuple(5),
      rfl::make_tuple(6), rfl::make_tuple(7), rfl::make_tuple(8));
  static_assert(rfl::tuple_size_v<decltype(c9)> == 9);
  EXPECT_EQ(rfl::get<8>(c9), 8);

  const auto c65 = []<std::size_t... _is>(std::index_sequence<_is...>) {
    return rfl::tuple_cat(rfl::make_tuple(static_cast<int>(_is))...);
  }(std::make_index_sequence<65>{});
  static_assert(rfl::tuple_size_v<decltype(c65)> == 65);
  EXPECT_EQ(rfl::get<0>(c65), 0);
  EXPECT_EQ(rfl::get<32>(c65), 32);
  EXPECT_EQ(rfl::get<64>(c65), 64);
}

TEST(TupleCat, adl_poisoned_get_ref_does_not_hijack) {
  const auto lval = rfl::Tuple<adl_poison::Poisoned>(adl_poison::Poisoned{11});
  auto rval =
      rfl::Tuple<adl_poison::Poisoned, int>(adl_poison::Poisoned{22}, 33);

  const auto mixed = rfl::tuple_cat(lval, std::move(rval));
  static_assert(
      std::is_same_v<std::remove_cvref_t<decltype(mixed)>,
                     rfl::Tuple<adl_poison::Poisoned, adl_poison::Poisoned,
                                int>>);
  EXPECT_EQ(rfl::get<0>(mixed).value, 11);
  EXPECT_EQ(rfl::get<1>(mixed).value, 22);
  EXPECT_EQ(rfl::get<2>(mixed), 33);

  const auto both_const = rfl::tuple_cat(lval, lval);
  EXPECT_EQ(rfl::get<0>(both_const).value, 11);
  EXPECT_EQ(rfl::get<1>(both_const).value, 11);
}

struct AdlInner {
  adl_poison::Poisoned inner_p;
};

struct WithAdlFlat {
  rfl::Flatten<AdlInner> flat;
  adl_poison::Poisoned outer_p;
};

struct AnnotatedAdlInner {
  rfl::Field<"inner_p", adl_poison::Poisoned> inner_p;
};

struct AnnotatedWithAdlFlat {
  rfl::Flatten<AnnotatedAdlInner> flat;
  rfl::Field<"outer_p", adl_poison::Poisoned> outer_p;
};

TEST(TupleCat, adl_poisoned_flatten_and_const_field_tuple) {
  // Plain struct with ADL-poisoned field + rfl::Flatten (to_view + to_named_tuple + from_named_tuple).
  WithAdlFlat wf{.flat = AdlInner{.inner_p = adl_poison::Poisoned{7}},
                 .outer_p = adl_poison::Poisoned{8}};
  const auto view = rfl::to_view(wf);
  EXPECT_EQ(rfl::get<"inner_p">(view)->value, 7);
  EXPECT_EQ(rfl::get<"outer_p">(view)->value, 8);
  auto nt = rfl::to_named_tuple(std::move(wf));
  EXPECT_EQ(rfl::get<"inner_p">(nt).value, 7);
  EXPECT_EQ(rfl::get<"outer_p">(nt).value, 8);
  const auto rebuilt = rfl::from_named_tuple<WithAdlFlat>(std::move(nt));
  EXPECT_EQ(rebuilt.flat.get().inner_p.value, 7);
  EXPECT_EQ(rebuilt.outer_p.value, 8);

  // Annotated struct with ADL-poisoned field + rfl::Flatten.
  AnnotatedWithAdlFlat awf{
      .flat = AnnotatedAdlInner{.inner_p = adl_poison::Poisoned{13}},
      .outer_p = adl_poison::Poisoned{14}};
  const auto aview = rfl::to_view(awf);
  EXPECT_EQ(rfl::get<"inner_p">(aview)->value, 13);
  EXPECT_EQ(rfl::get<"outer_p">(aview)->value, 14);
  auto ant = rfl::to_named_tuple(std::move(awf));
  const auto arebuilt =
      rfl::from_named_tuple<AnnotatedWithAdlFlat>(std::move(ant));
  EXPECT_EQ(arebuilt.flat.get().inner_p.value().value, 13);
  EXPECT_EQ(arebuilt.outer_p.value().value, 14);

  // const FieldTuple (plain, flattened, and std::tuple) in move_field_tuple_to_named_tuple.
  const auto const_ft = rfl::make_tuple(rfl::make_field<"a">(1),
                                        rfl::make_field<"b">(std::string("hi")));
  const auto const_nt = rfl::internal::move_field_tuple_to_named_tuple(const_ft);
  EXPECT_EQ(rfl::get<"a">(const_nt), 1);
  EXPECT_EQ(rfl::get<"b">(const_nt), "hi");

  const auto const_flat_ft = rfl::make_tuple(
      rfl::Flatten<AdlInner>(AdlInner{.inner_p = adl_poison::Poisoned{5}}),
      rfl::make_field<"z">(9));
  const auto const_flat_nt =
      rfl::internal::move_field_tuple_to_named_tuple(const_flat_ft);
  EXPECT_EQ(rfl::get<"inner_p">(const_flat_nt).value, 5);
  EXPECT_EQ(rfl::get<"z">(const_flat_nt), 9);

  const auto std_ft = std::make_tuple(rfl::make_field<"x">(42),
                                      rfl::make_field<"y">(std::string("std")));
  const auto std_nt = rfl::internal::move_field_tuple_to_named_tuple(std_ft);
  EXPECT_EQ(rfl::get<"x">(std_nt), 42);
  EXPECT_EQ(rfl::get<"y">(std_nt), "std");
}

struct EmptyStruct {};

struct SingleFieldStruct {
  int only = 0;
};

struct MoveOnlyStruct {
  std::unique_ptr<int> ptr;
  rfl::Box<std::string> label;
};

TEST(MoveFromTuple, empty_single_and_move_only_structs) {
  const auto empty_json = rfl::json::write(EmptyStruct{});
  const auto empty_res = rfl::json::read<EmptyStruct>(empty_json);
  ASSERT_TRUE(empty_res.has_value()) << empty_res.error().what();

  const auto single_res = rfl::json::read<SingleFieldStruct>(R"({"only":123})");
  ASSERT_TRUE(single_res.has_value()) << single_res.error().what();
  EXPECT_EQ(single_res.value().only, 123);

  auto mo = MoveOnlyStruct{.ptr = std::make_unique<int>(77),
                           .label = rfl::make_box<std::string>("move-only")};
  auto nt = rfl::to_named_tuple(std::move(mo));
  auto rebuilt = rfl::from_named_tuple<MoveOnlyStruct>(std::move(nt));
  ASSERT_NE(rebuilt.ptr, nullptr);
  EXPECT_EQ(*rebuilt.ptr, 77);
  EXPECT_EQ(*rebuilt.label, "move-only");

  const auto mo_json = rfl::json::write(rebuilt);
  const auto mo_res = rfl::json::read<MoveOnlyStruct>(mo_json);
  ASSERT_TRUE(mo_res.has_value()) << mo_res.error().what();
  ASSERT_NE(mo_res.value().ptr, nullptr);
  EXPECT_EQ(*mo_res.value().ptr, 77);
  EXPECT_EQ(*mo_res.value().label, "move-only");
}

struct InnerLeaf {
  int leaf_a;
  std::string leaf_b;
};

struct MidFlat {
  int mid_before;
  rfl::Flatten<InnerLeaf> leaf;
  double mid_after;
};

struct OuterNestedFlat {
  std::string head;
  rfl::Flatten<MidFlat> mid;
  rfl::Flatten<EmptyStruct> empty_flat;
  int tail;
};

struct OnlyEmptyFlatten {
  rfl::Flatten<EmptyStruct> empty_a;
  rfl::Flatten<EmptyStruct> empty_b;
};

TEST(MoveFromTuple, nested_flatten_and_empty_flatten_roundtrip) {
  auto orig = OuterNestedFlat{
      .head = "start",
      .mid = MidFlat{.mid_before = 1,
                     .leaf = InnerLeaf{.leaf_a = 2, .leaf_b = "deep"},
                     .mid_after = 3.5},
      .empty_flat = EmptyStruct{},
      .tail = 9};

  const auto json_str = rfl::json::write(orig);
  EXPECT_EQ(
      json_str,
      R"({"head":"start","mid_before":1,"leaf_a":2,"leaf_b":"deep","mid_after":3.5,"tail":9})");

  // Mutable to_view through nested Flatten modifies underlying fields in place.
  auto view = rfl::to_view(orig);
  *rfl::get<"leaf_a">(view) = 200;
  *rfl::get<"tail">(view) = 90;
  EXPECT_EQ(orig.mid.get().leaf.get().leaf_a, 200);
  EXPECT_EQ(orig.tail, 90);
  *rfl::get<"leaf_a">(view) = 2;
  *rfl::get<"tail">(view) = 9;

  const auto res = rfl::json::read<OuterNestedFlat>(json_str);
  ASSERT_TRUE(res.has_value()) << res.error().what();
  EXPECT_EQ(res.value().head, "start");
  EXPECT_EQ(res.value().mid.get().mid_before, 1);
  EXPECT_EQ(res.value().mid.get().leaf.get().leaf_a, 2);
  EXPECT_EQ(res.value().mid.get().leaf.get().leaf_b, "deep");
  EXPECT_DOUBLE_EQ(res.value().mid.get().mid_after, 3.5);
  EXPECT_EQ(res.value().tail, 9);

  auto nt = rfl::to_named_tuple(std::move(orig));
  const auto rebuilt = rfl::from_named_tuple<OuterNestedFlat>(std::move(nt));
  EXPECT_EQ(rfl::json::write(rebuilt), json_str);

  // Struct whose only members are empty flattened structs.
  const auto only_empty_json = rfl::json::write(OnlyEmptyFlatten{});
  EXPECT_EQ(only_empty_json, "{}");
  const auto only_empty_res = rfl::json::read<OnlyEmptyFlatten>(only_empty_json);
  ASSERT_TRUE(only_empty_res.has_value()) << only_empty_res.error().what();
  auto oe_nt = rfl::to_named_tuple(OnlyEmptyFlatten{});
  auto oe_rebuilt = rfl::from_named_tuple<OnlyEmptyFlatten>(std::move(oe_nt));
  EXPECT_EQ(rfl::json::write(oe_rebuilt), "{}");
}

#define RFL_TEST_FIELDS_8(p) \
  int p##0;                  \
  int p##1;                  \
  int p##2;                  \
  int p##3;                  \
  int p##4;                  \
  int p##5;                  \
  int p##6;                  \
  int p##7;

struct Wide64 {
  RFL_TEST_FIELDS_8(a)
  RFL_TEST_FIELDS_8(b)
  RFL_TEST_FIELDS_8(c)
  RFL_TEST_FIELDS_8(d)
  RFL_TEST_FIELDS_8(e)
  RFL_TEST_FIELDS_8(f)
  RFL_TEST_FIELDS_8(g)
  RFL_TEST_FIELDS_8(h)
};

struct FlatPair {
  int fp0;
  int fp1;
};

struct WideFlatten64 {
  rfl::Flatten<FlatPair> pair;
  RFL_TEST_FIELDS_8(a)
  RFL_TEST_FIELDS_8(b)
  RFL_TEST_FIELDS_8(c)
  RFL_TEST_FIELDS_8(d)
  RFL_TEST_FIELDS_8(e)
  RFL_TEST_FIELDS_8(f)
  RFL_TEST_FIELDS_8(g)
  int z0;
  int z1;
  int z2;
  int z3;
  int z4;
  int z5;
};

#undef RFL_TEST_FIELDS_8

TEST(MoveFromTuple, wide_64_plain_and_flatten_roundtrip) {
  Wide64 w{};
  w.a0 = 1;
  w.d4 = 44;
  w.h7 = 64;

  const auto w_json = rfl::json::write(w);
  const auto w_res = rfl::json::read<Wide64>(w_json);
  ASSERT_TRUE(w_res.has_value()) << w_res.error().what();
  EXPECT_EQ(w_res.value().a0, 1);
  EXPECT_EQ(w_res.value().d4, 44);
  EXPECT_EQ(w_res.value().h7, 64);

  auto wf = WideFlatten64{};
  wf.pair.get().fp0 = 100;
  wf.pair.get().fp1 = 200;
  wf.a0 = 10;
  wf.g7 = 77;
  wf.z5 = 999;

  const auto wf_json = rfl::json::write(wf);
  const auto wf_res = rfl::json::read<WideFlatten64>(wf_json);
  ASSERT_TRUE(wf_res.has_value()) << wf_res.error().what();
  EXPECT_EQ(wf_res.value().pair.get().fp0, 100);
  EXPECT_EQ(wf_res.value().pair.get().fp1, 200);
  EXPECT_EQ(wf_res.value().a0, 10);
  EXPECT_EQ(wf_res.value().g7, 77);
  EXPECT_EQ(wf_res.value().z5, 999);

  auto wf_nt = rfl::to_named_tuple(std::move(wf));
  const auto wf_rebuilt =
      rfl::from_named_tuple<WideFlatten64>(std::move(wf_nt));
  EXPECT_EQ(rfl::json::write(wf_rebuilt), wf_json);

  // TaggedUnion with a wide struct exercises TaggedUnionWrapper -> Flatten.
  using WideUnion = rfl::TaggedUnion<"kind", Wide64, FlatPair>;
  WideUnion u = w;
  const auto u_json = rfl::json::write(u);
  const auto u_res = rfl::json::read<WideUnion>(u_json);
  ASSERT_TRUE(u_res.has_value()) << u_res.error().what();
  ASSERT_TRUE(rfl::holds_alternative<Wide64>(u_res.value().variant()));
  EXPECT_EQ(rfl::get<Wide64>(u_res.value().variant()).h7, 64);
}

TEST(ConcatLiterals, edge_cases_and_order) {
  using rfl::internal::concat_literals;

  static_assert(std::is_same_v<decltype(concat_literals()), rfl::Literal<>>);
  static_assert(std::is_same_v<decltype(concat_literals(rfl::Literal<>{})),
                               rfl::Literal<>>);
  static_assert(std::is_same_v<decltype(concat_literals(rfl::Literal<"a">{})),
                               rfl::Literal<"a">>);
  static_assert(
      std::is_same_v<decltype(concat_literals(rfl::Literal<"a", "b">{})),
                     rfl::Literal<"a", "b">>);
  static_assert(
      std::is_same_v<decltype(concat_literals(rfl::Literal<"a">{},
                                              rfl::Literal<"b">{},
                                              rfl::Literal<"c">{})),
                     rfl::Literal<"a", "b", "c">>);
  static_assert(std::is_same_v<decltype(concat_literals(rfl::Literal<>{},
                                                        rfl::Literal<>{},
                                                        rfl::Literal<>{})),
                               rfl::Literal<>>);
  static_assert(
      std::is_same_v<
          decltype(concat_literals(rfl::Literal<>{}, rfl::Literal<"a", "b">{},
                                   rfl::Literal<>{}, rfl::Literal<"c">{},
                                   rfl::Literal<"d", "e", "f">{},
                                   rfl::Literal<>{})),
          rfl::Literal<"a", "b", "c", "d", "e", "f">>);
  static_assert(
      std::is_same_v<decltype(concat_literals(rfl::Literal<"x">{},
                                              rfl::Literal<"x", "y">{})),
                     rfl::Literal<"x", "x", "y">>);

  SUCCEED();
}

}  // namespace test_tuple_cat
