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

struct InrepoDiscordFixtures {
  gf::DiscordMessage obj;
  std::string ser;
};

InrepoDiscordFixtures g_disc;

}  // namespace

void init_inrepo_discord(const SuitePaths&) {
  g_disc.obj = gf::make_discord_message();
  g_disc.ser = rfl::json::write(g_disc.obj);
  auto re = rfl::json::read<gf::DiscordMessage>(g_disc.ser);
  if (!re) {
    throw std::runtime_error("glaze_discord roundtrip read failed: " + re.error().what());
  }
  gf::verify_discord_message(*re, "rfl glaze_discord");
  const std::string h = fnv1a_64_hex(g_disc.ser);

  add_case("glaze_discord_read", "inrepo", "discord", "read",
           static_cast<double>(g_disc.ser.size()), h,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r = rfl::json::read<gf::DiscordMessage>(g_disc.ser);
               sink += r->d.channels.size() + r->d.members.size() + r->d.roles.size();
             }
             return sink;
           });
  add_case("glaze_discord_write", "inrepo", "discord", "write",
           static_cast<double>(g_disc.ser.size()), h,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               sink += RFL_BENCH_WRITE_LEN(g_disc.obj, buf);
             }
             return sink;
           });
}

}  // namespace json_maxxing
