#include <gtest/gtest.h>

#include <memory>
#include <rfl.hpp>
#include <rfl/field_names_t.hpp>
#include <rfl/from_named_tuple.hpp>
#include <rfl/internal/field_tuple_t.hpp>
#include <rfl/internal/flattened_ptr_tuple_t.hpp>
#include <rfl/internal/flattened_tuple_t.hpp>
#include <rfl/json.hpp>
#include <string>
#include <type_traits>
#include <utility>

namespace test_invoke_result_decltype {

struct Obj {
  std::string a;
  std::string b;
  long c;
};

struct Inner {
  int x;
  std::string y;
};

struct OuterFlattened {
  rfl::Flatten<Inner> inner;
  double z;
};

using FlatNt = rfl::NamedTuple<rfl::Field<"k", int>, rfl::Field<"v", std::string>>;

struct OuterFlattenedNt {
  rfl::Flatten<FlatNt> nt;
  rfl::Field<"flag", bool> flag;
};

using MoveOnlyFlatNt = rfl::NamedTuple<rfl::Field<"p", std::unique_ptr<int>>>;

struct OuterMoveOnlyFlattenedNt {
  rfl::Flatten<MoveOnlyFlatNt> nt;
  rfl::Field<"tag", int> tag;
};

struct FieldStruct {
  rfl::Field<"first", int> first;
  rfl::Field<"second", std::string> second;
};

template <class T>
auto auto_return_double(const T& _v) {
  return _v * 2;
}

template <class T>
auto auto_return_result(const T& _v) {
  return rfl::Result<T>(_v + 1);
}

struct ConstOnlyCallable {
  int operator()(const int& _v) const { return _v + 10; }
  int operator()(int&&) && = delete;
};

struct ConstOnlyResultCallable {
  rfl::Result<int> operator()(const int& _v) const { return _v + 20; }
  rfl::Result<int> operator()(int&&) && = delete;
};

struct OverloadByValueCategory {
  int operator()(const int&) const { return 1; }
  double operator()(int&&) const { return 2.5; }
};

struct OverloadResultByValueCategory {
  rfl::Result<int> operator()(const int&) const { return 1; }
  rfl::Result<double> operator()(int&&) const { return 2.5; }
};

// Compile-time checks for field_names_t (triggers MSVC 14.52 C3539 with invoke_result).
static_assert(std::is_same_v<rfl::field_names_t<Obj>,
                             rfl::Literal<"a", "b", "c">>);
static_assert(std::is_same_v<rfl::field_names_t<const Obj>,
                             rfl::Literal<"a", "b", "c">>);
static_assert(std::is_same_v<rfl::field_names_t<Obj&>,
                             rfl::Literal<"a", "b", "c">>);
static_assert(std::is_same_v<rfl::field_names_t<const Obj&>,
                             rfl::Literal<"a", "b", "c">>);
static_assert(std::is_same_v<rfl::field_names_t<OuterFlattened>,
                             rfl::Literal<"x", "y", "z">>);
static_assert(std::is_same_v<rfl::field_names_t<FieldStruct>,
                             rfl::Literal<"first", "second">>);

// Compile-time checks for internal::field_tuple_t and internal::flattened_ptr_tuple_t.
static_assert(rfl::tuple_size_v<rfl::internal::field_tuple_t<Obj>> == 3);
static_assert(rfl::tuple_size_v<rfl::internal::flattened_ptr_tuple_t<Obj>> == 3);
static_assert(
    rfl::tuple_size_v<rfl::internal::flattened_ptr_tuple_t<Obj&>> == 3);
static_assert(
    rfl::tuple_size_v<rfl::internal::flattened_ptr_tuple_t<const Obj&>> == 3);
static_assert(
    rfl::tuple_size_v<rfl::internal::flattened_ptr_tuple_t<OuterFlattened>> == 3);
static_assert(
    rfl::tuple_size_v<rfl::internal::flattened_tuple_t<OuterFlattened>> == 3);

TEST(json, test_issue_805_repro_json_read) {
  // Exact reproducer from munich-data-engineering/reflect-cpp#805
  // (CTAD on rfl::Result + rfl::json::read<Obj>).
  rfl::Result result =
      rfl::json::read<Obj>("{\"a\":\"x\",\"b\":\"y\",\"c\":10}");
  ASSERT_TRUE(result.has_value());
  EXPECT_EQ(result->a, "x");
  EXPECT_EQ(result->b, "y");
  EXPECT_EQ(result->c, 10L);
}

TEST(json, test_move_from_named_tuple_and_flattened) {
  const auto nt = rfl::make_named_tuple(rfl::make_field<"x">(7),
                                        rfl::make_field<"y">(std::string("hi")),
                                        rfl::make_field<"z">(3.5));
  const auto out = rfl::from_named_tuple<OuterFlattened>(nt);
  EXPECT_EQ(out.inner.value_.x, 7);
  EXPECT_EQ(out.inner.value_.y, "hi");
  EXPECT_DOUBLE_EQ(out.z, 3.5);

  const auto flat_nt =
      rfl::make_named_tuple(rfl::make_field<"k">(42),
                            rfl::make_field<"v">(std::string("ok")),
                            rfl::make_field<"flag">(true));
  const auto out_nt = rfl::from_named_tuple<OuterFlattenedNt>(flat_nt);
  EXPECT_EQ(out_nt.nt.value_.get<"k">(), 42);
  EXPECT_EQ(out_nt.nt.value_.get<"v">(), "ok");
  EXPECT_TRUE(out_nt.flag());

  // Move-only flattened NamedTuple proves move_from_named_tuple selects the
  // non-const nt_to_ptr_named_tuple(T&) overload (mutable pointers).
  auto move_nt = rfl::make_named_tuple(
      rfl::make_field<"p">(std::make_unique<int>(123)),
      rfl::make_field<"tag">(9));
  const auto out_move =
      rfl::from_named_tuple<OuterMoveOnlyFlattenedNt>(std::move(move_nt));
  ASSERT_NE(out_move.nt.value_.get<"p">(), nullptr);
  EXPECT_EQ(*out_move.nt.value_.get<"p">(), 123);
  EXPECT_EQ(out_move.tag(), 9);
}

TEST(json, test_result_and_then_and_transform_decltype) {
  const rfl::Result<int> ok_const = 5;
  const rfl::Result<int> err_const = rfl::error("boom");

  // Auto-returning function templates on const& and && overloads.
  EXPECT_EQ(ok_const.transform(auto_return_double<int>).value(), 10);
  EXPECT_EQ(rfl::Result<int>(5).transform(auto_return_double<int>).value(), 10);
  EXPECT_EQ(ok_const.and_then(auto_return_result<int>).value(), 6);
  EXPECT_EQ(rfl::Result<int>(5).and_then(auto_return_result<int>).value(), 6);
  EXPECT_FALSE(err_const.transform(auto_return_double<int>).has_value());
  EXPECT_FALSE(err_const.and_then(auto_return_result<int>).has_value());

  // Const-only callables (rvalue operator() deleted) on all 4 overloads.
  const ConstOnlyCallable fn_t{};
  const ConstOnlyResultCallable fn_a{};
  EXPECT_EQ(ok_const.transform(fn_t).value(), 15);
  EXPECT_EQ(rfl::Result<int>(5).transform(fn_t).value(), 15);
  EXPECT_EQ(ok_const.and_then(fn_a).value(), 25);
  EXPECT_EQ(rfl::Result<int>(5).and_then(fn_a).value(), 25);

  // Overloaded callables respect const& vs && value category of contained T.
  const OverloadByValueCategory ov_t{};
  const auto t_lval = ok_const.transform(ov_t);
  static_assert(std::is_same_v<decltype(t_lval), const rfl::Result<int>>);
  EXPECT_EQ(t_lval.value(), 1);

  const auto t_rval = rfl::Result<int>(5).transform(ov_t);
  static_assert(std::is_same_v<decltype(t_rval), const rfl::Result<double>>);
  EXPECT_DOUBLE_EQ(t_rval.value(), 2.5);

  const OverloadResultByValueCategory ov_a{};
  const auto a_lval = ok_const.and_then(ov_a);
  static_assert(std::is_same_v<decltype(a_lval), const rfl::Result<int>>);
  EXPECT_EQ(a_lval.value(), 1);

  const auto a_rval = rfl::Result<int>(5).and_then(ov_a);
  static_assert(std::is_same_v<decltype(a_rval), const rfl::Result<double>>);
  EXPECT_DOUBLE_EQ(a_rval.value(), 2.5);

  // Move-only T on const& and && overloads.
  const rfl::Result<std::unique_ptr<int>> ok_ptr = std::make_unique<int>(99);
  EXPECT_EQ(ok_ptr.transform([](const auto& _p) { return *_p; }).value(), 99);
  EXPECT_EQ(rfl::Result<std::unique_ptr<int>>(std::make_unique<int>(88))
                .transform([](auto _p) { return *_p; })
                .value(),
            88);
  EXPECT_EQ(
      ok_ptr.and_then([](const auto& _p) { return rfl::Result<int>(*_p + 1); })
          .value(),
      100);
  EXPECT_EQ(rfl::Result<std::unique_ptr<int>>(std::make_unique<int>(77))
                .and_then([](auto _p) { return rfl::Result<int>(*_p); })
                .value(),
            77);
}

}  // namespace test_invoke_result_decltype
