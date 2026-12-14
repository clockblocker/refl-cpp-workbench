#include "glaze_bench_fixtures.hpp"
#include "glaze_common.hpp"

#include <cstdint>
#include <stdexcept>
#include <string>
#include <utility>

namespace json_maxxing::glaze_bench {
namespace {

namespace gf = glaze_fixtures;

struct InrepoDiscordFixtures {
  gf::DiscordMessage obj;
  std::string ser;
};

InrepoDiscordFixtures g_disc;

}  // namespace

void init_glaze_inrepo_discord(const SuitePaths&) {
  g_disc.obj = gf::make_discord_message();
  g_disc.ser = write_checked<kWriteOpts>(g_disc.obj, "glaze_discord");
  auto re = read_checked<kReadOpts, gf::DiscordMessage>(g_disc.ser, "glaze_discord_re");
  gf::verify_discord_message(re, "glaze glaze_discord");
  const std::string h = fnv1a_64_hex(g_disc.ser);

  add_case("glaze_discord_read", "inrepo", "discord", "read",
           static_cast<double>(g_disc.ser.size()), h,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               gf::DiscordMessage m{};
               auto ec = glz::read<kReadOpts>(m, g_disc.ser);
               if (ec) [[unlikely]] return 0;
               sink += m.d.channels.size() + m.d.members.size() + m.d.roles.size();
             }
             return sink;
           });
  add_case("glaze_discord_write", "inrepo", "discord", "write",
           static_cast<double>(g_disc.ser.size()), h,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               const std::size_t n = bench_glz_write_len(g_disc.obj, buf);
               if (n == 0) [[unlikely]] return 0;
               sink += n;
             }
             return sink;
           });
}

}  // namespace json_maxxing::glaze_bench
