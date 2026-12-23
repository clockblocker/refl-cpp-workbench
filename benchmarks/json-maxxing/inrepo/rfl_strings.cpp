#include "glaze_bench_fixtures.hpp"
#include "suite_internal.hpp"

#include <rfl.hpp>
#include <rfl/json.hpp>

#include <cstdint>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace json_maxxing {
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

void init_inrepo_strings(const SuitePaths&) {
  // 1. Heavily escaped strings (10,000 strings of 0..512 chars, json_perf_strings.cpp)
  g_str.esc_vec = gf::make_strings_vec(10000, gf::kEscapedCharset, 5489U);
  g_str.esc_raw = gf::serialize_string_vec_json(g_str.esc_vec);
  auto esc_r = rfl::json::read<std::vector<std::string>>(g_str.esc_raw);
  if (!esc_r || *esc_r != g_str.esc_vec) {
    throw std::runtime_error("glaze_strings_escaped read verification failed");
  }
  g_str.esc_ser = rfl::json::write(g_str.esc_vec);
  auto esc_re = rfl::json::read<std::vector<std::string>>(g_str.esc_ser);
  if (!esc_re || *esc_re != g_str.esc_vec) {
    throw std::runtime_error("glaze_strings_escaped write roundtrip failed");
  }
  const std::string esc_hash = fnv1a_64_hex(g_str.esc_ser);

  // 2. Plain ASCII unescaped strings (10,000 strings of 0..512 chars, json_perf_strings.cpp)
  g_str.basic_vec = gf::make_strings_vec(10000, gf::kBasicCharset, 12345U);
  g_str.basic_raw = gf::serialize_string_vec_json(g_str.basic_vec);
  auto basic_r = rfl::json::read<std::vector<std::string>>(g_str.basic_raw);
  if (!basic_r || *basic_r != g_str.basic_vec) {
    throw std::runtime_error("glaze_strings_basic read verification failed");
  }
  g_str.basic_ser = rfl::json::write(g_str.basic_vec);
  auto basic_re = rfl::json::read<std::vector<std::string>>(g_str.basic_ser);
  if (!basic_re || *basic_re != g_str.basic_vec) {
    throw std::runtime_error("glaze_strings_basic write roundtrip failed");
  }
  const std::string basic_hash = fnv1a_64_hex(g_str.basic_ser);

  add_case("glaze_strings_escaped_read", "inrepo", "strings", "read",
           static_cast<double>(g_str.esc_raw.size()), esc_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r = rfl::json::read<std::vector<std::string>>(g_str.esc_raw);
               sink += r->size() + (*r)[0].size();
             }
             return sink;
           });
  add_case("glaze_strings_escaped_write", "inrepo", "strings", "write",
           static_cast<double>(g_str.esc_ser.size()), esc_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               sink += RFL_BENCH_WRITE_LEN(g_str.esc_vec, buf);
             }
             return sink;
           });

  add_case("glaze_strings_basic_read", "inrepo", "strings", "read",
           static_cast<double>(g_str.basic_raw.size()), basic_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r = rfl::json::read<std::vector<std::string>>(g_str.basic_raw);
               sink += r->size() + (*r)[0].size();
             }
             return sink;
           });
  add_case("glaze_strings_basic_write", "inrepo", "strings", "write",
           static_cast<double>(g_str.basic_ser.size()), basic_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               sink += RFL_BENCH_WRITE_LEN(g_str.basic_vec, buf);
             }
             return sink;
           });
}

}  // namespace json_maxxing
