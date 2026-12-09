#include <gtest/gtest.h>

#include <rfl.hpp>
#include <rfl/flexbuf.hpp>
#include <sstream>
#include <string>
#include <vector>

namespace test_single_buffer_writes {

struct Item {
  int id;
  std::string name;
  double value;
  std::vector<int> scores;
};

struct Payload {
  std::string title;
  std::vector<Item> items;
};

Payload make_payload(const size_t n) {
  Payload p;
  p.title = "single-buffer-test";
  p.items.reserve(n);
  for (size_t i = 0; i < n; ++i) {
    p.items.push_back(Item{
        static_cast<int>(i),
        "item_name_" + std::to_string(i),
        static_cast<double>(i) * 1.25,
        {static_cast<int>(i), static_cast<int>(i + 1), static_cast<int>(i + 2)},
    });
  }
  return p;
}

TEST(flexbuffers, flexbuf_vector_and_stream_identical) {
  const auto payload = make_payload(128);
  const auto bytes = rfl::flexbuf::write(payload);
  const auto u8_buf = rfl::flexbuf::to_buffer(payload);
  std::ostringstream oss;
  rfl::flexbuf::write(payload, oss);
  const auto streamed = oss.str();

  ASSERT_EQ(bytes.size(), u8_buf.size());
  ASSERT_EQ(bytes.size(), streamed.size());
  EXPECT_EQ(std::memcmp(bytes.data(), u8_buf.data(), bytes.size()), 0);
  EXPECT_EQ(std::memcmp(bytes.data(), streamed.data(), bytes.size()), 0);

  const auto decoded = rfl::flexbuf::read<Payload>(bytes);
  ASSERT_TRUE(decoded.has_value()) << decoded.error().what();
  EXPECT_EQ(decoded->title, payload.title);
  ASSERT_EQ(decoded->items.size(), payload.items.size());
  EXPECT_EQ(decoded->items.back().name, payload.items.back().name);
}

}  // namespace test_single_buffer_writes
