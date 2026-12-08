// Suggested target path: queue-tests/json/test_enum_literal_bypass_and_lookup.cpp
#include <gtest/gtest.h>

#include <array>
#include <cstddef>
#include <cstdint>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <string>
#include <string_view>

namespace test_enum_literal_bypass_and_lookup {

// Boundary enum with 17 enumerators (just above kLinearScanThreshold = 16).
enum class Enum17 {
  v_0, v_1, v_2, v_3, v_4, v_5, v_6, v_7, v_8, v_9,
  v_10, v_11, v_12, v_13, v_14, v_15, v_16
};

// Large 64-enumerator enum with mixed name lengths.
#define DEF_ENUM_16(P) \
  P##_0, P##_1_longer, P##_2, P##_3_very_long_name, P##_4, P##_5, P##_6, P##_7, \
  P##_8, P##_9, P##_10, P##_11, P##_12, P##_13, P##_14, P##_15

enum class Enum64 {
  DEF_ENUM_16(a),
  DEF_ENUM_16(b),
  DEF_ENUM_16(c),
  DEF_ENUM_16(d)
};

// Sparse non-contiguous enum (> 16 entries) for O(log E) enum_to_string.
enum class Sparse20 {
  s0 = 0, s1 = 3, s2 = 7, s3 = 11, s4 = 15, s5 = 20, s6 = 25, s7 = 31,
  s8 = 40, s9 = 45, s10 = 52, s11 = 60, s12 = 71, s13 = 83, s14 = 95,
  s15 = 110, s16 = 125, s17 = 140, s18 = 180, s19 = 220
};

// Enum > 16 with case-folding wire-name collisions to test first-wins tie-break
// and O(E log E) unique deduplication.
enum class Collide20 {
  Alpha, alpha, Beta, beta, Gamma,
  c5, c6, c7, c8, c9, c10, c11, c12, c13, c14, c15, c16, c17, c18, c19
};

// Enum with out-of-range duplicate overrides and an empty wire name override.
enum class OutOfRangeDup {
  none_val = 0,
  high_a = 500,
  high_b = 600,
};

// Large (> 16) enum with mixed in-range, duplicate, and out-of-range overrides.
enum class Overridden20 {
  val_0 = 0, val_1, val_2, val_3, val_4, val_5, val_6, val_7, val_8, val_9,
  val_10, val_11, val_12, val_13, val_14, val_15, val_16, val_17, val_18, val_19,
  extra_z = 900,
  extra_a = 700,
};

// Bitflag enum with empty-string custom override on bit 0 to verify separator.
enum class CustomBitFlags : uint32_t {
  zero = 0,
  bit_a = 1u << 0,
  bit_b = 1u << 1,
  bit_c = 1u << 2,
};

inline CustomBitFlags operator|(CustomBitFlags _a, CustomBitFlags _b) noexcept {
  return static_cast<CustomBitFlags>(static_cast<uint32_t>(_a) |
                                     static_cast<uint32_t>(_b));
}

}  // namespace test_enum_literal_bypass_and_lookup

namespace rfl {

template <>
struct EnumNames<test_enum_literal_bypass_and_lookup::OutOfRangeDup> {
  static constexpr std::array<
      EnumOverride<test_enum_literal_bypass_and_lookup::OutOfRangeDup>, 4>
      overrides = {{
          {test_enum_literal_bypass_and_lookup::OutOfRangeDup::none_val, ""},
          {test_enum_literal_bypass_and_lookup::OutOfRangeDup::high_a, "first-a"},
          {test_enum_literal_bypass_and_lookup::OutOfRangeDup::high_a, "shadow-a"},
          {test_enum_literal_bypass_and_lookup::OutOfRangeDup::high_b, "first-b"},
      }};
};

template <>
struct EnumNames<test_enum_literal_bypass_and_lookup::Overridden20> {
  static constexpr std::array<
      EnumOverride<test_enum_literal_bypass_and_lookup::Overridden20>, 6>
      overrides = {{
          {test_enum_literal_bypass_and_lookup::Overridden20::val_15, "ov-15"},
          {test_enum_literal_bypass_and_lookup::Overridden20::extra_z, "z-last"},
          {test_enum_literal_bypass_and_lookup::Overridden20::val_3, "ov-3-first"},
          {test_enum_literal_bypass_and_lookup::Overridden20::val_3, "ov-3-shadow"},
          {test_enum_literal_bypass_and_lookup::Overridden20::extra_a, "a-first"},
          {test_enum_literal_bypass_and_lookup::Overridden20::extra_z, "z-shadow"},
      }};
};

template <>
struct EnumNames<test_enum_literal_bypass_and_lookup::CustomBitFlags> {
  static constexpr std::array<
      EnumOverride<test_enum_literal_bypass_and_lookup::CustomBitFlags>, 2>
      overrides = {{
          {test_enum_literal_bypass_and_lookup::CustomBitFlags::bit_a, ""},
          {test_enum_literal_bypass_and_lookup::CustomBitFlags::bit_b, "beta"},
      }};
};

}  // namespace rfl

namespace test_enum_literal_bypass_and_lookup {

TEST(json, test_enumerator_array_and_binary_search_boundary) {
  constexpr auto arr17 = rfl::get_enumerator_array<Enum17>();
  constexpr auto uarr17 = rfl::get_underlying_enumerator_array<Enum17>();
  static_assert(arr17.size() == 17u);
  static_assert(uarr17.size() == 17u);

  for (std::size_t i = 0; i < arr17.size(); ++i) {
    const auto parsed = rfl::string_to_enum<Enum17, true>(arr17[i].first);
    ASSERT_TRUE(parsed.has_value()) << arr17[i].first;
    EXPECT_EQ(*parsed, arr17[i].second);
    EXPECT_EQ(rfl::enum_to_string(arr17[i].second), arr17[i].first);
    EXPECT_EQ(uarr17[i].second, static_cast<int>(arr17[i].second));
  }
  EXPECT_FALSE((rfl::string_to_enum<Enum17, true>("v_17").has_value()));
  EXPECT_FALSE((rfl::string_to_enum<Enum17, true>("").has_value()));
  EXPECT_FALSE((rfl::string_to_enum<Enum17, true>(std::string_view{}).has_value()));

  // Public rfl::get_enumerators / get_underlying_enumerators still work.
  const auto nt = rfl::get_enumerators<Enum17>();
  EXPECT_EQ(rfl::get<"v_0">(nt), Enum17::v_0);
  EXPECT_EQ(rfl::get<"v_16">(nt), Enum17::v_16);
}

TEST(json, test_enum64_schema_read_write_and_transform) {
  constexpr auto arr64 = rfl::get_enumerator_array<Enum64>();
  static_assert(arr64.size() == 64u);

  for (const auto& [name, val] : arr64) {
    const auto parsed = rfl::string_to_enum<Enum64, true>(name);
    ASSERT_TRUE(parsed.has_value()) << name;
    EXPECT_EQ(*parsed, val);
    EXPECT_EQ(rfl::enum_to_string(val), name);

    const auto wire =
        rfl::enum_to_string<Enum64, rfl::EnumSnakeCaseToKebabCase>(val);
    const auto parsed_wire =
        rfl::string_to_enum<Enum64, true, rfl::EnumSnakeCaseToKebabCase>(wire);
    ASSERT_TRUE(parsed_wire.has_value()) << wire;
    EXPECT_EQ(*parsed_wire, val);
  }

  struct Wrapper {
    Enum64 e;
  };
  const auto schema = rfl::json::to_schema<Wrapper>();
  EXPECT_NE(schema.find(R"("a_0")"), std::string::npos);
  EXPECT_NE(schema.find(R"("a_3_very_long_name")"), std::string::npos);
  EXPECT_NE(schema.find(R"("d_15")"), std::string::npos);

  const auto js = rfl::json::write(Wrapper{.e = Enum64::d_15});
  EXPECT_EQ(js, R"({"e":"d_15"})");
  const auto back = rfl::json::read<Wrapper>(js);
  ASSERT_TRUE(back.has_value()) << back.error().what();
  EXPECT_EQ(back->e, Enum64::d_15);
}

TEST(json, test_sparse_enum_to_string_binary_search) {
  constexpr auto arr = rfl::get_enumerator_array<Sparse20>();
  static_assert(arr.size() == 20u);
  for (const auto& [name, val] : arr) {
    EXPECT_EQ(rfl::enum_to_string(val), name);
    const auto back = rfl::string_to_enum<Sparse20, true>(name);
    ASSERT_TRUE(back.has_value());
    EXPECT_EQ(*back, val);
  }
  // Undeclared values fall back to decimal underlying integer.
  EXPECT_EQ(rfl::enum_to_string(static_cast<Sparse20>(2)), "2");
  EXPECT_EQ(rfl::enum_to_string(static_cast<Sparse20>(-9)), "-9");
  EXPECT_EQ(rfl::enum_to_string(static_cast<Sparse20>(999)), "999");
}

TEST(json, test_duplicate_wire_names_and_overrides_preserve_first_wins) {
  // Collide20 (> 16 entries) under EnumToLowerCase: Alpha/alpha -> "alpha",
  // Beta/beta -> "beta". First declared enumerator must win.
  const auto p_alpha =
      rfl::string_to_enum<Collide20, true, rfl::EnumToLowerCase>("alpha");
  ASSERT_TRUE(p_alpha.has_value());
  EXPECT_EQ(*p_alpha, Collide20::Alpha);

  const auto p_beta =
      rfl::string_to_enum<Collide20, true, rfl::EnumToLowerCase>("beta");
  ASSERT_TRUE(p_beta.has_value());
  EXPECT_EQ(*p_beta, Collide20::Beta);

  // Schema must deduplicate wire names while preserving declaration order.
  const auto schema =
      rfl::json::to_schema<Collide20, rfl::EnumToLowerCase>();
  const auto first_alpha = schema.find(R"("alpha")");
  ASSERT_NE(first_alpha, std::string::npos);
  EXPECT_EQ(schema.find(R"("alpha")", first_alpha + 1), std::string::npos);

  // Out-of-range duplicate overrides + empty wire name override.
  EXPECT_EQ(rfl::enum_to_string(OutOfRangeDup::none_val), "");
  EXPECT_EQ(rfl::enum_to_string(OutOfRangeDup::high_a), "first-a");
  EXPECT_EQ(rfl::enum_to_string(OutOfRangeDup::high_b), "first-b");
  ASSERT_EQ(*(rfl::string_to_enum<OutOfRangeDup, true>("")),
            OutOfRangeDup::none_val);
  ASSERT_EQ(*(rfl::string_to_enum<OutOfRangeDup, true>("first-a")),
            OutOfRangeDup::high_a);
  EXPECT_FALSE((rfl::string_to_enum<OutOfRangeDup, true>("shadow-a")));

  // Bitflag with empty custom wire name on bit 0 still emits '|' separator.
  EXPECT_EQ(rfl::enum_to_string(CustomBitFlags::bit_a | CustomBitFlags::bit_b),
            "|beta");
  EXPECT_EQ(rfl::enum_to_string(CustomBitFlags::bit_b | CustomBitFlags::bit_c),
            "beta|bit_c");

  // Large (> 16) enum with unsorted + duplicate in-range and out-of-range
  // overrides combined with TransformEnumNames: verifies O((E+O) log(E+O))
  // override binary search, first-override-wins, and declaration order.
  EXPECT_EQ((rfl::enum_to_string<Overridden20, rfl::EnumSnakeCaseToKebabCase>(
                Overridden20::val_0)),
            "val-0");
  EXPECT_EQ((rfl::enum_to_string<Overridden20, rfl::EnumSnakeCaseToKebabCase>(
                Overridden20::val_3)),
            "ov-3-first");
  EXPECT_EQ((rfl::enum_to_string<Overridden20, rfl::EnumSnakeCaseToKebabCase>(
                Overridden20::val_15)),
            "ov-15");
  EXPECT_EQ((rfl::enum_to_string<Overridden20, rfl::EnumSnakeCaseToKebabCase>(
                Overridden20::extra_z)),
            "z-last");
  EXPECT_EQ((rfl::enum_to_string<Overridden20, rfl::EnumSnakeCaseToKebabCase>(
                Overridden20::extra_a)),
            "a-first");
  ASSERT_EQ((*(rfl::string_to_enum<Overridden20, true,
                                   rfl::EnumSnakeCaseToKebabCase>("ov-3-first"))),
            Overridden20::val_3);
  EXPECT_FALSE((rfl::string_to_enum<Overridden20, true,
                                    rfl::EnumSnakeCaseToKebabCase>("ov-3-shadow")
                    .has_value()));
  ASSERT_EQ((*(rfl::string_to_enum<Overridden20, true,
                                   rfl::EnumSnakeCaseToKebabCase>("z-last"))),
            Overridden20::extra_z);
  EXPECT_FALSE((rfl::string_to_enum<Overridden20, true,
                                    rfl::EnumSnakeCaseToKebabCase>("z-shadow")
                    .has_value()));
  const auto ov_schema =
      rfl::json::to_schema<Overridden20, rfl::EnumSnakeCaseToKebabCase>();
  const auto pos_z = ov_schema.find(R"("z-last")");
  const auto pos_a = ov_schema.find(R"("a-first")");
  ASSERT_NE(pos_z, std::string::npos);
  ASSERT_NE(pos_a, std::string::npos);
  // Out-of-range overrides preserve original override declaration order (z before a).
  EXPECT_LT(pos_z, pos_a);
}

}  // namespace test_enum_literal_bypass_and_lookup
