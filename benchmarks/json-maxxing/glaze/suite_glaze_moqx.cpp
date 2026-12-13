#include "glaze_common.hpp"

#include <cstdint>
#include <stdexcept>
#include <string>

namespace json_maxxing::glaze_bench {
namespace {

struct MoqxFixtures {
  std::string schema_raw;
  std::string schema_ser;
};

MoqxFixtures g_moqx;

}  // namespace

void init_glaze_moqx(const SuitePaths& paths) {
  g_moqx.schema_raw = read_file_all(join_path(paths.data_dir, "moqx_schema.json"));
  auto schema_gen = read_checked<kReadOpts, glz::generic>(g_moqx.schema_raw, "moqx_schema");
  if (!schema_gen.is_object() || !schema_gen.contains("$defs") ||
      schema_gen.at("$defs").get_object().size() < 50) {
    throw std::runtime_error("moqx_schema.json generic read missing expected $defs");
  }
  g_moqx.schema_ser = write_checked<kWriteOpts>(schema_gen, "moqx_schema");
  if (g_moqx.schema_ser.find("listeners") == std::string::npos ||
      g_moqx.schema_ser.find("services") == std::string::npos) {
    throw std::runtime_error("moqx_schema.json generic round-trip missing expected keys");
  }
  const std::string schema_hash = fnv1a_64_hex(g_moqx.schema_ser);

  add_case("moqx_schema_generic_read", "consumer", "moqx", "read",
           static_cast<double>(g_moqx.schema_raw.size()), schema_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               glz::generic r{};
               auto ec = glz::read<kReadOpts>(r, g_moqx.schema_raw);
               sink += static_cast<uint64_t>(!ec);
             }
             return sink;
           });
}

}  // namespace json_maxxing::glaze_bench
