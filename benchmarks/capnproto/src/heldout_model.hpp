#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <map>
#include <memory>
#include <optional>
#include <string>
#include <string_view>
#include <variant>
#include <vector>

#include "model.hpp"

namespace wb_capnp {

// ============================================================================
// Held-out Workload 1: ServiceManifest
// Wide 24-field sparse-optional config tree + Map(Struct) + ScalarMap +
// Map(Text).
// ============================================================================

struct CongestionProfile {
  std::string algorithm;
  std::uint32_t initial_cwnd_kb = 0;
  std::uint32_t max_cwnd_kb = 0;
  float pacing_gain = 0.0f;
  bool enable_ecn = false;
  bool operator==(const CongestionProfile&) const = default;
};

struct RetryPolicy {
  std::uint32_t max_attempts = 0;
  std::uint64_t initial_backoff_ms = 0;
  std::uint64_t max_backoff_ms = 0;
  float jitter_ratio = 0.0f;
  bool retry_idempotent_only = true;
  bool operator==(const RetryPolicy&) const = default;
};

// 24 fields: 8 required + 16 optional (66.7% optional).
struct TransportTuning {
  std::uint32_t connect_timeout_ms = 0;
  std::uint32_t idle_timeout_ms = 0;
  std::uint32_t max_streams = 0;
  std::uint32_t read_buffer_kb = 0;
  std::uint32_t write_buffer_kb = 0;
  bool tcp_nodelay = true;
  bool enable_tls = true;
  std::string alpn_protocol;

  std::optional<std::uint64_t> max_session_bytes;
  std::optional<std::uint64_t> keepalive_interval_ms;
  std::optional<std::uint64_t> handshake_deadline_ms;
  std::optional<std::uint64_t> drain_grace_ms;
  std::optional<std::uint32_t> max_datagram_kb;
  std::optional<std::uint32_t> send_window_kb;
  std::optional<std::uint32_t> recv_window_kb;
  std::optional<std::uint32_t> dscp_mark;
  std::optional<float> bandwidth_headroom;
  std::optional<float> loss_threshold;
  std::optional<bool> enable_zero_rtt;
  std::optional<bool> enable_compression;
  std::optional<std::string> tls_cipher_suite;
  std::optional<std::string> bind_interface;
  std::optional<CongestionProfile> congestion;
  std::optional<RetryPolicy> retry;

  bool operator==(const TransportTuning&) const = default;
};

enum class MatchMode { exact, prefix, regex, glob };

struct RouteRule {
  MatchMode mode = MatchMode::prefix;
  std::string pattern;
  std::optional<std::string> rewrite;
  std::vector<std::string> tags;
  bool operator==(const RouteRule&) const = default;
};

struct EndpointConfig {
  std::string name;
  std::string address;
  std::uint32_t port = 0;
  std::optional<TransportTuning> tuning;
  std::vector<RouteRule> routes;
  std::map<std::string, std::string> headers;
  std::map<std::string, std::int32_t> limits;
  std::optional<std::vector<std::string>> allow_list;
  bool operator==(const EndpointConfig&) const = default;
};

struct ServiceManifest {
  std::string manifest_id;
  std::string environment;
  std::uint64_t revision = 0;
  std::optional<TransportTuning> defaults;
  std::map<std::string, EndpointConfig> endpoints;
  std::vector<EndpointConfig> fallback_chain;
  bool operator==(const ServiceManifest&) const = default;
};

// ============================================================================
// Held-out Workload 2: ProtocolBatch
// Deeply nested 5-way std::variant + tiny structs + map<string, vector<Struct>>.
// ============================================================================

struct GridPos {
  std::uint32_t row = 0;
  std::uint32_t col = 0;
  bool operator==(const GridPos&) const = default;
};

struct GridRange {
  GridPos start;
  GridPos end;
  bool operator==(const GridRange&) const = default;
};

struct SourceRef {
  std::string uri;
  GridRange range;
  bool operator==(const SourceRef&) const = default;
};

enum class DiagLevel { info, warning, error, fatal };

struct DiagnosticItem {
  SourceRef loc;
  DiagLevel level = DiagLevel::info;
  std::uint32_t code = 0;
  std::string message;
  std::optional<std::string> hint;
  std::vector<SourceRef> related;
  bool operator==(const DiagnosticItem&) const = default;
};

struct PatchOp {
  GridRange range;
  std::string replacement;
  std::optional<std::uint32_t> priority;
  bool operator==(const PatchOp&) const = default;
};

struct PingPayload {
  std::uint64_t nonce = 0;
  std::uint64_t client_clock_us = 0;
  bool operator==(const PingPayload&) const = default;
};

struct QueryPayload {
  SourceRef target;
  std::string symbol_filter;
  bool include_indirect = false;
  bool operator==(const QueryPayload&) const = default;
};

struct DiagnosticsPayload {
  std::string document_uri;
  std::uint32_t version = 0;
  std::vector<DiagnosticItem> items;
  bool operator==(const DiagnosticsPayload&) const = default;
};

struct EditPayload {
  std::string transaction_id;
  std::map<std::string, std::vector<PatchOp>> file_patches;
  bool operator==(const EditPayload&) const = default;
};

struct StatusPayload {
  std::uint32_t active_workers = 0;
  std::uint32_t queued_jobs = 0;
  float load_avg = 0.0f;
  std::string state_label;
  bool operator==(const StatusPayload&) const = default;
};

using RpcPayload = std::variant<PingPayload, QueryPayload, DiagnosticsPayload,
                                EditPayload, StatusPayload>;

enum class ChannelKind { control, query, diagnostic, mutation };

struct RpcEnvelope {
  std::uint64_t seq = 0;
  std::uint64_t ts_us = 0;
  ChannelKind channel = ChannelKind::control;
  std::optional<std::uint64_t> reply_to;
  std::optional<std::string> trace_id;
  RpcPayload body;
  bool operator==(const RpcEnvelope&) const = default;
};

struct ProtocolBatch {
  std::string session_id;
  std::vector<RpcEnvelope> messages;
  bool operator==(const ProtocolBatch&) const = default;
};

// ============================================================================
// Held-out Workload 3: SensorStream
// Dense std::array<T, N>, std::vector<std::array<float, 4>>, and
// std::vector<std::byte> (rfl::Bytestring -> Cap'n Proto Data).
// ============================================================================

enum class PacketKind { telemetry, calibration, heartbeat, alert };

struct PacketHeader {
  std::uint64_t seq = 0;
  std::uint64_t tick_ns = 0;
  std::uint32_t device_id = 0;
  PacketKind kind = PacketKind::telemetry;
  std::array<std::uint32_t, 4> status_words{};
  bool operator==(const PacketHeader&) const = default;
};

struct SensorPacket {
  PacketHeader header;
  std::array<float, 9> joint_pos{};
  std::array<double, 6> pose{};
  std::vector<std::array<float, 4>> matrix_rows;
  std::vector<std::byte> raw_blob;
  std::optional<std::string> fault_note;
  bool operator==(const SensorPacket&) const = default;
};

struct SensorStream {
  std::string stream_id;
  std::string source_tag;
  std::vector<SensorPacket> packets;
  bool operator==(const SensorStream&) const = default;
};

// ============================================================================
// Held-out Workload 4: HierarchyTree
// Recursive TreeNode with std::vector<TreeNode> + nullable
// std::unique_ptr<TreeNode> + 3-way std::variant.
// ============================================================================

enum class NodeKind { root, group, leaf, alias };

struct LeafMetric {
  double value = 0.0;
  std::uint64_t count = 0;
  std::string unit;
  bool operator==(const LeafMetric&) const = default;
};

struct GroupStats {
  std::uint32_t child_budget = 0;
  double aggregate_weight = 0.0;
  bool sealed = false;
  bool operator==(const GroupStats&) const = default;
};

struct LinkTarget {
  std::uint64_t target_node_id = 0;
  std::string alias_path;
  bool operator==(const LinkTarget&) const = default;
};

using NodePayload = std::variant<LeafMetric, GroupStats, LinkTarget>;

struct TreeNode {
  std::uint64_t node_id = 0;
  std::string name;
  NodeKind kind = NodeKind::group;
  std::optional<std::string> annotation;
  NodePayload payload;
  std::vector<TreeNode> children;
  std::unique_ptr<TreeNode> override_node;

  bool operator==(const TreeNode& other) const {
    if (node_id != other.node_id || name != other.name || kind != other.kind ||
        annotation != other.annotation || payload != other.payload ||
        children != other.children) {
      return false;
    }
    if (static_cast<bool>(override_node) !=
        static_cast<bool>(other.override_node)) {
      return false;
    }
    if (override_node && !(*override_node == *other.override_node)) {
      return false;
    }
    return true;
  }
};

struct HierarchyTree {
  std::string tree_name;
  std::uint32_t max_depth = 0;
  TreeNode root;
  bool operator==(const HierarchyTree&) const = default;
};

// ============================================================================
// Held-out Scale Spec
// ============================================================================

struct HeldoutScaleSpec {
  const char* name;
  std::size_t manifest_endpoints;
  std::size_t protocol_messages;
  std::size_t sensor_packets;
  std::size_t tree_target_nodes;
  std::uint32_t tree_max_depth;
};

// ============================================================================
// Deterministic Generators
// ============================================================================

namespace detail {

inline TransportTuning make_transport_tuning(std::uint64_t& rng) {
  static constexpr const char* kAlpn[] = {"h2", "h3", "http/1.1", "grpc"};
  static constexpr const char* kCiphers[] = {"TLS_AES_256_GCM_SHA384",
                                             "TLS_CHACHA20_POLY1305_SHA256",
                                             "TLS_AES_128_GCM_SHA256"};
  static constexpr const char* kIfaces[] = {"eth0", "eth1", "bond0", "lo"};
  static constexpr const char* kAlgo[] = {"cubic", "bbr2", "reno", "vegas"};

  const std::uint64_t r0 = splitmix64(rng);
  const std::uint64_t r1 = splitmix64(rng);
  const std::uint64_t r2 = splitmix64(rng);

  TransportTuning t;
  t.connect_timeout_ms = static_cast<std::uint32_t>(500 + (r0 % 4500));
  t.idle_timeout_ms = static_cast<std::uint32_t>(15000 + ((r0 >> 12) % 90000));
  t.max_streams = static_cast<std::uint32_t>(32 + ((r0 >> 24) % 992));
  t.read_buffer_kb = static_cast<std::uint32_t>(16 << ((r0 >> 36) % 5));
  t.write_buffer_kb = static_cast<std::uint32_t>(16 << ((r0 >> 40) % 5));
  t.tcp_nodelay = ((r0 >> 44) & 1ULL) == 0;
  t.enable_tls = ((r0 >> 45) & 3ULL) != 0;
  t.alpn_protocol = kAlpn[(r0 >> 48) % 4];

  // Sparse population (~35-45% per optional field).
  if ((r1 % 10) < 4) t.max_session_bytes = 1048576ULL * (1ULL + (r2 % 512));
  if (((r1 >> 4) % 10) < 4) t.keepalive_interval_ms = 5000ULL + (r2 % 55000);
  if (((r1 >> 8) % 10) < 3) t.handshake_deadline_ms = 1000ULL + (r2 % 9000);
  if (((r1 >> 12) % 10) < 4) t.drain_grace_ms = 2000ULL + (r2 % 28000);
  if (((r1 >> 16) % 10) < 3)
    t.max_datagram_kb = static_cast<std::uint32_t>(1 + (r2 % 64));
  if (((r1 >> 20) % 10) < 4)
    t.send_window_kb = static_cast<std::uint32_t>(64 + ((r2 >> 8) % 4096));
  if (((r1 >> 24) % 10) < 4)
    t.recv_window_kb = static_cast<std::uint32_t>(64 + ((r2 >> 16) % 4096));
  if (((r1 >> 28) % 10) < 3)
    t.dscp_mark = static_cast<std::uint32_t>((r2 >> 24) % 64);
  if (((r1 >> 32) % 10) < 4)
    t.bandwidth_headroom = 1.05f + static_cast<float>(r2 % 40) * 0.01f;
  if (((r1 >> 36) % 10) < 3)
    t.loss_threshold = 0.005f + static_cast<float>((r2 >> 4) % 50) * 0.001f;
  if (((r1 >> 40) % 10) < 4) t.enable_zero_rtt = ((r2 >> 30) & 1ULL) != 0;
  if (((r1 >> 44) % 10) < 4) t.enable_compression = ((r2 >> 31) & 1ULL) != 0;
  if (((r1 >> 48) % 10) < 4) t.tls_cipher_suite = kCiphers[(r2 >> 32) % 3];
  if (((r1 >> 52) % 10) < 3) t.bind_interface = kIfaces[(r2 >> 36) % 4];

  if (((r1 >> 56) % 10) < 4) {
    const std::uint64_t rc = splitmix64(rng);
    t.congestion = CongestionProfile{
        .algorithm = kAlgo[rc % 4],
        .initial_cwnd_kb = static_cast<std::uint32_t>(16 + ((rc >> 4) % 128)),
        .max_cwnd_kb = static_cast<std::uint32_t>(1024 + ((rc >> 12) % 16384)),
        .pacing_gain = 1.1f + static_cast<float>((rc >> 24) % 40) * 0.025f,
        .enable_ecn = ((rc >> 32) & 1ULL) != 0,
    };
  }
  if (((r1 >> 60) % 10) < 4) {
    const std::uint64_t rr = splitmix64(rng);
    const std::uint64_t init_ms = 25ULL + (rr % 475);
    t.retry = RetryPolicy{
        .max_attempts = static_cast<std::uint32_t>(1 + ((rr >> 8) % 6)),
        .initial_backoff_ms = init_ms,
        .max_backoff_ms = init_ms * (4ULL + ((rr >> 16) % 16)),
        .jitter_ratio = 0.1f + static_cast<float>((rr >> 24) % 40) * 0.01f,
        .retry_idempotent_only = ((rr >> 32) & 1ULL) == 0,
    };
  }
  return t;
}

inline EndpointConfig make_endpoint_config(std::size_t idx, std::uint64_t& rng,
                                           std::string_view prefix) {
  static constexpr const char* kHeaderKeys[] = {
      "x-region", "x-tier", "x-routing-key", "x-tenant", "x-canary", "cache-ctl"};
  static constexpr const char* kHeaderVals[] = {
      "eu-west", "us-east", "primary", "edge", "v2", "no-store"};
  static constexpr const char* kLimitKeys[] = {
      "rps", "burst", "max_conn", "queue_depth", "in_flight"};
  static constexpr const char* kRouteTags[] = {
      "public", "internal", "cached", "idempotent", "rate-limited", "signed"};

  const std::uint64_t r0 = splitmix64(rng);
  EndpointConfig ep;
  ep.name = std::string(prefix) + "-" + std::to_string(idx);
  ep.address = "10." + std::to_string((idx >> 8) & 0xFFU) + "." +
               std::to_string(idx & 0xFFU) + "." +
               std::to_string(10 + (r0 % 200));
  ep.port = static_cast<std::uint32_t>(8000 + (idx % 2000));

  if ((r0 % 10) < 8) {
    ep.tuning = make_transport_tuning(rng);
  }

  const std::size_t n_routes = 2 + (r0 % 4);
  ep.routes.reserve(n_routes);
  for (std::size_t j = 0; j < n_routes; ++j) {
    const std::uint64_t rr = splitmix64(rng);
    RouteRule rule;
    rule.mode = static_cast<MatchMode>(rr % 4);
    rule.pattern = "/api/v" + std::to_string(1 + (rr % 3)) + "/" + ep.name +
                   "/r" + std::to_string(j);
    if ((rr & 0x3ULL) == 0) {
      rule.rewrite = "/v" + std::to_string(1 + ((rr >> 4) % 3)) + "/op" +
                     std::to_string(j);
    }
    const std::size_t n_tags = 1 + ((rr >> 8) % 3);
    rule.tags.reserve(n_tags);
    for (std::size_t k = 0; k < n_tags; ++k) {
      rule.tags.emplace_back(kRouteTags[(rr + k) % 6]);
    }
    ep.routes.push_back(std::move(rule));
  }

  const std::size_t n_headers = 3 + ((r0 >> 8) % 4);
  for (std::size_t h = 0; h < n_headers; ++h) {
    ep.headers.emplace(kHeaderKeys[h % 6],
                       std::string(kHeaderVals[(r0 + h) % 6]) + "-" +
                           std::to_string((idx + h) % 16));
  }

  const std::size_t n_limits = 3 + ((r0 >> 16) % 3);
  for (std::size_t l = 0; l < n_limits; ++l) {
    const std::int32_t sign = (l == 4 && ((r0 >> 20) & 1ULL)) ? -1 : 1;
    ep.limits.emplace(kLimitKeys[l % 5],
                      sign * static_cast<std::int32_t>(100 + ((r0 + l * 37) % 5000)));
  }

  if (((r0 >> 24) & 1ULL) == 0) {
    std::vector<std::string> al;
    const std::size_t n_al = 2 + ((r0 >> 28) % 3);
    al.reserve(n_al);
    for (std::size_t a = 0; a < n_al; ++a) {
      al.push_back("192.168." + std::to_string((idx + a) % 256) + ".0/24");
    }
    ep.allow_list = std::move(al);
  }

  return ep;
}

inline GridRange make_grid_range(std::uint64_t r) noexcept {
  const std::uint32_t row = static_cast<std::uint32_t>(1 + (r % 4000));
  const std::uint32_t col = static_cast<std::uint32_t>((r >> 16) % 120);
  const std::uint32_t row_delta = static_cast<std::uint32_t>((r >> 24) % 4);
  const std::uint32_t end_col =
      (row_delta == 0) ? (col + 1U + static_cast<std::uint32_t>((r >> 28) % 32))
                       : static_cast<std::uint32_t>((r >> 28) % 80);
  return GridRange{
      .start = GridPos{.row = row, .col = col},
      .end = GridPos{.row = row + row_delta, .col = end_col},
  };
}

inline TreeNode make_tree_node_recursive(std::uint64_t& next_id,
                                         std::size_t& remaining,
                                         std::uint32_t depth,
                                         std::uint32_t max_depth,
                                         std::uint64_t& rng,
                                         bool is_override) {
  static constexpr const char* kUnits[] = {"ms", "kb", "ops", "pct", "watts"};

  const std::uint64_t id = next_id++;
  const std::uint64_t r0 = splitmix64(rng);
  const std::uint64_t r1 = splitmix64(rng);

  TreeNode node;
  node.node_id = id;
  node.name = (is_override ? "ovr-" : "node-") + std::to_string(depth) + "-" +
              std::to_string(id);
  if ((r0 % 5) == 0) {
    node.annotation = "meta-" + std::to_string(id % 256) + "-d" +
                      std::to_string(depth);
  }

  const bool can_branch =
      (!is_override) && (depth < max_depth) && (remaining > 0);
  if (depth == 0) {
    node.kind = NodeKind::root;
  } else if (can_branch && ((r0 >> 8) % 10) < 7) {
    node.kind = NodeKind::group;
  } else if (((r0 >> 12) % 6) == 0) {
    node.kind = NodeKind::alias;
  } else {
    node.kind = NodeKind::leaf;
  }

  switch (node.kind) {
    case NodeKind::root:
    case NodeKind::group:
      node.payload = GroupStats{
          .child_budget = static_cast<std::uint32_t>(2 + (r1 % 16)),
          .aggregate_weight = 1.0 + static_cast<double>(r1 % 10000) * 0.05,
          .sealed = ((r1 >> 20) & 1ULL) != 0,
      };
      break;
    case NodeKind::leaf:
      node.payload = LeafMetric{
          .value = -50.0 + static_cast<double>(r1 % 20000) * 0.01,
          .count = 1ULL + ((r1 >> 16) % 50000),
          .unit = kUnits[(r1 >> 32) % 5],
      };
      break;
    case NodeKind::alias:
      node.payload = LinkTarget{
          .target_node_id = (id > 1) ? (1ULL + (r1 % (id - 1))) : 1ULL,
          .alias_path = "/root/sub/" + std::to_string(r1 % 128),
      };
      break;
  }

  // Optional nullable override_node (~12% of non-override nodes when depth <
  // max_depth and budget remains).
  if (!is_override && depth < max_depth && remaining > 0 &&
      ((r0 >> 20) % 8) == 0) {
    --remaining;
    node.override_node = std::make_unique<TreeNode>(make_tree_node_recursive(
        next_id, remaining, depth + 1, max_depth, rng, /*is_override=*/true));
  }

  return node;
}

}  // namespace detail

inline ServiceManifest make_service_manifest(
    std::size_t endpoint_count, std::uint64_t seed = 0x20a1c4f0ULL) {
  std::uint64_t rng = seed ^ (endpoint_count * 0x9e3779b97f4a7c15ULL);
  ServiceManifest m;
  m.manifest_id = "svc-manifest-" + std::to_string(endpoint_count);
  m.environment = "production-eu";
  m.revision = 1000ULL + endpoint_count;
  m.defaults = detail::make_transport_tuning(rng);

  for (std::size_t i = 0; i < endpoint_count; ++i) {
    auto ep = detail::make_endpoint_config(i, rng, "svc");
    std::string key = ep.name;
    m.endpoints.emplace(std::move(key), std::move(ep));
  }

  const std::size_t fb_count = std::min<std::size_t>(
      32, std::max<std::size_t>(4, endpoint_count / 32));
  m.fallback_chain.reserve(fb_count);
  for (std::size_t i = 0; i < fb_count; ++i) {
    m.fallback_chain.push_back(detail::make_endpoint_config(i, rng, "fb"));
  }
  return m;
}

inline ProtocolBatch make_protocol_batch(std::size_t message_count,
                                         std::uint64_t seed = 0x4b93d120ULL) {
  static constexpr const char* kUris[] = {
      "file:///ws/src/core/engine.cpp", "file:///ws/src/net/codec.cpp",
      "file:///ws/src/store/index.cpp", "file:///ws/include/api/types.hpp",
      "file:///ws/src/util/hash.cpp",   "file:///ws/src/sched/queue.cpp"};
  static constexpr const char* kDiagMsgs[] = {
      "narrowing conversion detected", "unused local declaration",
      "unreachable branch in switch",  "implicit capture by copy",
      "shadowed member identifier",    "missing return statement"};
  static constexpr const char* kStateLabels[] = {"ready", "busy", "draining",
                                                 "warming"};

  std::uint64_t rng = seed ^ (message_count * 0xbf58476d1ce4e5b9ULL);
  ProtocolBatch batch;
  batch.session_id = "rpc-sess-" + std::to_string(message_count);
  batch.messages.reserve(message_count);

  std::uint64_t ts = 1733500000000000ULL;
  for (std::size_t i = 0; i < message_count; ++i) {
    const std::uint64_t r0 = splitmix64(rng);
    const std::uint64_t r1 = splitmix64(rng);
    ts += 25ULL + (r0 & 0x3FFULL);

    RpcEnvelope env;
    env.seq = static_cast<std::uint64_t>(i + 1);
    env.ts_us = ts;
    env.channel = static_cast<ChannelKind>(r0 % 4);
    if (i > 0 && ((r0 >> 4) % 3) == 0) {
      env.reply_to = static_cast<std::uint64_t>(1 + (r1 % i));
    }
    if (((r0 >> 8) % 4) == 0) {
      env.trace_id = "tr-" + std::to_string(r1 & 0xFFFFFFULL);
    }

    const std::size_t kind_bucket = (r0 >> 16) % 20;
    if (kind_bucket < 5) {
      env.body = PingPayload{
          .nonce = r1,
          .client_clock_us = ts - (r0 & 0xFFULL),
      };
    } else if (kind_bucket < 10) {
      env.body = QueryPayload{
          .target =
              SourceRef{
                  .uri = kUris[r1 % 6],
                  .range = detail::make_grid_range(r1 >> 4),
              },
          .symbol_filter = "sym_" + std::to_string((r1 >> 20) % 512),
          .include_indirect = ((r1 >> 32) & 1ULL) != 0,
      };
    } else if (kind_bucket < 14) {
      DiagnosticsPayload dp;
      dp.document_uri = kUris[r1 % 6];
      dp.version = static_cast<std::uint32_t>(1 + ((r1 >> 8) % 200));
      const std::size_t n_items = 1 + ((r1 >> 16) % 3);
      dp.items.reserve(n_items);
      for (std::size_t d = 0; d < n_items; ++d) {
        const std::uint64_t rd = splitmix64(rng);
        DiagnosticItem item;
        item.loc = SourceRef{
            .uri = dp.document_uri,
            .range = detail::make_grid_range(rd),
        };
        item.level = static_cast<DiagLevel>((rd >> 4) % 4);
        item.code = static_cast<std::uint32_t>(1000 + ((rd >> 8) % 900));
        item.message = kDiagMsgs[(rd >> 16) % 6];
        if (((rd >> 24) % 3) == 0) {
          item.hint = "apply explicit cast or attribute";
        }
        const std::size_t n_rel = (rd >> 28) % 3;
        item.related.reserve(n_rel);
        for (std::size_t k = 0; k < n_rel; ++k) {
          item.related.push_back(SourceRef{
              .uri = kUris[(rd + k) % 6],
              .range = detail::make_grid_range(rd ^ (k * 0x12345ULL)),
          });
        }
        dp.items.push_back(std::move(item));
      }
      env.body = std::move(dp);
    } else if (kind_bucket < 17) {
      EditPayload ep;
      ep.transaction_id = "tx-" + std::to_string(env.seq);
      const std::size_t n_files = 1 + ((r1 >> 8) % 2);
      for (std::size_t f = 0; f < n_files; ++f) {
        const std::uint64_t rf = splitmix64(rng);
        std::vector<PatchOp> ops;
        const std::size_t n_ops = 1 + (rf % 3);
        ops.reserve(n_ops);
        for (std::size_t p = 0; p < n_ops; ++p) {
          const std::uint64_t rp = splitmix64(rng);
          PatchOp op;
          op.range = detail::make_grid_range(rp);
          op.replacement = "val_" + std::to_string(rp % 10000);
          if ((rp & 1ULL) == 0) {
            op.priority = static_cast<std::uint32_t>(1 + ((rp >> 8) % 10));
          }
          ops.push_back(std::move(op));
        }
        ep.file_patches.emplace(kUris[(r1 + f) % 6], std::move(ops));
      }
      env.body = std::move(ep);
    } else {
      env.body = StatusPayload{
          .active_workers = static_cast<std::uint32_t>(1 + (r1 % 64)),
          .queued_jobs = static_cast<std::uint32_t>((r1 >> 8) % 4096),
          .load_avg = 0.1f + static_cast<float>((r1 >> 20) % 1600) * 0.01f,
          .state_label = kStateLabels[(r1 >> 32) % 4],
      };
    }

    batch.messages.push_back(std::move(env));
  }
  return batch;
}

inline SensorStream make_sensor_stream(std::size_t packet_count,
                                       std::uint64_t seed = 0x8d4e1177ULL) {
  std::uint64_t rng = seed ^ (packet_count * 0x94d049bb133111ebULL);
  SensorStream stream;
  stream.stream_id = "sensor-bus-" + std::to_string(packet_count);
  stream.source_tag = "cell-rig-07";
  stream.packets.reserve(packet_count);

  std::uint64_t tick = 1733600000000000000ULL;
  for (std::size_t i = 0; i < packet_count; ++i) {
    const std::uint64_t r0 = splitmix64(rng);
    const std::uint64_t r1 = splitmix64(rng);
    tick += 1000000ULL + (r0 & 0xFFFFULL);

    SensorPacket pkt;
    pkt.header.seq = static_cast<std::uint64_t>(i + 1);
    pkt.header.tick_ns = tick;
    pkt.header.device_id = static_cast<std::uint32_t>(100 + (i % 32));
    pkt.header.kind = static_cast<PacketKind>(r0 % 4);
    for (std::size_t w = 0; w < 4; ++w) {
      pkt.header.status_words[w] =
          static_cast<std::uint32_t>((r0 >> (w * 16)) ^ (r1 >> (w * 8)));
    }

    for (std::size_t j = 0; j < 9; ++j) {
      const std::uint64_t rj = splitmix64(rng);
      pkt.joint_pos[j] =
          -3.14159f + static_cast<float>(rj % 62832) * 0.0001f;
    }
    for (std::size_t p = 0; p < 6; ++p) {
      const std::uint64_t rp = splitmix64(rng);
      pkt.pose[p] = -10.0 + static_cast<double>(rp % 200000) * 0.0001;
    }

    const std::size_t n_rows = 2 + (r0 % 3);  // 2..4 rows of 4 floats
    pkt.matrix_rows.reserve(n_rows);
    for (std::size_t row = 0; row < n_rows; ++row) {
      const std::uint64_t rm = splitmix64(rng);
      std::array<float, 4> vals{};
      for (std::size_t c = 0; c < 4; ++c) {
        vals[c] = -1.0f +
                  static_cast<float>((rm >> (c * 16)) & 0xFFFFULL) * 0.00003f;
      }
      pkt.matrix_rows.push_back(vals);
    }

    const std::size_t blob_len = 24 + static_cast<std::size_t>((r1 >> 16) % 49);
    pkt.raw_blob.resize(blob_len);
    std::uint64_t bstate = r1;
    for (std::size_t b = 0; b < blob_len; ++b) {
      if ((b & 7U) == 0) bstate = splitmix64(rng);
      pkt.raw_blob[b] = static_cast<std::byte>((bstate >> ((b & 7U) * 8)) & 0xFFU);
    }

    if (((r0 >> 24) % 10) == 0) {
      pkt.fault_note = "sensor-warn-dev-" + std::to_string(pkt.header.device_id);
    }

    stream.packets.push_back(std::move(pkt));
  }
  return stream;
}

inline HierarchyTree make_hierarchy_tree(std::size_t target_nodes,
                                         std::uint32_t max_depth,
                                         std::uint64_t seed = 0x6f21ab09ULL) {
  std::uint64_t rng = seed ^ (target_nodes * 0x100000001b3ULL);
  HierarchyTree tree;
  tree.tree_name = "hierarchy-" + std::to_string(target_nodes);
  tree.max_depth = max_depth;

  std::uint64_t next_id = 1;
  std::size_t remaining = (target_nodes > 0) ? (target_nodes - 1) : 0;

  // Build breadth-first using raw pointers into stable vectors? No, vectors
  // reallocate on push_back. Instead, compute per-subtree node budgets
  // top-down recursively so every node is built cleanly in place and depth is
  // strictly <= max_depth!
  auto build_subtree = [&](auto&& self, std::size_t budget,
                           std::uint32_t depth) -> TreeNode {
    std::size_t local_rem = (budget > 0) ? (budget - 1) : 0;
    TreeNode node = detail::make_tree_node_recursive(
        next_id, local_rem, depth, max_depth, rng, /*is_override=*/false);

    if (local_rem == 0 || depth >= max_depth) {
      return node;
    }

    // Force internal nodes with remaining budget to be root/group.
    if (node.kind != NodeKind::root && node.kind != NodeKind::group) {
      node.kind = NodeKind::group;
      const std::uint64_t r = splitmix64(rng);
      node.payload = GroupStats{
          .child_budget = static_cast<std::uint32_t>(local_rem),
          .aggregate_weight = 1.0 + static_cast<double>(r % 10000) * 0.05,
          .sealed = ((r >> 16) & 1ULL) != 0,
      };
    }

    // Pick branching factor so target_nodes distributes evenly within max_depth.
    std::size_t fanout = 4;
    if (depth == 0) {
      fanout = (target_nodes >= 10000) ? 8 : 5;
    } else if (depth == max_depth - 1) {
      fanout = local_rem;
    } else {
      const std::uint64_t r = splitmix64(rng);
      fanout = 3 + (r % 5);  // 3..7 children
    }
    if (fanout > local_rem) fanout = local_rem;
    if (fanout == 0) fanout = 1;

    node.children.reserve(fanout);
    std::size_t base_share = local_rem / fanout;
    std::size_t extra = local_rem % fanout;
    for (std::size_t c = 0; c < fanout; ++c) {
      const std::size_t child_budget = base_share + (c < extra ? 1 : 0);
      node.children.push_back(self(self, child_budget, depth + 1));
    }
    return node;
  };

  (void)remaining;
  tree.root = build_subtree(build_subtree, target_nodes, 0);
  return tree;
}

inline std::size_t count_tree_nodes(const TreeNode& node) noexcept {
  std::size_t n = 1;
  for (const auto& c : node.children) {
    n += count_tree_nodes(c);
  }
  if (node.override_node) {
    n += count_tree_nodes(*node.override_node);
  }
  return n;
}

// ============================================================================
// Deterministic 64-bit BatchDigest Computation (Must Match Zero-Copy Traversal)
// ============================================================================

namespace detail {

inline void mix_transport_tuning(BatchDigest& d,
                                 const TransportTuning& t) noexcept {
  d.mix_u32(t.connect_timeout_ms);
  d.mix_u32(t.idle_timeout_ms);
  d.mix_u32(t.max_streams);
  d.mix_u32(t.read_buffer_kb);
  d.mix_u32(t.write_buffer_kb);
  d.mix_bool(t.tcp_nodelay);
  d.mix_bool(t.enable_tls);
  d.mix_str(t.alpn_protocol);

  auto mix_opt_u64 = [&](const std::optional<std::uint64_t>& v) {
    d.mix_bool(v.has_value());
    if (v) d.mix_u64(*v);
  };
  auto mix_opt_u32 = [&](const std::optional<std::uint32_t>& v) {
    d.mix_bool(v.has_value());
    if (v) d.mix_u32(*v);
  };
  auto mix_opt_f32 = [&](const std::optional<float>& v) {
    d.mix_bool(v.has_value());
    if (v) d.mix_f32(*v);
  };
  auto mix_opt_bool = [&](const std::optional<bool>& v) {
    d.mix_bool(v.has_value());
    if (v) d.mix_bool(*v);
  };
  auto mix_opt_str = [&](const std::optional<std::string>& v) {
    d.mix_bool(v.has_value());
    if (v) d.mix_str(*v);
  };

  mix_opt_u64(t.max_session_bytes);
  mix_opt_u64(t.keepalive_interval_ms);
  mix_opt_u64(t.handshake_deadline_ms);
  mix_opt_u64(t.drain_grace_ms);
  mix_opt_u32(t.max_datagram_kb);
  mix_opt_u32(t.send_window_kb);
  mix_opt_u32(t.recv_window_kb);
  mix_opt_u32(t.dscp_mark);
  mix_opt_f32(t.bandwidth_headroom);
  mix_opt_f32(t.loss_threshold);
  mix_opt_bool(t.enable_zero_rtt);
  mix_opt_bool(t.enable_compression);
  mix_opt_str(t.tls_cipher_suite);
  mix_opt_str(t.bind_interface);

  d.mix_bool(t.congestion.has_value());
  if (t.congestion) {
    d.mix_str(t.congestion->algorithm);
    d.mix_u32(t.congestion->initial_cwnd_kb);
    d.mix_u32(t.congestion->max_cwnd_kb);
    d.mix_f32(t.congestion->pacing_gain);
    d.mix_bool(t.congestion->enable_ecn);
  }
  d.mix_bool(t.retry.has_value());
  if (t.retry) {
    d.mix_u32(t.retry->max_attempts);
    d.mix_u64(t.retry->initial_backoff_ms);
    d.mix_u64(t.retry->max_backoff_ms);
    d.mix_f32(t.retry->jitter_ratio);
    d.mix_bool(t.retry->retry_idempotent_only);
  }
}

inline void mix_endpoint_config(BatchDigest& d,
                                const EndpointConfig& ep) noexcept {
  d.record_count += 1;
  d.mix_str(ep.name);
  d.mix_str(ep.address);
  d.mix_u32(ep.port);
  d.mix_bool(ep.tuning.has_value());
  if (ep.tuning) mix_transport_tuning(d, *ep.tuning);

  d.mix_u64(ep.routes.size());
  for (const auto& r : ep.routes) {
    d.mix_u32(static_cast<std::uint32_t>(r.mode));
    d.mix_str(r.pattern);
    d.mix_bool(r.rewrite.has_value());
    if (r.rewrite) d.mix_str(*r.rewrite);
    d.mix_u64(r.tags.size());
    for (const auto& tag : r.tags) d.mix_str(tag);
  }

  d.mix_u64(ep.headers.size());
  for (const auto& [k, v] : ep.headers) {
    d.mix_str(k);
    d.mix_str(v);
  }

  d.mix_u64(ep.limits.size());
  for (const auto& [k, v] : ep.limits) {
    d.mix_str(k);
    d.mix_i32(v);
  }

  d.mix_bool(ep.allow_list.has_value());
  if (ep.allow_list) {
    d.mix_u64(ep.allow_list->size());
    for (const auto& entry : *ep.allow_list) d.mix_str(entry);
  }
}

inline void mix_grid_range(BatchDigest& d, const GridRange& r) noexcept {
  d.mix_u32(r.start.row);
  d.mix_u32(r.start.col);
  d.mix_u32(r.end.row);
  d.mix_u32(r.end.col);
}

inline void mix_source_ref(BatchDigest& d, const SourceRef& ref) noexcept {
  d.mix_str(ref.uri);
  mix_grid_range(d, ref.range);
}

inline void mix_tree_node(BatchDigest& d, const TreeNode& n) noexcept {
  d.record_count += 1;
  d.mix_u64(n.node_id);
  d.mix_str(n.name);
  d.mix_u32(static_cast<std::uint32_t>(n.kind));
  d.mix_bool(n.annotation.has_value());
  if (n.annotation) d.mix_str(*n.annotation);

  d.mix_u64(n.payload.index());
  std::visit(
      [&](const auto& p) {
        using T = std::decay_t<decltype(p)>;
        if constexpr (std::is_same_v<T, LeafMetric>) {
          d.mix_f64(p.value);
          d.mix_u64(p.count);
          d.mix_str(p.unit);
        } else if constexpr (std::is_same_v<T, GroupStats>) {
          d.mix_u32(p.child_budget);
          d.mix_f64(p.aggregate_weight);
          d.mix_bool(p.sealed);
        } else {
          d.mix_u64(p.target_node_id);
          d.mix_str(p.alias_path);
        }
      },
      n.payload);

  d.mix_u64(n.children.size());
  for (const auto& c : n.children) {
    mix_tree_node(d, c);
  }

  d.mix_bool(static_cast<bool>(n.override_node));
  if (n.override_node) {
    mix_tree_node(d, *n.override_node);
  }
}

}  // namespace detail

inline BatchDigest compute_digest(const ServiceManifest& m) noexcept {
  BatchDigest d;
  d.mix_str(m.manifest_id);
  d.mix_str(m.environment);
  d.mix_u64(m.revision);
  d.mix_bool(m.defaults.has_value());
  if (m.defaults) detail::mix_transport_tuning(d, *m.defaults);

  d.mix_u64(m.endpoints.size());
  for (const auto& [k, ep] : m.endpoints) {
    d.mix_str(k);
    detail::mix_endpoint_config(d, ep);
  }

  d.mix_u64(m.fallback_chain.size());
  for (const auto& ep : m.fallback_chain) {
    detail::mix_endpoint_config(d, ep);
  }
  return d;
}

inline BatchDigest compute_digest(const ProtocolBatch& b) noexcept {
  BatchDigest d;
  d.mix_str(b.session_id);
  d.mix_u64(b.messages.size());
  d.record_count = b.messages.size();
  for (const auto& env : b.messages) {
    d.mix_u64(env.seq);
    d.mix_u64(env.ts_us);
    d.mix_u32(static_cast<std::uint32_t>(env.channel));
    d.mix_bool(env.reply_to.has_value());
    if (env.reply_to) d.mix_u64(*env.reply_to);
    d.mix_bool(env.trace_id.has_value());
    if (env.trace_id) d.mix_str(*env.trace_id);

    d.mix_u64(env.body.index());
    std::visit(
        [&](const auto& p) {
          using T = std::decay_t<decltype(p)>;
          if constexpr (std::is_same_v<T, PingPayload>) {
            d.mix_u64(p.nonce);
            d.mix_u64(p.client_clock_us);
          } else if constexpr (std::is_same_v<T, QueryPayload>) {
            detail::mix_source_ref(d, p.target);
            d.mix_str(p.symbol_filter);
            d.mix_bool(p.include_indirect);
          } else if constexpr (std::is_same_v<T, DiagnosticsPayload>) {
            d.mix_str(p.document_uri);
            d.mix_u32(p.version);
            d.mix_u64(p.items.size());
            for (const auto& item : p.items) {
              detail::mix_source_ref(d, item.loc);
              d.mix_u32(static_cast<std::uint32_t>(item.level));
              d.mix_u32(item.code);
              d.mix_str(item.message);
              d.mix_bool(item.hint.has_value());
              if (item.hint) d.mix_str(*item.hint);
              d.mix_u64(item.related.size());
              for (const auto& rel : item.related) {
                detail::mix_source_ref(d, rel);
              }
            }
          } else if constexpr (std::is_same_v<T, EditPayload>) {
            d.mix_str(p.transaction_id);
            d.mix_u64(p.file_patches.size());
            for (const auto& [path, ops] : p.file_patches) {
              d.mix_str(path);
              d.mix_u64(ops.size());
              for (const auto& op : ops) {
                detail::mix_grid_range(d, op.range);
                d.mix_str(op.replacement);
                d.mix_bool(op.priority.has_value());
                if (op.priority) d.mix_u32(*op.priority);
              }
            }
          } else {
            d.mix_u32(p.active_workers);
            d.mix_u32(p.queued_jobs);
            d.mix_f32(p.load_avg);
            d.mix_str(p.state_label);
          }
        },
        env.body);
  }
  return d;
}

inline BatchDigest compute_digest(const SensorStream& s) noexcept {
  BatchDigest d;
  d.mix_str(s.stream_id);
  d.mix_str(s.source_tag);
  d.mix_u64(s.packets.size());
  d.record_count = s.packets.size();
  for (const auto& pkt : s.packets) {
    d.mix_u64(pkt.header.seq);
    d.mix_u64(pkt.header.tick_ns);
    d.mix_u32(pkt.header.device_id);
    d.mix_u32(static_cast<std::uint32_t>(pkt.header.kind));
    for (std::uint32_t w : pkt.header.status_words) d.mix_u32(w);
    for (float v : pkt.joint_pos) d.mix_f32(v);
    for (double v : pkt.pose) d.mix_f64(v);
    d.mix_u64(pkt.matrix_rows.size());
    for (const auto& row : pkt.matrix_rows) {
      for (float v : row) d.mix_f32(v);
    }
    d.mix_bytes(pkt.raw_blob.data(), pkt.raw_blob.size());
    d.mix_bool(pkt.fault_note.has_value());
    if (pkt.fault_note) d.mix_str(*pkt.fault_note);
  }
  return d;
}

inline BatchDigest compute_digest(const HierarchyTree& t) noexcept {
  BatchDigest d;
  d.mix_str(t.tree_name);
  d.mix_u32(t.max_depth);
  detail::mix_tree_node(d, t.root);
  return d;
}

}  // namespace wb_capnp
