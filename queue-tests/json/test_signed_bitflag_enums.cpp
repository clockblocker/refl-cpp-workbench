// Suggested target path: queue-tests/generic/test_signed_bitflag_enums.cpp
#include <gtest/gtest.h>

#include <cstdint>
#include <limits>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <string>

namespace test_signed_bitflag_enums {

enum class SignedFlags8 : int8_t {
  none = 0,
  low = 1,
  mid = 1 << 3,
  msb = static_cast<int8_t>(1u << 7),  // -128
};

inline SignedFlags8 operator|(SignedFlags8 _a, SignedFlags8 _b) noexcept {
  return static_cast<SignedFlags8>(static_cast<uint8_t>(_a) |
                                   static_cast<uint8_t>(_b));
}

enum class SignedFlags16 : int16_t {
  none = 0,
  low = 1,
  bit8 = 1 << 8,
  msb = static_cast<int16_t>(1u << 15),  // INT16_MIN
};

inline SignedFlags16 operator|(SignedFlags16 _a, SignedFlags16 _b) noexcept {
  return static_cast<SignedFlags16>(static_cast<uint16_t>(_a) |
                                    static_cast<uint16_t>(_b));
}

enum class UnsignedFlags8 : uint8_t {
  none = 0,
  bit0 = 1u << 0,
  msb = 1u << 7,
};

inline UnsignedFlags8 operator|(UnsignedFlags8 _a, UnsignedFlags8 _b) noexcept {
  return static_cast<UnsignedFlags8>(static_cast<uint8_t>(_a) |
                                     static_cast<uint8_t>(_b));
}

enum class UnsignedFlags64 : uint64_t {
  none = 0,
  bit0 = 1ULL << 0,
  bit31 = 1ULL << 31,
  msb = 1ULL << 63,
};

inline UnsignedFlags64 operator|(UnsignedFlags64 _a,
                                 UnsignedFlags64 _b) noexcept {
  return static_cast<UnsignedFlags64>(static_cast<uint64_t>(_a) |
                                      static_cast<uint64_t>(_b));
}

enum class SignedFlags32 : int32_t {
  none = 0,
  read_flag = 1 << 0,
  write_flag = 1 << 1,
  exec_flag = 1 << 2,
  sign_bit = static_cast<int32_t>(1u << 31),  // INT32_MIN
};

inline SignedFlags32 operator|(SignedFlags32 _a, SignedFlags32 _b) noexcept {
  return static_cast<SignedFlags32>(static_cast<uint32_t>(_a) |
                                    static_cast<uint32_t>(_b));
}

enum class SignedFlags64 : int64_t {
  none = 0,
  bit0 = 1LL << 0,
  bit40 = 1LL << 40,
  msb = static_cast<int64_t>(1ULL << 63),  // INT64_MIN
};

inline SignedFlags64 operator|(SignedFlags64 _a, SignedFlags64 _b) noexcept {
  return static_cast<SignedFlags64>(static_cast<uint64_t>(_a) |
                                    static_cast<uint64_t>(_b));
}

struct SignedFlagHolder {
  SignedFlags32 f32;
  SignedFlags64 f64;
};

TEST(generic, test_signed_bitflag_msb_terminates_without_ub) {
  // INT8_MIN
  EXPECT_EQ(rfl::enum_to_string(SignedFlags8::none), "none");
  EXPECT_EQ(rfl::enum_to_string(SignedFlags8::msb), "msb");
  EXPECT_EQ(rfl::enum_to_string(SignedFlags8::low | SignedFlags8::msb),
            "low|msb");
  const auto p8 = rfl::string_to_enum<SignedFlags8, true>("low|msb");
  ASSERT_TRUE(p8.has_value()) << p8.error().what();
  EXPECT_EQ(*p8, SignedFlags8::low | SignedFlags8::msb);

  // INT16_MIN
  EXPECT_EQ(rfl::enum_to_string(SignedFlags16::none), "none");
  EXPECT_EQ(rfl::enum_to_string(SignedFlags16::msb), "msb");
  EXPECT_EQ(rfl::enum_to_string(SignedFlags16::low | SignedFlags16::bit8 |
                                SignedFlags16::msb),
            "low|bit8|msb");
  const auto p16 = rfl::string_to_enum<SignedFlags16, true>("low|bit8|msb");
  ASSERT_TRUE(p16.has_value()) << p16.error().what();
  EXPECT_EQ(*p16, SignedFlags16::low | SignedFlags16::bit8 | SignedFlags16::msb);
  const auto all16 = rfl::enum_to_string(static_cast<SignedFlags16>(-1));
  const auto p_all16 = rfl::string_to_enum<SignedFlags16>(all16);
  ASSERT_TRUE(p_all16.has_value()) << p_all16.error().what();
  EXPECT_EQ(static_cast<int16_t>(*p_all16), -1);

  // Unsigned 8-bit and 64-bit MSB bitflags
  EXPECT_EQ(rfl::enum_to_string(UnsignedFlags8::bit0 | UnsignedFlags8::msb),
            "bit0|msb");
  const auto pu8 = rfl::string_to_enum<UnsignedFlags8, true>("bit0|msb");
  ASSERT_TRUE(pu8.has_value()) << pu8.error().what();
  EXPECT_EQ(*pu8, UnsignedFlags8::bit0 | UnsignedFlags8::msb);

  EXPECT_EQ(rfl::enum_to_string(UnsignedFlags64::bit0 | UnsignedFlags64::bit31 |
                                UnsignedFlags64::msb),
            "bit0|bit31|msb");
  const auto pu64 =
      rfl::string_to_enum<UnsignedFlags64, true>("bit0|bit31|msb");
  ASSERT_TRUE(pu64.has_value()) << pu64.error().what();
  EXPECT_EQ(*pu64,
            UnsignedFlags64::bit0 | UnsignedFlags64::bit31 | UnsignedFlags64::msb);

  // INT32_MIN + combined + all-bits-set (-1)
  EXPECT_EQ(rfl::enum_to_string(SignedFlags32::sign_bit), "sign_bit");
  EXPECT_EQ(
      rfl::enum_to_string(SignedFlags32::read_flag | SignedFlags32::sign_bit),
      "read_flag|sign_bit");
  const auto p32 =
      rfl::string_to_enum<SignedFlags32, true>("read_flag|sign_bit");
  ASSERT_TRUE(p32.has_value()) << p32.error().what();
  EXPECT_EQ(*p32, SignedFlags32::read_flag | SignedFlags32::sign_bit);

  // All-bits-set (-1): previously looped infinitely and OOMed.
  const auto all_bits = rfl::enum_to_string(static_cast<SignedFlags32>(-1));
  EXPECT_NE(all_bits.find("read_flag|write_flag|exec_flag|"),
            std::string::npos);
  EXPECT_NE(all_bits.find("|sign_bit"), std::string::npos);
  const auto p_all = rfl::string_to_enum<SignedFlags32>(all_bits);
  ASSERT_TRUE(p_all.has_value()) << p_all.error().what();
  EXPECT_EQ(static_cast<int32_t>(*p_all), -1);

  // INT64_MIN
  EXPECT_EQ(rfl::enum_to_string(SignedFlags64::msb), "msb");
  EXPECT_EQ(rfl::enum_to_string(SignedFlags64::bit0 | SignedFlags64::bit40 |
                                SignedFlags64::msb),
            "bit0|bit40|msb");
  const auto p64 = rfl::string_to_enum<SignedFlags64, true>("bit0|bit40|msb");
  ASSERT_TRUE(p64.has_value()) << p64.error().what();
  EXPECT_EQ(*p64,
            SignedFlags64::bit0 | SignedFlags64::bit40 | SignedFlags64::msb);

  // TransformEnumNames + JSON round-trip with negative MSB flags
  const SignedFlagHolder holder{
      .f32 = SignedFlags32::write_flag | SignedFlags32::sign_bit,
      .f64 = SignedFlags64::bit0 | SignedFlags64::msb,
  };
  const auto json_str =
      rfl::json::write<rfl::EnumSnakeCaseToKebabCase>(holder);
  EXPECT_EQ(json_str, R"({"f32":"write-flag|sign-bit","f64":"bit0|msb"})");
  const auto back =
      rfl::json::read<SignedFlagHolder, rfl::EnumSnakeCaseToKebabCase>(
          json_str);
  ASSERT_TRUE(back.has_value()) << back.error().what();
  EXPECT_EQ(back->f32, holder.f32);
  EXPECT_EQ(back->f64, holder.f64);
}

}  // namespace test_signed_bitflag_enums
