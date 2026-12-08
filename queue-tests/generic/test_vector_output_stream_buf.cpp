#include <gtest/gtest.h>

#include <rfl/internal/VectorOutputStreamBuf.hpp>
#include <ostream>
#include <string>
#include <utility>

namespace test_vector_output_stream_buf {

TEST(single_buffer_pr7c, vector_output_stream_buf_edge_cases) {
  {
    rfl::internal::VectorOutputStreamBuf buf(0);
    const auto out = std::move(buf).take();
    EXPECT_TRUE(out.empty());
  }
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

}  // namespace test_vector_output_stream_buf
