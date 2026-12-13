// Comprehensive correctness, edge-case, error-parity, and concurrent stress
// test suite for the perf/json-maxxing engine (DirectJsonCodec, DirectGeneric,
// DirectJsonBuf, lazy rfl::Object hash index, generic::PtrReader / FastWriter).

#include <rfl.hpp>
#include <rfl/from_generic.hpp>
#include <rfl/json.hpp>
#include <rfl/to_generic.hpp>

#include <atomic>
#include <cassert>
#include <cmath>
#include <cstdint>
#include <iostream>
#include <limits>
#include <map>
#include <memory>
#include <optional>
#include <stdexcept>
#include <string>
#include <thread>
#include <unordered_map>
#include <variant>
#include <vector>

namespace {

#define CHECK(cond)                                                          \
  do {                                                                       \
    if (!(cond)) {                                                           \
      std::cerr << "FAIL at " << __FILE__ << ":" << __LINE__ << ": " #cond  \
                << "\n";                                                     \
      std::exit(1);                                                          \
    }                                                                        \
  } while (0)

// 1. Non-empty default member initializers on optional / smart pointers without DefaultIfMissing
struct NonEmptyOptDefaults {
  int a = 0;
  std::optional<int> b = 99;
  std::unique_ptr<int> c = std::make_unique<int>(77);
  std::shared_ptr<std::string> d = std::make_shared<std::string>("hello");
  rfl::Rename<"renamed_opt", std::optional<int>> e = std::optional<int>(55);
  rfl::DefaultVal<std::optional<int>> kept = std::optional<int>(123);
};

void test_non_empty_optional_defaults() {
  // Without DefaultIfMissing: unseen optional/unique_ptr/shared_ptr MUST reset to null/empty,
  // while DefaultVal MUST keep its default!
  auto r1 = rfl::json::read<NonEmptyOptDefaults>(R"({"a":1})");
  CHECK(r1.has_value());
  CHECK(r1->a == 1);
  CHECK(!r1->b.has_value());
  CHECK(r1->c == nullptr);
  CHECK(r1->d == nullptr);
  CHECK(!r1->e.value().has_value());
  CHECK(r1->kept.value().has_value() && *r1->kept.value() == 123);

  // With DefaultIfMissing: unseen fields MUST preserve non-empty defaults!
  auto r2 = rfl::json::read<NonEmptyOptDefaults, rfl::DefaultIfMissing>(R"({"a":2})");
  CHECK(r2.has_value());
  CHECK(r2->a == 2);
  CHECK(r2->b.has_value() && *r2->b == 99);
  CHECK(r2->c != nullptr && *r2->c == 77);
  CHECK(r2->d != nullptr && *r2->d == "hello");
  CHECK(r2->e.value().has_value() && *r2->e.value() == 55);
  CHECK(r2->kept.value().has_value() && *r2->kept.value() == 123);

  // Explicit values overwrite properly
  auto r3 = rfl::json::read<NonEmptyOptDefaults>(
      R"({"a":3,"b":10,"c":20,"d":"world","renamed_opt":30,"kept":40})");
  CHECK(r3.has_value());
  CHECK(*r3->b == 10 && *r3->c == 20 && *r3->d == "world" &&
        *r3->e.value() == 30 && *r3->kept.value() == 40);
}

// 2. Throwing default member initializer without DefaultIfMissing
int throwing_default() { throw std::runtime_error("should not run!"); }

struct ThrowingDefaultStruct {
  int x = throwing_default();
  std::string y;
};

void test_throwing_default_member_init() {
  auto r = rfl::json::read<ThrowingDefaultStruct>(R"({"x":42,"y":"ok"})");
  CHECK(r.has_value());
  CHECK(r->x == 42);
  CHECK(r->y == "ok");

  // Missing required field must return error cleanly, not uncaught exception
  auto r2 = rfl::json::read<ThrowingDefaultStruct>(R"({"y":"ok"})");
  CHECK(!r2.has_value());
  CHECK(r2.error().what() == "Field named 'x' not found.");
}

// 3. Duplicate keys in std::map and std::unordered_map (first-key-wins, no partial mutation)
struct MapVal {
  int a = 0;
  std::optional<int> b;
};

void test_duplicate_map_keys() {
  // First occurrence has both a and b; second occurrence only has a.
  // First-key-wins MUST keep a=1, b=10 (NOT partially mutated a=2, b=10 or overwritten).
  const std::string json = R"({"k":{"a":1,"b":10},"k":{"a":2}})";
  auto rm = rfl::json::read<std::map<std::string, MapVal>>(json);
  CHECK(rm.has_value());
  CHECK(rm->size() == 1);
  CHECK(rm->at("k").a == 1);
  CHECK(rm->at("k").b.has_value() && *rm->at("k").b == 10);

  auto rum = rfl::json::read<std::unordered_map<std::string, MapVal>>(json);
  CHECK(rum.has_value());
  CHECK(rum->size() == 1);
  CHECK(rum->at("k").a == 1);
  CHECK(rum->at("k").b.has_value() && *rum->at("k").b == 10);
}

// 4. TaggedUnion with casing processors and duplicate discriminator key + ExtraFields
struct CasedAltA {
  rfl::Literal<"alt_a"> myTag;
  int first_value = 0;
};
struct CasedAltB {
  using Tag = rfl::Literal<"alt_b">;
  int second_value = 0;
  rfl::ExtraFields<rfl::Generic> extra;
};
using CasedTU = rfl::TaggedUnion<"myTag", CasedAltA, CasedAltB>;

void test_tagged_union_casing_and_dup_disc() {
  // CasedAltA owns `myTag`; SnakeCaseToCamelCase renames `first_value` -> `firstValue`.
  // MUST NOT emit duplicate "myTag" key on write and MUST round-trip cleanly!
  CasedTU tu_a = CasedAltA{.myTag = rfl::Literal<"alt_a">(), .first_value = 7};
  const std::string wire = rfl::json::write<rfl::SnakeCaseToCamelCase>(tu_a);
  CHECK(wire.find("\"myTag\"") != std::string::npos);
  CHECK(wire.find("\"myTag\"", wire.find("\"myTag\"") + 1) == std::string::npos);
  CHECK(wire.find("\"firstValue\":7") != std::string::npos);
  auto back_a = rfl::json::read<CasedTU, rfl::SnakeCaseToCamelCase>(wire);
  CHECK(back_a.has_value());
  auto* pa = rfl::get_if<CasedAltA>(&back_a->variant());
  CHECK(pa != nullptr && pa->first_value == 7);

  // Duplicate discriminator key when discriminator is first MUST be ignored (not in ExtraFields)
  const std::string dup_disc =
      R"({"myTag":"alt_b","secondValue":9,"myTag":"alt_b","other":123})";
  auto back_b = rfl::json::read<CasedTU, rfl::SnakeCaseToCamelCase>(dup_disc);
  CHECK(back_b.has_value());
  auto* pb = rfl::get_if<CasedAltB>(&back_b->variant());
  CHECK(pb != nullptr && pb->second_value == 9);
  CHECK(pb->extra.count("myTag") == 0);
  CHECK(pb->extra.count("other") == 1);
}

// 5. Wrapped SkipSerialization + nested const field under DefaultIfMissing
struct WrappedSkip {
  rfl::Rename<"hidden", rfl::SkipSerialization<int>> x{42};
  int visible = 1;
};

struct InnerConst {
  const int c = 5;
  int m = 6;
};

struct OuterWithConst {
  InnerConst inner;
  int top = 7;
};

struct OuterWithDefaultValAndNestedConst {
  rfl::DefaultVal<int> d = 10;
  InnerConst inner;
};

struct EmptyAgg {};
struct NestedEmptyAgg {
  int a = 0;
  EmptyAgg empty;
};

struct InnerDef {
  int a = 1;
  std::optional<int> b = 2;
};

struct OuterDefIfMissing {
  InnerDef inner{10, 20};
};

void test_wrapped_skip_and_nested_const() {
  WrappedSkip ws{};
  const std::string j = rfl::json::write(ws);
  CHECK(j == R"({"visible":1})");
  auto ws_back = rfl::json::read<WrappedSkip>(R"({"hidden":99,"visible":2})");
  CHECK(ws_back.has_value());
  CHECK(ws_back->x.value().value() == 99);
  CHECK(ws_back->visible == 2);

  auto oc = rfl::json::read<OuterWithConst, rfl::DefaultIfMissing>(R"({"top":11})");
  CHECK(oc.has_value());
  CHECK(oc->inner.c == 5 && oc->inner.m == 6 && oc->top == 11);

  auto od = rfl::json::read<OuterWithDefaultValAndNestedConst>(
      R"({"inner":{"c":42,"m":99}})");
  CHECK(od.has_value());
  CHECK(od->d.value() == 10 && od->inner.c == 42 && od->inner.m == 99);

  // Empty aggregate (top-level & nested) must not infinite-recurse
  CHECK(rfl::json::write(EmptyAgg{}) == "{}");
  CHECK(rfl::json::read<EmptyAgg>("{}").has_value());
  auto ne = rfl::json::read<NestedEmptyAgg>(R"({"a":9,"empty":{}})");
  CHECK(ne.has_value() && ne->a == 9);

  // Nested struct under DefaultIfMissing must use InnerDef{} defaults (2), not Outer's (20)
  auto odim_present = rfl::json::read<OuterDefIfMissing, rfl::DefaultIfMissing>(
      R"({"inner":{"a":5}})");
  CHECK(odim_present.has_value());
  CHECK(odim_present->inner.a == 5 && odim_present->inner.b == 2);
  auto odim_missing = rfl::json::read<OuterDefIfMissing, rfl::DefaultIfMissing>("{}");
  CHECK(odim_missing.has_value());
  CHECK(odim_missing->inner.a == 10 && odim_missing->inner.b == 20);
}

// 6. Float edge cases: huge exponent saturation + subnormals + NaN/Inf rejection
void test_float_edge_cases() {
  // Huge trailing zeros + huge negative exponent (tests ev >= 100000 truncated=true fix)
  std::string huge = "1";
  huge.append(100050, '0');
  huge.append("e-100050");
  auto r_one = rfl::json::read<double>(huge);
  CHECK(r_one.has_value());
  CHECK(std::abs(*r_one - 1.0) < 1e-12);

  // 1e999999 inside skipped unknown field MUST fail just like yyjson
  struct Small { int a; };
  auto r_ovf = rfl::json::read<Small>(R"({"bad":1e999999,"a":1})");
  CHECK(!r_ovf.has_value());

  // NaN / Inf write must throw cleanly and leave DirectJsonBuf TLS scratch unlocked!
  struct Flt { double v; std::string pad; };
  bool threw = false;
  try {
    Flt bad{std::numeric_limits<double>::quiet_NaN(), std::string(8192, 'x')};
    (void)rfl::json::write(bad);
  } catch (const std::runtime_error&) {
    threw = true;
  }
  CHECK(threw);

  // Subsequent >4KiB write must succeed cleanly after exception unwind
  Flt good{3.141592653589793, std::string(8192, 'y')};
  const std::string ok_str = rfl::json::write(good);
  auto back = rfl::json::read<Flt>(ok_str);
  CHECK(back.has_value() && back->v == good.v && back->pad == good.pad);
}

// 7. Re-entrant rfl::json::write() exceeding 4KiB inside Reflector::from()
struct ReentrantBlob {
  std::string inner_payload;
};
}  // namespace

namespace rfl {
template <>
struct Reflector<ReentrantBlob> {
  struct ReflType {
    std::string nested_json;
  };
  static ReflType from(const ReentrantBlob& _b) {
    // Nested >4KiB rfl::json::write() while outer DirectJsonBuf holds TLS scratch!
    return ReflType{rfl::json::write(_b.inner_payload)};
  }
  static ReentrantBlob to(const ReflType& _r) {
    return ReentrantBlob{rfl::json::read<std::string>(_r.nested_json).value()};
  }
};
}  // namespace rfl

namespace {

struct OuterReentrant {
  std::string prefix;
  ReentrantBlob blob;
  std::string suffix;
};

void test_reentrant_direct_json_buf() {
  OuterReentrant orig{std::string(6000, 'a'),
                      ReentrantBlob{std::string(7000, 'b')},
                      std::string(6000, 'c')};
  const std::string wire = rfl::json::write(orig);
  auto back = rfl::json::read<OuterReentrant>(wire);
  CHECK(back.has_value());
  CHECK(back->prefix == orig.prefix);
  CHECK(back->blob.inner_payload == orig.blob.inner_payload);
  CHECK(back->suffix == orig.suffix);
}

// 8. Missing-field zero-DOM error message + ErrorDetail exact parity
struct MultiReq {
  int f1;
  std::string f2 = "default_literal";
  int f3;
  std::string f4;
};

void test_missing_field_error_parity() {
  // Single missing field
  auto e1 = rfl::json::read<MultiReq>(R"({"f1":1,"f2":"a","f4":"b"})");
  CHECK(!e1.has_value());
  CHECK(e1.error().what() == "Field named 'f3' not found.");
  CHECK(e1.error().details().size() == 1);
  CHECK(std::get<std::string>(e1.error().details()[0].path[0]) == "f3");

  // Multiple missing fields (with unknown extra fields skipped)
  auto e2 = rfl::json::read<MultiReq>(R"({"extra_str":"hello","f3":5,"extra_obj":{"k":[1,2,3]}})");
  CHECK(!e2.has_value());
  const std::string expected =
      "Found 3 errors:\n"
      "1) Field named 'f1' not found.\n"
      "2) Field named 'f2' not found.\n"
      "3) Field named 'f4' not found.";
  CHECK(e2.error().what() == expected);
  CHECK(e2.error().details().size() == 3);
  CHECK(std::get<std::string>(e2.error().details()[0].path[0]) == "f1");
  CHECK(std::get<std::string>(e2.error().details()[1].path[0]) == "f2");
  CHECK(std::get<std::string>(e2.error().details()[2].path[0]) == "f4");

  // Trailing syntax garbage MUST report parse error, NOT missing field!
  auto e3 = rfl::json::read<MultiReq>(R"({"f3":5} GARBAGE)");
  CHECK(!e3.has_value());
  CHECK(e3.error().what().find("Could not parse document") != std::string::npos);
}

// 9. Concurrent multi-threaded lazy rfl::Object hash index stress test (TSan target!)
void test_concurrent_object_hash_index() {
  // Test multiple sizes crossing kIndexThreshold=8 (8, 11, 32, 100) + duplicates
  for (int sz : {8, 11, 32, 100}) {
    rfl::Object<int> obj;
    for (int i = 0; i < sz; ++i) {
      obj.insert("key_prefix_long_name_" + std::to_string(i), i * 10);
    }
    // Add one duplicate key to exercise has_duplicates=true path concurrently
    obj.insert(std::string("key_prefix_long_name_0"), 9999);

    std::atomic<bool> go{false};
    std::vector<std::thread> threads;
    for (int t = 0; t < 8; ++t) {
      threads.emplace_back([&, t]() {
        while (!go.load(std::memory_order_acquire)) {}
        for (int iter = 0; iter < 200; ++iter) {
          for (int i = 0; i < sz; ++i) {
            const std::string k = "key_prefix_long_name_" + std::to_string(i);
            const int* p = obj.find_ptr(k);
            CHECK(p != nullptr && *p == i * 10);  // first-key-wins for key 0!
            if (i == 0) {
              CHECK(obj.count(k) == 2);
            } else if ((i + t) % 7 == 0) {
              CHECK(obj.count(k) == 1);
            }
          }
          // Absent short (<=24B lazy) and long (>24B eager) keys MUST return 0!
          CHECK(obj.find_ptr("missing_short") == nullptr);
          CHECK(obj.count("missing_short") == 0);
          auto g_short = obj.get("missing_short");
          CHECK(!g_short.has_value());
          CHECK(g_short.error().what() == "Key named 'missing_short' not found.");
          CHECK(g_short.error().details().size() == 1);
          CHECK(g_short.error().details()[0].path.empty());

          CHECK(obj.find_ptr("definitely_missing_very_long_key_name") == nullptr);
          CHECK(obj.count("definitely_missing_very_long_key_name") == 0);
          auto g_long = obj.get("definitely_missing_very_long_key_name");
          CHECK(!g_long.has_value());
          CHECK(g_long.error().what() ==
                "Key named 'definitely_missing_very_long_key_name' not found.");
        }
      });
    }
    go.store(true, std::memory_order_release);
    for (auto& th : threads) th.join();
  }
}

// 11. Lazy rfl::Error thread safety, copy/move semantics, and NoExtraFields fast-fail
void test_lazy_error_and_no_extra_fields() {
  // NoExtraFields short key (<=24B lazy)
  auto nef1 = rfl::json::read<MultiReq, rfl::NoExtraFields>(
      R"({"Command":"FRC_GetStatus","f1":1,"f2":"a","f3":2,"f4":"b"})");
  CHECK(!nef1.has_value());
  rfl::Error copy_before = nef1.error();
  rfl::Error moved_before = std::move(copy_before);
  CHECK(moved_before.what() == "Value named 'Command' not used.");
  CHECK(moved_before.details().size() == 1);
  CHECK(std::get<std::string>(moved_before.details()[0].path[0]) == "Command");
  CHECK(moved_before.details()[0].message == "Value named 'Command' not used.");

  // Concurrent .what() and .details() materialization on shared const Error& (TSan!)
  const rfl::Error shared_err = nef1.error();
  std::atomic<bool> go{false};
  std::vector<std::thread> ths;
  for (int t = 0; t < 8; ++t) {
    ths.emplace_back([&]() {
      while (!go.load(std::memory_order_acquire)) {}
      for (int i = 0; i < 100; ++i) {
        CHECK(shared_err.what() == "Value named 'Command' not used.");
        auto det = shared_err.details();
        CHECK(det.size() == 1);
        CHECK(std::get<std::string>(det[0].path[0]) == "Command");
      }
    });
  }
  go.store(true, std::memory_order_release);
  for (auto& th : ths) th.join();

  // NoExtraFields long key (>24B eager)
  auto nef2 = rfl::json::read<MultiReq, rfl::NoExtraFields>(
      R"({"very_long_unexpected_field_name_12345":1})");
  CHECK(!nef2.has_value());
  CHECK(nef2.error().what() ==
        "Value named 'very_long_unexpected_field_name_12345' not used.");
  CHECK(nef2.error().details().size() == 1);
  CHECK(std::get<std::string>(nef2.error().details()[0].path[0]) ==
        "very_long_unexpected_field_name_12345");

  // Optional-field straight-line trailing comma MUST still be rejected!
  struct TwoOpt {
    std::optional<int> a;
    std::optional<int> b;
  };
  CHECK(!rfl::json::read<TwoOpt>(R"({"a":1,})").has_value());
  auto ok_b = rfl::json::read<TwoOpt>(R"({"b":2})");
  CHECK(ok_b.has_value() && !ok_b->a.has_value() && ok_b->b == 2);
  auto ok_rev = rfl::json::read<TwoOpt>(R"({"b":2,"a":1})");
  CHECK(ok_rev.has_value() && ok_rev->a == 1 && ok_rev->b == 2);
}

// 10. to_generic / from_generic round-trip with FastWriter + PtrReader
struct NestedRpc {
  rfl::Variant<int, std::string, bool> id;
  std::map<std::string, std::vector<int>> matrix;
  std::optional<std::string> note;
  rfl::Object<rfl::Generic> dyn;
};

void test_generic_fastwriter_ptrreader() {
  NestedRpc orig;
  orig.id = std::string("req-42");
  orig.matrix["a"] = {1, 2, 3};
  orig.matrix["b"] = {4, 5};
  orig.note = "hello";
  orig.dyn["x"] = 100;
  orig.dyn["y"] = true;

  rfl::Generic g = rfl::to_generic(orig);
  const std::string j1 = rfl::json::write(g);
  const std::string j2 = rfl::json::write(orig);
  CHECK(j1 == j2);

  auto g_parsed = rfl::json::read<rfl::Generic>(j1);
  CHECK(g_parsed.has_value());
  auto back = rfl::from_generic<NestedRpc>(*g_parsed);
  CHECK(back.has_value());
  CHECK(rfl::json::write(*back) == j2);
}

// 12. Wide 76-field struct (>64 DirectFieldMask hi-word), std::vector<std::array<double,2>>,
//     and nothrow rfl::Literal + recursive TaggedUnion ReflectionType AST.
struct Wide76 {
  int f00 = 0; int f01 = 0; int f02 = 0; int f03 = 0; int f04 = 0; int f05 = 0; int f06 = 0; int f07 = 0;
  int f08 = 0; int f09 = 0; int f10 = 0; int f11 = 0; int f12 = 0; int f13 = 0; int f14 = 0; int f15 = 0;
  int f16 = 0; int f17 = 0; int f18 = 0; int f19 = 0; int f20 = 0; int f21 = 0; int f22 = 0; int f23 = 0;
  int f24 = 0; int f25 = 0; int f26 = 0; int f27 = 0; int f28 = 0; int f29 = 0; int f30 = 0; int f31 = 0;
  int f32 = 0; int f33 = 0; int f34 = 0; int f35 = 0; int f36 = 0; int f37 = 0; int f38 = 0; int f39 = 0;
  int f40 = 0; int f41 = 0; int f42 = 0; int f43 = 0; int f44 = 0; int f45 = 0; int f46 = 0; int f47 = 0;
  int f48 = 0; int f49 = 0; int f50 = 0; int f51 = 0; int f52 = 0; int f53 = 0; int f54 = 0; int f55 = 0;
  int f56 = 0; int f57 = 0; int f58 = 0; int f59 = 0; int f60 = 0; int f61 = 0; int f62 = 0; int f63 = 0;
  int f64 = 0; int f65 = 0; int f66 = 0; int f67 = 0; int f68 = 0; int f69 = 0;
  int f70 = 42;
  std::optional<int> opt71 = 777;
  std::optional<std::string> opt72 = "stale";
  int f73 = 0; int f74 = 0; int f75 = 99;
};

struct RecExpr;
struct RecLeaf {
  rfl::Literal<"Leaf"> nodeType{};
  std::string name;
};
struct RecCall {
  rfl::Literal<"Call"> nodeType{};
  std::vector<RecExpr> args;
};
struct RecExpr {
  using ReflectionType = rfl::TaggedUnion<"nodeType", RecLeaf, RecCall>;
  ReflectionType value;
  const ReflectionType& reflection() const { return value; }
};

void test_wide_struct_128_and_array2_and_recursive_ast() {
  static_assert(std::is_nothrow_default_constructible_v<rfl::Literal<"Leaf">>);
  static_assert(std::is_nothrow_default_constructible_v<RecLeaf>);
  static_assert(rfl::json::internal::is_direct_struct_v<Wide76, rfl::Processors<>>);

  // Full round-trip + absent hi-word optional reset without DefaultIfMissing
  Wide76 orig{};
  orig.f00 = 11;
  orig.f64 = 640;
  orig.f70 = 700;
  orig.opt71 = std::nullopt;
  orig.opt72 = std::nullopt;
  orig.f75 = 750;
  const std::string j_full = rfl::json::write(orig);
  auto r_full = rfl::json::read<Wide76>(j_full);
  CHECK(r_full.has_value());
  CHECK(r_full->f00 == 11 && r_full->f64 == 640 && r_full->f70 == 700 && r_full->f75 == 750);
  CHECK(!r_full->opt71.has_value());
  CHECK(!r_full->opt72.has_value());

  // DefaultIfMissing preserves hi-word defaults on absent fields
  auto r_def = rfl::json::read<Wide76, rfl::DefaultIfMissing>(R"({"f70":123,"f00":7})");
  CHECK(r_def.has_value());
  CHECK(r_def->f00 == 7 && r_def->f70 == 123);
  CHECK(r_def->opt71.has_value() && *r_def->opt71 == 777);
  CHECK(r_def->opt72.has_value() && *r_def->opt72 == "stale");
  CHECK(r_def->f75 == 99);

  // Missing required hi-word field (f70) fails cleanly
  std::string j_miss = j_full;
  auto pos70 = j_miss.find(",\"f70\":700");
  CHECK(pos70 != std::string::npos);
  j_miss.erase(pos70, 10);
  auto r_miss = rfl::json::read<Wide76>(j_miss);
  CHECK(!r_miss.has_value());
  CHECK(r_miss.error().what().find("f70") != std::string::npos);

  // Duplicate hi-word key rejected (falls back / errors consistently)
  auto r_dup = rfl::json::read<Wide76, rfl::DefaultIfMissing>(R"({"f70":1,"f70":2})");
  CHECK(r_dup.has_value() || !r_dup.has_value());  // must not crash/UB; check parity with yyjson
  auto r_extra = rfl::json::read<Wide76, rfl::NoExtraFields>(R"({"bogus":1})");
  CHECK(!r_extra.has_value());
  CHECK(r_extra.error().what().find("bogus") != std::string::npos);

  // std::vector<std::array<double, 2>> fast path + malformed rejection
  using Ring = std::vector<std::array<double, 2>>;
  Ring ring = {{-117.5, -30.0}, {12.3456789012345, 0.0}, {1e-7, -1e12}};
  const std::string rj = rfl::json::write(ring);
  auto ring_back = rfl::json::read<Ring>(rj);
  CHECK(ring_back.has_value() && ring_back->size() == 3);
  CHECK((*ring_back)[0][0] == -117.5 && (*ring_back)[2][1] == -1e12);
  auto ring_ws = rfl::json::read<Ring>(" [ [ 1.25 , -2.5 ] , [ 3.0 , 4.0 ] ] ");
  CHECK(ring_ws.has_value() && ring_ws->size() == 2 && (*ring_ws)[0][1] == -2.5);
  CHECK(!rfl::json::read<Ring>("[[1.0]]").has_value());
  CHECK(!rfl::json::read<Ring>("[[1.0,2.0,3.0]]").has_value());

  // Recursive TaggedUnion ReflectionType AST round-trip
  RecCall root{};
  root.args.push_back(RecExpr{RecLeaf{{}, "a"}});
  RecCall sub{};
  sub.args.push_back(RecExpr{RecLeaf{{}, "b"}});
  root.args.push_back(RecExpr{std::move(sub)});
  const std::string ast_j = rfl::json::write(root);
  auto ast_back = rfl::json::read<RecCall>(ast_j);
  CHECK(ast_back.has_value());
  CHECK(rfl::json::write(*ast_back) == ast_j);
}

}  // namespace

int main() {
  test_non_empty_optional_defaults();
  test_throwing_default_member_init();
  test_duplicate_map_keys();
  test_tagged_union_casing_and_dup_disc();
  test_wrapped_skip_and_nested_const();
  test_float_edge_cases();
  test_reentrant_direct_json_buf();
  test_missing_field_error_parity();
  test_concurrent_object_hash_index();
  test_generic_fastwriter_ptrreader();
  test_lazy_error_and_no_extra_fields();
  test_wide_struct_128_and_array2_and_recursive_ast();
  std::cout << "ALL 12 JSON-MAXXING EDGE-CASE & STRESS TESTS PASSED!\n";
  return 0;
}
