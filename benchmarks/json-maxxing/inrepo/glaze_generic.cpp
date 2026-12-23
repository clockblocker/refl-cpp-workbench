#include "glaze_bench_fixtures.hpp"
#include "glaze_common.hpp"

#include <cstdint>
#include <stdexcept>
#include <string>
#include <utility>

namespace json_maxxing::glaze_bench {
namespace {

namespace gf = glaze_fixtures;

struct InrepoGenericFixtures {
  std::string small_raw;
  glz::generic small_obj;
  glz::generic::object_t small_map;
  std::string small_ser;

  std::string med_raw;
  glz::generic med_obj;
  std::string med_ser;

  std::string large_raw;
  glz::generic large_obj;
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
  mix_fnv(h, static_cast<uint64_t>(static_cast<int64_t>(m.at("id").get_number())));
  mix_fnv(h, static_cast<uint64_t>(static_cast<int64_t>(m.at("age").get_number())));
  mix_fnv(h, static_cast<uint64_t>(m.at("score").get_number() * 10.0));
  mix_fnv(h, static_cast<uint64_t>(m.at("active").get_boolean() ? 1 : 0));
  mix_fnv(h, static_cast<uint64_t>(m.at("verified").get_boolean() ? 1 : 0));
  mix_fnv(h, static_cast<uint64_t>(m.at("name").get_string().size()));
  mix_fnv(h, static_cast<uint64_t>(m.at("email").get_string().size()));
  mix_fnv(h, static_cast<uint64_t>(m.at("role").get_string().size()));
  return h;
}

}  // namespace

void init_glaze_inrepo_generic(const SuitePaths&) {
  g_gen.small_raw.assign(gf::kGenericSmallJson);
  g_gen.med_raw.assign(gf::kGenericMediumJson);
  g_gen.large_raw = gf::make_generic_large_json(100);

  g_gen.small_obj = read_checked<kReadOpts, glz::generic>(g_gen.small_raw, "glaze_generic_small");
  g_gen.small_map = g_gen.small_obj.get_object();
  if (g_gen.small_map.size() != 8) {
    throw std::runtime_error("glaze_generic_small expected 8 keys");
  }
  g_gen.small_ser = write_checked<kWriteOpts>(g_gen.small_obj, "glaze_generic_small");
  const std::string small_hash = fnv1a_64_hex(g_gen.small_ser);

  const uint64_t lk_val = run_small_lookup_once();
  const std::string lk_hash = fnv1a_64_hex(std::to_string(lk_val));

  g_gen.med_obj = read_checked<kReadOpts, glz::generic>(g_gen.med_raw, "glaze_generic_medium");
  if (g_gen.med_obj.get_object().size() != 5) {
    throw std::runtime_error("glaze_generic_medium expected 5 top-level keys");
  }
  g_gen.med_ser = write_checked<kWriteOpts>(g_gen.med_obj, "glaze_generic_medium");
  const std::string med_hash = fnv1a_64_hex(g_gen.med_ser);

  g_gen.large_obj = read_checked<kReadOpts, glz::generic>(g_gen.large_raw, "glaze_generic_large");
  if (g_gen.large_obj.get_object().at("users").get_array().size() != 100) {
    throw std::runtime_error("glaze_generic_large expected 100 users");
  }
  g_gen.large_ser = write_checked<kWriteOpts>(g_gen.large_obj, "glaze_generic_large");
  const std::string large_hash = fnv1a_64_hex(g_gen.large_ser);

  add_case("glaze_generic_small_read", "inrepo", "generic", "read",
           static_cast<double>(g_gen.small_raw.size()), small_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               glz::generic g{};
               auto ec = glz::read<kReadOpts>(g, g_gen.small_raw);
               if (ec) [[unlikely]] return 0;
               sink += g.get_object().size();
             }
             return sink;
           });
  add_case("glaze_generic_small_write", "inrepo", "generic", "write",
           static_cast<double>(g_gen.small_ser.size()), small_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               const std::size_t n = bench_glz_write_len(g_gen.small_obj, buf);
               if (n == 0) [[unlikely]] return 0;
               sink += n;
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
               glz::generic g{};
               auto ec = glz::read<kReadOpts>(g, g_gen.med_raw);
               if (ec) [[unlikely]] return 0;
               sink += g.get_object().size();
             }
             return sink;
           });
  add_case("glaze_generic_medium_write", "inrepo", "generic", "write",
           static_cast<double>(g_gen.med_ser.size()), med_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               const std::size_t n = bench_glz_write_len(g_gen.med_obj, buf);
               if (n == 0) [[unlikely]] return 0;
               sink += n;
             }
             return sink;
           });

  add_case("glaze_generic_large_read", "inrepo", "generic", "read",
           static_cast<double>(g_gen.large_raw.size()), large_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               glz::generic g{};
               auto ec = glz::read<kReadOpts>(g, g_gen.large_raw);
               if (ec) [[unlikely]] return 0;
               sink += g.get_object().size();
             }
             return sink;
           });
  add_case("glaze_generic_large_write", "inrepo", "generic", "write",
           static_cast<double>(g_gen.large_ser.size()), large_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               const std::size_t n = bench_glz_write_len(g_gen.large_obj, buf);
               if (n == 0) [[unlikely]] return 0;
               sink += n;
             }
             return sink;
           });
}

}  // namespace json_maxxing::glaze_bench
