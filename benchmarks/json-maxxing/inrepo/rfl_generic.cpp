#include "glaze_bench_fixtures.hpp"
#include "suite_internal.hpp"

#include <rfl.hpp>
#include <rfl/Generic.hpp>
#include <rfl/json.hpp>

#include <cstdint>
#include <stdexcept>
#include <string>
#include <utility>
#include <variant>

namespace json_maxxing {
namespace {

namespace gf = glaze_fixtures;

struct InrepoGenericFixtures {
  std::string small_raw;
  rfl::Generic small_obj;
  rfl::Generic::Object small_map;
  std::string small_ser;

  std::string med_raw;
  rfl::Generic med_obj;
  std::string med_ser;

  std::string large_raw;
  rfl::Generic large_obj;
  std::string large_ser;
};

InrepoGenericFixtures g_gen;

inline void mix_fnv(uint64_t& h, uint64_t v) noexcept {
  h ^= v;
  h *= 1099511628211ULL;
}

inline uint64_t run_small_lookup_once() {
  const auto& m = g_gen.small_map;
  uint64_t h = 14695981039346656037ULL;
  mix_fnv(h, static_cast<uint64_t>(std::get<int64_t>(m.at("id").get())));
  mix_fnv(h, static_cast<uint64_t>(std::get<int64_t>(m.at("age").get())));
  mix_fnv(h, static_cast<uint64_t>(std::get<double>(m.at("score").get()) * 10.0));
  mix_fnv(h, static_cast<uint64_t>(std::get<bool>(m.at("active").get()) ? 1 : 0));
  mix_fnv(h, static_cast<uint64_t>(std::get<bool>(m.at("verified").get()) ? 1 : 0));
  mix_fnv(h, static_cast<uint64_t>(std::get<std::string>(m.at("name").get()).size()));
  mix_fnv(h, static_cast<uint64_t>(std::get<std::string>(m.at("email").get()).size()));
  mix_fnv(h, static_cast<uint64_t>(std::get<std::string>(m.at("role").get()).size()));
  return h;
}

}  // namespace

void init_inrepo_generic(const SuitePaths&) {
  g_gen.small_raw.assign(gf::kGenericSmallJson);
  g_gen.med_raw.assign(gf::kGenericMediumJson);
  g_gen.large_raw = gf::make_generic_large_json(100);

  auto sr = rfl::json::read<rfl::Generic>(g_gen.small_raw);
  if (!sr) throw std::runtime_error("glaze_generic_small read failed: " + sr.error().what());
  g_gen.small_obj = std::move(*sr);
  g_gen.small_map = std::get<rfl::Generic::Object>(g_gen.small_obj.get());
  if (g_gen.small_map.size() != 8) {
    throw std::runtime_error("glaze_generic_small expected 8 keys");
  }
  g_gen.small_ser = rfl::json::write(g_gen.small_obj);
  const std::string small_hash = fnv1a_64_hex(g_gen.small_ser);

  const uint64_t lk_val = run_small_lookup_once();
  const std::string lk_hash = fnv1a_64_hex(std::to_string(lk_val));

  auto mr = rfl::json::read<rfl::Generic>(g_gen.med_raw);
  if (!mr) throw std::runtime_error("glaze_generic_medium read failed: " + mr.error().what());
  g_gen.med_obj = std::move(*mr);
  if (std::get<rfl::Generic::Object>(g_gen.med_obj.get()).size() != 5) {
    throw std::runtime_error("glaze_generic_medium expected 5 top-level keys");
  }
  g_gen.med_ser = rfl::json::write(g_gen.med_obj);
  const std::string med_hash = fnv1a_64_hex(g_gen.med_ser);

  auto lr = rfl::json::read<rfl::Generic>(g_gen.large_raw);
  if (!lr) throw std::runtime_error("glaze_generic_large read failed: " + lr.error().what());
  g_gen.large_obj = std::move(*lr);
  const auto& lobj = std::get<rfl::Generic::Object>(g_gen.large_obj.get());
  if (std::get<rfl::Generic::Array>(lobj.at("users").get()).size() != 100) {
    throw std::runtime_error("glaze_generic_large expected 100 users");
  }
  g_gen.large_ser = rfl::json::write(g_gen.large_obj);
  const std::string large_hash = fnv1a_64_hex(g_gen.large_ser);

  add_case("glaze_generic_small_read", "inrepo", "generic", "read",
           static_cast<double>(g_gen.small_raw.size()), small_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r = rfl::json::read<rfl::Generic>(g_gen.small_raw);
               sink += std::get<rfl::Generic::Object>(r->get()).size();
             }
             return sink;
           });
  add_case("glaze_generic_small_write", "inrepo", "generic", "write",
           static_cast<double>(g_gen.small_ser.size()), small_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               sink += RFL_BENCH_WRITE_LEN(g_gen.small_obj, buf);
             }
             return sink;
           });
  add_case("glaze_generic_small_lookup", "inrepo", "generic", "read",
           static_cast<double>(g_gen.small_raw.size()), lk_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               sink ^= run_small_lookup_once();
             }
             return sink;
           });

  add_case("glaze_generic_medium_read", "inrepo", "generic", "read",
           static_cast<double>(g_gen.med_raw.size()), med_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r = rfl::json::read<rfl::Generic>(g_gen.med_raw);
               sink += std::get<rfl::Generic::Object>(r->get()).size();
             }
             return sink;
           });
  add_case("glaze_generic_medium_write", "inrepo", "generic", "write",
           static_cast<double>(g_gen.med_ser.size()), med_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               sink += RFL_BENCH_WRITE_LEN(g_gen.med_obj, buf);
             }
             return sink;
           });

  add_case("glaze_generic_large_read", "inrepo", "generic", "read",
           static_cast<double>(g_gen.large_raw.size()), large_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r = rfl::json::read<rfl::Generic>(g_gen.large_raw);
               sink += std::get<rfl::Generic::Object>(r->get()).size();
             }
             return sink;
           });
  add_case("glaze_generic_large_write", "inrepo", "generic", "write",
           static_cast<double>(g_gen.large_ser.size()), large_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               sink += RFL_BENCH_WRITE_LEN(g_gen.large_obj, buf);
             }
             return sink;
           });
}

}  // namespace json_maxxing
