#include <gtest/gtest.h>

#include <rfl.hpp>
#include <rfl/flexbuf.hpp>
#include <rfl/internal/VectorOutputStreamBuf.hpp>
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

TEST(single_buffer_pr7c_fb, vector_output_stream_buf_edge_cases) {
  // Empty write
  {
    rfl::internal::VectorOutputStreamBuf buf(0);
    const auto out = std::move(buf).take();
    EXPECT_TRUE(out.empty());
  }
  // Single-byte overflow writes across multiple growths
  {
    rfl::internal::VectorOutputStreamBuf buf(4);
    std::ostream os(&buf);
    for (int i = 0; i < 1000; ++i) {
      os.put(static_cast<char>('a' + (i % 26)));
    }
    const auto out = std::move(buf).take();
    ASSERT_EQ(out.size(), 1000u);
    for (int i = 0; i < 1000; ++i) {
      EXPECT_EQ(out[static_cast<size_t>(i)], static_cast<char>('a' + (i % 26)));
    }
  }
  // Large xsputn write larger than initial buffer
  {
    rfl::internal::VectorOutputStreamBuf buf(8);
    std::ostream os(&buf);
    const std::string chunk(10000, 'Z');
    os.write(chunk.data(), static_cast<std::streamsize>(chunk.size()));
    const auto out = std::move(buf).take();
    ASSERT_EQ(out.size(), chunk.size());
    EXPECT_EQ(std::string(out.begin(), out.end()), chunk);
  }
}

TEST(single_buffer_pr7c, flexbuf_vector_and_stream_identical) {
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
