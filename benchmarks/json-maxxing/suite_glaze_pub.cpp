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

struct GlazePubFixtures {
  std::string obj_raw;
  gf::PubObj obj_val;
  std::string obj_ser;

  std::string abc_rev_raw;
  gf::AbcObj abc_val;
  std::string abc_ser;
};

GlazePubFixtures g_pub;

}  // namespace

void init_glaze_pub(const SuitePaths&) {
  // 1. Glaze README headline benchmark (stephenberry/json_performance obj_t)
  g_pub.obj_raw.assign(gf::kPubObjMinifiedJson);
  auto obj_r = rfl::json::read<gf::PubObj>(g_pub.obj_raw);
  if (!obj_r) {
    throw std::runtime_error("glaze_obj read failed: " + obj_r.error().what());
  }
  gf::verify_pub_obj(*obj_r, "rfl glaze_obj initial");
  g_pub.obj_val = std::move(*obj_r);
  g_pub.obj_ser = rfl::json::write(g_pub.obj_val);
  auto obj_re = rfl::json::read<gf::PubObj>(g_pub.obj_ser);
  if (!obj_re) {
    throw std::runtime_error("glaze_obj roundtrip read failed: " + obj_re.error().what());
  }
  gf::verify_pub_obj(*obj_re, "rfl glaze_obj roundtrip");
  const std::string obj_hash = fnv1a_64_hex(g_pub.obj_ser);

  // 2. Glaze ABC out-of-sequence benchmark (z..a JSON -> a..z struct)
  g_pub.abc_rev_raw = gf::make_abc_reversed_json();
  auto abc_r = rfl::json::read<gf::AbcObj>(g_pub.abc_rev_raw);
  if (!abc_r) {
    throw std::runtime_error("glaze_abc read failed: " + abc_r.error().what());
  }
  gf::verify_abc_obj(*abc_r, "rfl glaze_abc initial");
  g_pub.abc_val = std::move(*abc_r);
  g_pub.abc_ser = rfl::json::write(g_pub.abc_val);
  auto abc_re = rfl::json::read<gf::AbcObj>(g_pub.abc_ser);
  if (!abc_re) {
    throw std::runtime_error("glaze_abc roundtrip read failed: " + abc_re.error().what());
  }
  gf::verify_abc_obj(*abc_re, "rfl glaze_abc roundtrip");
  const std::string abc_hash = fnv1a_64_hex(g_pub.abc_ser);

  add_case("glaze_obj_read", "glaze_pub", "glaze_pub", "read",
           static_cast<double>(g_pub.obj_raw.size()), obj_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r = rfl::json::read<gf::PubObj>(g_pub.obj_raw);
               sink += r->fixed_object.int_array.size() + r->string_array.size();
             }
             return sink;
           });
  add_case("glaze_obj_write", "glaze_pub", "glaze_pub", "write",
           static_cast<double>(g_pub.obj_ser.size()), obj_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               sink += RFL_BENCH_WRITE_LEN(g_pub.obj_val, buf);
             }
             return sink;
           });

  add_case("glaze_abc_read", "glaze_pub", "glaze_pub", "read",
           static_cast<double>(g_pub.abc_rev_raw.size()), abc_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r = rfl::json::read<gf::AbcObj>(g_pub.abc_rev_raw);
               sink += r->a.size() + r->z.size();
             }
             return sink;
           });
  add_case("glaze_abc_write", "glaze_pub", "glaze_pub", "write",
           static_cast<double>(g_pub.abc_ser.size()), abc_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               sink += RFL_BENCH_WRITE_LEN(g_pub.abc_val, buf);
             }
             return sink;
           });
}

}  // namespace json_maxxing
