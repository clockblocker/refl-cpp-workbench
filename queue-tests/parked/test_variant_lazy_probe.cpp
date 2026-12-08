#include <gtest/gtest.h>

#include <cstdint>
#include <cstdlib>
#include <new>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <rfl/parsing/variant_probe_state.hpp>
#include <string>
#include <variant>
#include <vector>

#if defined(__SANITIZE_ADDRESS__)
#define W2_T5_ASAN_ACTIVE 1
#elif defined(__has_feature)
#if __has_feature(address_sanitizer)
#define W2_T5_ASAN_ACTIVE 1
#endif
#endif

#ifndef W2_T5_ASAN_ACTIVE
static thread_local bool g_track_allocs = false;
static thread_local std::uint64_t g_tracked_allocs = 0;

__attribute__((noinline)) void* operator new(std::size_t sz) {
  if (g_track_allocs) {
    ++g_tracked_allocs;
  }
  if (sz == 0) sz = 1;
  void* p = std::malloc(sz);
  if (!p) throw std::bad_alloc();
  return p;
}

__attribute__((noinline)) void operator delete(void* p) noexcept {
  std::free(p);
}
__attribute__((noinline)) void operator delete(void* p, std::size_t) noexcept {
  std::free(p);
}
#endif

namespace test_w2_t5_discuss_probe {

struct AllocScope {
#ifndef W2_T5_ASAN_ACTIVE
  AllocScope() {
    g_tracked_allocs = 0;
    g_track_allocs = true;
  }
  ~AllocScope() { g_track_allocs = false; }
  std::uint64_t count() const { return g_tracked_allocs; }
#else
  std::uint64_t count() const { return 0; }
#endif
};

template <int N>
struct Alt {
  int v;
};

struct S0 { int f0; };
struct S1 { int f1; };
struct S2 { int f2; };
struct S3 { int f3; };
struct S4 { int f4; };
struct S5 { int f5; };
struct S6 { int f6; };
struct S7 { int f7; };
struct S8 { int f8; };
struct S9 { int f9; };
struct S10 { int f10; };
struct S11 { int f11; };
struct S12 { int f12; };
struct S13 { int f13; };
struct S14 { int f14; };
struct S15 { int f15; };

using BigRflVar = rfl::Variant<S0, S1, S2, S3, S4, S5, S6, S7, S8, S9, S10, S11,
                               S12, S13, S14, S15>;
using BigStdVar = std::variant<S0, S1, S2, S3, S4, S5, S6, S7, S8, S9, S10, S11,
                               S12, S13, S14, S15>;

// 36 distinct struct types for nested >32-alt diagnostic regression (P0-2).
struct B0 { int b0; };   struct B1 { int b1; };   struct B2 { int b2; };
struct B3 { int b3; };   struct B4 { int b4; };   struct B5 { int b5; };
struct B6 { int b6; };   struct B7 { int b7; };   struct B8 { int b8; };
struct B9 { int b9; };   struct B10 { int b10; }; struct B11 { int b11; };
struct B12 { int b12; }; struct B13 { int b13; }; struct B14 { int b14; };
struct B15 { int b15; }; struct B16 { int b16; }; struct B17 { int b17; };
struct B18 { int b18; }; struct B19 { int b19; }; struct B20 { int b20; };
struct B21 { int b21; }; struct B22 { int b22; }; struct B23 { int b23; };
struct B24 { int b24; }; struct B25 { int b25; }; struct B26 { int b26; };
struct B27 { int b27; }; struct B28 { int b28; }; struct B29 { int b29; };
struct B30 { int b30; }; struct B31 { int b31; }; struct B32 { int b32; };
struct B33 { int b33; }; struct B34 { int b34; }; struct B35 { int b35; };

using Big36Rfl = rfl::Variant<B0, B1, B2, B3, B4, B5, B6, B7, B8, B9, B10, B11,
                              B12, B13, B14, B15, B16, B17, B18, B19, B20, B21,
                              B22, B23, B24, B25, B26, B27, B28, B29, B30, B31,
                              B32, B33, B34, B35>;
using Big36Std = std::variant<B0, B1, B2, B3, B4, B5, B6, B7, B8, B9, B10, B11,
                              B12, B13, B14, B15, B16, B17, B18, B19, B20, B21,
                              B22, B23, B24, B25, B26, B27, B28, B29, B30, B31,
                              B32, B33, B34, B35>;

// User type with Reflector::to calling public rfl::error(...) (P0-1 / Repro 2d).
struct ReflectorCapturesError {
  std::string captured_err;
};

struct RawCode {
  int code;
};

}  // namespace test_w2_t5_discuss_probe

namespace rfl {
template <>
struct Reflector<test_w2_t5_discuss_probe::ReflectorCapturesError> {
  using ReflType = test_w2_t5_discuss_probe::RawCode;
  static test_w2_t5_discuss_probe::ReflectorCapturesError to(
      const ReflType& r) noexcept {
    if (r.code < 0) {
      rfl::Result<int> inner = rfl::error("negative code not allowed");
      return {inner.error().what()};
    }
    return {"ok"};
  }
};
}  // namespace rfl

namespace test_w2_t5_discuss_probe {

TEST(DiscussLazyProbe, untagged_variant_zero_alloc_on_success) {
  const std::string j0 = R"({"f0":10})";
  const std::string j7 = R"({"f7":70})";
  const std::string j15 = R"({"f15":150})";

  for (const auto& [payload, expected_idx] :
       std::vector<std::pair<std::string, int>>{{j0, 0}, {j7, 7}, {j15, 15}}) {
    {
      AllocScope scope;
      const auto res = rfl::json::read<BigRflVar>(payload);
      const auto allocs = scope.count();
      ASSERT_TRUE(res.has_value()) << res.error().what();
      EXPECT_EQ(res->index(), expected_idx);
      EXPECT_EQ(allocs, 0u) << "rfl::Variant match idx=" << expected_idx;
    }
    {
      AllocScope scope;
      const auto res = rfl::json::read<BigStdVar>(payload);
      const auto allocs = scope.count();
      ASSERT_TRUE(res.has_value()) << res.error().what();
      EXPECT_EQ(res->index(), static_cast<std::size_t>(expected_idx));
      EXPECT_EQ(allocs, 0u) << "std::variant match idx=" << expected_idx;
    }
  }

  EXPECT_FALSE(rfl::parsing::variant_probe_suppress_errors());
  EXPECT_FALSE(rfl::parsing::variant_probe_is_diagnosing());
}

TEST(DiscussLazyProbe, nested_and_tagged_union_fallback_zero_alloc) {
  using Inner = rfl::Variant<S0, S1, S2>;
  using Outer = rfl::Variant<Inner, S15>;

  {
    const std::string payload = R"({"f15":99})";
    AllocScope scope;
    const auto res = rfl::json::read<Outer>(payload);
    const auto allocs = scope.count();
    ASSERT_TRUE(res.has_value()) << res.error().what();
    EXPECT_EQ(res->index(), 1);
    EXPECT_EQ(rfl::get<S15>(*res).f15, 99);
    EXPECT_EQ(allocs, 0u);
  }

  using TU = rfl::TaggedUnion<"kind", S0, S1>;
  using WithFallback = std::variant<TU, S15>;
  {
    const std::string fallback_payload = R"({"f15":777})";
    AllocScope scope;
    const auto res = rfl::json::read<WithFallback>(fallback_payload);
    const auto allocs = scope.count();
    ASSERT_TRUE(res.has_value()) << res.error().what();
    EXPECT_EQ(res->index(), 1u);
    EXPECT_EQ(std::get<S15>(*res).f15, 777);
    EXPECT_EQ(allocs, 0u);
  }

  EXPECT_FALSE(rfl::parsing::variant_probe_suppress_errors());
  EXPECT_FALSE(rfl::parsing::variant_probe_is_diagnosing());
}

TEST(DiscussLazyProbe, p0_1_parser_result_and_user_reflector_preserve_errors) {
  // Repro 2a: rfl::Variant<rfl::Result<int>, std::string> must NOT erase error.
  {
    using V = rfl::Variant<rfl::Result<int>, std::string>;
    const auto res = rfl::json::read<V>(R"({"error":"disk full"})");
    ASSERT_TRUE(res.has_value()) << res.error().what();
    ASSERT_EQ(res->index(), 0);
    const auto& inner = rfl::get<rfl::Result<int>>(*res);
    ASSERT_FALSE(inner.has_value());
    EXPECT_EQ(inner.error().what(), "disk full");
  }

  // Repro 2b: std::variant<StructWithResult, std::string> must preserve error.
  {
    struct StructWithResult {
      rfl::Result<int> r;
    };
    using V = std::variant<StructWithResult, std::string>;
    const auto res = rfl::json::read<V>(R"({"r":{"error":"boom 123"}})");
    ASSERT_TRUE(res.has_value()) << res.error().what();
    ASSERT_EQ(res->index(), 0u);
    const auto& inner = std::get<StructWithResult>(*res).r;
    ASSERT_FALSE(inner.has_value());
    EXPECT_EQ(inner.error().what(), "boom 123");
  }

  // Repro 2c: rfl::Result<rfl::Result<int>> must preserve inner error string.
  {
    const auto res =
        rfl::json::read<rfl::Result<rfl::Result<int>>>(R"({"error":"nested err"})");
    ASSERT_TRUE(res.has_value()) << res.error().what();
    ASSERT_TRUE(res->has_value());
    ASSERT_FALSE(res->value().has_value());
    EXPECT_EQ(res->value().error().what(), "nested err");
  }

  // Repro 2d: User Reflector::to calling public rfl::error(...) inside Variant.
  {
    using V = rfl::Variant<ReflectorCapturesError, std::string>;
    const auto res = rfl::json::read<V>(R"({"code":-5})");
    ASSERT_TRUE(res.has_value()) << res.error().what();
    ASSERT_EQ(res->index(), 0);
    EXPECT_EQ(rfl::get<ReflectorCapturesError>(*res).captured_err,
              "negative code not allowed");
  }
}

TEST(DiscussLazyProbe, p0_2_nested_big36_matches_during_outer_diagnostic) {
  // Repro 3: Outer diagnostic pass skips Pass 1 on nested Big36; inner Big36
  // MUST still attempt alt 35 (beyond 32-error storage cap) so it succeeds and
  // does not emit a bogus 32-line variant error!
  {
    struct Wrapper {
      Big36Rfl inner;
      int required_field;
    };
    struct OtherAlt {
      std::string other;
    };
    using Outer = rfl::Variant<Wrapper, OtherAlt>;
    const auto res = rfl::json::read<Outer>(R"({"inner":{"b35":99}})");
    ASSERT_FALSE(res.has_value());
    const auto& msg = res.error().what();
    EXPECT_NE(msg.find("Field named 'required_field' not found."),
              std::string::npos)
        << msg;
    EXPECT_EQ(msg.find("Failed to parse field 'inner'"), std::string::npos)
        << msg;
    EXPECT_EQ(msg.find("More than 32 errors"), std::string::npos) << msg;
  }

  // Same for std::variant Big36Std!
  {
    struct WrapperStd {
      Big36Std inner;
      int required_field;
    };
    struct OtherAlt {
      std::string other;
    };
    using Outer = std::variant<WrapperStd, OtherAlt>;
    const auto res = rfl::json::read<Outer>(R"({"inner":{"b35":99}})");
    ASSERT_FALSE(res.has_value());
    const auto& msg = res.error().what();
    EXPECT_NE(msg.find("Field named 'required_field' not found."),
              std::string::npos)
        << msg;
    EXPECT_EQ(msg.find("Failed to parse field 'inner'"), std::string::npos)
        << msg;
    EXPECT_EQ(msg.find("More than 32 errors"), std::string::npos) << msg;
  }
}

struct CountingReader {
  struct InputArrayType {};
  struct InputObjectType {};
  struct InputVarType {
    int dummy = 0;
  };
  template <class T>
  static constexpr bool has_custom_constructor = false;

  mutable int to_basic_calls = 0;

  bool is_empty(const InputVarType&) const noexcept { return false; }

  template <class T>
  rfl::Result<T> to_basic_type(const InputVarType&) const noexcept {
    ++to_basic_calls;
    return rfl::error("bad basic");
  }

  rfl::Result<InputArrayType> to_array(const InputVarType&) const noexcept {
    return rfl::error("not array");
  }

  rfl::Result<InputObjectType> to_object(const InputVarType&) const noexcept {
    return rfl::error("not object");
  }

  template <class ArrayReader>
  std::optional<rfl::Error> read_array(const ArrayReader&,
                                       const InputArrayType&) const noexcept {
    return std::nullopt;
  }

  template <class ObjectReader>
  std::optional<rfl::Error> read_object(const ObjectReader&,
                                        const InputObjectType&) const noexcept {
    return std::nullopt;
  }

  rfl::Result<InputVarType> get_field_from_array(
      const std::size_t, const InputArrayType&) const noexcept {
    return rfl::error("oob");
  }

  rfl::Result<InputVarType> get_field_from_object(
      const std::string&, const InputObjectType&) const noexcept {
    return rfl::error("missing");
  }

  template <class T>
  rfl::Result<T> use_custom_constructor(const InputVarType&) const noexcept {
    return rfl::error("unsupported");
  }
};

TEST(DiscussLazyProbe, p1_3_single_alt_variant_reads_only_once_on_failure) {
  // Repro 4: 1-alt untagged variants must NOT double-read on failure.
  {
    CountingReader reader;
    const auto res = rfl::parsing::Parser<
        CountingReader, rfl::json::Writer, rfl::Variant<int>,
        rfl::Processors<>>::read(reader, CountingReader::InputVarType{});
    ASSERT_FALSE(res.has_value());
    EXPECT_EQ(res.error().what(), "bad basic");
    EXPECT_EQ(reader.to_basic_calls, 1);
  }
  {
    CountingReader reader;
    const auto res = rfl::parsing::Parser<
        CountingReader, rfl::json::Writer, std::variant<int>,
        rfl::Processors<>>::read(reader, CountingReader::InputVarType{});
    ASSERT_FALSE(res.has_value());
    EXPECT_EQ(res.error().what(), "bad basic");
    EXPECT_EQ(reader.to_basic_calls, 1);
  }
}

TEST(DiscussLazyProbe, exact_error_format_limit_cap_and_details) {
  using Var2 = std::variant<int, std::string>;
  const auto res2 = rfl::json::read<Var2>("1.5");
  ASSERT_FALSE(res2.has_value());
  EXPECT_EQ(res2.error().what(),
            "Could not parse the variant. Each of the possible alternatives "
            "failed for the following reasons: \n"
            "1) Could not cast to int.\n"
            "2) Could not cast to string.");

  using Var36 = rfl::Variant<
      Alt<0>, Alt<1>, Alt<2>, Alt<3>, Alt<4>, Alt<5>, Alt<6>, Alt<7>, Alt<8>,
      Alt<9>, Alt<10>, Alt<11>, Alt<12>, Alt<13>, Alt<14>, Alt<15>, Alt<16>,
      Alt<17>, Alt<18>, Alt<19>, Alt<20>, Alt<21>, Alt<22>, Alt<23>, Alt<24>,
      Alt<25>, Alt<26>, Alt<27>, Alt<28>, Alt<29>, Alt<30>, Alt<31>, Alt<32>,
      Alt<33>, Alt<34>, Alt<35>>;
  const auto res36 = rfl::json::read<Var36>("42");
  ASSERT_FALSE(res36.has_value());
  EXPECT_NE(res36.error().what().find("32) Could not cast to object!"),
            std::string::npos);
  EXPECT_NE(res36.error().what().find(
                "More than 32 errors occurred, but I am only showing the first "
                "32."),
            std::string::npos);

  struct Wrapper {
    rfl::Variant<S0, S1> item;
  };
  const auto det = rfl::json::read<Wrapper>(R"({"item":{"other":1}})");
  ASSERT_FALSE(det.has_value());
  ASSERT_EQ(det.error().details().size(), 1u);
  ASSERT_EQ(det.error().details()[0].path.size(), 1u);
  EXPECT_EQ(std::get<std::string>(det.error().details()[0].path[0]), "item");
  EXPECT_NE(det.error().details()[0].message.find("1) Field named 'f0' not found."),
            std::string::npos);
  EXPECT_NE(det.error().details()[0].message.find("2) Field named 'f1' not found."),
            std::string::npos);
}

}  // namespace test_w2_t5_discuss_probe
