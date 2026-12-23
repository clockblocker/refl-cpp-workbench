#include "glaze_bench_fixtures.hpp"
#include "glaze_common.hpp"

#include <cstdint>
#include <stdexcept>
#include <string>
#include <utility>

namespace json_maxxing::glaze_bench {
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
  g_pub.obj_val = read_checked<kReadOpts, gf::PubObj>(g_pub.obj_raw, "glaze_obj");
  gf::verify_pub_obj(g_pub.obj_val, "glaze glaze_obj initial");
  g_pub.obj_ser = write_checked<kWriteOpts>(g_pub.obj_val, "glaze_obj");
  auto obj_re = read_checked<kReadOpts, gf::PubObj>(g_pub.obj_ser, "glaze_obj_re");
  gf::verify_pub_obj(obj_re, "glaze glaze_obj roundtrip");
  const std::string obj_hash = fnv1a_64_hex(g_pub.obj_ser);

  // 2. Glaze ABC out-of-sequence benchmark (z..a JSON -> a..z struct)
  g_pub.abc_rev_raw = gf::make_abc_reversed_json();
  g_pub.abc_val = read_checked<kReadOpts, gf::AbcObj>(g_pub.abc_rev_raw, "glaze_abc");
  gf::verify_abc_obj(g_pub.abc_val, "glaze glaze_abc initial");
  g_pub.abc_ser = write_checked<kWriteOpts>(g_pub.abc_val, "glaze_abc");
  auto abc_re = read_checked<kReadOpts, gf::AbcObj>(g_pub.abc_ser, "glaze_abc_re");
  gf::verify_abc_obj(abc_re, "glaze glaze_abc roundtrip");
  const std::string abc_hash = fnv1a_64_hex(g_pub.abc_ser);

  add_case("glaze_obj_read", "glaze_pub", "glaze_pub", "read",
           static_cast<double>(g_pub.obj_raw.size()), obj_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               gf::PubObj obj{};
               auto ec = glz::read<kReadOpts>(obj, g_pub.obj_raw);
               if (ec) [[unlikely]] return 0;
               sink += obj.fixed_object.int_array.size() + obj.string_array.size();
             }
             return sink;
           });
  add_case("glaze_obj_write", "glaze_pub", "glaze_pub", "write",
           static_cast<double>(g_pub.obj_ser.size()), obj_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               const std::size_t n = bench_glz_write_len(g_pub.obj_val, buf);
               if (n == 0) [[unlikely]] return 0;
               sink += n;
             }
             return sink;
           });

  add_case("glaze_abc_read", "glaze_pub", "glaze_pub", "read",
           static_cast<double>(g_pub.abc_rev_raw.size()), abc_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               gf::AbcObj obj{};
               auto ec = glz::read<kReadOpts>(obj, g_pub.abc_rev_raw);
               if (ec) [[unlikely]] return 0;
               sink += obj.a.size() + obj.z.size();
             }
             return sink;
           });
  add_case("glaze_abc_write", "glaze_pub", "glaze_pub", "write",
           static_cast<double>(g_pub.abc_ser.size()), abc_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               const std::size_t n = bench_glz_write_len(g_pub.abc_val, buf);
               if (n == 0) [[unlikely]] return 0;
               sink += n;
             }
             return sink;
           });
}

}  // namespace json_maxxing::glaze_bench
