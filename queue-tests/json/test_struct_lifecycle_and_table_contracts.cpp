#include <gtest/gtest.h>

#include <cstddef>
#include <cstdint>
#include <optional>
#include <rfl.hpp>
#include <rfl/Deprecated.hpp>
#include <rfl/json.hpp>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace test_struct_lifecycle_and_table_contracts {

// ---------------------------------------------------------------------------
// 1. Strict non-default-constructible lifetime & double-destroy detector
// ---------------------------------------------------------------------------

class StrictTracked {
 public:
  static constexpr uint64_t kLiveMagic = 0x5A1EC0DE12345678ULL;
  static constexpr uint64_t kDeadMagic = 0xDEADBEEFDEADBEEFULL;

  inline static int constructed = 0;
  inline static int destroyed = 0;
  inline static int live = 0;
  inline static int double_destroys = 0;

  static void reset_counters() {
    constructed = 0;
    destroyed = 0;
    live = 0;
    double_destroys = 0;
  }

  using ReflectionType = std::string;

  StrictTracked() = delete;

  explicit StrictTracked(std::string _value)
      : magic_(kLiveMagic), value_(std::move(_value)) {
    ++constructed;
    ++live;
  }

  StrictTracked(const StrictTracked& _other)
      : magic_(kLiveMagic), value_(_other.value_) {
    if (_other.magic_ != kLiveMagic) {
      ++double_destroys;
    }
    ++constructed;
    ++live;
  }

  StrictTracked(StrictTracked&& _other) noexcept
      : magic_(kLiveMagic), value_(std::move(_other.value_)) {
    if (_other.magic_ != kLiveMagic) {
      ++double_destroys;
    }
    ++constructed;
    ++live;
  }

  StrictTracked& operator=(const StrictTracked& _other) {
    if (magic_ != kLiveMagic || _other.magic_ != kLiveMagic) {
      ++double_destroys;
    }
    value_ = _other.value_;
    return *this;
  }

  StrictTracked& operator=(StrictTracked&& _other) noexcept {
    if (magic_ != kLiveMagic || _other.magic_ != kLiveMagic) {
      ++double_destroys;
    }
    value_ = std::move(_other.value_);
    return *this;
  }

  ~StrictTracked() {
    if (magic_ != kLiveMagic) {
      ++double_destroys;
    }
    magic_ = kDeadMagic;
    ++destroyed;
    --live;
  }

  const std::string& reflection() const { return value_; }
  const std::string& value() const { return value_; }

  bool operator==(const StrictTracked& _other) const {
    return value_ == _other.value_;
  }

 private:
  uint64_t magic_;
  std::string value_;
};

static_assert(!std::is_default_constructible_v<StrictTracked>);

class DefaultableTracked {
 public:
  static constexpr uint64_t kLiveMagic = 0x1122334455667788ULL;
  static constexpr uint64_t kDeadMagic = 0xCAFEBABECAFEBABEULL;

  inline static int constructed = 0;
  inline static int destroyed = 0;
  inline static int live = 0;
  inline static int double_destroys = 0;

  static void reset_counters() {
    constructed = 0;
    destroyed = 0;
    live = 0;
    double_destroys = 0;
  }

  using ReflectionType = std::string;

  DefaultableTracked() : magic_(kLiveMagic), value_("default") {
    ++constructed;
    ++live;
  }

  explicit DefaultableTracked(std::string _value)
      : magic_(kLiveMagic), value_(std::move(_value)) {
    ++constructed;
    ++live;
  }

  DefaultableTracked(const DefaultableTracked& _other)
      : magic_(kLiveMagic), value_(_other.value_) {
    ++constructed;
    ++live;
  }

  DefaultableTracked(DefaultableTracked&& _other) noexcept
      : magic_(kLiveMagic), value_(std::move(_other.value_)) {
    ++constructed;
    ++live;
  }

  DefaultableTracked& operator=(const DefaultableTracked& _other) {
    if (magic_ != kLiveMagic || _other.magic_ != kLiveMagic) {
      ++double_destroys;
    }
    value_ = _other.value_;
    return *this;
  }

  DefaultableTracked& operator=(DefaultableTracked&& _other) noexcept {
    if (magic_ != kLiveMagic || _other.magic_ != kLiveMagic) {
      ++double_destroys;
    }
    value_ = std::move(_other.value_);
    return *this;
  }

  ~DefaultableTracked() {
    if (magic_ != kLiveMagic) {
      ++double_destroys;
    }
    magic_ = kDeadMagic;
    ++destroyed;
    --live;
  }

  const std::string& reflection() const { return value_; }
  const std::string& value() const { return value_; }

 private:
  uint64_t magic_;
  std::string value_;
};

struct ThrowingDefaultField {
  inline static bool should_throw = false;

  using ReflectionType = int;

  ThrowingDefaultField() : val(0) {
    if (should_throw) {
      throw std::runtime_error("default ctor boom");
    }
  }

  explicit ThrowingDefaultField(int _v) : val(_v) {}
  int reflection() const { return val; }
  int val;
};

struct BombViaReflector {
  std::string payload;
  bool operator==(const BombViaReflector&) const = default;
};

enum class MatrixMode {
  FastPath,
  SlowSafe,
};

enum class MatrixColor {
  BrightRed,
  DarkBlue,
};

}  // namespace test_struct_lifecycle_and_table_contracts

namespace rfl {

template <>
struct Reflector<test_struct_lifecycle_and_table_contracts::BombViaReflector> {
  struct ReflType {
    std::string payload;
  };

  static test_struct_lifecycle_and_table_contracts::BombViaReflector to(
      const ReflType& _v) {
    if (_v.payload == "BOOM") {
      throw std::runtime_error("reflector boom");
    }
    return test_struct_lifecycle_and_table_contracts::BombViaReflector{
        .payload = _v.payload};
  }

  static ReflType from(
      const test_struct_lifecycle_and_table_contracts::BombViaReflector& _v) {
    return ReflType{.payload = _v.payload};
  }
};

template <>
struct EnumNames<test_struct_lifecycle_and_table_contracts::MatrixMode> {
  static constexpr std::array<
      EnumOverride<test_struct_lifecycle_and_table_contracts::MatrixMode>, 2>
      overrides = {{
          {test_struct_lifecycle_and_table_contracts::MatrixMode::FastPath,
           "fast"},
          {test_struct_lifecycle_and_table_contracts::MatrixMode::SlowSafe,
           "safe"},
      }};
};

}  // namespace rfl

namespace test_struct_lifecycle_and_table_contracts {

struct SmallLifecycle {
  StrictTracked a;
  int b;
  StrictTracked c;
};

struct EightFieldLifecycle {
  StrictTracked f0;
  int f1;
  StrictTracked f2;
  std::string f3;
  StrictTracked f4;
  int f5;
  StrictTracked f6;
  const StrictTracked f7;
};

struct WithBombField {
  StrictTracked before;
  BombViaReflector bomb;
  StrictTracked after;
};

struct WithThrowingDefault {
  DefaultableTracked first;
  ThrowingDefaultField middle;
  DefaultableTracked last;
};

struct WithDefaultBomb {
  DefaultableTracked first;
  BombViaReflector bomb;
  DefaultableTracked last;
};

TEST(json, test_strict_lifetime_success_and_partial_destruction) {
  // 1) Successful small struct (<= 4 fields) & medium struct (> 4 fields, with const member).
  StrictTracked::reset_counters();
  {
    const auto res =
        rfl::json::read<SmallLifecycle>(R"({"a":"one","b":2,"c":"three"})");
    ASSERT_TRUE(res.has_value()) << res.error().what();
    EXPECT_EQ(res->a.value(), "one");
    EXPECT_EQ(res->b, 2);
    EXPECT_EQ(res->c.value(), "three");
    EXPECT_EQ(StrictTracked::live, 2);
  }
  EXPECT_EQ(StrictTracked::live, 0);
  EXPECT_EQ(StrictTracked::constructed, StrictTracked::destroyed);
  EXPECT_EQ(StrictTracked::double_destroys, 0);

  StrictTracked::reset_counters();
  {
    const auto res = rfl::json::read<EightFieldLifecycle>(
        R"({"f0":"v0","f1":1,"f2":"v2","f3":"v3","f4":"v4","f5":5,"f6":"v6","f7":"v7"})");
    ASSERT_TRUE(res.has_value()) << res.error().what();
    EXPECT_EQ(res->f0.value(), "v0");
    EXPECT_EQ(res->f7.value(), "v7");
    EXPECT_EQ(StrictTracked::live, 5);
  }
  EXPECT_EQ(StrictTracked::live, 0);
  EXPECT_EQ(StrictTracked::constructed, StrictTracked::destroyed);
  EXPECT_EQ(StrictTracked::double_destroys, 0);

  // 2) Parse error on middle and last fields (default & FailFast, in-order & reversed).
  for (const std::string& bad_small : {
           std::string(R"({"a":"one","b":"not_an_int","c":"three"})"),
           std::string(R"({"a":"one","b":2,"c":999})"),
           std::string(R"({"c":"three","b":"bad","a":"one"})"),
           std::string(R"({"a":"one","b":2})"),  // missing required 'c'
       }) {
    StrictTracked::reset_counters();
    EXPECT_FALSE(rfl::json::read<SmallLifecycle>(bad_small).has_value());
    EXPECT_EQ(StrictTracked::live, 0) << bad_small;
    EXPECT_EQ(StrictTracked::constructed, StrictTracked::destroyed) << bad_small;
    EXPECT_EQ(StrictTracked::double_destroys, 0) << bad_small;

    StrictTracked::reset_counters();
    EXPECT_FALSE(
        (rfl::json::read<SmallLifecycle, rfl::FailFast>(bad_small)).has_value());
    EXPECT_EQ(StrictTracked::live, 0) << bad_small;
    EXPECT_EQ(StrictTracked::constructed, StrictTracked::destroyed) << bad_small;
    EXPECT_EQ(StrictTracked::double_destroys, 0) << bad_small;
  }

  for (const std::string& bad_eight : {
           std::string(
               R"({"f0":"v0","f1":1,"f2":"v2","f3":"v3","f4":404,"f5":5,"f6":"v6","f7":"v7"})"),
           std::string(
               R"({"f7":"v7","f6":"v6","f5":5,"f4":"v4","f3":"v3","f2":123,"f1":1,"f0":"v0"})"),
           std::string(
               R"({"f0":"v0","f1":1,"f2":"v2","f3":"v3","f4":"v4","f5":5,"f6":"v6"})"),
       }) {
    StrictTracked::reset_counters();
    EXPECT_FALSE(rfl::json::read<EightFieldLifecycle>(bad_eight).has_value());
    EXPECT_EQ(StrictTracked::live, 0) << bad_eight;
    EXPECT_EQ(StrictTracked::constructed, StrictTracked::destroyed) << bad_eight;
    EXPECT_EQ(StrictTracked::double_destroys, 0) << bad_eight;

    StrictTracked::reset_counters();
    EXPECT_FALSE((rfl::json::read<EightFieldLifecycle, rfl::FailFast>(bad_eight))
                     .has_value());
    EXPECT_EQ(StrictTracked::live, 0) << bad_eight;
    EXPECT_EQ(StrictTracked::constructed, StrictTracked::destroyed) << bad_eight;
    EXPECT_EQ(StrictTracked::double_destroys, 0) << bad_eight;
  }
}

TEST(json, test_strict_lifetime_duplicate_keys_and_exceptions) {
  // Duplicate keys in small struct (<= 4 fields): first value wins, no leak or double-destroy.
  StrictTracked::reset_counters();
  {
    const auto dup = rfl::json::read<SmallLifecycle>(
        R"({"a":"first","a":"second","b":2,"c":"end","c":"ignored"})");
    ASSERT_TRUE(dup.has_value()) << dup.error().what();
    EXPECT_EQ(dup->a.value(), "first");
    EXPECT_EQ(dup->c.value(), "end");
  }
  EXPECT_EQ(StrictTracked::live, 0);
  EXPECT_EQ(StrictTracked::constructed, StrictTracked::destroyed);
  EXPECT_EQ(StrictTracked::double_destroys, 0);

  // Duplicate key with bad second value and with NoExtraFields.
  StrictTracked::reset_counters();
  {
    const auto dup_bad_second = rfl::json::read<SmallLifecycle>(
        R"({"a":"first","a":12345,"b":2,"c":"end"})");
    ASSERT_TRUE(dup_bad_second.has_value());
    EXPECT_EQ(dup_bad_second->a.value(), "first");
  }
  EXPECT_EQ(StrictTracked::live, 0);
  EXPECT_EQ(StrictTracked::constructed, StrictTracked::destroyed);
  EXPECT_EQ(StrictTracked::double_destroys, 0);

  StrictTracked::reset_counters();
  EXPECT_FALSE(
      (rfl::json::read<SmallLifecycle, rfl::NoExtraFields>(
           R"({"a":"first","a":"second","b":2,"c":"end"})"))
          .has_value());
  EXPECT_EQ(StrictTracked::live, 0);
  EXPECT_EQ(StrictTracked::constructed, StrictTracked::destroyed);
  EXPECT_EQ(StrictTracked::double_destroys, 0);

  // Duplicate keys in >4-field struct.
  StrictTracked::reset_counters();
  {
    const auto dup8 = rfl::json::read<EightFieldLifecycle>(
        R"({"f0":"first0","f1":1,"f2":"v2","f3":"v3","f4":"v4","f0":"dup0","f5":5,"f6":"v6","f7":"v7","f7":"dup7"})");
    ASSERT_TRUE(dup8.has_value()) << dup8.error().what();
    EXPECT_EQ(dup8->f0.value(), "first0");
    EXPECT_EQ(dup8->f7.value(), "v7");
  }
  EXPECT_EQ(StrictTracked::live, 0);
  EXPECT_EQ(StrictTracked::constructed, StrictTracked::destroyed);
  EXPECT_EQ(StrictTracked::double_destroys, 0);

  // Throwing Reflector::to after earlier non-trivial field constructed.
  StrictTracked::reset_counters();
  {
    const auto boom = rfl::json::read<WithBombField>(
        R"({"before":"alive","bomb":{"payload":"BOOM"},"after":"also"})");
    ASSERT_FALSE(boom.has_value());
    EXPECT_NE(boom.error().what().find("reflector boom"), std::string::npos);
  }
  EXPECT_EQ(StrictTracked::live, 0);
  EXPECT_EQ(StrictTracked::constructed, StrictTracked::destroyed);
  EXPECT_EQ(StrictTracked::double_destroys, 0);

  // Throwing default constructor under DefaultIfMissing.
  DefaultableTracked::reset_counters();
  ThrowingDefaultField::should_throw = true;
  {
    const auto res =
        rfl::json::read<WithThrowingDefault, rfl::DefaultIfMissing>("{}");
    ASSERT_FALSE(res.has_value());
    EXPECT_NE(res.error().what().find("default ctor boom"), std::string::npos);
    EXPECT_NE(res.error().what().find("DefaultIfMissing"), std::string::npos);
  }
  ThrowingDefaultField::should_throw = false;
  EXPECT_EQ(DefaultableTracked::live, 0);
  EXPECT_EQ(DefaultableTracked::constructed, DefaultableTracked::destroyed);
  EXPECT_EQ(DefaultableTracked::double_destroys, 0);

  // Throwing Reflector::to under DefaultIfMissing (after T{} succeeds).
  DefaultableTracked::reset_counters();
  {
    const auto res = rfl::json::read<WithDefaultBomb, rfl::DefaultIfMissing>(
        R"({"first":"ok","bomb":{"payload":"BOOM"}})");
    ASSERT_FALSE(res.has_value());
    EXPECT_NE(res.error().what().find("reflector boom"), std::string::npos);
  }
  EXPECT_EQ(DefaultableTracked::live, 0);
  EXPECT_EQ(DefaultableTracked::constructed, DefaultableTracked::destroyed);
  EXPECT_EQ(DefaultableTracked::double_destroys, 0);
}

// ---------------------------------------------------------------------------
// 2. Rich Error::details() path contracts
// ---------------------------------------------------------------------------

struct OrderItem {
  std::string item_sku;
  rfl::Validator<int, rfl::Minimum<1>> unit_price;
};

struct CustomerAddress {
  rfl::Rename<"postalCode", std::string> zip_code;
};

struct OrderRequest {
  std::string first_name;
  rfl::Flatten<CustomerAddress> address;
  std::vector<OrderItem> order_items;
};

TEST(json, test_rich_error_details_paths_fail_fast_and_wire_names) {
  using Path = std::vector<rfl::ErrorDetail::PathSegment>;

  // Multiple errors across nested vector, flattened rename, missing field,
  // and NoExtraFields with SnakeCaseToCamelCase wire names.
  const std::string bad_input = R"({
    "firstName": 123,
    "orderItems": [
      {"itemSku": "A1", "unitPrice": 10},
      {"itemSku": "B2", "unitPrice": 0, "extraInner": true}
    ],
    "unexpectedExtra": 42
  })";

  // Default mode collects ALL errors with wire-format path segments.
  const auto all_errs =
      rfl::json::read<OrderRequest, rfl::SnakeCaseToCamelCase,
                      rfl::NoExtraFields>(bad_input);
  ASSERT_FALSE(all_errs.has_value());
  const auto details = all_errs.error().details();
  ASSERT_EQ(details.size(), 5u) << all_errs.error().what();
  EXPECT_EQ(details[0].path, (Path{"firstName"}));
  EXPECT_EQ(details[1].path, (Path{"orderItems", size_t{1}, "unitPrice"}));
  EXPECT_EQ(details[2].path, (Path{"orderItems", size_t{1}, "extraInner"}));
  EXPECT_EQ(details[3].path, (Path{"unexpectedExtra"}));
  EXPECT_EQ(details[4].path, (Path{"postalCode"}));

  // FailFast stops at the very first failure (exactly 1 ErrorDetail).
  const auto fast_err =
      rfl::json::read<OrderRequest, rfl::SnakeCaseToCamelCase,
                      rfl::NoExtraFields, rfl::FailFast>(bad_input);
  ASSERT_FALSE(fast_err.has_value());
  ASSERT_EQ(fast_err.error().details().size(), 1u) << fast_err.error().what();
  EXPECT_EQ(fast_err.error().details()[0].path, (Path{"firstName"}));
}

// ---------------------------------------------------------------------------
// 3. Empty struct, const-member struct, and 68-field wide struct (> 64 fields!)
// ---------------------------------------------------------------------------

struct EmptyStruct {};

struct ConstMemberDefaultable {
  const int id = 7;
  const std::string label = "init";
  bool operator==(const ConstMemberDefaultable&) const = default;
};

struct Wide68 {
  int f00; int f01; int f02; int f03; int f04; int f05; int f06; int f07;
  int f08; int f09; int f10; int f11; int f12; int f13; int f14; int f15;
  std::string f16; std::string f17; std::string f18; std::string f19;
  double f20; double f21; bool f22; bool f23;
  int f24; int f25; int f26; int f27; int f28; int f29; int f30; int f31;
  StrictTracked f32;
  int f33; int f34; int f35; int f36; int f37; int f38; int f39;
  int f40; int f41; int f42; int f43; int f44; int f45; int f46; int f47;
  int f48; int f49; int f50; int f51; int f52; int f53; int f54; int f55;
  int f56; int f57; int f58; int f59; int f60; int f61; int f62;
  std::optional<int> f63;
  StrictTracked f64;
  int f65;
  StrictTracked f66;
  std::string f67;
};

static_assert(rfl::num_fields<Wide68> == 68u);

struct WideDefault68 {
  int f00 = 0;  int f01 = 1;  int f02 = 2;  int f03 = 3;
  int f04 = 4;  int f05 = 5;  int f06 = 6;  int f07 = 7;
  int f08 = 8;  int f09 = 9;  int f10 = 10; int f11 = 11;
  int f12 = 12; int f13 = 13; int f14 = 14; int f15 = 15;
  int f16 = 16; int f17 = 17; int f18 = 18; int f19 = 19;
  int f20 = 20; int f21 = 21; int f22 = 22; int f23 = 23;
  int f24 = 24; int f25 = 25; int f26 = 26; int f27 = 27;
  int f28 = 28; int f29 = 29; int f30 = 30; int f31 = 31;
  int f32 = 32; int f33 = 33; int f34 = 34; int f35 = 35;
  int f36 = 36; int f37 = 37; int f38 = 38; int f39 = 39;
  int f40 = 40; int f41 = 41; int f42 = 42; int f43 = 43;
  int f44 = 44; int f45 = 45; int f46 = 46; int f47 = 47;
  int f48 = 48; int f49 = 49; int f50 = 50; int f51 = 51;
  int f52 = 52; int f53 = 53; int f54 = 54; int f55 = 55;
  int f56 = 56; int f57 = 57; int f58 = 58; int f59 = 59;
  int f60 = 60; int f61 = 61; int f62 = 62; int f63 = 63;
  int f64 = 64; int f65 = 65; int f66 = 66; int f67 = 67;
};

static_assert(rfl::num_fields<WideDefault68> == 68u);

std::string build_wide68_json(const bool _reverse,
                              const int _omit_idx = -1,
                              const int _corrupt_idx = -1,
                              const bool _duplicate_f66 = false) {
  std::vector<std::string> entries;
  entries.reserve(69);
  for (int i = 0; i < 68; ++i) {
    if (i == _omit_idx) {
      continue;
    }
    const std::string key =
        (i < 10 ? "f0" : "f") + std::to_string(i);
    std::string val;
    if (i == _corrupt_idx) {
      val = (i == 16 || i == 17 || i == 18 || i == 19 || i == 32 || i == 64 ||
             i == 66 || i == 67)
                ? "12345"
                : R"("bad")";
    } else if (i >= 16 && i <= 19) {
      val = "\"s" + std::to_string(i) + "\"";
    } else if (i == 20 || i == 21) {
      val = std::to_string(i) + ".5";
    } else if (i == 22 || i == 23) {
      val = (i == 22) ? "true" : "false";
    } else if (i == 32 || i == 64 || i == 66 || i == 67) {
      val = "\"t" + std::to_string(i) + "\"";
    } else {
      val = std::to_string(i * 10);
    }
    entries.push_back("\"" + key + "\":" + val);
  }
  if (_duplicate_f66) {
    entries.push_back(R"("f66":"dup_ignored")");
  }
  if (_reverse) {
    std::reverse(entries.begin(), entries.end());
  }
  std::string out = "{";
  for (size_t i = 0; i < entries.size(); ++i) {
    if (i > 0) out += ',';
    out += entries[i];
  }
  out += '}';
  return out;
}

TEST(json, test_empty_const_member_and_wide68_struct_contracts) {
  // Empty struct round-trip and NoExtraFields rejection.
  EXPECT_EQ(rfl::json::write(EmptyStruct{}), "{}");
  EXPECT_TRUE(rfl::json::read<EmptyStruct>("{}").has_value());
  EXPECT_TRUE(
      (rfl::json::read<EmptyStruct, rfl::DefaultIfMissing>("{}")).has_value());
  EXPECT_FALSE(
      (rfl::json::read<EmptyStruct, rfl::NoExtraFields>(R"({"a":1})"))
          .has_value());

  // Const member struct with both standard read and DefaultIfMissing read.
  const auto c_full = rfl::json::read<ConstMemberDefaultable>(
      R"({"id":99,"label":"updated"})");
  ASSERT_TRUE(c_full.has_value());
  EXPECT_EQ(c_full->id, 99);
  EXPECT_EQ(c_full->label, "updated");

  const auto c_partial =
      rfl::json::read<ConstMemberDefaultable, rfl::DefaultIfMissing>(
          R"({"label":"patched"})");
  ASSERT_TRUE(c_partial.has_value());
  EXPECT_EQ(c_partial->id, 7);
  EXPECT_EQ(c_partial->label, "patched");

  // 68-field wide struct (> 64 fields) in declaration order and reverse order.
  for (const bool reverse : {false, true}) {
    StrictTracked::reset_counters();
    {
      const auto parsed =
          rfl::json::read<Wide68>(build_wide68_json(reverse));
      ASSERT_TRUE(parsed.has_value()) << parsed.error().what();
      EXPECT_EQ(parsed->f00, 0);
      EXPECT_EQ(parsed->f32.value(), "t32");
      ASSERT_TRUE(parsed->f63.has_value());
      EXPECT_EQ(*parsed->f63, 630);
      EXPECT_EQ(parsed->f64.value(), "t64");
      EXPECT_EQ(parsed->f65, 650);
      EXPECT_EQ(parsed->f66.value(), "t66");
      EXPECT_EQ(parsed->f67, "t67");

      // Write back and re-read to verify serializer handles >64 fields too.
      const auto rewritten = rfl::json::write(*parsed);
      const auto reparsed = rfl::json::read<Wide68>(rewritten);
      ASSERT_TRUE(reparsed.has_value()) << reparsed.error().what();
      EXPECT_EQ(reparsed->f64.value(), "t64");
      EXPECT_EQ(reparsed->f67, "t67");
    }
    EXPECT_EQ(StrictTracked::live, 0);
    EXPECT_EQ(StrictTracked::constructed, StrictTracked::destroyed);
    EXPECT_EQ(StrictTracked::double_destroys, 0);
  }

  // Wide68: missing field >64 (f67), corrupt field >64 (f65), duplicate >64 (f66).
  StrictTracked::reset_counters();
  {
    const auto missing67 =
        rfl::json::read<Wide68>(build_wide68_json(false, /*omit=*/67));
    ASSERT_FALSE(missing67.has_value());
    ASSERT_EQ(missing67.error().details().size(), 1u);
    EXPECT_EQ(missing67.error().details()[0].path,
              (std::vector<rfl::ErrorDetail::PathSegment>{"f67"}));
  }
  EXPECT_EQ(StrictTracked::live, 0);
  EXPECT_EQ(StrictTracked::constructed, StrictTracked::destroyed);
  EXPECT_EQ(StrictTracked::double_destroys, 0);

  StrictTracked::reset_counters();
  {
    const auto corrupt65 = rfl::json::read<Wide68>(
        build_wide68_json(false, /*omit=*/-1, /*corrupt=*/65));
    ASSERT_FALSE(corrupt65.has_value());
    ASSERT_EQ(corrupt65.error().details().size(), 1u);
    EXPECT_EQ(corrupt65.error().details()[0].path,
              (std::vector<rfl::ErrorDetail::PathSegment>{"f65"}));
  }
  EXPECT_EQ(StrictTracked::live, 0);
  EXPECT_EQ(StrictTracked::constructed, StrictTracked::destroyed);
  EXPECT_EQ(StrictTracked::double_destroys, 0);

  StrictTracked::reset_counters();
  {
    const auto dup66 = rfl::json::read<Wide68>(
        build_wide68_json(false, -1, -1, /*duplicate_f66=*/true));
    ASSERT_TRUE(dup66.has_value()) << dup66.error().what();
    EXPECT_EQ(dup66->f66.value(), "t66");
  }
  EXPECT_EQ(StrictTracked::live, 0);
  EXPECT_EQ(StrictTracked::constructed, StrictTracked::destroyed);
  EXPECT_EQ(StrictTracked::double_destroys, 0);

  // WideDefault68 with DefaultIfMissing updating only fields 0 and 67.
  const auto wd = rfl::json::read<WideDefault68, rfl::DefaultIfMissing>(
      R"({"f00":1000,"f67":6700})");
  ASSERT_TRUE(wd.has_value()) << wd.error().what();
  EXPECT_EQ(wd->f00, 1000);
  EXPECT_EQ(wd->f01, 1);
  EXPECT_EQ(wd->f63, 63);
  EXPECT_EQ(wd->f64, 64);
  EXPECT_EQ(wd->f66, 66);
  EXPECT_EQ(wd->f67, 6700);
}

// ---------------------------------------------------------------------------
// 4. Full wrapper + processor matrix
// ---------------------------------------------------------------------------

struct MatrixBase {
  std::string base_tag = "base";
};

struct MatrixRecord {
  rfl::Flatten<MatrixBase> base;
  rfl::Rename<"wireId", int16_t> internal_id = 0;
  rfl::Description<"primary count", int32_t> item_count = 0;
  rfl::Deprecated<"use_new_label", "legacy label", std::string> old_label = "";
  rfl::DefaultVal<int> retry_limit = 3;
  rfl::Skip<std::string> ephemeral_secret = "not_serialized";
  MatrixMode mode = MatrixMode::FastPath;
  MatrixColor accent_color = MatrixColor::BrightRed;
  rfl::Variant<int, std::string> payload = 0;
  rfl::ExtraFields<std::string> extra_meta;
};

TEST(json, test_full_wrapper_and_processor_matrix) {
  MatrixRecord in;
  in.base.value_.base_tag = "v1";
  in.internal_id = int16_t{12};
  in.item_count = 50;
  in.old_label = "legacy";
  in.retry_limit = 5;
  in.ephemeral_secret = "top_secret";
  in.mode = MatrixMode::SlowSafe;
  in.accent_color = MatrixColor::DarkBlue;
  in.payload = std::string("hello");
  in.extra_meta["region"] = "eu";

  const auto written =
      rfl::json::write<rfl::SnakeCaseToCamelCase, rfl::EnumCamelCaseToSnakeCase,
                       rfl::IntegerBounds, rfl::VariantsAsOneOf>(in);
  EXPECT_EQ(
      written,
      R"({"baseTag":"v1","wireId":12,"itemCount":50,"oldLabel":"legacy","retryLimit":5,"mode":"safe","accentColor":"dark_blue","payload":"hello","region":"eu"})");
  EXPECT_EQ(written.find("top_secret"), std::string::npos);
  EXPECT_EQ(written.find("ephemeralSecret"), std::string::npos);

  // Read back with omitted DefaultVal ("retryLimit") and extra field ("region").
  const std::string wire_in =
      R"({"baseTag":"v1","wireId":12,"itemCount":50,"oldLabel":"legacy","mode":"safe","accentColor":"dark_blue","payload":"hello","region":"eu"})";
  const auto parsed =
      rfl::json::read<MatrixRecord, rfl::SnakeCaseToCamelCase,
                      rfl::EnumCamelCaseToSnakeCase, rfl::IntegerBounds,
                      rfl::VariantsAsOneOf>(wire_in);
  ASSERT_TRUE(parsed.has_value()) << parsed.error().what();
  EXPECT_EQ(parsed->base.value_.base_tag, "v1");
  EXPECT_EQ(parsed->internal_id.value(), 12);
  EXPECT_EQ(parsed->item_count.value(), 50);
  EXPECT_EQ(parsed->old_label.value(), "legacy");
  EXPECT_EQ(parsed->retry_limit.value(), 3);  // defaulted
  EXPECT_EQ(parsed->ephemeral_secret.value(), "not_serialized");
  EXPECT_EQ(parsed->mode, MatrixMode::SlowSafe);
  EXPECT_EQ(parsed->accent_color, MatrixColor::DarkBlue);
  ASSERT_TRUE(rfl::holds_alternative<std::string>(parsed->payload));
  EXPECT_EQ(*rfl::get_if<std::string>(&parsed->payload), "hello");
  EXPECT_EQ(parsed->extra_meta.at("region"), "eu");

  // Schema with all four processors combined: IntegerBounds + VariantsAsOneOf +
  // SnakeCaseToCamelCase + EnumCamelCaseToSnakeCase.
  const auto schema =
      rfl::json::to_schema<MatrixRecord, rfl::SnakeCaseToCamelCase,
                           rfl::EnumCamelCaseToSnakeCase, rfl::IntegerBounds,
                           rfl::VariantsAsOneOf>();
  EXPECT_NE(schema.find(R"("baseTag")"), std::string::npos);
  EXPECT_NE(schema.find(R"("wireId")"), std::string::npos);
  EXPECT_NE(schema.find(R"("minimum":-32768,"maximum":32767)"),
            std::string::npos);
  EXPECT_NE(schema.find(R"("description":"primary count")"), std::string::npos);
  EXPECT_NE(schema.find(R"("deprecationMessage":"use_new_label")"),
            std::string::npos);
  EXPECT_NE(schema.find(R"("default":3)"), std::string::npos);
  EXPECT_EQ(schema.find("ephemeralSecret"), std::string::npos);
  EXPECT_NE(schema.find(R"("enum":["fast","safe"])"), std::string::npos);
  EXPECT_NE(schema.find(R"("enum":["bright_red","dark_blue"])"),
            std::string::npos);
  EXPECT_NE(
      schema.find(
          R"("oneOf":[{"type":"integer","minimum":-2147483648,"maximum":2147483647},{"type":"string"}])"),
      std::string::npos);
  EXPECT_NE(schema.find(R"("additionalProperties":{"type":"string"})"),
            std::string::npos);
}

}  // namespace test_struct_lifecycle_and_table_contracts
