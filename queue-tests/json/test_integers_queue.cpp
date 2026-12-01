#include <gtest/gtest.h>

#include <cstdint>
#include <rfl.hpp>
#include <rfl/json.hpp>

namespace test_integers_queue {

TEST(json, test_signed_overflow_from_large_uint64) {
  struct Signed64 {
    int64_t value;
  };
  struct Signed32 {
    int32_t value;
  };
  struct Signed8 {
    int8_t value;
  };

  // INT64_MAX + 1 (9223372036854775808) and UINT64_MAX (18446744073709551615)
  // are parsed by yyjson as YYJSON_SUBTYPE_UINT and must not wrap around to
  // negative signed integers (e.g. INT64_MIN or -1).
  EXPECT_FALSE(
      rfl::json::read<Signed64>(R"({"value":9223372036854775808})"));
  EXPECT_FALSE(
      rfl::json::read<Signed64>(R"({"value":18446744073709551615})"));
  EXPECT_FALSE(
      rfl::json::read<Signed32>(R"({"value":18446744073709551615})"));
  EXPECT_FALSE(
      rfl::json::read<Signed8>(R"({"value":18446744073709551615})"));

  // Boundary values must still succeed.
  const auto max_i64 =
      rfl::json::read<Signed64>(R"({"value":9223372036854775807})");
  ASSERT_TRUE(max_i64.has_value());
  EXPECT_EQ(max_i64->value, INT64_MAX);

  const auto min_i64 =
      rfl::json::read<Signed64>(R"({"value":-9223372036854775808})");
  ASSERT_TRUE(min_i64.has_value());
  EXPECT_EQ(min_i64->value, INT64_MIN);

  // rfl::Generic must not wrap UINT64_MAX into int64_t(-1).
  const auto generic_val =
      rfl::json::read<rfl::Generic>("18446744073709551615");
  ASSERT_TRUE(generic_val.has_value());
  EXPECT_FALSE(generic_val->to_int64().has_value());
}

}  // namespace test_integers_queue
