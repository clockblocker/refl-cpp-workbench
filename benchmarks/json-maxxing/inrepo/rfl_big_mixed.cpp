#include "glaze_bench_fixtures.hpp"
#include "suite_internal.hpp"

#include <rfl.hpp>
#include <rfl/json.hpp>

#include <cstdint>
#include <stdexcept>
#include <string>
#include <utility>

namespace json_maxxing {
namespace {

namespace gf = glaze_fixtures;

struct InrepoBigMixedFixtures {
  gf::BigMixedObj obj;
  std::string raw;
  std::string ser;
};

InrepoBigMixedFixtures g_big;

}  // namespace

void init_inrepo_big_mixed(const SuitePaths&) {
  g_big.obj = gf::make_big_mixed_obj();
  g_big.raw = gf::serialize_big_mixed_json(g_big.obj);
  const std::size_t expected_items = gf::count_big_mixed_items(g_big.obj);

  auto r = rfl::json::read<gf::BigMixedObj>(g_big.raw);
  if (!r || gf::count_big_mixed_items(*r) != expected_items ||
      r->a.size() != g_big.obj.a.size() || r->z.size() != g_big.obj.z.size() ||
      (!g_big.obj.a.empty() && r->a[0].testStrings != g_big.obj.a[0].testStrings) ||
      (!g_big.obj.a.empty() && r->a[0].testUints != g_big.obj.a[0].testUints) ||
      (!g_big.obj.a.empty() && r->a[0].testInts != g_big.obj.a[0].testInts) ||
      (!g_big.obj.a.empty() && r->a[0].testBools != g_big.obj.a[0].testBools)) {
    throw std::runtime_error("glaze_big_mixed read verification failed");
  }
  g_big.ser = rfl::json::write(g_big.obj);
  auto re = rfl::json::read<gf::BigMixedObj>(g_big.ser);
  if (!re || gf::count_big_mixed_items(*re) != expected_items) {
    throw std::runtime_error("glaze_big_mixed write roundtrip failed");
  }
  const std::string h = fnv1a_64_hex(g_big.ser);

  add_case("glaze_big_mixed_read", "inrepo", "big_mixed", "read",
           static_cast<double>(g_big.raw.size()), h,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto res = rfl::json::read<gf::BigMixedObj>(g_big.raw);
               sink += res->a.size() + res->z.size();
             }
             return sink;
           });
  add_case("glaze_big_mixed_write", "inrepo", "big_mixed", "write",
           static_cast<double>(g_big.ser.size()), h,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               sink += RFL_BENCH_WRITE_LEN(g_big.obj, buf);
             }
             return sink;
           });
}

}  // namespace json_maxxing
