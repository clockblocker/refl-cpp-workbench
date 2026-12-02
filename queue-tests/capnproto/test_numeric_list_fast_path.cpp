#include <gtest/gtest.h>

#include <array>
#include <cstdint>
#include <limits>
#include <map>
#include <optional>
#include <rfl.hpp>
#include <rfl/capnproto.hpp>
#include <string>
#include <variant>
#include <vector>

namespace test_numeric_list_fast_path {

struct AllScalarVectors {
  std::vector<bool> bools;
  std::vector<int32_t> i32s;
  std::vector<uint32_t> u32s;
  std::vector<int64_t> i64s;
  std::vector<uint64_t> u64s;
  std::vector<float> f32s;
  std::vector<double> f64s;

  bool operator==(const AllScalarVectors&) const = default;
};

struct AllScalarArrays {
  std::array<bool, 9> bools;
  std::array<int32_t, 4> i32s;
  std::array<uint32_t, 3> u32s;
  std::array<int64_t, 3> i64s;
  std::array<uint64_t, 3> u64s;
  std::array<float, 4> f32s;
  std::array<double, 2> f64s;
  std::array<int32_t, 0> zero_len;

  bool operator==(const AllScalarArrays&) const = default;
};

struct NestedNumericContainers {
  std::vector<std::array<float, 4>> vec_of_arrays;
  std::vector<std::vector<int32_t>> vec_of_vecs;
  std::array<std::array<double, 2>, 2> matrix;
  std::map<std::string, std::vector<int64_t>> map_of_vecs;
  std::optional<std::vector<uint32_t>> opt_vec;
  std::variant<std::vector<bool>, std::array<int32_t, 3>> var_container;

  bool operator==(const NestedNumericContainers&) const = default;
};

struct NonExactScalarContainers {
  std::vector<int16_t> i16s;
  std::vector<uint8_t> u8s;
  std::array<uint16_t, 3> u16_arr;

  bool operator==(const NonExactScalarContainers&) const = default;
};

struct WireVecRecord {
  std::vector<int32_t> values;
};

struct WireArrRecord {
  std::array<int32_t, 3> values;

  bool operator==(const WireArrRecord&) const = default;
};

struct MismatchedWidthRecord {
  std::vector<int32_t> vec;
  std::array<int32_t, 3> arr;

  bool operator==(const MismatchedWidthRecord&) const = default;
};

struct WrongTypeTarget {
  std::vector<int32_t> vec;
  std::array<double, 2> arr;
};

TEST(capnproto_numeric_list_fast_path, all_seven_scalar_vector_types) {
  std::vector<bool> many_bools;
  many_bools.reserve(137);
  for (int i = 0; i < 137; ++i) {
    many_bools.push_back((i % 3) == 0 || (i % 7) == 0);
  }

  const AllScalarVectors input{
      .bools = many_bools,
      .i32s = {std::numeric_limits<int32_t>::min(), -1, 0, 42,
               std::numeric_limits<int32_t>::max()},
      .u32s = {0u, 1u, 123456u, std::numeric_limits<uint32_t>::max()},
      .i64s = {std::numeric_limits<int64_t>::min(), -99999999999LL, 0,
               std::numeric_limits<int64_t>::max()},
      .u64s = {0ull, 1ull, (uint64_t{1} << 50) + 7,
               std::numeric_limits<uint64_t>::max()},
      .f32s = {-123.5f, -0.0f, 0.25f, 3.5f, 1e20f},
      .f64s = {-1e100, -0.125, 0.0, 2.718281828459045, 1e100},
  };

  const auto bytes = rfl::capnproto::write(input);
  const auto restored = rfl::capnproto::read<AllScalarVectors>(bytes);
  ASSERT_TRUE(restored) << restored.error().what();
  EXPECT_EQ(*restored, input);
}

TEST(capnproto_numeric_list_fast_path, empty_scalar_vectors) {
  const AllScalarVectors empty{};
  const auto bytes = rfl::capnproto::write(empty);
  const auto restored = rfl::capnproto::read<AllScalarVectors>(bytes);
  ASSERT_TRUE(restored) << restored.error().what();
  EXPECT_EQ(*restored, empty);
}

TEST(capnproto_numeric_list_fast_path, all_seven_scalar_array_types) {
  const AllScalarArrays input{
      .bools = {true, false, true, true, false, false, true, false, true},
      .i32s = {std::numeric_limits<int32_t>::min(), -7, 0,
               std::numeric_limits<int32_t>::max()},
      .u32s = {0u, 999u, std::numeric_limits<uint32_t>::max()},
      .i64s = {std::numeric_limits<int64_t>::min(), 0,
               std::numeric_limits<int64_t>::max()},
      .u64s = {0ull, 42ull, std::numeric_limits<uint64_t>::max()},
      .f32s = {-1.0f, 0.5f, 2.25f, 100.0f},
      .f64s = {-3.141592653589793, 2.718281828459045},
      .zero_len = {},
  };

  const auto bytes = rfl::capnproto::write(input);
  const auto restored = rfl::capnproto::read<AllScalarArrays>(bytes);
  ASSERT_TRUE(restored) << restored.error().what();
  EXPECT_EQ(*restored, input);
}

TEST(capnproto_numeric_list_fast_path, nested_containers_and_vec_of_arrays) {
  const NestedNumericContainers input{
      .vec_of_arrays = {{1.0f, 2.0f, 3.0f, 4.0f},
                        {-0.5f, 0.25f, 8.5f, 16.0f},
                        {0.0f, 0.0f, 0.0f, 0.0f}},
      .vec_of_vecs = {{}, {1}, {2, 3, 4}},
      .matrix = {{{1.5, 2.5}, {3.5, 4.5}}},
      .map_of_vecs = {{"empty", {}}, {"vals", {-10, 0, 10, 20}}},
      .opt_vec = std::vector<uint32_t>{7u, 8u, 9u},
      .var_container = std::array<int32_t, 3>{11, 22, 33},
  };

  const auto bytes = rfl::capnproto::write(input);
  const auto restored = rfl::capnproto::read<NestedNumericContainers>(bytes);
  ASSERT_TRUE(restored) << restored.error().what();
  EXPECT_EQ(*restored, input);
}

TEST(capnproto_numeric_list_fast_path, non_exact_widths_keep_generic_path) {
  const NonExactScalarContainers input{
      .i16s = {-32000, 0, 32000},
      .u8s = {0, 127, 255},
      .u16_arr = {0, 1000, 65535},
  };
  const auto bytes = rfl::capnproto::write(input);
  const auto restored = rfl::capnproto::read<NonExactScalarContainers>(bytes);
  ASSERT_TRUE(restored) << restored.error().what();
  EXPECT_EQ(*restored, input);
}

TEST(capnproto_numeric_list_fast_path, array_length_mismatch_returns_error) {
  // Write a variable-length list of 2 and 4 elements into a schema whose root
  // matches WireArrRecord, then decode into std::array<int32_t, 3>.
  const auto arr_root_name = rfl::capnproto::get_root_name<WireArrRecord>();
  const std::string schema_str =
      "@0xdbb9ad1f14bf0b36;\n\n"
      "struct " +
      arr_root_name +
      " {\n"
      "  values @0 :List(Int32);\n"
      "}\n";
  const auto arr_schema =
      rfl::capnproto::Schema<WireArrRecord>::from_string(schema_str);
  ASSERT_TRUE(arr_schema) << arr_schema.error().what();

  const auto vec_root_name = rfl::capnproto::get_root_name<WireVecRecord>();
  const std::string vec_schema_str =
      "@0xdbb9ad1f14bf0b36;\n\n"
      "struct " +
      vec_root_name +
      " {\n"
      "  values @0 :List(Int32);\n"
      "}\n";
  const auto vec_schema =
      rfl::capnproto::Schema<WireVecRecord>::from_string(vec_schema_str);
  ASSERT_TRUE(vec_schema) << vec_schema.error().what();

  // Too few elements (2 vs 3)
  {
    const auto bytes =
        rfl::capnproto::write(WireVecRecord{.values = {1, 2}}, *vec_schema);
    const auto res = rfl::capnproto::read<WireArrRecord>(bytes, *arr_schema);
    ASSERT_FALSE(res.has_value());
    EXPECT_NE(res.error().what().find("Expected 3 elements, got 2"),
              std::string::npos)
        << res.error().what();
  }

  // Too many elements (4 vs 3)
  {
    const auto bytes = rfl::capnproto::write(
        WireVecRecord{.values = {1, 2, 3, 4}}, *vec_schema);
    const auto res = rfl::capnproto::read<WireArrRecord>(bytes, *arr_schema);
    ASSERT_FALSE(res.has_value());
    EXPECT_NE(res.error().what().find("Expected 3 elements, got 4"),
              std::string::npos)
        << res.error().what();
  }

  // Exact match (3 vs 3) succeeds
  {
    const auto bytes =
        rfl::capnproto::write(WireVecRecord{.values = {10, 20, 30}}, *vec_schema);
    const auto res = rfl::capnproto::read<WireArrRecord>(bytes, *arr_schema);
    ASSERT_TRUE(res) << res.error().what();
    EXPECT_EQ(*res, (WireArrRecord{.values = {10, 20, 30}}));
  }
}

TEST(capnproto_numeric_list_fast_path, external_schema_width_mismatch_fallback) {
  // External schema uses List(Int64) where C++ uses vector<int32_t> and
  // array<int32_t, 3>. Both write and read must fall back cleanly instead of
  // throwing from DynamicList::as<capnp::List<int32_t>>().
  const auto root_name =
      rfl::capnproto::get_root_name<MismatchedWidthRecord>();
  const std::string schema_str =
      "@0xdbb9ad1f14bf0b36;\n\n"
      "struct " +
      root_name +
      " {\n"
      "  vec @0 :List(Int64);\n"
      "  arr @1 :List(Int64);\n"
      "}\n";
  const auto schema =
      rfl::capnproto::Schema<MismatchedWidthRecord>::from_string(schema_str);
  ASSERT_TRUE(schema) << schema.error().what();

  const MismatchedWidthRecord input{
      .vec = {-100, 0, 100, 200},
      .arr = {7, 8, 9},
  };
  const auto bytes = rfl::capnproto::write(input, *schema);
  const auto restored =
      rfl::capnproto::read<MismatchedWidthRecord>(bytes, *schema);
  ASSERT_TRUE(restored) << restored.error().what();
  EXPECT_EQ(*restored, input);
}

TEST(capnproto_numeric_list_fast_path, wrong_wire_type_returns_error) {
  // Schema declares Text instead of List(...) -> read must return rfl::Error.
  const auto root_name = rfl::capnproto::get_root_name<WrongTypeTarget>();
  const std::string schema_str =
      "@0xdbb9ad1f14bf0b36;\n\n"
      "struct " +
      root_name +
      " {\n"
      "  vec @0 :Text;\n"
      "  arr @1 :Int32;\n"
      "}\n";
  const auto schema =
      rfl::capnproto::Schema<WrongTypeTarget>::from_string(schema_str);
  ASSERT_TRUE(schema) << schema.error().what();

  // Build a valid wire message matching schema_str directly via Cap'n Proto.
  capnp::MallocMessageBuilder msg;
  const auto root_schema =
      schema->value().getNested(root_name.c_str()).asStruct();
  auto root = msg.initRoot<capnp::DynamicStruct>(root_schema);
  root.set("vec", "not-a-list");
  root.set("arr", 123);
  kj::VectorOutputStream out;
  capnp::writePackedMessage(out, msg);
  const auto arr = out.getArray();
  const std::vector<char> bytes(reinterpret_cast<const char*>(arr.begin()),
                                reinterpret_cast<const char*>(arr.end()));

  const auto res = rfl::capnproto::read<WrongTypeTarget>(bytes, *schema);
  ASSERT_FALSE(res.has_value());
  EXPECT_NE(res.error().what().find("Could not cast to a list"),
            std::string::npos)
      << res.error().what();
}

}  // namespace test_numeric_list_fast_path
