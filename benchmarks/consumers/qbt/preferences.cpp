// Qt-free shape control. The real client and server conversions live in bench_port.cpp.
#include "../../json-guinea-pigs/suite_internal.hpp"
#include <rfl/json.hpp>
#include <rfl/Generic.hpp>
#include <map>
#include <optional>

namespace {
using Folders = std::map<std::string, int>;
struct Response {
#define QBT_BENCH_PREFS_READ_FIELDS
#define PREF_R_BOOL(k, v) bool k = v;
#define PREF_R_INT(k, v) int k = v;
#define PREF_R_I64(k, v) std::int64_t k = v;
#define PREF_R_STR(k, v) std::string k = v;
#define PREF_R_OPT_DBL(k, v) std::optional<double> k = v;
#define PREF_R_ENUM(k, type, v) std::string k = #v;
#define PREF_R_SCANDIRS(k) Folders k{{"/inbox", 1}};
#include "bench_prefs_schema.inc"
#undef QBT_BENCH_PREFS_READ_FIELDS
};

struct Patch {
#define QBT_BENCH_PREFS_PATCH_FIELDS
#define PREF_P_BOOL(k, ...) std::optional<bool> k;
#define PREF_P_INT(k, ...) std::optional<int> k;
#define PREF_P_INT_VAL PREF_P_INT
#define PREF_P_I64(k, ...) std::optional<std::int64_t> k;
#define PREF_P_STR(k, ...) std::optional<std::string> k;
#define PREF_P_STR_VAL PREF_P_STR
#define PREF_P_ENUM PREF_P_STR
#define PREF_P_DBL(k, ...) std::optional<double> k;
#define PREF_P_SCANDIRS(k) std::optional<Folders> k;
#include "bench_prefs_schema.inc"
#undef QBT_BENCH_PREFS_PATCH_FIELDS
};

const Response response;
const std::string sparse = R"({"locale":"en_US","dl_limit":1024,"up_limit":0,"max_ratio":1.5,"dht":false,"pex":true,"save_path":"/tmp/test","auto_tmm_enabled":false})";
}  // namespace

namespace json_guinea_pigs {
void init_preferences() {
  const auto json = rfl::json::write(response);
  auto fields = rfl::json::read<std::map<std::string, rfl::Generic>>(json);
  if (!fields || fields->size() != 240 || !fields->contains("max_ratio") ||
      !fields->contains("max_outstanding_block_requests"))
    throw std::runtime_error("incomplete preferences response");

  auto patch = rfl::json::read<Patch>(sparse);
  if (!patch || patch->dl_limit != 1024 || patch->up_limit != 0 ||
      patch->dht != false || patch->pex != true || patch->max_ratio != 1.5 ||
      patch->save_path != "/tmp/test" || patch->locale != "en_US" ||
      patch->auto_tmm_enabled != false || patch->web_ui_password ||
      rfl::json::read<Patch>(R"({"dl_limit":"invalid"})"))
    throw std::runtime_error("sparse update lost type or presence");

  add_case("preferences_write_240", "qbt", "qbittorrent", "write",
           json.size(), fnv1a_64_hex(json), [](int n) -> uint64_t {
    uint64_t sum = 0;
    for (int i = 0; i < n; ++i) sum += rfl::json::write(response).size();
    return sum;
  });
  add_case("preferences_patch_8_of_241", "qbt", "qbittorrent", "read",
           sparse.size(), fnv1a_64_hex(sparse), [](int n) -> uint64_t {
    uint64_t sum = 0;
    for (int i = 0; i < n; ++i) {
      auto parsed = rfl::json::read<Patch>(sparse);
      sum += parsed.value().dl_limit.value();
    }
    return sum;
  });
}
}  // namespace json_guinea_pigs
