#include <gtest/gtest.h>

#include <atomic>
#include <optional>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <string>

namespace test_named_tuple_inline_policy {

struct Small4 {
  int a = 0;
  std::string b;
  std::optional<int> c;
  rfl::DefaultVal<int> d = 42;
};

struct Large5 {
  int f0 = 0;
  std::string f1;
  std::optional<int> f2;
  rfl::DefaultVal<int> f3 = 33;
  double f4 = 0.0;
};

struct Large8WithExtra {
  int f0 = 0;
  int f1 = 0;
  int f2 = 0;
  int f3 = 0;
  int f4 = 0;
  std::optional<std::string> f5;
  rfl::DefaultVal<int> f6 = 66;
  rfl::ExtraFields<std::string> extra;
};

struct TrackedString {
  static inline std::atomic<int> live_count{0};
  struct Refl {
    std::string value;
  };
  using ReflectionType = Refl;
  std::string value;

  TrackedString() { live_count.fetch_add(1, std::memory_order_relaxed); }
  explicit TrackedString(std::string _v) : value(std::move(_v)) {
    live_count.fetch_add(1, std::memory_order_relaxed);
  }
  explicit TrackedString(const ReflectionType& _r) : value(_r.value) {
    live_count.fetch_add(1, std::memory_order_relaxed);
  }
  explicit TrackedString(ReflectionType&& _r) : value(std::move(_r.value)) {
    live_count.fetch_add(1, std::memory_order_relaxed);
  }
  TrackedString(const TrackedString& _o) : value(_o.value) {
    live_count.fetch_add(1, std::memory_order_relaxed);
  }
  TrackedString(TrackedString&& _o) noexcept : value(std::move(_o.value)) {
    live_count.fetch_add(1, std::memory_order_relaxed);
  }
  TrackedString& operator=(const TrackedString&) = default;
  TrackedString& operator=(TrackedString&&) noexcept = default;
  ~TrackedString() { live_count.fetch_sub(1, std::memory_order_relaxed); }

  ReflectionType reflection() const { return ReflectionType{value}; }
};

struct LargeTrackedPartialFail {
  TrackedString s0;
  TrackedString s1;
  int required_int = 0;
  TrackedString s3;
  TrackedString s4;
  int required_tail = 0;
};

struct SmallTrackedPartialFail {
  TrackedString s0;
  int required_int = 0;
  TrackedString s2;
};

TEST(json, test_small_and_large_missing_optional_and_default_val) {
  // Small (<= 4 fields) takes read_object_or_array_small /
  // handle_missing_fields_small.
  const auto s4 =
      rfl::json::read<Small4>(R"({"a":7,"b":"hi"})").value();
  EXPECT_EQ(s4.a, 7);
  EXPECT_EQ(s4.b, "hi");
  EXPECT_FALSE(s4.c.has_value());
  EXPECT_EQ(s4.d.value(), 42);

  const auto s4_missing = rfl::json::read<Small4>(R"({"a":7})");
  EXPECT_FALSE(s4_missing.has_value());

  // Large (> 4 fields) takes non-forced-inline read_object_or_array /
  // handle_missing_fields.
  const auto l5 =
      rfl::json::read<Large5>(R"({"f0":10,"f1":"hello","f4":2.5})").value();
  EXPECT_EQ(l5.f0, 10);
  EXPECT_EQ(l5.f1, "hello");
  EXPECT_FALSE(l5.f2.has_value());
  EXPECT_EQ(l5.f3.value(), 33);
  EXPECT_DOUBLE_EQ(l5.f4, 2.5);

  const auto l5_missing = rfl::json::read<Large5>(R"({"f0":10,"f4":2.5})");
  EXPECT_FALSE(l5_missing.has_value());
  EXPECT_NE(l5_missing.error().what().find("f1"), std::string::npos);

  // Multiple missing required fields report all missing fields unless
  // FailFast is enabled.
  const auto l5_multi_err = rfl::json::read<Large5>(R"({})");
  EXPECT_FALSE(l5_multi_err.has_value());
  EXPECT_NE(l5_multi_err.error().what().find("f0"), std::string::npos);
  EXPECT_NE(l5_multi_err.error().what().find("f1"), std::string::npos);
  EXPECT_NE(l5_multi_err.error().what().find("f4"), std::string::npos);

  const auto l5_fail_fast =
      rfl::json::read<Large5, rfl::FailFast>(R"({})");
  EXPECT_FALSE(l5_fail_fast.has_value());
  EXPECT_NE(l5_fail_fast.error().what().find("f0"), std::string::npos);
  EXPECT_EQ(l5_fail_fast.error().what().find("f4"), std::string::npos);
}

TEST(json, test_large_extra_fields_and_processors) {
  const auto ok =
      rfl::json::read<Large8WithExtra>(
          R"({"f0":0,"f1":1,"f2":2,"f3":3,"f4":4,"k":"v"})")
          .value();
  EXPECT_EQ(ok.f4, 4);
  EXPECT_FALSE(ok.f5.has_value());
  EXPECT_EQ(ok.f6.value(), 66);
  EXPECT_EQ(ok.extra.at("k"), "v");

  // ExtraFields omitted completely must still default-construct cleanly.
  const auto no_extras =
      rfl::json::read<Large8WithExtra>(
          R"({"f0":0,"f1":1,"f2":2,"f3":3,"f4":4})")
          .value();
  EXPECT_TRUE(no_extras.extra.empty());

  // NoFieldNames (array representation) on both small and large structs.
  const auto arr_small =
      rfl::json::read<Small4, rfl::NoFieldNames>(R"([1,"x",2,3])").value();
  EXPECT_EQ(arr_small.a, 1);
  EXPECT_EQ(arr_small.b, "x");
  EXPECT_EQ(arr_small.c.value(), 2);
  EXPECT_EQ(arr_small.d.value(), 3);

  const auto arr_large =
      rfl::json::read<Large5, rfl::NoFieldNames>(R"([1,"y",null,9,4.5])")
          .value();
  EXPECT_EQ(arr_large.f0, 1);
  EXPECT_EQ(arr_large.f1, "y");
  EXPECT_FALSE(arr_large.f2.has_value());
  EXPECT_EQ(arr_large.f3.value(), 9);
  EXPECT_DOUBLE_EQ(arr_large.f4, 4.5);

  // Direct rfl::NamedTuple (> 4 fields).
  using NT6 = rfl::NamedTuple<rfl::Field<"a", int>, rfl::Field<"b", int>,
                              rfl::Field<"c", int>, rfl::Field<"d", int>,
                              rfl::Field<"e", int>, rfl::Field<"f", std::optional<int>>>;
  const auto nt =
      rfl::json::read<NT6>(R"({"a":1,"b":2,"c":3,"d":4,"e":5})").value();
  EXPECT_EQ(rfl::get<"e">(nt), 5);
  EXPECT_FALSE(rfl::get<"f">(nt).has_value());
}

TEST(json, test_partial_parse_destructor_cleanup_small_and_large) {
  TrackedString::live_count.store(0, std::memory_order_relaxed);
  {
    // Parse fails partway through on a small struct (missing required_int).
    const auto res = rfl::json::read<SmallTrackedPartialFail>(
        R"({"s0":{"value":"one"},"s2":{"value":"two"}})");
    EXPECT_FALSE(res.has_value());
  }
  EXPECT_EQ(TrackedString::live_count.load(std::memory_order_relaxed), 0);

  {
    // Parse fails partway through on a large struct (bad type + missing tail).
    const auto res = rfl::json::read<LargeTrackedPartialFail>(
        R"({"s0":{"value":"a"},"s1":{"value":"b"},"required_int":"bad","s3":{"value":"c"}})");
    EXPECT_FALSE(res.has_value());
  }
  EXPECT_EQ(TrackedString::live_count.load(std::memory_order_relaxed), 0);

  {
    // Full success followed by normal destruction.
    const auto res = rfl::json::read<LargeTrackedPartialFail>(
        R"({"s0":{"value":"a"},"s1":{"value":"b"},"required_int":1,"s3":{"value":"c"},"s4":{"value":"d"},"required_tail":2})");
    ASSERT_TRUE(res.has_value());
    EXPECT_EQ(res->s0.value, "a");
    EXPECT_EQ(res->s4.value, "d");
    EXPECT_EQ(TrackedString::live_count.load(std::memory_order_relaxed), 4);
  }
  EXPECT_EQ(TrackedString::live_count.load(std::memory_order_relaxed), 0);
}

}  // namespace test_named_tuple_inline_policy
