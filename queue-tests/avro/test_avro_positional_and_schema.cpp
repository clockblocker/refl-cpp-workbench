#include <gtest/gtest.h>

#include <cstddef>
#include <cstdint>
#include <map>
#include <optional>
#include <rfl.hpp>
#include <rfl/avro.hpp>
#include <rfl/avro/to_schema.hpp>
#include <string>
#include <string_view>
#include <variant>
#include <vector>

namespace test_avro_positional_and_schema {

struct InnerRecord {
  int id;
  std::string label;
  double score;
  bool active;
};

struct ComplexRecord {
  std::string title;
  int count;
  InnerRecord inner;
  std::optional<std::string> note;
  std::vector<InnerRecord> items;
  std::map<std::string, int> metrics;
  rfl::Bytestring payload;
  rfl::Vectorstring raw_chars;
  rfl::Bytestring empty_bytes;
};

struct ReorderedTarget {
  int first;
  std::string second;
  double third;
};

struct CustomBlob {
  std::vector<std::byte> bytes;
};

}  // namespace test_avro_positional_and_schema

namespace rfl {
template <>
struct Reflector<test_avro_positional_and_schema::CustomBlob> {
  struct ReflType {
    rfl::Bytestring data;
  };
  static test_avro_positional_and_schema::CustomBlob to(const ReflType& _v) {
    return {_v.data};
  }
  static ReflType from(const test_avro_positional_and_schema::CustomBlob& _v) {
    // Returns a temporary Bytestring inside ReflType to verify libavro owns
    // its copy and does not dangle after Reflector::from returns.
    return ReflType{.data = _v.bytes};
  }
};
}  // namespace rfl

namespace test_avro_positional_and_schema {

TEST(avro_pr7a, complex_roundtrip_and_large_bytestring) {
  rfl::Bytestring big_bytes(16384);
  for (size_t i = 0; i < big_bytes.size(); ++i) {
    big_bytes[i] = static_cast<std::byte>(i & 0xFFu);
  }
  rfl::Vectorstring raw(4096);
  for (size_t i = 0; i < raw.size(); ++i) {
    raw[i] = static_cast<char>('a' + (i % 26));
  }

  std::string long_key(320, 'k');
  const ComplexRecord orig{
      .title = "report",
      .count = 42,
      .inner = InnerRecord{1, "one", 3.5, true},
      .note = "present",
      .items = {InnerRecord{2, "two", 4.5, false},
                InnerRecord{3, "three", 5.5, true}},
      .metrics = {{"alpha", 1}, {"beta", 2}, {long_key, 999}},
      .payload = big_bytes,
      .raw_chars = raw,
      .empty_bytes = {},
  };

  const auto schema = rfl::avro::to_schema<ComplexRecord>();
  const auto encoded = rfl::avro::write(orig, schema);
  const auto decoded = rfl::avro::read<ComplexRecord>(encoded, schema);
  ASSERT_TRUE(decoded.has_value()) << decoded.error().what();
  EXPECT_EQ(decoded->title, orig.title);
  EXPECT_EQ(decoded->count, orig.count);
  EXPECT_EQ(decoded->inner.id, orig.inner.id);
  EXPECT_EQ(decoded->inner.label, orig.inner.label);
  EXPECT_DOUBLE_EQ(decoded->inner.score, orig.inner.score);
  EXPECT_EQ(decoded->inner.active, orig.inner.active);
  EXPECT_EQ(decoded->note, orig.note);
  ASSERT_EQ(decoded->items.size(), 2u);
  EXPECT_EQ(decoded->items[1].label, "three");
  EXPECT_EQ(decoded->metrics, orig.metrics);
  EXPECT_EQ(decoded->payload, orig.payload);
  EXPECT_EQ(decoded->raw_chars, orig.raw_chars);
  EXPECT_TRUE(decoded->empty_bytes.empty());
}

TEST(avro_pr7a, reordered_external_schema_fallback) {
  // External schema has fields in reverse order vs C++ struct ReorderedTarget.
  const std::string ext_schema_json = R"({
    "type": "record",
    "name": "ReorderedTarget",
    "fields": [
      {"name": "third", "type": "double"},
      {"name": "second", "type": "string"},
      {"name": "first", "type": "int"}
    ]
  })";
  const auto schema_res =
      rfl::avro::Schema<ReorderedTarget>::from_json(ext_schema_json);
  ASSERT_TRUE(schema_res.has_value()) << schema_res.error().what();

  const ReorderedTarget orig{.first = 7, .second = "hello", .third = 2.25};
  const auto encoded = rfl::avro::write(orig, *schema_res);

  // Verify the encoded bytes decode back through libavro with the same schema.
  avro_reader_t reader = avro_reader_memory(encoded.data(), encoded.size());
  avro_value_t root;
  ASSERT_EQ(avro_generic_value_new(schema_res->iface(), &root), 0);
  ASSERT_EQ(avro_value_read(reader, &root), 0);

  avro_value_t f_third, f_second, f_first;
  ASSERT_EQ(avro_value_get_by_index(&root, 0, &f_third, nullptr), 0);
  ASSERT_EQ(avro_value_get_by_index(&root, 1, &f_second, nullptr), 0);
  ASSERT_EQ(avro_value_get_by_index(&root, 2, &f_first, nullptr), 0);

  double d = 0.0;
  const char* s = nullptr;
  size_t slen = 0;
  int32_t i = 0;
  ASSERT_EQ(avro_value_get_double(&f_third, &d), 0);
  ASSERT_EQ(avro_value_get_string(&f_second, &s, &slen), 0);
  ASSERT_EQ(avro_value_get_int(&f_first, &i), 0);
  EXPECT_DOUBLE_EQ(d, 2.25);
  EXPECT_EQ(std::string(s, slen - 1), "hello");
  EXPECT_EQ(i, 7);

  avro_value_decref(&root);
  avro_reader_free(reader);
}

TEST(avro_pr7a, non_null_terminated_string_view_keys_and_temporary_bytestring) {
  // Test temporary Bytestring from Reflector::from (ASan/LSan verifies no UAF).
  CustomBlob blob;
  blob.bytes = {std::byte{0x11}, std::byte{0x22}, std::byte{0x33},
                std::byte{0x44}};
  const auto encoded = rfl::avro::write(blob);
  const auto decoded = rfl::avro::read<CustomBlob>(encoded);
  ASSERT_TRUE(decoded.has_value()) << decoded.error().what();
  EXPECT_EQ(decoded->bytes, blob.bytes);

  // Test Writer with non-null-terminated string_view map key directly.
  const std::string backing = "prefix_mykey_suffix";
  const std::string_view non_nul_key(backing.data() + 7, 5);
  ASSERT_EQ(non_nul_key, "mykey");

  using MapType = std::map<std::string, int>;
  const auto map_schema = rfl::avro::to_schema<MapType>();
  avro_value_t root;
  ASSERT_EQ(avro_generic_value_new(map_schema.iface(), &root), 0);
  const rfl::avro::Writer writer(&root);
  auto m = writer.map_as_root(1);
  writer.add_value_to_map(non_nul_key, 123, &m);

  avro_value_t out;
  ASSERT_EQ(avro_value_get_by_name(&root, "mykey", &out, nullptr), 0);
  int32_t val = 0;
  ASSERT_EQ(avro_value_get_int(&out, &val), 0);
  EXPECT_EQ(val, 123);
  avro_value_decref(&root);
}

TEST(avro_pr7a, give_bytes_error_path_no_leak) {
  // Writing Bytestring into an int schema must throw cleanly without leaking
  // the wrapped buffer (verified under ASan+LSan).
  const auto int_schema = rfl::avro::to_schema<int>();
  avro_value_t root;
  ASSERT_EQ(avro_generic_value_new(int_schema.iface(), &root), 0);
  const rfl::avro::Writer writer(&root);
  rfl::Bytestring bytes = {std::byte{0x01}, std::byte{0x02}};
  EXPECT_THROW(writer.value_as_root(bytes), std::runtime_error);
  avro_value_decref(&root);
}

TEST(avro_pr7a, to_schema_cycle_guard_and_dag_reuse) {
  using SType = rfl::parsing::schema::Type;
  rfl::parsing::schema::Definition def;

  // Direct self-cycle on a non-named definition: AliasA -> TypedArray(Ref(AliasA))
  def.definitions_["AliasA"] = SType{SType::TypedArray{
      .type_ = rfl::Ref<SType>::make(SType{SType::Reference{"AliasA"}})}};
  def.root_ = SType{SType::Reference{"AliasA"}};

  const auto json_str = rfl::avro::to_json_representation(def);
  EXPECT_NE(json_str.find("AliasA"), std::string::npos);

  // Mutual cycle on non-named definitions: M1 -> Optional(Ref(M2)), M2 -> TypedArray(Ref(M1))
  rfl::parsing::schema::Definition mutual;
  mutual.definitions_["M1"] = SType{SType::Optional{
      .type_ = rfl::Ref<SType>::make(SType{SType::Reference{"M2"}})}};
  mutual.definitions_["M2"] = SType{SType::TypedArray{
      .type_ = rfl::Ref<SType>::make(SType{SType::Reference{"M1"}})}};
  mutual.root_ = SType{SType::Reference{"M1"}};
  const auto mutual_json = rfl::avro::to_json_representation(mutual);
  EXPECT_NE(mutual_json.find("M1"), std::string::npos);

  // Non-cyclic DAG reuse of non-named definition must still inline in both places.
  rfl::parsing::schema::Definition dag;
  dag.definitions_["IntAlias"] = SType{SType::Int32{}};
  SType::Object obj;
  obj.types_.insert(std::string("a"), SType{SType::Reference{"IntAlias"}});
  obj.types_.insert(std::string("b"), SType{SType::Reference{"IntAlias"}});
  dag.definitions_["RootObj"] = SType{std::move(obj)};
  dag.root_ = SType{SType::Reference{"RootObj"}};
  const auto dag_json = rfl::avro::to_json_representation(dag);
  EXPECT_NE(dag_json.find(R"("name":"RootObj")"), std::string::npos);
  EXPECT_EQ(dag_json.find("IntAlias"), std::string::npos);
}

}  // namespace test_avro_positional_and_schema
