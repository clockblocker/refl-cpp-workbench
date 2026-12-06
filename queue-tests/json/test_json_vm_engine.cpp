#include <gtest/gtest.h>

#include <cmath>
#include <cstdint>
#include <limits>
#include <map>
#include <optional>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace test_json_vm_engine {

// ---------------------------------------------------------------------------
// 1. ExtraFields: 0 extra keys, >=1 keys, parse failure & exception cleanup
// ---------------------------------------------------------------------------

struct CountedExtraVal {
  using ReflectionType = int;
  static inline int live = 0;
  static inline bool throw_on_negative = false;

  int value = 0;

  CountedExtraVal() { ++live; }
  explicit CountedExtraVal(const int _v) : value(_v) {
    if (throw_on_negative && _v < 0) {
      throw std::runtime_error("negative extra value");
    }
    ++live;
  }
  CountedExtraVal(const CountedExtraVal& _o) : value(_o.value) { ++live; }
  CountedExtraVal(CountedExtraVal&& _o) noexcept : value(_o.value) { ++live; }
  CountedExtraVal& operator=(const CountedExtraVal&) = default;
  CountedExtraVal& operator=(CountedExtraVal&&) noexcept = default;
  ~CountedExtraVal() { --live; }

  int reflection() const { return value; }
};

struct WithExtra {
  int id;
  std::string name;
  rfl::ExtraFields<CountedExtraVal> extra;
};

struct OnlyExtra {
  rfl::ExtraFields<std::string> extra;
};

struct ThrowingField {};

}  // namespace test_json_vm_engine

namespace rfl::parsing {

template <class ProcessorsType>
struct Parser<json::Reader, json::Writer, test_json_vm_engine::ThrowingField,
              ProcessorsType> {
  using InputVarType = typename json::Reader::InputVarType;

  static Result<test_json_vm_engine::ThrowingField> read(
      const json::Reader&, const InputVarType&) {
    throw std::runtime_error("intentional parser exception");
  }

  template <class P>
  static void write(const json::Writer& _w,
                    const test_json_vm_engine::ThrowingField&,
                    const P& _parent) {
    Parent<json::Writer>::add_null(_w, _parent);
  }
};

}  // namespace rfl::parsing

namespace test_json_vm_engine {

struct ExtraWithThrowingField {
  int id;
  ThrowingField boom;
  rfl::ExtraFields<CountedExtraVal> extra;
};

struct ExtraWithThrowingValue {
  int id;
  rfl::ExtraFields<ThrowingField> extra;
};

TEST(json, vm_extra_fields_zero_keys_and_populated) {
  CountedExtraVal::live = 0;
  CountedExtraVal::throw_on_negative = false;
  {
    const auto zero = rfl::json::read<WithExtra>(R"({"id":7,"name":"ok"})");
    ASSERT_TRUE(zero.has_value()) << zero.error().what();
    EXPECT_EQ(zero->id, 7);
    EXPECT_EQ(zero->name, "ok");
    EXPECT_EQ(zero->extra.size(), 0u);
    EXPECT_EQ(rfl::json::write(*zero), R"({"id":7,"name":"ok"})");

    const auto some = rfl::json::read<WithExtra>(
        R"({"id":8,"name":"hi","x":10,"y":20})");
    ASSERT_TRUE(some.has_value()) << some.error().what();
    EXPECT_EQ(some->extra.size(), 2u);
    EXPECT_EQ(some->extra.get("x").value().value, 10);
    EXPECT_EQ(some->extra.get("y").value().value, 20);
    EXPECT_EQ(rfl::json::write(*some),
              R"({"id":8,"name":"hi","x":10,"y":20})");

    const auto only_empty = rfl::json::read<OnlyExtra>("{}");
    ASSERT_TRUE(only_empty.has_value()) << only_empty.error().what();
    EXPECT_EQ(only_empty->extra.size(), 0u);

    const auto only_nonempty = rfl::json::read<OnlyExtra>(R"({"a":"b"})");
    ASSERT_TRUE(only_nonempty.has_value()) << only_nonempty.error().what();
    EXPECT_EQ(only_nonempty->extra.size(), 1u);
    EXPECT_EQ(only_nonempty->extra.get("a").value(), "b");
  }
  EXPECT_EQ(CountedExtraVal::live, 0);
}

TEST(json, vm_extra_fields_parse_error_and_exception_cleanup) {
  CountedExtraVal::live = 0;
  CountedExtraVal::throw_on_negative = false;

  // Parse failure in a regular field AFTER extra keys were already constructed.
  const auto bad_regular = rfl::json::read<WithExtra>(
      R"({"x":1,"y":2,"id":"not_an_int","name":"ok"})");
  EXPECT_FALSE(bad_regular.has_value());
  EXPECT_EQ(CountedExtraVal::live, 0);

  // Parse failure in a later extra key AFTER an earlier extra key succeeded.
  const auto bad_extra = rfl::json::read<WithExtra>(
      R"({"id":1,"name":"ok","x":1,"y":"bad"})");
  EXPECT_FALSE(bad_extra.has_value());
  EXPECT_EQ(CountedExtraVal::live, 0);

  // Exception thrown from a sibling field AFTER ExtraFields was constructed.
  EXPECT_THROW(
      (void)rfl::json::read<ExtraWithThrowingField>(
          R"({"x":1,"y":2,"id":3,"boom":null})"),
      std::runtime_error);
  EXPECT_EQ(CountedExtraVal::live, 0);

  // Exception thrown inside ExtraFields value construction on the 1st and 2nd key.
  CountedExtraVal::throw_on_negative = true;
  EXPECT_FALSE(
      rfl::json::read<WithExtra>(R"({"id":1,"name":"ok","x":-1})").has_value());
  const auto neg_extra = rfl::json::read<WithExtra>(
      R"({"id":1,"name":"ok","x":5,"y":-1})");
  EXPECT_FALSE(neg_extra.has_value());
  CountedExtraVal::throw_on_negative = false;
  EXPECT_EQ(CountedExtraVal::live, 0);

  // Uncaught exception thrown directly from ExtraFields value parser on key #1.
  EXPECT_THROW((void)rfl::json::read<ExtraWithThrowingValue>(
                   R"({"id":1,"x":null})"),
               std::runtime_error);
}

// ---------------------------------------------------------------------------
// 2. NestedStruct under ReadDefault (sibling DefaultVal, DefaultIfMissing, #786)
// ---------------------------------------------------------------------------

struct InnerDefaults {
  int a = 1;
  std::optional<int> b = 2;
};

struct OuterWithSiblingDefaultVal {
  rfl::DefaultVal<int> d = 0;
  InnerDefaults inner{10, 20};
};

struct OuterDefaultIfMissing {
  InnerDefaults inner{10, 20};
};

struct OuterContainersWithDefaultVal {
  rfl::DefaultVal<int> d = 5;
  std::vector<InnerDefaults> items;
  std::map<std::string, InnerDefaults> by_key;
};

struct InnerWithConstDefault {
  const int a = 1;
  rfl::DefaultVal<int> b = 2;
};

struct InnerConstField {
  const int a = 1;
  int b = 2;
};

struct OuterWithDefaultValAndNestedConst {
  rfl::DefaultVal<int> d = 0;
  InnerConstField inner{10, 20};
};

TEST(json, vm_nested_struct_read_default_semantics) {
  // Case A: sibling DefaultVal must NOT leak into InnerDefaults's optional.
  const auto res_a =
      rfl::json::read<OuterWithSiblingDefaultVal>(R"({"inner":{"a":5}})");
  ASSERT_TRUE(res_a.has_value()) << res_a.error().what();
  EXPECT_EQ(res_a->d(), 0);
  EXPECT_EQ(res_a->inner.a, 5);
  EXPECT_EQ(res_a->inner.b, std::nullopt);

  // Case B: DefaultIfMissing must use InnerDefaults{} defaults (b == 2), NOT
  // OuterDefaultIfMissing's member initializer (20).
  const auto res_b = rfl::json::read<OuterDefaultIfMissing,
                                     rfl::DefaultIfMissing>(
      R"({"inner":{"a":5}})");
  ASSERT_TRUE(res_b.has_value()) << res_b.error().what();
  EXPECT_EQ(res_b->inner.a, 5);
  EXPECT_EQ(res_b->inner.b, 2);

  // When "inner" itself is missing under DefaultIfMissing, keep Outer's default.
  const auto res_b_missing =
      rfl::json::read<OuterDefaultIfMissing, rfl::DefaultIfMissing>("{}");
  ASSERT_TRUE(res_b_missing.has_value()) << res_b_missing.error().what();
  EXPECT_EQ(res_b_missing->inner.a, 10);
  EXPECT_EQ(res_b_missing->inner.b, 20);

  // Case C: const field inside struct with DefaultVal, and NestedStruct
  // containing a const field alongside sibling DefaultVal.
  const auto res_c = rfl::json::read<InnerWithConstDefault>(R"({"a":42})");
  ASSERT_TRUE(res_c.has_value()) << res_c.error().what();
  EXPECT_EQ(res_c->a, 42);
  EXPECT_EQ(res_c->b(), 2);

  const auto res_c_nested =
      rfl::json::read<OuterWithDefaultValAndNestedConst>(
          R"({"inner":{"a":77,"b":88}})");
  ASSERT_TRUE(res_c_nested.has_value()) << res_c_nested.error().what();
  EXPECT_EQ(res_c_nested->d(), 0);
  EXPECT_EQ(res_c_nested->inner.a, 77);
  EXPECT_EQ(res_c_nested->inner.b, 88);

  // Containers of nested structs alongside sibling DefaultVal.
  const auto res_cont = rfl::json::read<OuterContainersWithDefaultVal>(
      R"({"items":[{"a":7}],"by_key":{"k":{"a":8}}})");
  ASSERT_TRUE(res_cont.has_value()) << res_cont.error().what();
  EXPECT_EQ(res_cont->d(), 5);
  ASSERT_EQ(res_cont->items.size(), 1u);
  EXPECT_EQ(res_cont->items[0].a, 7);
  EXPECT_EQ(res_cont->items[0].b, std::nullopt);
  ASSERT_EQ(res_cont->by_key.count("k"), 1u);
  EXPECT_EQ(res_cont->by_key.at("k").a, 8);
  EXPECT_EQ(res_cont->by_key.at("k").b, std::nullopt);
}

// ---------------------------------------------------------------------------
// 3. Aggregate with user-defined destructor (~TrackedAgg)
// ---------------------------------------------------------------------------

struct TrackedPrimAgg {
  static inline int dtors = 0;
  int x = 0;
  ~TrackedPrimAgg() { ++dtors; }
};
static_assert(std::is_aggregate_v<TrackedPrimAgg>);
static_assert(!std::is_trivially_destructible_v<TrackedPrimAgg>);

struct TrackedAggWithString {
  static inline int dtors = 0;
  int x = 0;
  std::string label;
  ~TrackedAggWithString() { ++dtors; }
};
static_assert(std::is_aggregate_v<TrackedAggWithString>);

struct NonNoexceptDefaultStr {
  std::string s;
  NonNoexceptDefaultStr() noexcept(false) {}
};

struct TrackedNonInplaceAgg {
  static inline int dtors = 0;
  int x = 0;
  NonNoexceptDefaultStr payload;
  ~TrackedNonInplaceAgg() { ++dtors; }
};
static_assert(std::is_aggregate_v<TrackedNonInplaceAgg>);
static_assert(!std::is_nothrow_default_constructible_v<TrackedNonInplaceAgg>);

struct OuterTrackedNested {
  TrackedPrimAgg prim;
  TrackedAggWithString full;
  int tail;
};

struct OuterTrackedContainers {
  std::vector<TrackedPrimAgg> prim_vec;
  std::map<std::string, TrackedPrimAgg> prim_map;
  std::vector<TrackedNonInplaceAgg> slow_vec;
  std::map<std::string, TrackedNonInplaceAgg> slow_map;
};

TEST(json, vm_aggregate_user_defined_destructor) {
  // Partial failure in parent after NestedStruct subobjects are fully built:
  // both TrackedPrimAgg::~TrackedPrimAgg() and TrackedAggWithString::~... must
  // execute during cleanup.
  TrackedPrimAgg::dtors = 0;
  TrackedAggWithString::dtors = 0;
  {
    const auto fail = rfl::json::read<OuterTrackedNested>(
        R"({"prim":{"x":1},"full":{"x":2,"label":"ok"},"tail":"bad"})");
    EXPECT_FALSE(fail.has_value());
  }
  EXPECT_EQ(TrackedPrimAgg::dtors, 1);
  EXPECT_EQ(TrackedAggWithString::dtors, 1);

  // Success path: destructors run on temporary buffer AND final Result object.
  TrackedPrimAgg::dtors = 0;
  TrackedAggWithString::dtors = 0;
  {
    const auto ok = rfl::json::read<OuterTrackedNested>(
        R"({"prim":{"x":1},"full":{"x":2,"label":"ok"},"tail":3})");
    ASSERT_TRUE(ok.has_value()) << ok.error().what();
    EXPECT_EQ(ok->prim.x, 1);
    EXPECT_EQ(ok->full.label, "ok");
    EXPECT_EQ(ok->tail, 3);
  }
  EXPECT_GE(TrackedPrimAgg::dtors, 2);
  EXPECT_GE(TrackedAggWithString::dtors, 2);

  // VecNestedStruct & MapStrNestedStruct: duplicate keys + mid-container fail.
  TrackedPrimAgg::dtors = 0;
  TrackedNonInplaceAgg::dtors = 0;
  {
    // Duplicate key in prim_map (inplace path) constructs dup_tmp and destroys
    // it; slow_vec & slow_map (non-inplace path) construct tmp and destroy it.
    const auto ok = rfl::json::read<OuterTrackedContainers>(
        R"({"prim_vec":[{"x":1},{"x":2}],"prim_map":{"a":{"x":3},"a":{"x":4}},"slow_vec":[{"x":5,"payload":{"s":"v"}}],"slow_map":{"k":{"x":6,"payload":{"s":"m"}},"k":{"x":7,"payload":{"s":"d"}}}})");
    ASSERT_TRUE(ok.has_value()) << ok.error().what();
    EXPECT_EQ(ok->prim_vec.size(), 2u);
    EXPECT_EQ(ok->prim_map.at("a").x, 3);
    EXPECT_EQ(ok->slow_vec.size(), 1u);
    EXPECT_EQ(ok->slow_map.at("k").x, 6);
  }
  // prim_vec (2) + prim_map (1 stored + 1 dup_tmp) = at least 4 dtors.
  EXPECT_GE(TrackedPrimAgg::dtors, 4);
  // slow_vec (1 tmp + 1 stored) + slow_map (2 tmps + 1 stored) = at least 5.
  EXPECT_GE(TrackedNonInplaceAgg::dtors, 5);

  // Mid-vector parse failure cleans up already-constructed elements.
  TrackedPrimAgg::dtors = 0;
  TrackedNonInplaceAgg::dtors = 0;
  {
    const auto fail_vec = rfl::json::read<OuterTrackedContainers>(
        R"({"prim_vec":[{"x":1},{"x":"bad"}],"prim_map":{},"slow_vec":[],"slow_map":{}})");
    EXPECT_FALSE(fail_vec.has_value());
    EXPECT_EQ(TrackedPrimAgg::dtors, 2);  // resized to 2, both destroyed

    const auto fail_slow = rfl::json::read<OuterTrackedContainers>(
        R"({"prim_vec":[],"prim_map":{},"slow_vec":[{"x":1,"payload":{"s":"a"}},{"x":"bad","payload":{"s":"b"}}],"slow_map":{}})");
    EXPECT_FALSE(fail_slow.has_value());
    EXPECT_GE(TrackedNonInplaceAgg::dtors, 2);  // 1 tmp + 1 pushed element
  }
}

// ---------------------------------------------------------------------------
// 4. const subobjects under ReadDefault (DefaultVal & DefaultIfMissing)
// ---------------------------------------------------------------------------

struct ConstMembersDefault {
  const int a = 1;
  const std::string s = "init";
  const std::optional<int> opt = 7;
  const std::vector<int> vec = {1, 2};
  const std::map<std::string, int> mp = {{"k", 3}};
  rfl::DefaultVal<int> d = 9;
};

struct ConstMembersUninit {
  const int a;
  const std::string s;
};

TEST(json, vm_const_members_read_default_and_uninit) {
  const auto full = rfl::json::read<ConstMembersDefault>(
      R"({"a":42,"s":"updated","opt":99,"vec":[3,4,5],"mp":{"z":8},"d":11})");
  ASSERT_TRUE(full.has_value()) << full.error().what();
  EXPECT_EQ(full->a, 42);
  EXPECT_EQ(full->s, "updated");
  EXPECT_EQ(full->opt, 99);
  EXPECT_EQ(full->vec, (std::vector<int>{3, 4, 5}));
  EXPECT_EQ(full->mp.at("z"), 8);
  EXPECT_EQ(full->d(), 11);

  const auto partial =
      rfl::json::read<ConstMembersDefault, rfl::DefaultIfMissing>(
          R"({"a":10,"s":"partial"})");
  ASSERT_TRUE(partial.has_value()) << partial.error().what();
  EXPECT_EQ(partial->a, 10);
  EXPECT_EQ(partial->s, "partial");
  EXPECT_EQ(partial->opt, 7);
  EXPECT_EQ(partial->vec, (std::vector<int>{1, 2}));
  EXPECT_EQ(partial->mp.at("k"), 3);
  EXPECT_EQ(partial->d(), 9);

  const auto uninit =
      rfl::json::read<ConstMembersUninit>(R"({"a":55,"s":"const_ok"})");
  ASSERT_TRUE(uninit.has_value()) << uninit.error().what();
  EXPECT_EQ(uninit->a, 55);
  EXPECT_EQ(uninit->s, "const_ok");
}

// ---------------------------------------------------------------------------
// 5. Peeled transparent wrappers (Rename, Description, Deprecated, Short)
// ---------------------------------------------------------------------------

struct WrappedFields {
  rfl::Rename<"user_id", int> id;
  rfl::Description<"Display name", std::string> name;
  rfl::Deprecated<"use v2", "Legacy score", double> score;
  rfl::Short<"f", bool> flag;
  rfl::Description<"Optional tag", std::optional<std::string>> opt_tag;
  rfl::Rename<"items_list", rfl::Description<"Nested rename", std::vector<int>>>
      items;
};

struct ConstWrappedDefault {
  const rfl::Description<"Const str", std::string> label = std::string("orig");
  const rfl::Rename<"num", int> count = 1;
  rfl::DefaultVal<int> d = 3;
};

TEST(json, vm_peeled_transparent_wrappers_lifetime_and_schema) {
  const std::string input =
      R"({"user_id":7,"name":"alice","score":2.5,"flag":true,"opt_tag":"vip","items_list":[1,2,3]})";
  const auto parsed = rfl::json::read<WrappedFields>(input);
  ASSERT_TRUE(parsed.has_value()) << parsed.error().what();
  EXPECT_EQ(parsed->id(), 7);
  EXPECT_EQ(parsed->name(), "alice");
  EXPECT_DOUBLE_EQ(parsed->score(), 2.5);
  EXPECT_TRUE(parsed->flag());
  EXPECT_EQ(parsed->opt_tag(), std::optional<std::string>("vip"));
  EXPECT_EQ(parsed->items()(), (std::vector<int>{1, 2, 3}));
  EXPECT_EQ(rfl::json::write(*parsed), input);

  // Missing optional wrapped field and parse-failure cleanup.
  const auto missing_opt = rfl::json::read<WrappedFields>(
      R"({"user_id":7,"name":"alice","score":2.5,"flag":false,"items_list":[]})");
  ASSERT_TRUE(missing_opt.has_value()) << missing_opt.error().what();
  EXPECT_EQ(missing_opt->opt_tag(), std::nullopt);

  const auto fail_after_str = rfl::json::read<WrappedFields>(
      R"({"user_id":7,"name":"alice","score":"bad","flag":true,"items_list":[1]})");
  EXPECT_FALSE(fail_after_str.has_value());

  // Schema still preserves Description and Deprecated metadata.
  const auto schema = rfl::json::to_schema<WrappedFields>();
  EXPECT_NE(schema.find("Display name"), std::string::npos);
  EXPECT_NE(schema.find("Legacy score"), std::string::npos);
  EXPECT_NE(schema.find("Nested rename"), std::string::npos);

  // Const peeled wrappers under ReadDefault.
  const auto cwd = rfl::json::read<ConstWrappedDefault>(
      R"({"label":"new_val","num":99})");
  ASSERT_TRUE(cwd.has_value()) << cwd.error().what();
  EXPECT_EQ(cwd->label.get(), "new_val");
  EXPECT_EQ(cwd->count.get(), 99);
  EXPECT_EQ(cwd->d(), 3);
}

// ---------------------------------------------------------------------------
// 6. VmFastBuf & VM edge cases: escapes, UTF-8, numeric limits, flags, bypasses
// ---------------------------------------------------------------------------

struct StringEdgeStruct {
  std::string text;
};

struct NumericExtremes {
  std::int8_t i8;
  std::int16_t i16;
  std::int32_t i32;
  std::int64_t i64_min;
  std::int64_t i64_max;
  std::uint8_t u8;
  std::uint16_t u16;
  std::uint32_t u32;
  std::uint64_t u64_max;
  float f32;
  double f64;
};

struct EmptyRec {};

struct NestedEmpty {
  int a;
  EmptyRec empty;
};

struct NonSimpleKeyStruct {
  rfl::Rename<"a\"b\\c\nd", int> x;
};

struct OptAndReqStruct {
  int req;
  std::optional<int> opt;
  std::optional<std::string> opt_str;
};

struct Wide12 {
  int f00;
  std::string f01;
  double f02;
  bool f03;
  std::optional<int> f04;
  std::vector<int> f05;
  std::int64_t f06;
  std::uint64_t f07;
  std::string f08;
  int f09;
  bool f10;
  std::optional<std::string> f11;
};

struct CustomParserType {
  int v = 0;
};

struct CustomReflectorType {
  int v = 0;
};

struct WithCustomFieldTypes {
  int plain;
  CustomParserType cp;
  CustomReflectorType cr;
};

}  // namespace test_json_vm_engine

namespace rfl {

template <>
struct Reflector<test_json_vm_engine::CustomReflectorType> {
  struct ReflType {
    int doubled;
  };
  static test_json_vm_engine::CustomReflectorType to(const ReflType& _r) {
    return {_r.doubled / 2};
  }
  static ReflType from(const test_json_vm_engine::CustomReflectorType& _v) {
    return {_v.v * 2};
  }
};

}  // namespace rfl

namespace rfl::parsing {

template <class ProcessorsType>
struct Parser<json::Reader, json::Writer, test_json_vm_engine::CustomParserType,
              ProcessorsType> {
  using InputVarType = typename json::Reader::InputVarType;

  static Result<test_json_vm_engine::CustomParserType> read(
      const json::Reader& _r, const InputVarType& _var) {
    return _r.template to_basic_type<int>(_var).transform(
        [](const int _x) { return test_json_vm_engine::CustomParserType{_x + 100}; });
  }

  template <class P>
  static void write(const json::Writer& _w,
                    const test_json_vm_engine::CustomParserType& _v,
                    const P& _parent) {
    Parent<json::Writer>::add_value(_w, _v.v - 100, _parent);
  }
};

}  // namespace rfl::parsing

namespace test_json_vm_engine {

TEST(json, vm_fastbuf_escapes_utf8_and_grow) {
  // All ASCII control characters 0x00..0x1f (incl. embedded NUL), quotes,
  // backslashes, and valid 2/3/4-byte UTF-8.
  std::string all_ctrl;
  for (int c = 0; c < 0x20; ++c) {
    all_ctrl.push_back(static_cast<char>(c));
  }
  all_ctrl += "\"\\caf\xC3\xA9\xE2\x82\xAC\xF0\x9F\x98\x80";

  const StringEdgeStruct in{all_ctrl};
  const std::string fast_json = rfl::json::write(in);
  EXPECT_NE(fast_json.find("\\u0000"), std::string::npos);
  EXPECT_NE(fast_json.find("\\b"), std::string::npos);
  EXPECT_NE(fast_json.find("\\f"), std::string::npos);
  EXPECT_NE(fast_json.find("\\n"), std::string::npos);
  EXPECT_NE(fast_json.find("\\r"), std::string::npos);
  EXPECT_NE(fast_json.find("\\t"), std::string::npos);
  EXPECT_NE(fast_json.find("\\\""), std::string::npos);
  EXPECT_NE(fast_json.find("\\\\"), std::string::npos);

  const auto roundtrip = rfl::json::read<StringEdgeStruct>(fast_json);
  ASSERT_TRUE(roundtrip.has_value()) << roundtrip.error().what();
  EXPECT_EQ(roundtrip->text, all_ctrl);

  // Stream writer fast path AND pretty (DOM) path.
  std::ostringstream oss_fast;
  rfl::json::write(in, oss_fast);
  EXPECT_EQ(oss_fast.str(), fast_json);

  std::ostringstream oss_pretty;
  rfl::json::write(in, oss_pretty, rfl::json::pretty);
  const auto rt_pretty = rfl::json::read<StringEdgeStruct>(oss_pretty.str());
  ASSERT_TRUE(rt_pretty.has_value()) << rt_pretty.error().what();
  EXPECT_EQ(rt_pretty->text, all_ctrl);

  // Large string (> 4 KiB stack buffer) exercises VmFastBuf::grow onto heap.
  const std::string big(12000, 'x');
  const StringEdgeStruct big_in{big};
  const std::string big_json = rfl::json::write(big_in);
  const auto big_out = rfl::json::read<StringEdgeStruct>(big_json);
  ASSERT_TRUE(big_out.has_value()) << big_out.error().what();
  EXPECT_EQ(big_out->text, big);

  // Invalid UTF-8 rejected just like DOM writer.
  EXPECT_THROW((void)rfl::json::write(StringEdgeStruct{"\xFF\xFE"}),
               std::runtime_error);
  EXPECT_THROW((void)rfl::json::write(StringEdgeStruct{"\xED\xA0\x80"}),
               std::runtime_error);

  // Non-simple JSON field name (escaped key).
  const NonSimpleKeyStruct nsk{123};
  const std::string nsk_json = rfl::json::write(nsk);
  const auto nsk_out = rfl::json::read<NonSimpleKeyStruct>(nsk_json);
  ASSERT_TRUE(nsk_out.has_value()) << nsk_out.error().what();
  EXPECT_EQ(nsk_out->x(), 123);
}

TEST(json, vm_numeric_extremes_and_non_finite) {
  const NumericExtremes in{
      .i8 = std::numeric_limits<std::int8_t>::min(),
      .i16 = std::numeric_limits<std::int16_t>::max(),
      .i32 = std::numeric_limits<std::int32_t>::min(),
      .i64_min = std::numeric_limits<std::int64_t>::min(),
      .i64_max = std::numeric_limits<std::int64_t>::max(),
      .u8 = std::numeric_limits<std::uint8_t>::max(),
      .u16 = std::numeric_limits<std::uint16_t>::max(),
      .u32 = std::numeric_limits<std::uint32_t>::max(),
      .u64_max = std::numeric_limits<std::uint64_t>::max(),
      .f32 = -3.25f,
      .f64 = 1.7976931348623157e+308,
  };
  const std::string encoded = rfl::json::write(in);
  const auto out = rfl::json::read<NumericExtremes>(encoded);
  ASSERT_TRUE(out.has_value()) << out.error().what();
  EXPECT_EQ(out->i8, in.i8);
  EXPECT_EQ(out->i16, in.i16);
  EXPECT_EQ(out->i32, in.i32);
  EXPECT_EQ(out->i64_min, in.i64_min);
  EXPECT_EQ(out->i64_max, in.i64_max);
  EXPECT_EQ(out->u8, in.u8);
  EXPECT_EQ(out->u16, in.u16);
  EXPECT_EQ(out->u32, in.u32);
  EXPECT_EQ(out->u64_max, in.u64_max);
  EXPECT_FLOAT_EQ(out->f32, in.f32);
  EXPECT_DOUBLE_EQ(out->f64, in.f64);

  // Non-finite float/double throws when flags == 0.
  NumericExtremes nan_in = in;
  nan_in.f64 = std::numeric_limits<double>::quiet_NaN();
  EXPECT_THROW((void)rfl::json::write(nan_in), std::runtime_error);
  nan_in.f64 = std::numeric_limits<double>::infinity();
  EXPECT_THROW((void)rfl::json::write(nan_in), std::runtime_error);

  // Integer range overflow rejected.
  struct TinyInt {
    std::int8_t v;
  };
  EXPECT_FALSE(rfl::json::read<TinyInt>(R"({"v":200})").has_value());
  EXPECT_FALSE(rfl::json::read<TinyInt>(R"({"v":-200})").has_value());
}

TEST(json, vm_empty_processors_wide_and_custom_bypasses) {
  // Empty struct (top-level & nested).
  EXPECT_EQ(rfl::json::write(EmptyRec{}), "{}");
  EXPECT_TRUE(rfl::json::read<EmptyRec>("{}").has_value());
  const auto ne = rfl::json::read<NestedEmpty>(R"({"a":9,"empty":{}})");
  ASSERT_TRUE(ne.has_value()) << ne.error().what();
  EXPECT_EQ(ne->a, 9);

  // NoOptionals & NoFieldNames.
  const OptAndReqStruct oar{5, std::nullopt, "hi"};
  EXPECT_EQ((rfl::json::write<rfl::NoOptionals>(oar)),
            R"({"req":5,"opt":null,"opt_str":"hi"})");
  EXPECT_FALSE((rfl::json::read<OptAndReqStruct, rfl::NoOptionals>(
                    R"({"req":5,"opt_str":"hi"})")
                    .has_value()));
  EXPECT_EQ((rfl::json::write<rfl::NoFieldNames>(oar)), R"([5,null,"hi"])");
  const auto nfn_ok =
      rfl::json::read<OptAndReqStruct, rfl::NoFieldNames>(R"([5,null,"hi"])");
  ASSERT_TRUE(nfn_ok.has_value()) << nfn_ok.error().what();
  EXPECT_EQ(nfn_ok->req, 5);
  EXPECT_EQ(nfn_ok->opt, std::nullopt);
  EXPECT_EQ(nfn_ok->opt_str, "hi");
  EXPECT_FALSE((rfl::json::read<OptAndReqStruct, rfl::NoFieldNames>(
                    R"([5,null,"hi",99])")
                    .has_value()));

  // Wide struct (> 8 fields) with reversed/out-of-order JSON keys.
  const Wide12 w_in{1, "a", 2.5, true, 7, {1, 2}, -9, 99, "b", 10, false, "c"};
  const auto w_out = rfl::json::read<Wide12>(
      R"({"f11":"c","f10":false,"f09":10,"f08":"b","f07":99,"f06":-9,"f05":[1,2],"f04":7,"f03":true,"f02":2.5,"f01":"a","f00":1})");
  ASSERT_TRUE(w_out.has_value()) << w_out.error().what();
  EXPECT_EQ(rfl::json::write(*w_out), rfl::json::write(w_in));

  // Custom Parser & custom Reflector bypass (both top-level and as VM fields).
  const auto cp_top = rfl::json::read<CustomParserType>("5");
  ASSERT_TRUE(cp_top.has_value());
  EXPECT_EQ(cp_top->v, 105);
  EXPECT_EQ(rfl::json::write(*cp_top), "5");

  const auto cr_top = rfl::json::read<CustomReflectorType>(R"({"doubled":14})");
  ASSERT_TRUE(cr_top.has_value());
  EXPECT_EQ(cr_top->v, 7);
  EXPECT_EQ(rfl::json::write(*cr_top), R"({"doubled":14})");

  const auto custom_nested = rfl::json::read<WithCustomFieldTypes>(
      R"({"plain":3,"cp":7,"cr":{"doubled":12}})");
  ASSERT_TRUE(custom_nested.has_value()) << custom_nested.error().what();
  EXPECT_EQ(custom_nested->plain, 3);
  EXPECT_EQ(custom_nested->cp.v, 107);
  EXPECT_EQ(custom_nested->cr.v, 6);
  EXPECT_EQ(rfl::json::write(*custom_nested),
            R"({"plain":3,"cp":7,"cr":{"doubled":12}})");
}

}  // namespace test_json_vm_engine
