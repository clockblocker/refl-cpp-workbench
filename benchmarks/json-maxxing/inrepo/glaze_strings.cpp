#include "glaze_bench_fixtures.hpp"
#include "glaze_common.hpp"

#include <cstdint>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace json_maxxing::glaze_bench {
namespace {

namespace gf = glaze_fixtures;

struct InrepoStringsFixtures {
  std::vector<std::string> esc_vec;
  std::string esc_raw;
  std::string esc_ser;

  std::vector<std::string> basic_vec;
  std::string basic_raw;
  std::string basic_ser;
};

InrepoStringsFixtures g_str;

}  // namespace

void init_glaze_inrepo_strings(const SuitePaths&) {
  // 1. Heavily escaped strings (10,000 strings of 0..512 chars, json_perf_strings.cpp)
  g_str.esc_vec = gf::make_strings_vec(10000, gf::kEscapedCharset, 5489U);
  g_str.esc_raw = gf::serialize_string_vec_json(g_str.esc_vec);
  auto esc_r = read_checked<kReadOpts, std::vector<std::string>>(g_str.esc_raw, "glaze_strings_escaped");
  if (esc_r != g_str.esc_vec) {
    throw std::runtime_error("glaze_strings_escaped read verification failed");
  }
  g_str.esc_ser = write_checked<kWriteOpts>(g_str.esc_vec, "glaze_strings_escaped");
  auto esc_re = read_checked<kReadOpts, std::vector<std::string>>(g_str.esc_ser, "glaze_strings_escaped_re");
  if (esc_re != g_str.esc_vec) {
    throw std::runtime_error("glaze_strings_escaped write roundtrip failed");
  }
  const std::string esc_hash = fnv1a_64_hex(g_str.esc_ser);

  // 2. Plain ASCII unescaped strings (10,000 strings of 0..512 chars, json_perf_strings.cpp)
  g_str.basic_vec = gf::make_strings_vec(10000, gf::kBasicCharset, 12345U);
  g_str.basic_raw = gf::serialize_string_vec_json(g_str.basic_vec);
  auto basic_r = read_checked<kReadOpts, std::vector<std::string>>(g_str.basic_raw, "glaze_strings_basic");
  if (basic_r != g_str.basic_vec) {
    throw std::runtime_error("glaze_strings_basic read verification failed");
  }
  g_str.basic_ser = write_checked<kWriteOpts>(g_str.basic_vec, "glaze_strings_basic");
  auto basic_re = read_checked<kReadOpts, std::vector<std::string>>(g_str.basic_ser, "glaze_strings_basic_re");
  if (basic_re != g_str.basic_vec) {
    throw std::runtime_error("glaze_strings_basic write roundtrip failed");
  }
  const std::string basic_hash = fnv1a_64_hex(g_str.basic_ser);

  add_case("glaze_strings_escaped_read", "inrepo", "strings", "read",
           static_cast<double>(g_str.esc_raw.size()), esc_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               std::vector<std::string> vec;
               auto ec = glz::read<kReadOpts>(vec, g_str.esc_raw);
               if (ec) [[unlikely]] return 0;
               sink += vec.size() + vec[0].size();
             }
             return sink;
           });
  add_case("glaze_strings_escaped_write", "inrepo", "strings", "write",
           static_cast<double>(g_str.esc_ser.size()), esc_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               const std::size_t n = bench_glz_write_len(g_str.esc_vec, buf);
               if (n == 0) [[unlikely]] return 0;
               sink += n;
             }
             return sink;
           });

  add_case("glaze_strings_basic_read", "inrepo", "strings", "read",
           static_cast<double>(g_str.basic_raw.size()), basic_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               std::vector<std::string> vec;
               auto ec = glz::read<kReadOpts>(vec, g_str.basic_raw);
               if (ec) [[unlikely]] return 0;
               sink += vec.size() + vec[0].size();
             }
             return sink;
           });
  add_case("glaze_strings_basic_write", "inrepo", "strings", "write",
           static_cast<double>(g_str.basic_ser.size()), basic_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               const std::size_t n = bench_glz_write_len(g_str.basic_vec, buf);
               if (n == 0) [[unlikely]] return 0;
               sink += n;
             }
             return sink;
           });
}

}  // namespace json_maxxing::glaze_bench
