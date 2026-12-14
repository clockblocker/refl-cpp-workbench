#include "suite_internal.hpp"

#include <rfl.hpp>
#include <rfl/Generic.hpp>
#include <rfl/json.hpp>

#include <array>
#include <cstdint>
#include <cstring>
#include <stdexcept>
#include <string>
#include <utility>
#include <variant>
#include <vector>

namespace json_maxxing {
namespace {

struct HoloscanFixtures {
  std::array<std::string, 3> raw;
  std::array<rfl::Generic, 3> objs;
  std::array<std::string, 3> ser;

  // Dedicated rfl::Object<rfl::Generic> roots for lookup benchmark (79-82 keys each + 50 $defs keys)
  std::array<rfl::Generic::Object, 3> plan_objs;
  rfl::Generic::Object moqx_defs;
  std::vector<std::string> moqx_present_keys_str;
  std::vector<std::string> holoscan_present_keys_str;
};

HoloscanFixtures g_holoscan;

constexpr std::array<const char*, 20> kHoloscanAtKeys = {
    "schema",
    "admitted",
    "profile",
    "endpoint_catalog",
    "cuda_green_context_resources",
    "graph_hash",
    "parameter_runtime_capacity",
    "execution_lanes",
    "clock_catalog",
    "partitioning",
    "scheduler",
    "lifecycle_checkpoints",
    "tensor_transfer_plans",
    "graph_generation",
    "diagnostics",
    "window_triggers",
    "cuda_compute_stream_policy",
    "vertex_process_placements",
    "queue_sizing_recipes",
    "support_thread_affinities",
};

constexpr std::array<const char*, 12> kHoloscanGetKeys = {
    // Scalar / tiny present keys across all 3 plans
    "admitted",
    "graph_generation",
    "graph_hash",
    "cuda_compute_stream_policy",
    "lifecycle_transaction_capacity",
    "schema",
    // Version-optional keys (present in cuda_graph_declaration, absent in the other 2)
    "cuda_graph_capture_eligible_operators",
    "cuda_graph_regions",
    // Always absent keys
    "legacy_v8_compat",
    "custom_scheduler_override",
    "nonexistent_plan_extension",
    "cuda_graph_override_policy",
};

constexpr std::array<const char*, 12> kHoloscanCountKeys = {
    "schema",
    "graph_hash",
    "partitioning",
    "execution_lanes",
    "cuda_green_context_pools",
    "operator_parameters",
    "cuda_graph_capture_plans",
    "cuda_graph_regions",
    "legacy_v8_compat",
    "nonexistent_field_alpha",
    "nonexistent_field_beta",
    "tensor_override_table",
};

constexpr std::array<const char*, 5> kProfileNestedKeys = {
    "disposition", "effective", "derived_capacities", "explicit_fallbacks", "evidence_references"};
constexpr std::array<const char*, 5> kParamCapNestedKeys = {
    "arena_strategy", "event_capacity", "enabled_operator_count", "audit_capacity",
    "compute_ingress_capacity"};
constexpr std::array<const char*, 5> kPartNestedKeys = {
    "accepted_algorithm", "disposition", "config_digest", "authored_partition_count",
    "automatic_partition_count"};

// Non-sequential jump pattern across the 50 long common-prefix $defs keys in moqx_schema.json
constexpr std::array<const char*, 12> kMoqxAtLiteralKeys = {
    "openmoq__moqx__config__ParsedUpstreamTlsConfig",
    "openmoq__moqx__config__ParsedAccessLogBatchConfig",
    "openmoq__moqx__config__ParsedMvfstConfig__ParsedCubic",
    "openmoq__moqx__config__ParsedAuthConfig__AnonymousScope__ExactNamespace",
    "openmoq__moqx__config__ParsedServiceConfig__MatchRule__PrefixPath",
    "openmoq__moqx__config__ParsedConfig",
    "openmoq__moqx__config__ParsedAuthConfig__HmacKey",
    "openmoq__moqx__config__ParsedQuicConfig",
    "openmoq__moqx__config__ParsedListenerTlsConfig",
    "openmoq__moqx__config__ParsedServiceDefaultsConfig__AuthDefaults",
    "openmoq__moqx__config__ParsedAdminConfig",
    "openmoq__moqx__config__ParsedMvfstConfig__ParsedBBR2",
};

constexpr std::array<const char*, 12> kMoqxAtStrKeysInit = {
    "openmoq__moqx__config__ParsedUdpConfig",
    "openmoq__moqx__config__ParsedAccessLogFormatConfig",
    "openmoq__moqx__config__ParsedServiceConfig__MatchRule__WildcardAuthority",
    "openmoq__moqx__config__ParsedAuthConfig__AnonymousScope__SuffixTrack",
    "openmoq__moqx__config__ParsedListeners",
    "openmoq__moqx__config__ParsedMvfstConfig__ParsedL4S",
    "openmoq__moqx__config__ParsedCacheConfig",
    "openmoq__moqx__config__ParsedQLogConfig",
    "openmoq__moqx__config__ParsedServiceConfig",
    "openmoq__moqx__config__ParsedAuthConfig__AnonymousScope__ContainsTrack",
    "openmoq__moqx__config__ParsedSocketConfig",
    "openmoq__moqx__config__ParsedUpstreamConfig",
};

constexpr std::array<const char*, 12> kMoqxCountKeys = {
    "openmoq__moqx__config__ParsedConfig",
    "openmoq__moqx__config__ParsedMvfstConfig__ParsedBBR",
    "openmoq__moqx__config__ParsedServiceConfig__MatchRule__ExactPath",
    "openmoq__moqx__config__ParsedListenerEntry",
    "openmoq__moqx__config__ParsedLoggingConfig",
    "openmoq__moqx__config__ParsedClusterConfig",
    // Absent long-prefix keys
    "openmoq__moqx__config__ParsedNonExistentConfig",
    "openmoq__moqx__config__ParsedMvfstConfig__ParsedVegas",
    "openmoq__moqx__config__ParsedServiceConfig__MatchRule__RegexPath",
    "openmoq__moqx__config__ParsedAuthConfig__AnonymousScope__RegexTrack",
    "openmoq__moqx__config__ParsedTelemetryConfig",
    "openmoq__moqx__config__ParsedUpstreamQuicConfig",
};

constexpr std::array<const char*, 8> kMoqxGetAbsentKeys = {
    "openmoq__moqx__config__ParsedMissingSchemaA",
    "openmoq__moqx__config__ParsedMissingSchemaB",
    "openmoq__moqx__config__ParsedAuthConfig__AnonymousScope__UnknownRule",
    "openmoq__moqx__config__ParsedMvfstConfig__ParsedReno",
    "openmoq__moqx__config__ParsedServiceConfig__MatchRule__HeaderMatch",
    "openmoq__moqx__config__ParsedListenerHttp3Config",
    "openmoq__moqx__config__ParsedAccessLogKafkaSink",
    "openmoq__moqx__config__ParsedAdminAuthConfig",
};

inline void mix_fnv(uint64_t& h, uint64_t v) noexcept {
  h ^= v;
  h *= 1099511628211ULL;
}

inline uint64_t summarize_generic(const rfl::Generic& g) noexcept {
  const auto& var = g.get();
  const uint64_t idx = static_cast<uint64_t>(var.index());
  return std::visit(
      [idx](const auto& v) -> uint64_t {
        using T = std::decay_t<decltype(v)>;
        if constexpr (std::is_same_v<T, bool>) {
          return (idx << 4) | static_cast<uint64_t>(v ? 1 : 0);
        } else if constexpr (std::is_same_v<T, int64_t>) {
          return (idx << 4) ^ static_cast<uint64_t>(v);
        } else if constexpr (std::is_same_v<T, double>) {
          return (idx << 4) ^ static_cast<uint64_t>(v * 1000.0);
        } else if constexpr (std::is_same_v<T, std::string>) {
          return (idx << 4) ^ static_cast<uint64_t>(v.size());
        } else if constexpr (std::is_same_v<T, rfl::Generic::Object>) {
          return (idx << 4) ^ static_cast<uint64_t>(v.size());
        } else if constexpr (std::is_same_v<T, rfl::Generic::Array>) {
          return (idx << 4) ^ static_cast<uint64_t>(v.size());
        } else {
          return (idx << 4) | 0xAULL;
        }
      },
      var);
}

template <class Obj>
inline uint64_t lookup_summary(const Obj& obj, const char* k) {
  if constexpr (requires { obj.find_ptr(k); }) {
    const auto* res = obj.find_ptr(k);
    return res ? (0x100ULL | summarize_generic(*res)) : 0xFFULL;
  } else {
    auto res = obj.get(k);
    return res ? (0x100ULL | summarize_generic(*res)) : 0xFFULL;
  }
}

template <class Obj>
inline uint64_t lookup_absent_flag(const Obj& obj, const char* k) {
  if constexpr (requires { obj.find_ptr(k); }) {
    return obj.find_ptr(k) ? 1ULL : 0x55ULL;
  } else {
    return obj.get(k) ? 1ULL : 0x55ULL;
  }
}

uint64_t run_holoscan_lookup_once() {
  uint64_t h = 14695981039346656037ULL;

  // 1. Repeated out-of-order lookups across all 3 Holoscan v9 root rfl::Objects (79-82 keys)
  for (std::size_t p = 0; p < 3; ++p) {
    const auto& obj = g_holoscan.plan_objs[p];

    // at(const char*) across 20 non-sequential keys
    for (const char* k : kHoloscanAtKeys) {
      mix_fnv(h, summarize_generic(obj.at(k)));
    }
    // at(const std::string&) across 10 non-sequential keys
    for (const std::string& k : g_holoscan.holoscan_present_keys_str) {
      mix_fnv(h, summarize_generic(obj.at(k)));
    }
    // Nested rfl::Object lookups inside profile (19 keys), parameter_runtime_capacity (15), partitioning (11)
    const auto& prof = std::get<rfl::Generic::Object>(obj.at("profile").get());
    for (const char* nk : kProfileNestedKeys) {
      mix_fnv(h, summarize_generic(prof.at(nk)));
    }
    const auto& pcap = std::get<rfl::Generic::Object>(obj.at("parameter_runtime_capacity").get());
    for (const char* nk : kParamCapNestedKeys) {
      mix_fnv(h, summarize_generic(pcap.at(nk)));
    }
    const auto& part = std::get<rfl::Generic::Object>(obj.at("partitioning").get());
    for (const char* nk : kPartNestedKeys) {
      mix_fnv(h, summarize_generic(part.at(nk)));
    }
    // Zero-copy find_ptr(const char*) where available (matches Glaze obj.find()),
    // falling back to get(const char*) on pre-find_ptr baselines (V0_main / V1_uq).
    for (const char* k : kHoloscanGetKeys) {
      mix_fnv(h, lookup_summary(obj, k));
    }
    // count(const char*) across present and absent keys
    for (const char* k : kHoloscanCountKeys) {
      mix_fnv(h, static_cast<uint64_t>(obj.count(k)));
    }
  }

  // 2. Repeated lookups across moqx_schema.json $defs (50 long common-prefix keys)
  const auto& defs = g_holoscan.moqx_defs;
  for (const char* k : kMoqxAtLiteralKeys) {
    const auto& def_obj = std::get<rfl::Generic::Object>(defs.at(k).get());
    mix_fnv(h, static_cast<uint64_t>(def_obj.size()) ^
                   (static_cast<uint64_t>(def_obj.count("properties")) << 8) ^
                   (static_cast<uint64_t>(def_obj.count("required")) << 12));
  }
  for (const std::string& k : g_holoscan.moqx_present_keys_str) {
    const auto& def_obj = std::get<rfl::Generic::Object>(defs.at(k).get());
    mix_fnv(h, static_cast<uint64_t>(def_obj.size()) ^
                   (static_cast<uint64_t>(def_obj.count("type")) << 8));
  }
  for (const char* k : kMoqxCountKeys) {
    mix_fnv(h, static_cast<uint64_t>(defs.count(k)));
  }
  for (const char* k : kMoqxGetAbsentKeys) {
    mix_fnv(h, lookup_absent_flag(defs, k));
  }

  return h;
}

double compute_lookup_key_bytes() {
  std::size_t total = 0;
  std::size_t per_plan = 0;
  for (const char* k : kHoloscanAtKeys) per_plan += std::strlen(k);
  for (const std::string& k : g_holoscan.holoscan_present_keys_str) per_plan += k.size();
  per_plan += std::strlen("profile") + std::strlen("parameter_runtime_capacity") +
              std::strlen("partitioning");
  for (const char* k : kProfileNestedKeys) per_plan += std::strlen(k);
  for (const char* k : kParamCapNestedKeys) per_plan += std::strlen(k);
  for (const char* k : kPartNestedKeys) per_plan += std::strlen(k);
  for (const char* k : kHoloscanGetKeys) per_plan += std::strlen(k);
  for (const char* k : kHoloscanCountKeys) per_plan += std::strlen(k);
  total += 3 * per_plan;

  for (const char* k : kMoqxAtLiteralKeys) {
    total += std::strlen(k) + std::strlen("properties") + std::strlen("required");
  }
  for (const std::string& k : g_holoscan.moqx_present_keys_str) {
    total += k.size() + std::strlen("type");
  }
  for (const char* k : kMoqxCountKeys) total += std::strlen(k);
  for (const char* k : kMoqxGetAbsentKeys) total += std::strlen(k);
  return static_cast<double>(total);
}

}  // namespace

void init_holoscan(const SuitePaths& paths) {
  static constexpr const char* kFiles[3] = {
      "green_context_partitions.v9.normalized.json",
      "zero_binding_tensor_graph.v9.normalized.json",
      "cuda_graph_declaration.v9.normalized.json",
  };

  double raw_bytes = 0.0;
  double ser_bytes = 0.0;
  std::string combined_ser;

  for (std::size_t i = 0; i < 3; ++i) {
    g_holoscan.raw[i] = read_file_all(join_path(paths.data_dir, kFiles[i]));
    auto parsed = rfl::json::read<rfl::Generic>(g_holoscan.raw[i]);
    if (!parsed) {
      throw std::runtime_error(std::string("holoscan read failed (") + kFiles[i] +
                               "): " + parsed.error().what());
    }
    g_holoscan.objs[i] = std::move(*parsed);
    g_holoscan.ser[i] = rfl::json::write(g_holoscan.objs[i]);
    auto reparsed = rfl::json::read<rfl::Generic>(g_holoscan.ser[i]);
    if (!reparsed) {
      throw std::runtime_error(std::string("holoscan round-trip failed (") + kFiles[i] + ")");
    }
    raw_bytes += static_cast<double>(g_holoscan.raw[i].size());
    ser_bytes += static_cast<double>(g_holoscan.ser[i].size());
    if (i > 0) combined_ser.push_back('\n');
    combined_ser.append(g_holoscan.ser[i]);
  }

  const std::string holoscan_hash = fnv1a_64_hex(combined_ser);

  add_case("holoscan_generic_read", "consumer", "holoscan", "read", raw_bytes, holoscan_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r0 = rfl::json::read<rfl::Generic>(g_holoscan.raw[0]);
               auto r1 = rfl::json::read<rfl::Generic>(g_holoscan.raw[1]);
               auto r2 = rfl::json::read<rfl::Generic>(g_holoscan.raw[2]);
               sink += static_cast<uint64_t>(r0.has_value() + r1.has_value() + r2.has_value());
             }
             return sink;
           });
  add_case("holoscan_generic_write", "consumer", "holoscan", "write", ser_bytes, holoscan_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               sink += RFL_BENCH_WRITE_LEN(g_holoscan.objs[0], buf) +
                       RFL_BENCH_WRITE_LEN(g_holoscan.objs[1], buf) +
                       RFL_BENCH_WRITE_LEN(g_holoscan.objs[2], buf);
             }
             return sink;
           });

  // 3. rfl::Object key lookups across the 3 Holoscan v9 root objects (79-82 keys)
  //    and moqx_schema.json $defs (50 keys).
  for (std::size_t i = 0; i < 3; ++i) {
    auto obj = g_holoscan.objs[i].to_object();
    if (!obj || obj->size() < 79) {
      throw std::runtime_error(std::string("holoscan root object size mismatch (") + kFiles[i] +
                               ")");
    }
    g_holoscan.plan_objs[i] = std::move(*obj);
  }
  const std::string moqx_raw = read_file_all(join_path(paths.data_dir, "moqx_schema.json"));
  auto moqx_gen = rfl::json::read<rfl::Generic>(moqx_raw);
  if (!moqx_gen) {
    throw std::runtime_error("holoscan lookup: moqx_schema.json read failed");
  }
  auto moqx_root = moqx_gen->to_object();
  if (!moqx_root) {
    throw std::runtime_error("holoscan lookup: moqx_schema.json root is not object");
  }
  auto defs_res = moqx_root->get("$defs");
  if (!defs_res) {
    throw std::runtime_error("holoscan lookup: moqx_schema.json missing $defs");
  }
  auto defs_obj = defs_res->to_object();
  if (!defs_obj || defs_obj->size() < 50) {
    throw std::runtime_error("holoscan lookup: moqx_schema.json $defs expected >=50 keys");
  }
  g_holoscan.moqx_defs = std::move(*defs_obj);

  g_holoscan.holoscan_present_keys_str.assign(
      {"window_triggers", "admitted", "tensor_device_resources", "clock_triggers",
       "operator_hosts", "schema", "partition_decisions", "graph_generation",
       "lifecycle_restart_targets", "scheduler"});
  g_holoscan.moqx_present_keys_str.clear();
  for (const char* k : kMoqxAtStrKeysInit) {
    g_holoscan.moqx_present_keys_str.emplace_back(k);
  }

  const uint64_t lookup_chk1 = run_holoscan_lookup_once();
  const uint64_t lookup_chk2 = run_holoscan_lookup_once();
  if (lookup_chk1 != lookup_chk2) {
    throw std::runtime_error("holoscan_generic_lookup checksum nondeterministic");
  }
  const std::string lookup_hash = fnv1a_64_hex("lookup_chk=" + std::to_string(lookup_chk1));
  const double lookup_bytes = compute_lookup_key_bytes();

  add_case("holoscan_generic_lookup", "consumer", "holoscan", "read", lookup_bytes, lookup_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               sink ^= run_holoscan_lookup_once();
             }
             return sink;
           });
}

}  // namespace json_maxxing
