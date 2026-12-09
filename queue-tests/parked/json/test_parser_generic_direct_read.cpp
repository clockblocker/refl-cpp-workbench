#include <gtest/gtest.h>

#include <climits>
#include <cstdint>
#include <cstdlib>
#include <new>
#include <rfl.hpp>
#include <rfl/generic/read.hpp>
#include <rfl/json.hpp>
#include <string>
#include <vector>

#if defined(__SANITIZE_ADDRESS__)
#define W2_T5_ASAN_ACTIVE 1
#elif defined(__has_feature)
#if __has_feature(address_sanitizer)
#define W2_T5_ASAN_ACTIVE 1
#endif
#endif

#ifndef W2_T5_ASAN_ACTIVE
#if defined(_MSC_VER) && !defined(__clang__)
#define W2_T5_NOINLINE __declspec(noinline)
#else
#define W2_T5_NOINLINE __attribute__((noinline))
#endif

static thread_local bool g_track_allocs = false;
static thread_local std::uint64_t g_tracked_allocs = 0;

W2_T5_NOINLINE void* operator new(std::size_t sz) {
  if (g_track_allocs) {
    ++g_tracked_allocs;
  }
  if (sz == 0) sz = 1;
  void* p = std::malloc(sz);
  if (!p) throw std::bad_alloc();
  return p;
}

W2_T5_NOINLINE void operator delete(void* p) noexcept {
  std::free(p);
}
W2_T5_NOINLINE void operator delete(void* p, std::size_t) noexcept {
  std::free(p);
}
#endif

namespace test_w2_t5_pr5b_generic {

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

TEST(PR5bGeneric, all_json_kinds_edge_cases_and_roundtrip) {
  const std::string doc =
      R"({"n":null,"bt":true,"bf":false,"i":42,"neg":-9223372036854775808,)"
      R"("imax":9223372036854775807,"ubig":18446744073709551615,"d":3.25,)"
      R"("s":"hello","empty":"","nul":"a\u0000b",)"
      R"("arr":[1,"two",true,null,{"k":"v"}],"obj":{},"dup":1,"dup":2})";
  const auto parsed = rfl::json::read<rfl::Generic>(doc);
  ASSERT_TRUE(parsed.has_value()) << parsed.error().what();
  const auto obj_res = parsed->to_object();
  ASSERT_TRUE(obj_res.has_value());
  const auto& obj = *obj_res;

  EXPECT_TRUE(obj.at("n").is_null());
  EXPECT_EQ(obj.at("bt").to_bool().value(), true);
  EXPECT_EQ(obj.at("bf").to_bool().value(), false);
  EXPECT_EQ(obj.at("i").to_int64().value(), 42);
  EXPECT_EQ(obj.at("neg").to_int64().value(), INT64_MIN);
  EXPECT_EQ(obj.at("imax").to_int64().value(), INT64_MAX);
  // uint64_t > INT64_MAX falls back to double (matching baseline).
  EXPECT_FALSE(obj.at("ubig").to_int64().has_value());
  EXPECT_TRUE(obj.at("ubig").to_double().has_value());
  EXPECT_DOUBLE_EQ(obj.at("d").to_double().value(), 3.25);
  EXPECT_EQ(obj.at("s").to_string().value(), "hello");
  EXPECT_EQ(obj.at("empty").to_string().value(), "");
  EXPECT_EQ(obj.at("nul").to_string().value(), std::string("a\0b", 3));
  ASSERT_EQ(obj.at("arr").to_array().value().size(), 5u);
  EXPECT_TRUE(obj.at("obj").to_object().value().empty());
  // Duplicate keys preserved positionally in rfl::Object<Generic>.
  EXPECT_EQ(obj.count("dup"), 2u);

  // Generic-to-Generic direct read_generic fast path.
  const auto g2 = rfl::generic::read<rfl::Generic>(*parsed);
  ASSERT_TRUE(g2.has_value());
  EXPECT_EQ(*g2, *parsed);
}

TEST(PR5bGeneric, alloc_parity_with_vector_of_string) {
  std::string json_1000 = "[";
  for (int i = 0; i < 1000; ++i) {
    if (i > 0) json_1000 += ",";
    json_1000 += "\"long_string_payload_for_alloc_parity_";
    json_1000 += std::to_string(10000 + i);
    json_1000 += "\"";
  }
  json_1000 += "]";

  std::uint64_t vec_allocs = 0;
  {
    AllocScope scope;
    const auto v = rfl::json::read<std::vector<std::string>>(json_1000);
    vec_allocs = scope.count();
    ASSERT_TRUE(v.has_value());
    EXPECT_EQ(v->size(), 1000u);
  }
  std::uint64_t gen_allocs = 0;
  {
    AllocScope scope;
    const auto g = rfl::json::read<rfl::Generic>(json_1000);
    gen_allocs = scope.count();
    ASSERT_TRUE(g.has_value());
    EXPECT_EQ(std::get<rfl::Generic::Array>(g->variant()).size(), 1000u);
  }
  EXPECT_EQ(gen_allocs, vec_allocs);
}

TEST(PR5bGeneric, add_namespaced_tags_and_null_handling) {
  const auto tagged_int =
      rfl::json::write<rfl::AddNamespacedTagsToVariants>(rfl::Generic(42));
  const auto back_int =
      rfl::json::read<rfl::Generic, rfl::AddNamespacedTagsToVariants>(
          tagged_int);
  ASSERT_TRUE(back_int.has_value()) << back_int.error().what();
  EXPECT_EQ(back_int->to_int64().value(), 42);

  const auto back_null =
      rfl::json::read<rfl::Generic, rfl::AddNamespacedTagsToVariants>("null");
  ASSERT_TRUE(back_null.has_value()) << back_null.error().what();
  EXPECT_TRUE(back_null->is_null());

  // Root scalar / null / empty containers directly via json::read<Generic>.
  EXPECT_TRUE(rfl::json::read<rfl::Generic>("null").value().is_null());
  EXPECT_EQ(rfl::json::read<rfl::Generic>("true").value().to_bool().value(),
            true);
  EXPECT_EQ(rfl::json::read<rfl::Generic>("\"hi\"").value().to_string().value(),
            "hi");
  EXPECT_TRUE(
      rfl::json::read<rfl::Generic>("[]").value().to_array().value().empty());
  EXPECT_TRUE(
      rfl::json::read<rfl::Generic>("{}").value().to_object().value().empty());
}

}  // namespace test_w2_t5_pr5b_generic
