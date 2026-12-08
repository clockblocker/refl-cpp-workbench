#include <gtest/gtest.h>

#include <cstdint>
#include <limits>
#include <rfl/Hex.hpp>
#include <rfl/Oct.hpp>
#include <rfl/Timestamp.hpp>
#include <rfl/json.hpp>
#include <rfl/parsing/AreReaderAndWriter.hpp>
#include <string>

namespace test_w2_t6_headers {

struct HexOctStruct {
  rfl::Hex<int> h_int;
  rfl::Hex<uint64_t> h_u64;
  rfl::Hex<uint8_t> h_u8;
  rfl::Oct<int> o_int;
  rfl::Oct<uint64_t> o_u64;
  rfl::Oct<uint8_t> o_u8;
};

TEST(w2_t6_headers, hex_formatting_and_parsing_edge_cases) {
  EXPECT_EQ(rfl::Hex<int>(0).str(), "0");
  EXPECT_EQ(rfl::Hex<int>(30).str(), "1e");
  EXPECT_EQ(rfl::Hex<int>(255).str(), "ff");
  EXPECT_EQ(rfl::Hex<int>(-1).str(), "ffffffff");
  EXPECT_EQ(rfl::Hex<uint64_t>(0xdeadbeef12345678ULL).str(),
            "deadbeef12345678");
  EXPECT_EQ(rfl::Hex<uint8_t>(0x1e).str(), "1e");
  EXPECT_EQ(rfl::Hex<bool>(true).str(), "1");
  EXPECT_EQ(rfl::Hex<bool>(false).str(), "0");

  EXPECT_EQ(rfl::Hex<int>(std::string("1e")).get(), 30);
  EXPECT_EQ(rfl::Hex<int>(std::string("0x1E")).get(), 30);
  EXPECT_EQ(rfl::Hex<int>(std::string("  0X1a2B")).get(), 0x1a2b);
  EXPECT_EQ(rfl::Hex<int>(std::string("-1e")).get(), -30);
  EXPECT_EQ(rfl::Hex<int>(std::string("+ff")).get(), 255);
  EXPECT_EQ(rfl::Hex<int>(std::string("ffffffff")).get(), -1);
  EXPECT_EQ(rfl::Hex<int>(std::string("not_hex")).get(), 0);
  EXPECT_EQ(rfl::Hex<int>(std::string("")).get(), 0);
  EXPECT_EQ(rfl::Hex<uint64_t>(std::string("0xDEADBEEF12345678")).get(),
            0xdeadbeef12345678ULL);
  EXPECT_EQ(rfl::Hex<uint8_t>(std::string("0xff")).get(), 255);
  EXPECT_TRUE(rfl::Hex<bool>(std::string("1")).get());
  EXPECT_FALSE(rfl::Hex<bool>(std::string("0")).get());
}

TEST(w2_t6_headers, oct_formatting_and_parsing_edge_cases) {
  EXPECT_EQ(rfl::Oct<int>(0).str(), "0");
  EXPECT_EQ(rfl::Oct<int>(30).str(), "36");
  EXPECT_EQ(rfl::Oct<int>(-1).str(), "37777777777");
  EXPECT_EQ(rfl::Oct<uint64_t>(0777777777777ULL).str(), "777777777777");
  EXPECT_EQ(rfl::Oct<uint8_t>(036).str(), "36");
  EXPECT_EQ(rfl::Oct<bool>(true).str(), "1");
  EXPECT_EQ(rfl::Oct<bool>(false).str(), "0");

  EXPECT_EQ(rfl::Oct<int>(std::string("36")).get(), 30);
  EXPECT_EQ(rfl::Oct<int>(std::string("  036")).get(), 30);
  EXPECT_EQ(rfl::Oct<int>(std::string("-36")).get(), -30);
  EXPECT_EQ(rfl::Oct<int>(std::string("+77")).get(), 63);
  EXPECT_EQ(rfl::Oct<int>(std::string("37777777777")).get(), -1);
  EXPECT_EQ(rfl::Oct<int>(std::string("89")).get(), 0);
  EXPECT_EQ(rfl::Oct<int>(std::string("")).get(), 0);
}

TEST(w2_t6_headers, hex_oct_timestamp_json_roundtrip) {
  const HexOctStruct s{.h_int = 0x1a2b,
                       .h_u64 = 0x123456789abcdef0ULL,
                       .h_u8 = 0xab,
                       .o_int = 0755,
                       .o_u64 = 01234567012345ULL,
                       .o_u8 = 077};
  const auto encoded = rfl::json::write(s);
  const auto decoded = rfl::json::read<HexOctStruct>(encoded);
  ASSERT_TRUE(decoded.has_value()) << decoded.error().what();
  EXPECT_EQ(decoded->h_int.get(), s.h_int.get());
  EXPECT_EQ(decoded->h_u64.get(), s.h_u64.get());
  EXPECT_EQ(decoded->h_u8.get(), s.h_u8.get());
  EXPECT_EQ(decoded->o_int.get(), s.o_int.get());
  EXPECT_EQ(decoded->o_u64.get(), s.o_u64.get());
  EXPECT_EQ(decoded->o_u8.get(), s.o_u8.get());

  using TS = rfl::Timestamp<"%Y-%m-%d">;
  const auto ts = TS::from_string("2026-12-08");
  ASSERT_TRUE(ts.has_value());
  EXPECT_EQ(ts->str(), "2026-12-08");
  EXPECT_FALSE(TS::from_string("2026-12-08x").has_value());
}

TEST(w2_t6_headers, concept_caching_contracts) {
  static_assert(rfl::parsing::IsReader<rfl::json::Reader, int>);
  static_assert(rfl::parsing::IsReader<rfl::json::Reader, HexOctStruct>);
  static_assert(rfl::parsing::IsWriter<rfl::json::Writer, int>);
  static_assert(rfl::parsing::IsWriter<rfl::json::Writer, HexOctStruct>);
  static_assert(rfl::parsing::AreReaderAndWriter<
                rfl::json::Reader, rfl::json::Writer, HexOctStruct>);
  static_assert(!rfl::parsing::IsReader<int, int>);
  static_assert(!rfl::parsing::IsWriter<int, int>);
  static_assert(!rfl::parsing::IsReader<rfl::json::Reader, void>);
  static_assert(!rfl::parsing::IsWriter<rfl::json::Writer, void>);
  SUCCEED();
}

TEST(w2_t6_headers, hex_oct_overflow_saturation_and_bool_shift) {
  // Overflow saturation matches std::istringstream instead of silent wraparound.
  EXPECT_EQ(rfl::Hex<uint64_t>("10000000000000000").get(),
            std::numeric_limits<uint64_t>::max());
  EXPECT_EQ(rfl::Hex<int>("100000000").get(), std::numeric_limits<int>::max());
  EXPECT_EQ(rfl::Hex<int>("99999999999999999999").get(),
            std::numeric_limits<int>::max());
  EXPECT_EQ(rfl::Hex<int>("-99999999999999999999").get(),
            std::numeric_limits<int>::min());
  EXPECT_EQ(rfl::Hex<int8_t>("-81").get(), std::numeric_limits<int8_t>::min());
  EXPECT_EQ(rfl::Hex<int8_t>("-80").get(), std::numeric_limits<int8_t>::min());
  EXPECT_EQ(rfl::Hex<uint8_t>("100").get(), std::numeric_limits<uint8_t>::max());
  EXPECT_EQ(rfl::Oct<uint64_t>("2000000000000000000000").get(),
            std::numeric_limits<uint64_t>::max());
  EXPECT_EQ(rfl::Oct<int>("40000000000").get(), std::numeric_limits<int>::max());
  EXPECT_EQ(rfl::Oct<int>("-40000000000").get(), std::numeric_limits<int>::min());
  EXPECT_EQ(rfl::Oct<uint8_t>("400").get(), std::numeric_limits<uint8_t>::max());

  // Exact width-fitting two's-complement values still round-trip cleanly.
  EXPECT_EQ(rfl::Hex<int>("ffffffff").get(), -1);
  EXPECT_EQ(rfl::Hex<int64_t>("8000000000000000").get(),
            std::numeric_limits<int64_t>::min());
  EXPECT_EQ(rfl::Oct<int>("37777777777").get(), -1);

  // #303 regression: explicit leading '+' on signed types must saturate to
  // max() instead of wrapping to negative values.
  EXPECT_EQ(rfl::Hex<int>("+80000000").get(), std::numeric_limits<int>::max());
  EXPECT_EQ(rfl::Hex<int>("+ffffffff").get(), std::numeric_limits<int>::max());
  EXPECT_EQ(rfl::Hex<int8_t>("+80").get(), std::numeric_limits<int8_t>::max());
  EXPECT_EQ(rfl::Hex<int64_t>("+8000000000000000").get(),
            std::numeric_limits<int64_t>::max());
  EXPECT_EQ(rfl::Oct<int>("+20000000000").get(),
            std::numeric_limits<int>::max());
  EXPECT_EQ(rfl::Oct<int>("+37777777777").get(),
            std::numeric_limits<int>::max());
  EXPECT_EQ(rfl::Oct<int8_t>("+200").get(), std::numeric_limits<int8_t>::max());
  EXPECT_EQ(rfl::Hex<int>("+7fffffff").get(), std::numeric_limits<int>::max());
  EXPECT_EQ(rfl::Hex<int>("+1a").get(), 0x1a);
  EXPECT_EQ(rfl::Oct<int>("+77").get(), 077);

  // Bool parsing must not shift high non-zero digits off a 32-bit accumulator.
  // (Pass std::string explicitly because const char* converts directly to bool.)
  EXPECT_TRUE(rfl::Hex<bool>(std::string("100000000")).get());
  EXPECT_TRUE(rfl::Hex<bool>(std::string("0x10000000000000000")).get());
  EXPECT_FALSE(rfl::Hex<bool>(std::string("000000000")).get());
  EXPECT_TRUE(rfl::Oct<bool>(std::string("40000000000")).get());
  EXPECT_FALSE(rfl::Oct<bool>(std::string("00000000000")).get());
}

}  // namespace test_w2_t6_headers
