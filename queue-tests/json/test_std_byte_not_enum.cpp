#include <gtest/gtest.h>

#include <cstddef>
#include <cstdint>
#include <rfl.hpp>
#include <rfl/internal/enums/is_flag_enum.hpp>
#include <rfl/internal/enums/is_scoped_enum.hpp>
#include <rfl/json.hpp>
#include <vector>

namespace rfl {
template <>
struct Reflector<std::byte> {
  using ReflType = std::uint8_t;
  static std::byte to(const ReflType& _v) noexcept {
    return static_cast<std::byte>(_v);
  }
  static ReflType from(const std::byte& _v) noexcept {
    return std::to_integer<ReflType>(_v);
  }
};
}  // namespace rfl

namespace test_std_byte_not_enum {

enum class RegularScoped { First, Second };

enum class BitFlags : unsigned {
  None = 0,
  Read = 1,
  Write = 2,
};

constexpr BitFlags operator|(const BitFlags _a, const BitFlags _b) noexcept {
  return static_cast<BitFlags>(static_cast<unsigned>(_a) |
                               static_cast<unsigned>(_b));
}

struct WithCustomByte {
  std::byte tag;
  rfl::Bytestring payload;
  std::vector<rfl::Bytestring> chunks;
};

static_assert(!rfl::internal::enums::is_non_byte_enum<std::byte>);
static_assert(!rfl::internal::enums::is_non_byte_enum<const std::byte>);
static_assert(!rfl::internal::enums::is_scoped_enum<std::byte>);
static_assert(!rfl::internal::enums::is_flag_enum<std::byte>);
static_assert(!enchantum::is_bitflag<std::byte>);
static_assert(rfl::internal::enums::is_non_byte_enum<RegularScoped>);
static_assert(rfl::internal::enums::is_scoped_enum<RegularScoped>);
static_assert(rfl::internal::enums::is_flag_enum<BitFlags>);

TEST(json, test_std_byte_reflector_and_bytestring_unaffected) {
  const WithCustomByte input{
      .tag = std::byte{42},
      .payload = rfl::Bytestring{std::byte{1}, std::byte{2}, std::byte{255}},
      .chunks = {rfl::Bytestring{}, rfl::Bytestring{std::byte{0}, std::byte{9}}},
  };
  const auto serialized = rfl::json::write(input);
  const auto parsed = rfl::json::read<WithCustomByte>(serialized);
  ASSERT_TRUE(parsed.has_value()) << parsed.error().what();
  EXPECT_EQ(parsed->tag, input.tag);
  EXPECT_EQ(parsed->payload, input.payload);
  EXPECT_EQ(parsed->chunks, input.chunks);

  const auto schema = rfl::json::to_schema<WithCustomByte>();
  EXPECT_FALSE(schema.empty());
}

}  // namespace test_std_byte_not_enum
