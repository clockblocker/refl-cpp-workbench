#include "glaze_bench_fixtures.hpp"
#include "suite_internal.hpp"

#include <rfl.hpp>
#include <rfl/json.hpp>

#include <cmath>
#include <cstdint>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace json_maxxing {
namespace {

namespace gf = glaze_fixtures;

struct InrepoNumbersFixtures {
  std::vector<gf::IntegersItem> ints_vec;
  std::string ints_raw;
  std::string ints_ser;

  std::vector<std::uint64_t> u64_vec;
  std::string u64_raw;
  std::string u64_ser;

  std::vector<float> flt_vec;
  std::string flt_raw;
  std::string flt_ser;
};

InrepoNumbersFixtures g_num;

}  // namespace

void init_inrepo_numbers(const SuitePaths&) {
  // 1. Integers struct array (1,000 items of {int32, uint32, int64, uint64})
  g_num.ints_vec = gf::make_integers_vec(1000);
  g_num.ints_raw = gf::serialize_integers_vec_json(g_num.ints_vec);
  auto ir = rfl::json::read<std::vector<gf::IntegersItem>>(g_num.ints_raw);
  if (!ir || ir->size() != g_num.ints_vec.size() ||
      (*ir)[0].a != g_num.ints_vec[0].a || (*ir)[999].d != g_num.ints_vec[999].d) {
    throw std::runtime_error("glaze_num_integers read verification failed");
  }
  g_num.ints_ser = rfl::json::write(g_num.ints_vec);
  const std::string ints_hash = fnv1a_64_hex(g_num.ints_ser);

  // 2. uint64_t array (10,000 items)
  g_num.u64_vec = gf::make_u64_vec(10000);
  g_num.u64_raw = gf::serialize_u64_vec_json(g_num.u64_vec);
  auto ur = rfl::json::read<std::vector<std::uint64_t>>(g_num.u64_raw);
  if (!ur || *ur != g_num.u64_vec) {
    throw std::runtime_error("glaze_num_u64 read verification failed");
  }
  g_num.u64_ser = rfl::json::write(g_num.u64_vec);
  auto ure = rfl::json::read<std::vector<std::uint64_t>>(g_num.u64_ser);
  if (!ure || *ure != g_num.u64_vec) {
    throw std::runtime_error("glaze_num_u64 write roundtrip failed");
  }
  const std::string u64_hash = fnv1a_64_hex(g_num.u64_ser);

  // 3. float array (10,000 finite floats)
  g_num.flt_vec = gf::make_float_vec(10000);
  g_num.flt_raw = gf::serialize_float_vec_json(g_num.flt_vec);
  auto fr = rfl::json::read<std::vector<float>>(g_num.flt_raw);
  if (!fr || fr->size() != g_num.flt_vec.size()) {
    throw std::runtime_error("glaze_num_float read verification failed");
  }
  for (std::size_t i = 0; i < g_num.flt_vec.size(); ++i) {
    if ((*fr)[i] != g_num.flt_vec[i]) {
      throw std::runtime_error("glaze_num_float roundtrip bit mismatch at idx " + std::to_string(i));
    }
  }
  g_num.flt_ser = rfl::json::write(g_num.flt_vec);
  auto fre = rfl::json::read<std::vector<float>>(g_num.flt_ser);
  if (!fre || fre->size() != g_num.flt_vec.size()) {
    throw std::runtime_error("glaze_num_float write roundtrip failed");
  }
  const std::string flt_hash = fnv1a_64_hex(g_num.flt_ser);

  add_case("glaze_num_integers_read", "inrepo", "numbers", "read",
           static_cast<double>(g_num.ints_raw.size()), ints_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r = rfl::json::read<std::vector<gf::IntegersItem>>(g_num.ints_raw);
               sink += r->size() + (*r).back().d;
             }
             return sink;
           });
  add_case("glaze_num_integers_write", "inrepo", "numbers", "write",
           static_cast<double>(g_num.ints_ser.size()), ints_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               sink += RFL_BENCH_WRITE_LEN(g_num.ints_vec, buf);
             }
             return sink;
           });

  add_case("glaze_num_u64_read", "inrepo", "numbers", "read",
           static_cast<double>(g_num.u64_raw.size()), u64_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r = rfl::json::read<std::vector<std::uint64_t>>(g_num.u64_raw);
               sink += r->size() + (*r).back();
             }
             return sink;
           });
  add_case("glaze_num_u64_write", "inrepo", "numbers", "write",
           static_cast<double>(g_num.u64_ser.size()), u64_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               sink += RFL_BENCH_WRITE_LEN(g_num.u64_vec, buf);
             }
             return sink;
           });

  add_case("glaze_num_float_read", "inrepo", "numbers", "read",
           static_cast<double>(g_num.flt_raw.size()), flt_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r = rfl::json::read<std::vector<float>>(g_num.flt_raw);
               sink += r->size() + static_cast<uint64_t>((*r)[0] != 0.0f);
             }
             return sink;
           });
  add_case("glaze_num_float_write", "inrepo", "numbers", "write",
           static_cast<double>(g_num.flt_ser.size()), flt_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               sink += RFL_BENCH_WRITE_LEN(g_num.flt_vec, buf);
             }
             return sink;
           });
}

}  // namespace json_maxxing
