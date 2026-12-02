#include <gtest/gtest.h>

#include <cstdint>
#include <map>
#include <optional>
#include <rfl.hpp>
#include <rfl/capnproto.hpp>
#include <string>
#include <unordered_map>
#include <variant>
#include <vector>

namespace test_fast_dynamic_paths {

struct ReorderedRecord {
  int32_t alpha;
  std::string beta;
  double gamma;
  std::vector<int32_t> delta;
  std::optional<std::string> epsilon;

  bool operator==(const ReorderedRecord&) const = default;
};

struct EmbeddedNulRecord {
  std::string direct;
  std::vector<std::string> items;
  std::map<std::string, std::string> mapping;
  std::optional<std::string> maybe_text;
  std::variant<int32_t, std::string> choice;

  bool operator==(const EmbeddedNulRecord&) const = default;
};

struct MapItem {
  int32_t id;
  std::string label;

  bool operator==(const MapItem&) const = default;
};

struct RichMapRecord {
  std::map<std::string, int32_t> ints;
  std::map<std::string, std::string> texts;
  std::map<std::string, MapItem> structs;
  std::map<std::string, std::vector<int32_t>> lists;
  std::map<std::string, std::optional<int32_t>> optionals;
  std::map<std::string, std::map<std::string, std::string>> nested;
  std::vector<std::map<std::string, int32_t>> map_vec;
  std::variant<int32_t, std::map<std::string, std::string>> map_union;

  bool operator==(const RichMapRecord&) const = default;
};

struct ReorderedMapEntryRecord {
  std::map<std::string, std::string> kv;

  bool operator==(const ReorderedMapEntryRecord&) const = default;
};

struct FlatInner {
  int32_t x;
  std::string y;

  bool operator==(const FlatInner&) const = default;
};

struct FlatOuter {
  std::string head;
  rfl::Flatten<FlatInner> inner;
  double tail;

  bool operator==(const FlatOuter&) const = default;
};

TEST(capnproto_fast_dynamic_paths, reordered_external_schema_fallback) {
  // Deliberately reorder struct fields relative to C++ declaration order:
  // C++ order: alpha, beta, gamma, delta, epsilon
  // Schema order: epsilon, gamma, alpha, delta, beta
  const auto root_name = rfl::capnproto::get_root_name<ReorderedRecord>();
  const std::string schema_str =
      "@0xdbb9ad1f14bf0b36;\n\n"
      "struct " +
      root_name +
      " {\n"
      "  epsilon :union {\n"
      "    epsilonSome @0 :Text;\n"
      "    epsilonNone @1 :Void;\n"
      "  }\n"
      "  gamma @2 :Float64;\n"
      "  alpha @3 :Int32;\n"
      "  delta @4 :List(Int32);\n"
      "  beta @5 :Text;\n"
      "}\n";
  const auto schema_res =
      rfl::capnproto::Schema<ReorderedRecord>::from_string(schema_str);
  ASSERT_TRUE(schema_res) << schema_res.error().what();

  const ReorderedRecord input{
      .alpha = -123456,
      .beta = "reordered-beta",
      .gamma = 3.25,
      .delta = {10, 20, 30, 40},
      .epsilon = std::string("present"),
  };

  // Write with reordered external schema: Writer::next_field must fall back to
  // getFieldByName instead of mis-indexing by position.
  const auto bytes = rfl::capnproto::write(input, *schema_res);

  // Verify wire values directly by field name via Cap'n Proto DynamicStruct.
  const auto arr = kj::ArrayPtr<const kj::byte>(
      reinterpret_cast<const kj::byte*>(bytes.data()), bytes.size());
  kj::ArrayInputStream input_stream(arr);
  capnp::PackedMessageReader msg_reader(input_stream);
  const auto root_schema =
      schema_res->value().getNested(root_name.c_str()).asStruct();
  const auto root = msg_reader.getRoot<capnp::DynamicStruct>(root_schema);
  EXPECT_EQ(root.get("alpha").as<int32_t>(), input.alpha);
  EXPECT_EQ(std::string(root.get("beta").as<capnp::Text>().cStr()), input.beta);
  EXPECT_DOUBLE_EQ(root.get("gamma").as<double>(), input.gamma);
  const auto delta = root.get("delta").as<capnp::DynamicList>();
  ASSERT_EQ(delta.size(), input.delta.size());
  for (unsigned int i = 0; i < delta.size(); ++i) {
    EXPECT_EQ(delta[i].as<int32_t>(), input.delta[i]);
  }
  const auto eps = root.get("epsilon").as<capnp::DynamicStruct>();
  EXPECT_EQ(std::string(eps.get("epsilonSome").as<capnp::Text>().cStr()),
            *input.epsilon);
}

TEST(capnproto_fast_dynamic_paths, reordered_map_entry_schema_fallback) {
  // Map Entry has value @0 and key @1 (swapped relative to default schema).
  const auto root_name =
      rfl::capnproto::get_root_name<ReorderedMapEntryRecord>();
  const std::string schema_str =
      "@0xdbb9ad1f14bf0b36;\n\n"
      "struct ReorderedMap {\n"
      "  entries @0 :List(Entry);\n"
      "  struct Entry {\n"
      "    value @0 :Text;\n"
      "    key @1 :Text;\n"
      "  }\n"
      "}\n\n"
      "struct " +
      root_name +
      " {\n"
      "  kv @0 :ReorderedMap;\n"
      "}\n";
  const auto schema_res =
      rfl::capnproto::Schema<ReorderedMapEntryRecord>::from_string(schema_str);
  ASSERT_TRUE(schema_res) << schema_res.error().what();

  const ReorderedMapEntryRecord input{
      .kv = {{"k1", "v1"}, {"k2", "v2"}, {"", "empty-key"}},
  };
  const auto bytes = rfl::capnproto::write(input, *schema_res);
  const auto restored =
      rfl::capnproto::read<ReorderedMapEntryRecord>(bytes, *schema_res);
  ASSERT_TRUE(restored) << restored.error().what();
  EXPECT_EQ(*restored, input);
}

TEST(capnproto_fast_dynamic_paths, embedded_nul_strings_round_trip) {
  const std::string with_mid_nul("a\0b\0c", 5);
  const std::string with_leading_nul("\0lead", 5);
  const std::string with_trailing_nul("trail\0", 6);
  const std::string only_nuls("\0\0\0", 3);
  const std::string map_key_nul("k\0ey", 4);
  const std::string map_val_nul("v\0al\0!", 6);

  const EmbeddedNulRecord input{
      .direct = with_mid_nul,
      .items = {"", with_mid_nul, with_leading_nul, with_trailing_nul,
                only_nuls},
      .mapping = {{"plain", with_trailing_nul},
                  {map_key_nul, map_val_nul},
                  {"", only_nuls}},
      .maybe_text = with_leading_nul,
      .choice = with_mid_nul,
  };

  const auto bytes = rfl::capnproto::write(input);
  const auto restored = rfl::capnproto::read<EmbeddedNulRecord>(bytes);
  ASSERT_TRUE(restored) << restored.error().what();

  EXPECT_EQ(restored->direct.size(), 5u);
  EXPECT_EQ(*restored, input);
}

TEST(capnproto_fast_dynamic_paths, rich_maps_and_large_payload) {
  RichMapRecord input{
      .ints = {},
      .texts = {{"", ""}, {"short", "v"}, {"long_key_0123456789", std::string(2048, 'x')}},
      .structs = {{"first", MapItem{1, "one"}}, {"second", MapItem{2, "two"}}},
      .lists = {{"empty", {}}, {"nums", {1, 2, 3, 4, 5}}},
      .optionals = {{"none", std::nullopt}, {"some", 99}},
      .nested = {{"outer", {{"inner_a", "A"}, {"inner_b", "B"}}}},
      .map_vec = {{}, {{"a", 1}, {"b", 2}}},
      .map_union = std::map<std::string, std::string>{{"u1", "v1"}, {"u2", "v2"}},
  };
  for (int32_t i = 0; i < 400; ++i) {
    input.ints["k_" + std::to_string(i)] = i * 7919 + 17;
  }

  const auto bytes = rfl::capnproto::write(input);
  const auto restored = rfl::capnproto::read<RichMapRecord>(bytes);
  ASSERT_TRUE(restored) << restored.error().what();
  EXPECT_EQ(*restored, input);

  const auto schema = rfl::capnproto::to_schema<RichMapRecord>();
  const auto bytes2 = rfl::capnproto::write(input, schema);
  const auto restored2 = rfl::capnproto::read<RichMapRecord>(bytes2, schema);
  ASSERT_TRUE(restored2) << restored2.error().what();
  EXPECT_EQ(*restored2, input);
}

TEST(capnproto_fast_dynamic_paths, flatten_and_repeated_round_trip) {
  const FlatOuter input{
      .head = "start",
      .inner = FlatInner{.x = 42, .y = "mid"},
      .tail = -9.5,
  };
  for (int i = 0; i < 10; ++i) {
    const auto bytes = rfl::capnproto::write(input);
    const auto restored = rfl::capnproto::read<FlatOuter>(bytes);
    ASSERT_TRUE(restored) << restored.error().what();
    EXPECT_EQ(*restored, input);
  }
}

}  // namespace test_fast_dynamic_paths
