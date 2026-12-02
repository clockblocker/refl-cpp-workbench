#include <gtest/gtest.h>

#include <cstdint>
#include <map>
#include <optional>
#include <rfl.hpp>
#include <rfl/capnproto.hpp>
#include <string>
#include <variant>
#include <vector>

namespace test_capnproto_vectorstring {

struct StructFieldHolder {
  rfl::Vectorstring payload;
};

struct OptionalHolder {
  std::optional<rfl::Vectorstring> maybe_payload;
};

struct VariantHolder {
  std::variant<int, rfl::Vectorstring> item;
};

struct RflVariantHolder {
  rfl::Variant<int, rfl::Vectorstring> item;
};

struct VectorHolder {
  std::vector<rfl::Vectorstring> items;
};

struct MapHolder {
  std::map<std::string, rfl::Vectorstring> entries;
};

struct CombinedHolder {
  rfl::Vectorstring direct;
  std::optional<rfl::Vectorstring> present_opt;
  std::optional<rfl::Vectorstring> empty_opt;
  std::variant<int, rfl::Vectorstring> variant_bytes;
  std::variant<int, rfl::Vectorstring> variant_int;
  std::vector<rfl::Vectorstring> vec;
  std::map<std::string, rfl::Vectorstring> map;
};

template <class T>
rfl::Result<T> round_trip(const T& _input) {
  const auto bytes1 = rfl::capnproto::write(_input);
  const auto res = rfl::capnproto::read<T>(bytes1);
  if (!res.has_value()) {
    return rfl::error(res.error().what());
  }
  const auto bytes2 = rfl::capnproto::write(*res);
  EXPECT_EQ(bytes1, bytes2);
  return *res;
}

TEST(capnproto, test_vectorstring_struct_field) {
  const StructFieldHolder input{
      .payload = rfl::Vectorstring{'h', 'e', 'l', 'l', 'o'}};
  const auto out = round_trip(input);
  ASSERT_TRUE(out.has_value()) << out.error().what();
  EXPECT_EQ(out->payload, input.payload);
}

TEST(capnproto, test_vectorstring_empty) {
  const StructFieldHolder input{.payload = rfl::Vectorstring{}};
  const auto out = round_trip(input);
  ASSERT_TRUE(out.has_value()) << out.error().what();
  EXPECT_TRUE(out->payload.empty());
}

TEST(capnproto, test_vectorstring_binary_and_nul_bytes) {
  rfl::Vectorstring all_bytes;
  all_bytes.reserve(260);
  all_bytes.push_back('\0');
  all_bytes.push_back('A');
  all_bytes.push_back('\0');
  all_bytes.push_back('\0');
  for (int i = 0; i < 256; ++i) {
    all_bytes.push_back(static_cast<char>(static_cast<std::uint8_t>(i)));
  }

  const StructFieldHolder input{.payload = all_bytes};
  const auto out = round_trip(input);
  ASSERT_TRUE(out.has_value()) << out.error().what();
  EXPECT_EQ(out->payload.size(), all_bytes.size());
  EXPECT_EQ(out->payload, all_bytes);
}

TEST(capnproto, test_vectorstring_optional) {
  const OptionalHolder with_data{
      .maybe_payload = rfl::Vectorstring{'\0', 'x', '\x7f', '\0'}};
  const auto out_data = round_trip(with_data);
  ASSERT_TRUE(out_data.has_value()) << out_data.error().what();
  ASSERT_TRUE(out_data->maybe_payload.has_value());
  EXPECT_EQ(*out_data->maybe_payload, *with_data.maybe_payload);

  const OptionalHolder with_empty{.maybe_payload = rfl::Vectorstring{}};
  const auto out_empty = round_trip(with_empty);
  ASSERT_TRUE(out_empty.has_value()) << out_empty.error().what();
  ASSERT_TRUE(out_empty->maybe_payload.has_value());
  EXPECT_TRUE(out_empty->maybe_payload->empty());

  const OptionalHolder without_data{.maybe_payload = std::nullopt};
  const auto out_none = round_trip(without_data);
  ASSERT_TRUE(out_none.has_value()) << out_none.error().what();
  EXPECT_FALSE(out_none->maybe_payload.has_value());
}

TEST(capnproto, test_vectorstring_variant) {
  const VariantHolder with_bytes{
      .item = rfl::Vectorstring{'\0', 'b', 'i', 'n', '\0',
                                static_cast<char>(0xff)}};
  const auto out_bytes = round_trip(with_bytes);
  ASSERT_TRUE(out_bytes.has_value()) << out_bytes.error().what();
  ASSERT_TRUE(std::holds_alternative<rfl::Vectorstring>(out_bytes->item));
  EXPECT_EQ(std::get<rfl::Vectorstring>(out_bytes->item),
            std::get<rfl::Vectorstring>(with_bytes.item));

  const VariantHolder with_empty_bytes{.item = rfl::Vectorstring{}};
  const auto out_empty = round_trip(with_empty_bytes);
  ASSERT_TRUE(out_empty.has_value()) << out_empty.error().what();
  ASSERT_TRUE(std::holds_alternative<rfl::Vectorstring>(out_empty->item));
  EXPECT_TRUE(std::get<rfl::Vectorstring>(out_empty->item).empty());

  const VariantHolder with_int{.item = 42};
  const auto out_int = round_trip(with_int);
  ASSERT_TRUE(out_int.has_value()) << out_int.error().what();
  ASSERT_TRUE(std::holds_alternative<int>(out_int->item));
  EXPECT_EQ(std::get<int>(out_int->item), 42);

  const RflVariantHolder rfl_var_bytes{
      .item = rfl::Vectorstring{'r', '\0', 'f', 'l'}};
  const auto out_rfl_var = round_trip(rfl_var_bytes);
  ASSERT_TRUE(out_rfl_var.has_value()) << out_rfl_var.error().what();
  ASSERT_TRUE(rfl::holds_alternative<rfl::Vectorstring>(out_rfl_var->item));
  EXPECT_EQ(rfl::get<rfl::Vectorstring>(out_rfl_var->item),
            rfl::get<rfl::Vectorstring>(rfl_var_bytes.item));
}

TEST(capnproto, test_vectorstring_vector) {
  const VectorHolder input{
      .items = {rfl::Vectorstring{},
                rfl::Vectorstring{'\0'},
                rfl::Vectorstring{'a', '\0', 'b', static_cast<char>(0xfe)}}};
  const auto out = round_trip(input);
  ASSERT_TRUE(out.has_value()) << out.error().what();
  EXPECT_EQ(out->items, input.items);
}

TEST(capnproto, test_vectorstring_map) {
  const MapHolder input{
      .entries = {
          {"empty", rfl::Vectorstring{}},
          {"ascii", rfl::Vectorstring{'o', 'k'}},
          {"binary",
           rfl::Vectorstring{'\0', static_cast<char>(0x80), '\0',
                             static_cast<char>(0xff)}},
      }};
  const auto out = round_trip(input);
  ASSERT_TRUE(out.has_value()) << out.error().what();
  EXPECT_EQ(out->entries, input.entries);
}

TEST(capnproto, test_vectorstring_combined) {
  const CombinedHolder input{
      .direct = rfl::Vectorstring{'d', '\0', '1'},
      .present_opt = rfl::Vectorstring{'o', '\0', '2'},
      .empty_opt = std::nullopt,
      .variant_bytes = rfl::Vectorstring{'v', '\0', '3'},
      .variant_int = -7,
      .vec = {rfl::Vectorstring{}, rfl::Vectorstring{'a', '\0', 'z'}},
      .map = {{"k1", rfl::Vectorstring{}},
              {"k2", rfl::Vectorstring{'m', '\0', '4'}}},
  };
  const auto out = round_trip(input);
  ASSERT_TRUE(out.has_value()) << out.error().what();
  EXPECT_EQ(out->direct, input.direct);
  EXPECT_EQ(out->present_opt, input.present_opt);
  EXPECT_EQ(out->empty_opt, input.empty_opt);
  EXPECT_EQ(out->variant_bytes, input.variant_bytes);
  EXPECT_EQ(out->variant_int, input.variant_int);
  EXPECT_EQ(out->vec, input.vec);
  EXPECT_EQ(out->map, input.map);
}

}  // namespace test_capnproto_vectorstring
