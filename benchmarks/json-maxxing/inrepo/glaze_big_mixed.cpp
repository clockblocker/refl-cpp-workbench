#include "glaze_bench_fixtures.hpp"
#include "glaze_common.hpp"

#include <cstdint>
#include <stdexcept>
#include <string>
#include <utility>

namespace json_maxxing::glaze_bench {
namespace {

namespace gf = glaze_fixtures;

struct InrepoBigMixedFixtures {
  gf::BigMixedObj obj;
  std::string raw;
  std::string ser;
};

InrepoBigMixedFixtures g_big;

}  // namespace

void init_glaze_inrepo_big_mixed(const SuitePaths&) {
  g_big.obj = gf::make_big_mixed_obj();
  g_big.raw = gf::serialize_big_mixed_json(g_big.obj);
  const std::size_t expected_items = gf::count_big_mixed_items(g_big.obj);

  auto r = read_checked<kReadOpts, gf::BigMixedObj>(g_big.raw, "glaze_big_mixed");
  if (gf::count_big_mixed_items(r) != expected_items ||
      r.a.size() != g_big.obj.a.size() || r.z.size() != g_big.obj.z.size() ||
      (!g_big.obj.a.empty() && r.a[0].testStrings != g_big.obj.a[0].testStrings) ||
      (!g_big.obj.a.empty() && r.a[0].testUints != g_big.obj.a[0].testUints) ||
      (!g_big.obj.a.empty() && r.a[0].testInts != g_big.obj.a[0].testInts) ||
      (!g_big.obj.a.empty() && r.a[0].testBools != g_big.obj.a[0].testBools)) {
    throw std::runtime_error("glaze_big_mixed read verification failed");
  }
  g_big.ser = write_checked<kWriteOpts>(g_big.obj, "glaze_big_mixed");
  auto re = read_checked<kReadOpts, gf::BigMixedObj>(g_big.ser, "glaze_big_mixed_re");
  if (gf::count_big_mixed_items(re) != expected_items) {
    throw std::runtime_error("glaze_big_mixed write roundtrip failed");
  }
  const std::string h = fnv1a_64_hex(g_big.ser);

  add_case("glaze_big_mixed_read", "inrepo", "big_mixed", "read",
           static_cast<double>(g_big.raw.size()), h,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               gf::BigMixedObj obj{};
               auto ec = glz::read<kReadOpts>(obj, g_big.raw);
               if (ec) [[unlikely]] return 0;
               sink += obj.a.size() + obj.z.size();
             }
             return sink;
           });
  add_case("glaze_big_mixed_write", "inrepo", "big_mixed", "write",
           static_cast<double>(g_big.ser.size()), h,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               const std::size_t n = bench_glz_write_len(g_big.obj, buf);
               if (n == 0) [[unlikely]] return 0;
               sink += n;
             }
             return sink;
           });
}

}  // namespace json_maxxing::glaze_bench
