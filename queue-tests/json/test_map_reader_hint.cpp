#include <gtest/gtest.h>

#include <algorithm>
#include <cstdio>
#include <functional>
#include <map>
#include <memory>
#include <numeric>
#include <random>
#include <rfl.hpp>
#include <rfl/generic/Parser.hpp>
#include <rfl/json.hpp>
#include <rfl/parsing/MapReader.hpp>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

namespace test_json_map_reader_hint {

struct SpyOrderedMap {
  using key_type = std::string;
  using mapped_type = int;
  using value_type = std::pair<const std::string, int>;
  using key_compare = std::less<std::string>;

  std::map<std::string, int> data;
  int emplace_calls = 0;
  int emplace_hint_calls = 0;
  int hint_was_end = 0;

  auto end() { return data.end(); }

  template <class... Args>
  auto emplace(Args&&... _args) {
    ++emplace_calls;
    return data.emplace(std::forward<Args>(_args)...);
  }

  template <class It, class... Args>
  auto emplace_hint(It _hint, Args&&... _args) {
    ++emplace_hint_calls;
    if (_hint == data.end()) {
      ++hint_was_end;
    }
    return data.emplace_hint(_hint, std::forward<Args>(_args)...);
  }
};

struct SpyUnorderedMap {
  using key_type = std::string;
  using mapped_type = int;
  using value_type = std::pair<const std::string, int>;

  std::unordered_map<std::string, int> data;
  int emplace_calls = 0;
  int emplace_hint_calls = 0;

  auto end() { return data.end(); }

  template <class... Args>
  auto emplace(Args&&... _args) {
    ++emplace_calls;
    return data.emplace(std::forward<Args>(_args)...);
  }

  template <class It, class... Args>
  auto emplace_hint(It _hint, Args&&... _args) {
    ++emplace_hint_calls;
    return data.emplace_hint(_hint, std::forward<Args>(_args)...);
  }
};

struct SpyOrderedWithoutHint {
  using key_type = std::string;
  using mapped_type = int;
  using value_type = std::pair<const std::string, int>;
  using key_compare = std::less<std::string>;

  std::map<std::string, int> data;
  int emplace_calls = 0;

  template <class... Args>
  auto emplace(Args&&... _args) {
    ++emplace_calls;
    return data.emplace(std::forward<Args>(_args)...);
  }
};

template <class MapType>
rfl::Result<MapType> read_via_map_reader(const std::string& _json) {
  const auto generic_res = rfl::json::read<rfl::Generic>(_json);
  if (!generic_res) {
    return rfl::error(generic_res.error().what());
  }
  const rfl::generic::Reader reader;
  const auto obj = reader.to_object(*generic_res);
  if (!obj) {
    return rfl::error(obj.error().what());
  }
  MapType map;
  std::vector<rfl::Error> errors;
  const rfl::parsing::MapReader<rfl::generic::Reader, rfl::generic::Writer,
                                MapType, rfl::Processors<>>
      map_reader(&reader, &map, &errors);
  const auto err = reader.read_object(map_reader, *obj);
  if (err) {
    return rfl::error(err->what());
  }
  if (!errors.empty()) {
    return rfl::error(errors.front().what());
  }
  return map;
}

std::string make_key(const int _i) {
  char buf[16];
  std::snprintf(buf, sizeof(buf), "k%06d", _i);
  return std::string(buf);
}

std::string build_json_object(const std::vector<int>& _order) {
  std::string out;
  out.reserve(_order.size() * 20 + 2);
  out.push_back('{');
  for (std::size_t idx = 0; idx < _order.size(); ++idx) {
    if (idx > 0) {
      out.push_back(',');
    }
    const int v = _order[idx];
    out.push_back('"');
    out.append(make_key(v));
    out.append("\":");
    out.append(std::to_string(v));
  }
  out.push_back('}');
  return out;
}

TEST(json, test_map_reader_hint_dispatch_trait) {
  const std::string input = R"({"a":1,"b":2,"c":3,"d":4})";

  const auto ordered = read_via_map_reader<SpyOrderedMap>(input);
  ASSERT_TRUE(ordered.has_value());
  EXPECT_EQ(ordered->emplace_hint_calls, 4);
  EXPECT_EQ(ordered->hint_was_end, 4);
  EXPECT_EQ(ordered->emplace_calls, 0);
  EXPECT_EQ(ordered->data.size(), 4u);
  EXPECT_EQ(ordered->data.at("c"), 3);

  const auto unordered = read_via_map_reader<SpyUnorderedMap>(input);
  ASSERT_TRUE(unordered.has_value());
  EXPECT_EQ(unordered->emplace_calls, 4);
  EXPECT_EQ(unordered->emplace_hint_calls, 0);
  EXPECT_EQ(unordered->data.size(), 4u);
  EXPECT_EQ(unordered->data.at("d"), 4);

  const auto no_hint = read_via_map_reader<SpyOrderedWithoutHint>(input);
  ASSERT_TRUE(no_hint.has_value());
  EXPECT_EQ(no_hint->emplace_calls, 4);
  EXPECT_EQ(no_hint->data.size(), 4u);
}

TEST(json, test_map_reader_hint_sorted_std_map) {
  std::map<std::string, int> expected;
  for (int i = 0; i < 200; ++i) {
    expected.emplace(make_key(i), i * 3 - 7);
  }
  const auto serialized = rfl::json::write(expected);
  const auto parsed = rfl::json::read<std::map<std::string, int>>(serialized);
  ASSERT_TRUE(parsed.has_value()) << parsed.error().what();
  EXPECT_EQ(*parsed, expected);
}

TEST(json, test_map_reader_hint_reverse_and_shuffled_std_map) {
  std::vector<int> order(256);
  std::iota(order.begin(), order.end(), 0);
  std::reverse(order.begin(), order.end());

  const auto rev_parsed =
      rfl::json::read<std::map<std::string, int>>(build_json_object(order));
  ASSERT_TRUE(rev_parsed.has_value()) << rev_parsed.error().what();
  ASSERT_EQ(rev_parsed->size(), order.size());
  for (int i = 0; i < 256; ++i) {
    EXPECT_EQ(rev_parsed->at(make_key(i)), i);
  }

  std::mt19937 rng(0x5eed1234u);
  std::shuffle(order.begin(), order.end(), rng);
  const auto shuf_parsed =
      rfl::json::read<std::map<std::string, int>>(build_json_object(order));
  ASSERT_TRUE(shuf_parsed.has_value()) << shuf_parsed.error().what();
  EXPECT_EQ(*shuf_parsed, *rev_parsed);
}

TEST(json, test_map_reader_hint_duplicate_keys) {
  const std::string json = R"({"a":1,"b":2,"a":99,"c":3,"b":77})";
  const auto parsed = rfl::json::read<std::map<std::string, int>>(json);
  ASSERT_TRUE(parsed.has_value()) << parsed.error().what();
  ASSERT_EQ(parsed->size(), 3u);
  EXPECT_EQ(parsed->at("a"), 1);
  EXPECT_EQ(parsed->at("b"), 2);
  EXPECT_EQ(parsed->at("c"), 3);
}

TEST(json, test_map_reader_hint_multimap) {
  const std::string json = R"({"a":1,"a":2,"b":3,"a":4,"c":5,"b":6})";
  const auto direct = read_via_map_reader<std::multimap<std::string, int>>(json);
  ASSERT_TRUE(direct.has_value()) << direct.error().what();
  EXPECT_EQ(direct->size(), 6u);
  EXPECT_EQ(direct->count("a"), 3u);
  EXPECT_EQ(direct->count("b"), 2u);
  EXPECT_EQ(direct->count("c"), 1u);

  std::vector<int> a_vals;
  for (auto [it, end] = direct->equal_range("a"); it != end; ++it) {
    a_vals.push_back(it->second);
  }
  EXPECT_EQ(a_vals, (std::vector<int>{1, 2, 4}));

  const std::multimap<std::string, int> mm{
      {"alpha", 1}, {"alpha", 2}, {"beta", 3}};
  const auto serialized = rfl::json::write(mm);
  const auto parsed =
      rfl::json::read<std::multimap<std::string, int>>(serialized);
  ASSERT_TRUE(parsed.has_value()) << parsed.error().what();
  EXPECT_EQ(*parsed, mm);
}

TEST(json, test_map_reader_hint_unordered_map) {
  const std::string json = R"({"x":10,"y":20,"z":30,"x":99})";
  const auto parsed =
      rfl::json::read<std::unordered_map<std::string, int>>(json);
  ASSERT_TRUE(parsed.has_value()) << parsed.error().what();
  ASSERT_EQ(parsed->size(), 3u);
  EXPECT_EQ(parsed->at("x"), 10);
  EXPECT_EQ(parsed->at("y"), 20);
  EXPECT_EQ(parsed->at("z"), 30);
}

TEST(json, test_map_reader_hint_int_keys_and_custom_comparator_and_move_only) {
  const std::map<int, std::string> int_map{
      {-50, "neg"}, {0, "zero"}, {7, "seven"}, {1024, "k"}};
  const auto int_json = rfl::json::write(int_map);
  const auto int_parsed =
      rfl::json::read<std::map<int, std::string>>(int_json);
  ASSERT_TRUE(int_parsed.has_value()) << int_parsed.error().what();
  EXPECT_EQ(*int_parsed, int_map);

  const std::map<std::string, int, std::greater<std::string>> desc_map{
      {"c", 3}, {"b", 2}, {"a", 1}};
  const auto desc_json = rfl::json::write(desc_map);
  const auto desc_parsed =
      rfl::json::read<std::map<std::string, int, std::greater<std::string>>>(
          desc_json);
  ASSERT_TRUE(desc_parsed.has_value()) << desc_parsed.error().what();
  EXPECT_EQ(*desc_parsed, desc_map);

  const auto ptr_parsed =
      rfl::json::read<std::map<std::string, std::unique_ptr<int>>>(
          R"({"a":11,"b":22,"c":33})");
  ASSERT_TRUE(ptr_parsed.has_value()) << ptr_parsed.error().what();
  ASSERT_EQ(ptr_parsed->size(), 3u);
  EXPECT_EQ(*ptr_parsed->at("a"), 11);
  EXPECT_EQ(*ptr_parsed->at("b"), 22);
  EXPECT_EQ(*ptr_parsed->at("c"), 33);

  const auto obj_parsed =
      rfl::json::read<rfl::Object<int>>(R"({"z":1,"a":2,"m":3})");
  ASSERT_TRUE(obj_parsed.has_value()) << obj_parsed.error().what();
  ASSERT_EQ(obj_parsed->size(), 3u);
  EXPECT_EQ(obj_parsed->begin()->first, "z");
  EXPECT_EQ(obj_parsed->begin()->second, 1);

  struct WithExtra {
    int fixed = 0;
    rfl::ExtraFields<int> extra;
  };
  const auto extra_parsed =
      rfl::json::read<WithExtra>(R"({"fixed":7,"z":1,"a":2})");
  ASSERT_TRUE(extra_parsed.has_value()) << extra_parsed.error().what();
  EXPECT_EQ(extra_parsed->fixed, 7);
  ASSERT_EQ(extra_parsed->extra.size(), 2u);
  EXPECT_EQ(extra_parsed->extra.at("z"), 1);
  EXPECT_EQ(extra_parsed->extra.at("a"), 2);
}

TEST(json, test_map_reader_hint_sorted_and_shuffled_256_round_trip) {
  constexpr int kCount = 256;
  std::map<std::string, int> expected;
  for (int i = 0; i < kCount; ++i) {
    expected.emplace_hint(expected.end(), make_key(i), i);
  }

  const auto sorted_json = rfl::json::write(expected);
  const auto parsed_sorted =
      rfl::json::read<std::map<std::string, int>>(sorted_json);
  ASSERT_TRUE(parsed_sorted.has_value()) << parsed_sorted.error().what();
  EXPECT_EQ(*parsed_sorted, expected);

  std::vector<int> order(kCount);
  std::iota(order.begin(), order.end(), 0);
  std::mt19937 rng(0x12345678u);
  std::shuffle(order.begin(), order.end(), rng);
  const auto shuffled_json = build_json_object(order);
  const auto parsed_shuffled =
      rfl::json::read<std::map<std::string, int>>(shuffled_json);
  ASSERT_TRUE(parsed_shuffled.has_value()) << parsed_shuffled.error().what();
  EXPECT_EQ(*parsed_shuffled, expected);
}

}  // namespace test_json_map_reader_hint
