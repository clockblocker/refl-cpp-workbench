#include <gtest/gtest.h>

#include <cstdint>
#include <map>
#include <optional>
#include <random>
#include <rfl.hpp>
#include <rfl/capnproto.hpp>
#include <sstream>
#include <string>
#include <variant>
#include <vector>

namespace test_capnproto_error_safety {

struct SampleRecord {
  int32_t id;
  std::string name;
  std::vector<int32_t> values;
  std::map<std::string, std::string> labels;
  std::optional<std::string> note;
  std::variant<int32_t, std::string> choice;

  bool operator==(const SampleRecord&) const = default;
};

TEST(capnproto_error_safety, empty_buffer_returns_error) {
  const std::vector<char> empty;
  const auto schema = rfl::capnproto::to_schema<SampleRecord>();

  const auto r1 = rfl::capnproto::read<SampleRecord>(empty);
  ASSERT_FALSE(r1.has_value());
  EXPECT_FALSE(r1.error().what().empty());

  const auto r2 = rfl::capnproto::read<SampleRecord>(empty, schema);
  ASSERT_FALSE(r2.has_value());
  EXPECT_FALSE(r2.error().what().empty());

  const auto r3 = rfl::capnproto::read<SampleRecord>(empty.data(), empty.size());
  ASSERT_FALSE(r3.has_value());
  EXPECT_FALSE(r3.error().what().empty());

  const auto r4 =
      rfl::capnproto::read<SampleRecord>(empty.data(), empty.size(), schema);
  ASSERT_FALSE(r4.has_value());
  EXPECT_FALSE(r4.error().what().empty());

  std::istringstream empty_stream;
  const auto r5 = rfl::capnproto::read<SampleRecord>(empty_stream);
  ASSERT_FALSE(r5.has_value());
  EXPECT_FALSE(r5.error().what().empty());

  std::istringstream empty_stream2;
  const auto r6 = rfl::capnproto::read<SampleRecord>(empty_stream2, schema);
  ASSERT_FALSE(r6.has_value());
  EXPECT_FALSE(r6.error().what().empty());

  const auto r_null = rfl::capnproto::read<SampleRecord>(
      static_cast<const char*>(nullptr), 8, schema);
  ASSERT_FALSE(r_null.has_value());
  EXPECT_FALSE(r_null.error().what().empty());
}

TEST(capnproto_error_safety, truncated_packed_buffer_returns_error) {
  const SampleRecord input{
      .id = 42,
      .name = "hello-world-payload",
      .values = {1, 2, 3, 4, 5, 6, 7, 8},
      .labels = {{"k1", "v1"}, {"k2", "v2"}},
      .note = std::string("present"),
      .choice = std::string("variant-text"),
  };
  const auto valid = rfl::capnproto::write(input);
  ASSERT_GT(valid.size(), 16u);
  const auto schema = rfl::capnproto::to_schema<SampleRecord>();

  for (const size_t cut : {size_t{1}, size_t{2}, size_t{3}, size_t{7},
                           valid.size() / 2, valid.size() - 1}) {
    const std::vector<char> truncated(valid.begin(), valid.begin() + cut);

    const auto r1 = rfl::capnproto::read<SampleRecord>(truncated);
    ASSERT_FALSE(r1.has_value()) << "cut=" << cut;
    EXPECT_FALSE(r1.error().what().empty());

    const auto r2 = rfl::capnproto::read<SampleRecord>(truncated, schema);
    ASSERT_FALSE(r2.has_value()) << "cut=" << cut;
    EXPECT_FALSE(r2.error().what().empty());

    std::istringstream ss(std::string(truncated.data(), truncated.size()));
    const auto r3 = rfl::capnproto::read<SampleRecord>(ss);
    ASSERT_FALSE(r3.has_value()) << "cut=" << cut;
    EXPECT_FALSE(r3.error().what().empty());
  }
}

TEST(capnproto_error_safety, corrupt_and_random_bytes_return_error) {
  const auto schema = rfl::capnproto::to_schema<SampleRecord>();

  // All 0xff bytes (invalid packed stream / huge segment counts)
  {
    const std::vector<char> all_ff(64, static_cast<char>(0xff));
    const auto r1 = rfl::capnproto::read<SampleRecord>(all_ff);
    ASSERT_FALSE(r1.has_value());
    EXPECT_FALSE(r1.error().what().empty());

    const auto r2 = rfl::capnproto::read<SampleRecord>(all_ff, schema);
    ASSERT_FALSE(r2.has_value());
    EXPECT_FALSE(r2.error().what().empty());
  }

  // Deterministic pseudo-random corrupt payloads of varying lengths
  std::mt19937 rng(0xbadc0de1u);
  for (const size_t len : {size_t{4}, size_t{16}, size_t{64}, size_t{256}}) {
    std::vector<char> junk(len);
    for (size_t i = 0; i < len; ++i) {
      junk[i] = static_cast<char>(rng() & 0xffu);
    }
    // Must never throw or terminate; may only succeed if bytes happen to
    // decode validly, otherwise returns rfl::Error.
    const auto res = rfl::capnproto::read<SampleRecord>(junk, schema);
    if (!res.has_value()) {
      EXPECT_FALSE(res.error().what().empty());
    }
  }

  // Corrupt bytes inside a valid message payload (bit-flip pointer words)
  {
    const SampleRecord input{
        .id = 7,
        .name = "payload-to-corrupt",
        .values = {10, 20, 30},
        .labels = {{"alpha", "beta"}},
        .note = std::string("note"),
        .choice = std::string("alt"),
    };
    auto bytes = rfl::capnproto::write(input);
    ASSERT_GT(bytes.size(), 8u);
    // Corrupt segment count / pointer header bytes
    bytes[0] = static_cast<char>(0xfe);
    bytes[1] = static_cast<char>(0x7f);
    bytes[2] = static_cast<char>(0x7f);
    const auto res = rfl::capnproto::read<SampleRecord>(bytes);
    ASSERT_FALSE(res.has_value());
    EXPECT_FALSE(res.error().what().empty());
  }
}

TEST(capnproto_error_safety, const_type_and_const_schema_compile_and_round_trip) {
  const SampleRecord input{
      .id = 123,
      .name = "const-check",
      .values = {-1, 0, 1},
      .labels = {{"env", "test"}},
      .note = std::string("ok"),
      .choice = 99,
  };
  const auto bytes = rfl::capnproto::write(input);
  const auto schema = rfl::capnproto::to_schema<SampleRecord>();
  const auto const_schema = rfl::capnproto::to_schema<const SampleRecord>();

  // read<const S>(bytes)
  {
    const auto res = rfl::capnproto::read<const SampleRecord>(bytes);
    ASSERT_TRUE(res.has_value()) << res.error().what();
    EXPECT_EQ(*res, input);
  }

  // read<const S>(bytes, to_schema<const S>())
  {
    const auto res =
        rfl::capnproto::read<const SampleRecord>(bytes, const_schema);
    ASSERT_TRUE(res.has_value()) << res.error().what();
    EXPECT_EQ(*res, input);
  }

  // read<const S>(bytes, to_schema<S>())
  {
    const auto res = rfl::capnproto::read<const SampleRecord>(bytes, schema);
    ASSERT_TRUE(res.has_value()) << res.error().what();
    EXPECT_EQ(*res, input);
  }

  // read<S>(bytes, to_schema<const S>())
  {
    const auto res = rfl::capnproto::read<SampleRecord>(bytes, const_schema);
    ASSERT_TRUE(res.has_value()) << res.error().what();
    EXPECT_EQ(*res, input);
  }

  // read<const S>(stream, to_schema<const S>())
  {
    std::istringstream ss(std::string(bytes.data(), bytes.size()));
    const auto res = rfl::capnproto::read<const SampleRecord>(ss, const_schema);
    ASSERT_TRUE(res.has_value()) << res.error().what();
    EXPECT_EQ(*res, input);
  }
}

}  // namespace test_capnproto_error_safety
