#include <gtest/gtest.h>

#include <rfl.hpp>
#include <rfl/json.hpp>
#include <stdexcept>
#include <string>
#include <vector>

namespace test_w2_t6_processors_validators {

struct Record {
  int first_field = 1;
  std::string second_field = "hello";
  bool operator==(const Record&) const = default;
};

struct EmptyRec {
  bool operator==(const EmptyRec&) const = default;
};

struct CopyCountedElem {
  static inline int copies = 0;
  int v = 0;
  CopyCountedElem() = default;
  CopyCountedElem(int x) : v(x) {}
  CopyCountedElem(const CopyCountedElem& o) : v(o.v) { ++copies; }
  CopyCountedElem(CopyCountedElem&&) noexcept = default;
  CopyCountedElem& operator=(const CopyCountedElem& o) {
    v = o.v;
    ++copies;
    return *this;
  }
  CopyCountedElem& operator=(CopyCountedElem&&) noexcept = default;
};

struct ElemWrap {
  int value;
  rfl::Skip<CopyCountedElem> tracker;
};

TEST(w2_t6_processors_validators, markers_and_add_struct_name) {
  const Record rec{.first_field = 10, .second_field = "world"};
  const auto encoded = rfl::json::write<
      rfl::NoExtraFields, rfl::DefaultIfMissing, rfl::FailFast,
      rfl::UnderlyingEnums, rfl::AddStructName<"type">>(rec);
  EXPECT_EQ(encoded,
            R"({"type":"Record","first_field":10,"second_field":"world"})");

  const auto decoded = rfl::json::read<
      Record, rfl::NoExtraFields, rfl::DefaultIfMissing, rfl::FailFast,
      rfl::UnderlyingEnums, rfl::AddStructName<"type">>(encoded);
  ASSERT_TRUE(decoded.has_value()) << decoded.error().what();
  EXPECT_EQ(*decoded, rec);

  // Empty struct + AddStructName
  const auto empty_json =
      rfl::json::write<rfl::AddStructName<"kind">>(EmptyRec{});
  EXPECT_EQ(empty_json, R"({"kind":"EmptyRec"})");
  const auto empty_back =
      rfl::json::read<EmptyRec, rfl::AddStructName<"kind">>(empty_json);
  EXPECT_TRUE(empty_back.has_value());

  // view_t and processed_t remain value types (not rvalue references).
  static_assert(!std::is_reference_v<
                rfl::view_t<Record, rfl::NoExtraFields, rfl::FailFast>>);
  static_assert(!std::is_reference_v<rfl::internal::processed_t<
                    Record, rfl::Processors<rfl::NoExtraFields, rfl::FailFast>>>);
}

TEST(w2_t6_processors_validators, composite_validators_zero_copies) {
  using AnySized = rfl::Validator<
      std::vector<ElemWrap>,
      rfl::AnyOf<rfl::Size<rfl::EqualTo<1>>, rfl::Size<rfl::EqualTo<2>>,
                 rfl::Size<rfl::EqualTo<3>>, rfl::Size<rfl::EqualTo<4>>>>;

  using OneSized = rfl::Validator<
      std::vector<ElemWrap>,
      rfl::OneOf<rfl::Size<rfl::EqualTo<1>>, rfl::Size<rfl::EqualTo<2>>,
                 rfl::Size<rfl::EqualTo<3>>, rfl::Size<rfl::EqualTo<4>>>>;

  using AllSized = rfl::Validator<
      std::vector<ElemWrap>,
      rfl::AllOf<rfl::Size<rfl::Minimum<1>>, rfl::Size<rfl::Maximum<10>>,
                 rfl::Size<rfl::NotEqualTo<5>>>>;

  // Move into AnyOf -> 0 copies even when matching the 4th branch!
  CopyCountedElem::copies = 0;
  std::vector<ElemWrap> v4(4);
  const auto r_any = AnySized::from_value(std::move(v4));
  ASSERT_TRUE(r_any.has_value()) << r_any.error().what();
  EXPECT_EQ(CopyCountedElem::copies, 0);

  // Move into OneOf -> 0 copies across all 4 branches (was K+1 = 5 deep copies)!
  CopyCountedElem::copies = 0;
  std::vector<ElemWrap> v3(3);
  const auto r_one = OneSized::from_value(std::move(v3));
  ASSERT_TRUE(r_one.has_value()) << r_one.error().what();
  EXPECT_EQ(CopyCountedElem::copies, 0);

  // Move into AllOf -> 0 copies!
  CopyCountedElem::copies = 0;
  std::vector<ElemWrap> v2(2);
  const auto r_all = AllSized::from_value(std::move(v2));
  ASSERT_TRUE(r_all.has_value()) << r_all.error().what();
  EXPECT_EQ(CopyCountedElem::copies, 0);

  // AnyOf failure error format preserved.
  std::vector<ElemWrap> v9(9);
  const auto r_any_fail = AnySized::from_value(std::move(v9));
  ASSERT_FALSE(r_any_fail.has_value());
  EXPECT_NE(r_any_fail.error().what().find(
                "Expected at least one of the following validations to pass"),
            std::string::npos);

  // OneOf multiple-match failure error format preserved.
  using Overlap = rfl::Validator<
      int, rfl::OneOf<rfl::Minimum<0>, rfl::Maximum<10>, rfl::NotEqualTo<99>>>;
  const auto r_ov = Overlap::from_value(5);
  ASSERT_FALSE(r_ov.has_value());
  EXPECT_NE(r_ov.error().what().find("Expected exactly 1 out of 3 validations"),
            std::string::npos);
}

struct CustomNoCheckValidator {
  static rfl::Result<int> validate(int _v) {
    if (_v < 0) {
      throw std::runtime_error("custom negative");
    }
    if (_v % 2 != 0) {
      return rfl::error("must be even");
    }
    return _v + 100;  // mutating validator!
  }
};

TEST(w2_t6_processors_validators, custom_validator_without_check_fallback) {
  using AnyCustom =
      rfl::Validator<int, rfl::AnyOf<rfl::EqualTo<7>, CustomNoCheckValidator>>;
  const auto r1 = AnyCustom::from_value(4);
  ASSERT_TRUE(r1.has_value());
  EXPECT_EQ(r1->value(), 104);  // mutation preserved!

  const auto r_throw = AnyCustom::from_value(-3);
  ASSERT_FALSE(r_throw.has_value());
  EXPECT_NE(r_throw.error().what().find("custom negative"), std::string::npos);

  using OneCustom =
      rfl::Validator<int, rfl::OneOf<rfl::EqualTo<7>, CustomNoCheckValidator>>;
  const auto r2 = OneCustom::from_value(4);
  ASSERT_TRUE(r2.has_value());
  EXPECT_EQ(r2->value(), 104);
}

struct CustomWithBoolCheck {
  static bool check(int _v) noexcept { return _v % 2 == 0; }
  static rfl::Result<int> validate(int _v) noexcept {
    if (!check(_v)) {
      return rfl::error("odd");
    }
    return _v;
  }
};

struct CustomWithOptionalErrorCheckAndMutatingValidate {
  static inline int check_calls = 0;
  static std::optional<rfl::Error> check(int) noexcept {
    ++check_calls;
    return std::nullopt;
  }
  static rfl::Result<int> validate(int _v) noexcept { return _v * 2; }
};

struct TrimValidator {
  static rfl::Result<std::string> validate(std::string _s) noexcept {
    while (!_s.empty() && _s.front() == ' ') _s.erase(_s.begin());
    while (!_s.empty() && _s.back() == ' ') _s.pop_back();
    return _s;
  }
};

TEST(w2_t6_processors_validators, custom_validator_check_collision_and_oneof_transform) {
  // P1 regression: a custom validator with static bool check(int) must NOT
  // collide with the library-scoped rfl_check protocol.
  using AllBoolCheck =
      rfl::Validator<int, rfl::AllOf<rfl::Minimum<0>, CustomWithBoolCheck>>;
  const auto r1 = AllBoolCheck::from_value(4);
  ASSERT_TRUE(r1.has_value());
  EXPECT_EQ(r1->value(), 4);
  EXPECT_FALSE(AllBoolCheck::from_value(3).has_value());

  using AnyBoolCheck =
      rfl::Validator<int, rfl::AnyOf<rfl::EqualTo<99>, CustomWithBoolCheck>>;
  ASSERT_TRUE(AnyBoolCheck::from_value(6).has_value());

  using OneBoolCheck =
      rfl::Validator<int, rfl::OneOf<rfl::EqualTo<99>, CustomWithBoolCheck>>;
  ASSERT_TRUE(OneBoolCheck::from_value(6).has_value());

  // Even a custom validator with std::optional<Error> check(int) must NOT be
  // mistakenly treated as non-mutating: validate() must run and mutate.
  CustomWithOptionalErrorCheckAndMutatingValidate::check_calls = 0;
  using AllMutCheck =
      rfl::Validator<int, rfl::AllOf<rfl::Minimum<0>,
                                     CustomWithOptionalErrorCheckAndMutatingValidate>>;
  const auto rm = AllMutCheck::from_value(5);
  ASSERT_TRUE(rm.has_value());
  EXPECT_EQ(rm->value(), 10);
  EXPECT_EQ(CustomWithOptionalErrorCheckAndMutatingValidate::check_calls, 0);

  // OneOf preserves transformation when the unique passing branch transforms.
  using OneTrim =
      rfl::Validator<std::string,
                     rfl::OneOf<rfl::Size<rfl::EqualTo<0>>, TrimValidator>>;
  const auto rt = OneTrim::from_value(std::string("  xy  "));
  ASSERT_TRUE(rt.has_value());
  EXPECT_EQ(rt->value(), "xy");
}

struct ThrowingMoveValue {
  int v = 0;
  int throw_on_move_countdown = 0;
  ThrowingMoveValue() = default;
  ThrowingMoveValue(int _v, int _countdown)
      : v(_v), throw_on_move_countdown(_countdown) {}
  ThrowingMoveValue(const ThrowingMoveValue&) = default;
  ThrowingMoveValue(ThrowingMoveValue&& _other)
      : v(_other.v),
        throw_on_move_countdown(_other.throw_on_move_countdown > 0
                                    ? _other.throw_on_move_countdown - 1
                                    : 0) {
    if (_other.throw_on_move_countdown == 1) {
      throw std::runtime_error("move failed");
    }
  }
  ThrowingMoveValue& operator=(const ThrowingMoveValue&) = default;
  ThrowingMoveValue& operator=(ThrowingMoveValue&&) = default;
};

struct ThrowingMovePassValidator {
  static rfl::Result<ThrowingMoveValue> validate(const ThrowingMoveValue& _v) {
    // Construct Result<ThrowingMoveValue> via const& (no move), leaving
    // countdown == 1 so passed_value.emplace(std::move(*res)) throws inside
    // OneOf::validate's try/catch block.
    const ThrowingMoveValue out(_v.v, 1);
    return rfl::Result<ThrowingMoveValue>(out);
  }
  template <class T>
  static rfl::parsing::schema::ValidationType to_schema() {
    return rfl::parsing::schema::ValidationType{
        rfl::parsing::schema::ValidationType::AllOf{}};
  }
};

struct AlwaysFailThrowingMoveValidator {
  static rfl::Result<ThrowingMoveValue> validate(const ThrowingMoveValue&) {
    return rfl::error("nope");
  }
  template <class T>
  static rfl::parsing::schema::ValidationType to_schema() {
    return rfl::parsing::schema::ValidationType{
        rfl::parsing::schema::ValidationType::AllOf{}};
  }
};

struct ConstVsMutOverloadValidator {
  static rfl::Result<int> validate(int& _v) {
    _v = -999;
    return rfl::error("mutated");
  }
  static rfl::Result<int> validate(const int&) {
    return rfl::error("const-fail");
  }
  template <class T>
  static rfl::parsing::schema::ValidationType to_schema() {
    return rfl::parsing::schema::ValidationType{
        rfl::parsing::schema::ValidationType::AllOf{}};
  }
};

TEST(w2_t6_processors_validators, one_of_throwing_move_and_const_passing) {
  // #309 regression 1: OneOf must not increment passed_count before
  // passed_value.emplace(), otherwise a throwing move ctor leaves passed_value
  // empty while passed_count == 1 (UB).
  using OneThrow = rfl::Validator<
      ThrowingMoveValue,
      rfl::OneOf<ThrowingMovePassValidator, AlwaysFailThrowingMoveValidator>>;
  const auto r = OneThrow::from_value(ThrowingMoveValue(5, 0));
  EXPECT_FALSE(r.has_value());

  // #309 regression 2: AnyOf / OneOf must pass const T& to sub-validators so a
  // failing earlier branch cannot mutate _value before a passing later branch.
  using AnyConst =
      rfl::Validator<int, rfl::AnyOf<ConstVsMutOverloadValidator,
                                     rfl::Minimum<0>>>;
  const auto ra = AnyConst::from_value(42);
  ASSERT_TRUE(ra.has_value()) << ra.error().what();
  EXPECT_EQ(ra->value(), 42);

  using OneConst =
      rfl::Validator<int, rfl::OneOf<ConstVsMutOverloadValidator,
                                     rfl::Minimum<0>>>;
  const auto ro = OneConst::from_value(42);
  ASSERT_TRUE(ro.has_value()) << ro.error().what();
  EXPECT_EQ(ro->value(), 42);
}

TEST(w2_t6_processors_validators, schema_type_out_of_line_barrier_ctors) {
  using T = rfl::parsing::schema::Type;
  T t_bool{T::Boolean{}};
  T t_bytes{T::Bytestring{}};
  T t_vstr{T::Vectorstring{}};
  T t_i32{T::Int32{}};
  T t_i64{T::Int64{}};
  T t_u32{T::UInt32{}};
  T t_u64{T::UInt64{}};
  T t_int{T::Integer{}};
  T t_bi{T::BoundedInteger{.minimum_ = -128, .maximum_ = 127}};
  T t_flt{T::Float{}};
  T t_dbl{T::Double{}};
  T t_str{T::String{}};
  T t_ref{T::Reference{.name_ = "MyRef"}};
  EXPECT_TRUE(rfl::holds_alternative<T::Boolean>(t_bool.variant_));
  EXPECT_TRUE(rfl::holds_alternative<T::Bytestring>(t_bytes.variant_));
  EXPECT_TRUE(rfl::holds_alternative<T::Vectorstring>(t_vstr.variant_));
  EXPECT_TRUE(rfl::holds_alternative<T::Int32>(t_i32.variant_));
  EXPECT_TRUE(rfl::holds_alternative<T::Int64>(t_i64.variant_));
  EXPECT_TRUE(rfl::holds_alternative<T::UInt32>(t_u32.variant_));
  EXPECT_TRUE(rfl::holds_alternative<T::UInt64>(t_u64.variant_));
  EXPECT_TRUE(rfl::holds_alternative<T::Integer>(t_int.variant_));
  EXPECT_TRUE(rfl::holds_alternative<T::BoundedInteger>(t_bi.variant_));
  EXPECT_TRUE(rfl::holds_alternative<T::Float>(t_flt.variant_));
  EXPECT_TRUE(rfl::holds_alternative<T::Double>(t_dbl.variant_));
  EXPECT_TRUE(rfl::holds_alternative<T::String>(t_str.variant_));
  EXPECT_TRUE(rfl::holds_alternative<T::Reference>(t_ref.variant_));
}

}  // namespace test_w2_t6_processors_validators
