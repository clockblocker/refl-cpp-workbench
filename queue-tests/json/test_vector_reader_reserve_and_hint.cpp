#include <gtest/gtest.h>

#include <map>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <set>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <vector>

namespace test_vector_reader_reserve_and_hint {

struct PairKey {
  int a;
  int b;
  bool operator==(const PairKey&) const = default;
  auto operator<=>(const PairKey&) const = default;
};

struct PairKeyHash {
  std::size_t operator()(const PairKey& k) const noexcept {
    return (static_cast<std::size_t>(k.a) << 16) ^ static_cast<std::size_t>(k.b);
  }
};

TEST(json, test_vector_reader_hash_reserve_and_ordered_emplace_hint) {
  std::vector<int> vals;
  for (int i = 0; i < 200; ++i) vals.push_back(i * 3);
  const auto arr_json = rfl::json::write(vals);

  const auto us = rfl::json::read<std::unordered_set<int>>(arr_json);
  ASSERT_TRUE(us.has_value()) << us.error().what();
  EXPECT_EQ(us->size(), 200u);
  EXPECT_TRUE(us->contains(0));
  EXPECT_TRUE(us->contains(597));

  const auto os = rfl::json::read<std::set<int>>(arr_json);
  ASSERT_TRUE(os.has_value()) << os.error().what();
  EXPECT_EQ(os->size(), 200u);
  EXPECT_EQ(*os->begin(), 0);
  EXPECT_EQ(*os->rbegin(), 597);

  const auto os_unsorted = rfl::json::read<std::set<int>>("[5,1,9,3,5,2]");
  ASSERT_TRUE(os_unsorted.has_value());
  EXPECT_EQ(*os_unsorted, (std::set<int>{1, 2, 3, 5, 9}));

  std::unordered_map<PairKey, std::string, PairKeyHash> um;
  for (int i = 0; i < 64; ++i) {
    um.emplace(PairKey{i, i + 1}, "v" + std::to_string(i));
  }
  const auto um_json = rfl::json::write(um);
  const auto um_back =
      rfl::json::read<std::unordered_map<PairKey, std::string, PairKeyHash>>(
          um_json);
  ASSERT_TRUE(um_back.has_value()) << um_back.error().what();
  EXPECT_EQ(*um_back, um);

  std::map<PairKey, std::string> om;
  for (int i = 0; i < 64; ++i) {
    om.emplace(PairKey{i, i + 1}, "v" + std::to_string(i));
  }
  const auto om_json = rfl::json::write(om);
  const auto om_back = rfl::json::read<std::map<PairKey, std::string>>(om_json);
  ASSERT_TRUE(om_back.has_value()) << om_back.error().what();
  EXPECT_EQ(*om_back, om);
}

}  // namespace test_vector_reader_reserve_and_hint
