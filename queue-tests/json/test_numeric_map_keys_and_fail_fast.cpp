#include <gtest/gtest.h>

#include <cstdint>
#include <map>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <string>
#include <unordered_map>

namespace test_numeric_map_keys_and_fail_fast {

TEST(json, test_numeric_map_keys_and_fail_fast) {
  std::map<int64_t, std::string> m64{
      {-9223372036854775807LL, "min"},
      {0, "zero"},
      {42, "answer"},
      {9223372036854775807LL, "max"},
  };
  const auto s64 = rfl::json::write(m64);
  const auto r64 = rfl::json::read<std::map<int64_t, std::string>>(s64);
  ASSERT_TRUE(r64.has_value()) << r64.error().what();
  EXPECT_EQ(*r64, m64);

  std::unordered_map<uint64_t, int> u64{
      {0ULL, 1},
      {18446744073709551615ULL, 2},
  };
  const auto su64 = rfl::json::write(u64);
  const auto ru64 = rfl::json::read<std::unordered_map<uint64_t, int>>(su64);
  ASSERT_TRUE(ru64.has_value()) << ru64.error().what();
  EXPECT_EQ(*ru64, u64);

  EXPECT_FALSE((rfl::json::read<std::map<int, int>>(R"({"abc":1})").has_value()));
  EXPECT_FALSE((rfl::json::read<std::map<int, int>>(R"({"12abc":1})").has_value()));

  const std::string bad_map = R"({"a":"x","b":"y","c":"z"})";
  const auto all_errs = rfl::json::read<std::map<std::string, int>>(bad_map);
  ASSERT_FALSE(all_errs.has_value());
  EXPECT_EQ(all_errs.error().details().size(), 3u);

  const auto ff_err =
      rfl::json::read<std::map<std::string, int>, rfl::FailFast>(bad_map);
  ASSERT_FALSE(ff_err.has_value());
  EXPECT_EQ(ff_err.error().details().size(), 1u);
}

}  // namespace test_numeric_map_keys_and_fail_fast
