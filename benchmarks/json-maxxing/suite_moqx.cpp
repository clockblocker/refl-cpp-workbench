#include "suite_internal.hpp"

#include "config/loader/ParsedConfig.h"

#include <rfl/Generic.hpp>
#include <rfl/json.hpp>

#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <type_traits>
#include <utility>
#include <vector>

// Exact ParsedListeners reflection implementation from openmoq/moqx src/config/Loader.cpp
// (reproduced here without folly::readFile so ParsedConfig.h links standalone).
namespace openmoq::moqx::config {

ParsedListeners::ParsedListeners(ReflectionType listeners) {
  listeners.visit([this](auto& alt) {
    using Alt = std::decay_t<decltype(alt)>;
    if constexpr (std::is_same_v<Alt, std::vector<ParsedDeprecatedListenerListEntry>>) {
      for (std::size_t i = 0; i < alt.size(); ++i) {
        if (alt[i].name.value().empty()) {
          throw std::invalid_argument("listeners: name must not be empty");
        }
        push_back({{std::move(alt[i].listener.get())}, std::move(alt[i].name.value())});
      }
      listForm_ = true;
    } else {
      for (auto& [key, listener] : alt) {
        if (key.empty()) {
          throw std::invalid_argument("listeners: a listener name must not be empty");
        }
        push_back({{std::move(listener)}, key});
      }
    }
  });
}

ParsedListeners::ReflectionType ParsedListeners::reflection() const {
  rfl::Object<ParsedListenerEntry> entries;
  for (const auto& listener : *this) {
    entries.insert(listener.name.value(), static_cast<const ParsedListenerEntry&>(listener));
  }
  return entries;
}

}  // namespace openmoq::moqx::config

namespace json_maxxing {
namespace {

struct MoqxFixtures {
  std::string cfg_raw;
  std::optional<openmoq::moqx::config::ParsedConfig> cfg_obj;
  std::string cfg_ser;

  std::string schema_raw;
  std::string schema_ser;
};

MoqxFixtures g_moqx;

}  // namespace

void init_moqx(const SuitePaths& paths) {
  using openmoq::moqx::config::ParsedConfig;

  // 1. ParsedConfig with rfl::NoExtraFields
  g_moqx.cfg_raw = read_file_all(join_path(paths.data_dir, "moqx_config.json"));
  auto parsed = rfl::json::read<ParsedConfig, rfl::NoExtraFields>(g_moqx.cfg_raw);
  if (!parsed) {
    throw std::runtime_error("moqx_config.json read failed: " + parsed.error().what());
  }
  if (parsed->listeners.value().empty() || parsed->services.value().empty()) {
    throw std::runtime_error("moqx_config.json parsed empty listeners/services");
  }
  g_moqx.cfg_obj = std::move(*parsed);
  g_moqx.cfg_ser = rfl::json::write(*g_moqx.cfg_obj);
  auto reparsed = rfl::json::read<ParsedConfig, rfl::NoExtraFields>(g_moqx.cfg_ser);
  if (!reparsed ||
      reparsed->listeners.value().size() != g_moqx.cfg_obj->listeners.value().size() ||
      reparsed->services.value().size() != g_moqx.cfg_obj->services.value().size()) {
    throw std::runtime_error("moqx_config.json round-trip mismatch");
  }
  const std::string cfg_hash = fnv1a_64_hex(g_moqx.cfg_ser);

  // 2. Real JSON Schema parsed into rfl::Generic
  g_moqx.schema_raw = read_file_all(join_path(paths.data_dir, "moqx_schema.json"));
  auto schema_gen = rfl::json::read<rfl::Generic>(g_moqx.schema_raw);
  if (!schema_gen) {
    throw std::runtime_error("moqx_schema.json generic read failed: " + schema_gen.error().what());
  }
  g_moqx.schema_ser = rfl::json::write(*schema_gen);
  if (g_moqx.schema_ser.find("listeners") == std::string::npos ||
      g_moqx.schema_ser.find("services") == std::string::npos) {
    throw std::runtime_error("moqx_schema.json generic round-trip missing expected keys");
  }
  const std::string schema_hash = fnv1a_64_hex(g_moqx.schema_ser);

  add_case("moqx_config_read", "consumer", "moqx", "read",
           static_cast<double>(g_moqx.cfg_raw.size()), cfg_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r = rfl::json::read<ParsedConfig, rfl::NoExtraFields>(g_moqx.cfg_raw);
               sink += r->listeners.value().size() + r->services.value().size();
             }
             return sink;
           });
  add_case("moqx_config_write", "consumer", "moqx", "write",
           static_cast<double>(g_moqx.cfg_ser.size()), cfg_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               sink += RFL_BENCH_WRITE_LEN(*g_moqx.cfg_obj, buf);
             }
             return sink;
           });
  add_case("moqx_schema_generic_read", "consumer", "moqx", "read",
           static_cast<double>(g_moqx.schema_raw.size()), schema_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r = rfl::json::read<rfl::Generic>(g_moqx.schema_raw);
               sink += static_cast<uint64_t>(r.has_value());
             }
             return sink;
           });
}

}  // namespace json_maxxing
