#include "heldout_rfl.hpp"

#include <chrono>
#include <optional>
#include <rfl.hpp>
#include <rfl/capnproto.hpp>
#include <stdexcept>
#include <string>

namespace wb_capnp {
namespace {

std::optional<rfl::capnproto::Schema<ServiceManifest>> g_manifest_schema;
std::optional<rfl::capnproto::Schema<ProtocolBatch>> g_protocol_schema;
std::optional<rfl::capnproto::Schema<SensorStream>> g_sensor_schema;
std::optional<rfl::capnproto::Schema<HierarchyTree>> g_tree_schema;

const rfl::capnproto::Schema<ServiceManifest>& get_manifest_schema() {
  if (!g_manifest_schema.has_value()) {
    g_manifest_schema = rfl::capnproto::to_schema<ServiceManifest>();
  }
  return *g_manifest_schema;
}

const rfl::capnproto::Schema<ProtocolBatch>& get_protocol_schema() {
  if (!g_protocol_schema.has_value()) {
    g_protocol_schema = rfl::capnproto::to_schema<ProtocolBatch>();
  }
  return *g_protocol_schema;
}

const rfl::capnproto::Schema<SensorStream>& get_sensor_schema() {
  if (!g_sensor_schema.has_value()) {
    g_sensor_schema = rfl::capnproto::to_schema<SensorStream>();
  }
  return *g_sensor_schema;
}

const rfl::capnproto::Schema<HierarchyTree>& get_tree_schema() {
  if (!g_tree_schema.has_value()) {
    g_tree_schema = rfl::capnproto::to_schema<HierarchyTree>();
  }
  return *g_tree_schema;
}

#ifdef WB_CAPNP_HAS_UNPACKED
template <class T, class SchemaT>
kj::Array<capnp::word> call_write_unpacked(const T& obj, const SchemaT& schema,
                                           std::size_t word_hint) {
  if constexpr (requires {
                  rfl::capnproto::write_unpacked(obj, schema, word_hint);
                }) {
    return rfl::capnproto::write_unpacked(obj, schema, word_hint);
  } else {
    (void)word_hint;
    return rfl::capnproto::write_unpacked(obj, schema);
  }
}
#endif

#ifdef WB_CAPNP_HAS_VIEW
void traverse_transport_tuning_view(
    BatchDigest& d, rfl::capnproto::StructView<TransportTuning> t) {
  d.mix_u32(t.get<"connect_timeout_ms">());
  d.mix_u32(t.get<"idle_timeout_ms">());
  d.mix_u32(t.get<"max_streams">());
  d.mix_u32(t.get<"read_buffer_kb">());
  d.mix_u32(t.get<"write_buffer_kb">());
  d.mix_bool(t.get<"tcp_nodelay">());
  d.mix_bool(t.get<"enable_tls">());
  d.mix_str(t.get<"alpn_protocol">());

  auto mix_opt_u64 = [&](const auto& v) {
    d.mix_bool(v.has_value());
    if (v) d.mix_u64(*v);
  };
  auto mix_opt_u32 = [&](const auto& v) {
    d.mix_bool(v.has_value());
    if (v) d.mix_u32(*v);
  };
  auto mix_opt_f32 = [&](const auto& v) {
    d.mix_bool(v.has_value());
    if (v) d.mix_f32(*v);
  };
  auto mix_opt_bool = [&](const auto& v) {
    d.mix_bool(v.has_value());
    if (v) d.mix_bool(*v);
  };
  auto mix_opt_str = [&](const auto& v) {
    d.mix_bool(v.has_value());
    if (v) d.mix_str(*v);
  };

  mix_opt_u64(t.get<"max_session_bytes">());
  mix_opt_u64(t.get<"keepalive_interval_ms">());
  mix_opt_u64(t.get<"handshake_deadline_ms">());
  mix_opt_u64(t.get<"drain_grace_ms">());
  mix_opt_u32(t.get<"max_datagram_kb">());
  mix_opt_u32(t.get<"send_window_kb">());
  mix_opt_u32(t.get<"recv_window_kb">());
  mix_opt_u32(t.get<"dscp_mark">());
  mix_opt_f32(t.get<"bandwidth_headroom">());
  mix_opt_f32(t.get<"loss_threshold">());
  mix_opt_bool(t.get<"enable_zero_rtt">());
  mix_opt_bool(t.get<"enable_compression">());
  mix_opt_str(t.get<"tls_cipher_suite">());
  mix_opt_str(t.get<"bind_interface">());

  auto cong = t.get<"congestion">();
  d.mix_bool(cong.has_value());
  if (cong) {
    d.mix_str(cong->get<"algorithm">());
    d.mix_u32(cong->get<"initial_cwnd_kb">());
    d.mix_u32(cong->get<"max_cwnd_kb">());
    d.mix_f32(cong->get<"pacing_gain">());
    d.mix_bool(cong->get<"enable_ecn">());
  }

  auto retry = t.get<"retry">();
  d.mix_bool(retry.has_value());
  if (retry) {
    d.mix_u32(retry->get<"max_attempts">());
    d.mix_u64(retry->get<"initial_backoff_ms">());
    d.mix_u64(retry->get<"max_backoff_ms">());
    d.mix_f32(retry->get<"jitter_ratio">());
    d.mix_bool(retry->get<"retry_idempotent_only">());
  }
}

void traverse_endpoint_config_view(
    BatchDigest& d, rfl::capnproto::StructView<EndpointConfig> ep) {
  d.record_count += 1;
  d.mix_str(ep.get<"name">());
  d.mix_str(ep.get<"address">());
  d.mix_u32(ep.get<"port">());

  auto tuning = ep.get<"tuning">();
  d.mix_bool(tuning.has_value());
  if (tuning) traverse_transport_tuning_view(d, *tuning);

  auto routes = ep.get<"routes">();
  d.mix_u64(routes.size());
  for (auto r : routes) {
    d.mix_u32(static_cast<std::uint32_t>(r.get<"mode">()));
    d.mix_str(r.get<"pattern">());
    auto rw = r.get<"rewrite">();
    d.mix_bool(rw.has_value());
    if (rw) d.mix_str(*rw);
    auto tags = r.get<"tags">();
    d.mix_u64(tags.size());
    for (auto tag : tags) d.mix_str(tag);
  }

  auto headers = ep.get<"headers">();
  d.mix_u64(headers.size());
  for (auto kv : headers) {
    d.mix_str(kv.key());
    d.mix_str(kv.value());
  }

  auto limits = ep.get<"limits">();
  d.mix_u64(limits.size());
  for (auto kv : limits) {
    d.mix_str(kv.key());
    d.mix_i32(kv.value());
  }

  auto al = ep.get<"allow_list">();
  d.mix_bool(al.has_value());
  if (al) {
    d.mix_u64(al->size());
    for (auto s : *al) d.mix_str(s);
  }
}

BatchDigest traverse_manifest_view(
    rfl::capnproto::StructView<ServiceManifest> root) {
  BatchDigest d;
  d.mix_str(root.get<"manifest_id">());
  d.mix_str(root.get<"environment">());
  d.mix_u64(root.get<"revision">());
  auto def = root.get<"defaults">();
  d.mix_bool(def.has_value());
  if (def) traverse_transport_tuning_view(d, *def);

  auto eps = root.get<"endpoints">();
  d.mix_u64(eps.size());
  for (auto entry : eps) {
    d.mix_str(entry.key());
    traverse_endpoint_config_view(d, entry.value());
  }

  auto fb = root.get<"fallback_chain">();
  d.mix_u64(fb.size());
  for (auto ep : fb) {
    traverse_endpoint_config_view(d, ep);
  }
  return d;
}

void traverse_grid_range_view(BatchDigest& d,
                              rfl::capnproto::StructView<GridRange> r) {
  auto st = r.get<"start">();
  d.mix_u32(st.get<"row">());
  d.mix_u32(st.get<"col">());
  auto en = r.get<"end">();
  d.mix_u32(en.get<"row">());
  d.mix_u32(en.get<"col">());
}

void traverse_source_ref_view(BatchDigest& d,
                              rfl::capnproto::StructView<SourceRef> ref) {
  d.mix_str(ref.get<"uri">());
  traverse_grid_range_view(d, ref.get<"range">());
}

BatchDigest traverse_protocol_view(
    rfl::capnproto::StructView<ProtocolBatch> root) {
  BatchDigest d;
  d.mix_str(root.get<"session_id">());
  auto msgs = root.get<"messages">();
  d.mix_u64(msgs.size());
  d.record_count = msgs.size();
  for (auto env : msgs) {
    d.mix_u64(env.get<"seq">());
    d.mix_u64(env.get<"ts_us">());
    d.mix_u32(static_cast<std::uint32_t>(env.get<"channel">()));
    auto reply = env.get<"reply_to">();
    d.mix_bool(reply.has_value());
    if (reply) d.mix_u64(*reply);
    auto trace = env.get<"trace_id">();
    d.mix_bool(trace.has_value());
    if (trace) d.mix_str(*trace);

    auto body = env.get<"body">();
    switch (body.index()) {
      case 0: {
        d.mix_u64(0);
        auto b = body.template get<0>();
        d.mix_u64(b.template get<"nonce">());
        d.mix_u64(b.template get<"client_clock_us">());
        break;
      }
      case 1: {
        d.mix_u64(1);
        auto b = body.template get<1>();
        traverse_source_ref_view(d, b.template get<"target">());
        d.mix_str(b.template get<"symbol_filter">());
        d.mix_bool(b.template get<"include_indirect">());
        break;
      }
      case 2: {
        d.mix_u64(2);
        auto b = body.template get<2>();
        d.mix_str(b.template get<"document_uri">());
        d.mix_u32(b.template get<"version">());
        auto items = b.template get<"items">();
        d.mix_u64(items.size());
        for (auto it : items) {
          traverse_source_ref_view(d, it.template get<"loc">());
          d.mix_u32(static_cast<std::uint32_t>(it.template get<"level">()));
          d.mix_u32(it.template get<"code">());
          d.mix_str(it.template get<"message">());
          auto hint = it.template get<"hint">();
          d.mix_bool(hint.has_value());
          if (hint) d.mix_str(*hint);
          auto rel = it.template get<"related">();
          d.mix_u64(rel.size());
          for (auto sr : rel) traverse_source_ref_view(d, sr);
        }
        break;
      }
      case 3: {
        d.mix_u64(3);
        auto b = body.template get<3>();
        d.mix_str(b.template get<"transaction_id">());
        auto patches = b.template get<"file_patches">();
        d.mix_u64(patches.size());
        for (auto entry : patches) {
          d.mix_str(entry.key());
          auto ops = entry.value();
          d.mix_u64(ops.size());
          for (auto op : ops) {
            traverse_grid_range_view(d, op.template get<"range">());
            d.mix_str(op.template get<"replacement">());
            auto prio = op.template get<"priority">();
            d.mix_bool(prio.has_value());
            if (prio) d.mix_u32(*prio);
          }
        }
        break;
      }
      case 4: {
        d.mix_u64(4);
        auto b = body.template get<4>();
        d.mix_u32(b.template get<"active_workers">());
        d.mix_u32(b.template get<"queued_jobs">());
        d.mix_f32(b.template get<"load_avg">());
        d.mix_str(b.template get<"state_label">());
        break;
      }
      default:
        throw std::runtime_error("Invalid RpcPayload discriminant in view");
    }
  }
  return d;
}

BatchDigest traverse_sensor_view(rfl::capnproto::StructView<SensorStream> root) {
  BatchDigest d;
  d.mix_str(root.get<"stream_id">());
  d.mix_str(root.get<"source_tag">());
  auto pkts = root.get<"packets">();
  d.mix_u64(pkts.size());
  d.record_count = pkts.size();
  for (auto sp : pkts) {
    auto hdr = sp.get<"header">();
    d.mix_u64(hdr.get<"seq">());
    d.mix_u64(hdr.get<"tick_ns">());
    d.mix_u32(hdr.get<"device_id">());
    d.mix_u32(static_cast<std::uint32_t>(hdr.get<"kind">()));
    for (auto w : hdr.get<"status_words">()) d.mix_u32(w);
    for (auto v : sp.get<"joint_pos">()) d.mix_f32(v);
    for (auto v : sp.get<"pose">()) d.mix_f64(v);
    auto rows = sp.get<"matrix_rows">();
    d.mix_u64(rows.size());
    for (auto row : rows) {
      for (auto v : row) d.mix_f32(v);
    }
    auto blob = sp.get<"raw_blob">();
    d.mix_bytes(blob.data(), blob.size());
    auto fn = sp.get<"fault_note">();
    d.mix_bool(fn.has_value());
    if (fn) d.mix_str(*fn);
  }
  return d;
}

void traverse_tree_node_view(BatchDigest& d,
                             rfl::capnproto::StructView<TreeNode> n) {
  d.record_count += 1;
  d.mix_u64(n.get<"node_id">());
  d.mix_str(n.get<"name">());
  d.mix_u32(static_cast<std::uint32_t>(n.get<"kind">()));
  auto ann = n.get<"annotation">();
  d.mix_bool(ann.has_value());
  if (ann) d.mix_str(*ann);

  auto payload = n.get<"payload">();
  switch (payload.index()) {
    case 0: {
      d.mix_u64(0);
      auto lm = payload.template get<0>();
      d.mix_f64(lm.template get<"value">());
      d.mix_u64(lm.template get<"count">());
      d.mix_str(lm.template get<"unit">());
      break;
    }
    case 1: {
      d.mix_u64(1);
      auto gs = payload.template get<1>();
      d.mix_u32(gs.template get<"child_budget">());
      d.mix_f64(gs.template get<"aggregate_weight">());
      d.mix_bool(gs.template get<"sealed">());
      break;
    }
    case 2: {
      d.mix_u64(2);
      auto lt = payload.template get<2>();
      d.mix_u64(lt.template get<"target_node_id">());
      d.mix_str(lt.template get<"alias_path">());
      break;
    }
    default:
      throw std::runtime_error("Invalid NodePayload discriminant in view");
  }

  auto ch = n.get<"children">();
  d.mix_u64(ch.size());
  for (auto c : ch) {
    traverse_tree_node_view(d, c);
  }

  auto ovr = n.get<"override_node">();
  d.mix_bool(ovr.has_value());
  if (ovr) {
    traverse_tree_node_view(d, *ovr);
  }
}

BatchDigest traverse_tree_view(
    rfl::capnproto::StructView<HierarchyTree> root) {
  BatchDigest d;
  d.mix_str(root.get<"tree_name">());
  d.mix_u32(root.get<"max_depth">());
  traverse_tree_node_view(d, root.get<"root">());
  return d;
}
#endif

}  // namespace

HeldoutRflSchemaStats rfl_init_heldout_schemas() {
  HeldoutRflSchemaStats stats;
  const auto t0 = std::chrono::steady_clock::now();
  const auto& sm = get_manifest_schema();
  const auto t1 = std::chrono::steady_clock::now();
  const auto& sp = get_protocol_schema();
  const auto t2 = std::chrono::steady_clock::now();
  const auto& ss = get_sensor_schema();
  const auto t3 = std::chrono::steady_clock::now();
  const auto& st = get_tree_schema();
  const auto t4 = std::chrono::steady_clock::now();

  stats.manifest_schema_ms =
      std::chrono::duration<double, std::milli>(t1 - t0).count();
  stats.protocol_schema_ms =
      std::chrono::duration<double, std::milli>(t2 - t1).count();
  stats.sensor_schema_ms =
      std::chrono::duration<double, std::milli>(t3 - t2).count();
  stats.tree_schema_ms =
      std::chrono::duration<double, std::milli>(t4 - t3).count();
  stats.manifest_schema_str = sm.str();
  stats.protocol_schema_str = sp.str();
  stats.sensor_schema_str = ss.str();
  stats.tree_schema_str = st.str();
  return stats;
}

std::vector<char> rfl_write_packed_manifest(const ServiceManifest& m) {
  return rfl::capnproto::write(m, get_manifest_schema());
}

kj::Array<capnp::word> rfl_write_unpacked_manifest(const ServiceManifest& m,
                                                   std::size_t word_hint) {
#ifdef WB_CAPNP_HAS_UNPACKED
  return call_write_unpacked(m, get_manifest_schema(), word_hint);
#else
  (void)m;
  (void)word_hint;
  return nullptr;
#endif
}

ServiceManifest rfl_read_packed_manifest(const std::vector<char>& bytes) {
  auto res =
      rfl::capnproto::read<ServiceManifest>(bytes, get_manifest_schema());
  if (!res) {
    throw std::runtime_error(
        "rfl::capnproto::read<ServiceManifest> failed: " + res.error().what());
  }
  return std::move(*res);
}

ServiceManifest rfl_read_unpacked_manifest(
    kj::ArrayPtr<const capnp::word> words) {
#ifdef WB_CAPNP_HAS_UNPACKED
  auto res = rfl::capnproto::read_unpacked<ServiceManifest>(
      words, get_manifest_schema());
  if (!res) {
    throw std::runtime_error(
        "rfl::capnproto::read_unpacked<ServiceManifest> failed: " +
        res.error().what());
  }
  return std::move(*res);
#else
  (void)words;
  throw std::runtime_error("rfl::capnproto::read_unpacked not available");
#endif
}

BatchDigest rfl_read_unpacked_zerocopy_manifest(
    kj::ArrayPtr<const capnp::word> words) {
#ifdef WB_CAPNP_HAS_VIEW
  auto view = rfl::capnproto::view_unpacked<ServiceManifest>(words);
  return traverse_manifest_view(view.root());
#else
  (void)words;
  throw std::runtime_error("rfl::capnproto::view_unpacked not available");
#endif
}

std::vector<char> rfl_write_packed_protocol(const ProtocolBatch& b) {
  return rfl::capnproto::write(b, get_protocol_schema());
}

kj::Array<capnp::word> rfl_write_unpacked_protocol(const ProtocolBatch& b,
                                                   std::size_t word_hint) {
#ifdef WB_CAPNP_HAS_UNPACKED
  return call_write_unpacked(b, get_protocol_schema(), word_hint);
#else
  (void)b;
  (void)word_hint;
  return nullptr;
#endif
}

ProtocolBatch rfl_read_packed_protocol(const std::vector<char>& bytes) {
  auto res = rfl::capnproto::read<ProtocolBatch>(bytes, get_protocol_schema());
  if (!res) {
    throw std::runtime_error("rfl::capnproto::read<ProtocolBatch> failed: " +
                             res.error().what());
  }
  return std::move(*res);
}

ProtocolBatch rfl_read_unpacked_protocol(kj::ArrayPtr<const capnp::word> words) {
#ifdef WB_CAPNP_HAS_UNPACKED
  auto res = rfl::capnproto::read_unpacked<ProtocolBatch>(
      words, get_protocol_schema());
  if (!res) {
    throw std::runtime_error(
        "rfl::capnproto::read_unpacked<ProtocolBatch> failed: " +
        res.error().what());
  }
  return std::move(*res);
#else
  (void)words;
  throw std::runtime_error("rfl::capnproto::read_unpacked not available");
#endif
}

BatchDigest rfl_read_unpacked_zerocopy_protocol(
    kj::ArrayPtr<const capnp::word> words) {
#ifdef WB_CAPNP_HAS_VIEW
  auto view = rfl::capnproto::view_unpacked<ProtocolBatch>(words);
  return traverse_protocol_view(view.root());
#else
  (void)words;
  throw std::runtime_error("rfl::capnproto::view_unpacked not available");
#endif
}

std::vector<char> rfl_write_packed_sensor(const SensorStream& s) {
  return rfl::capnproto::write(s, get_sensor_schema());
}

kj::Array<capnp::word> rfl_write_unpacked_sensor(const SensorStream& s,
                                                 std::size_t word_hint) {
#ifdef WB_CAPNP_HAS_UNPACKED
  return call_write_unpacked(s, get_sensor_schema(), word_hint);
#else
  (void)s;
  (void)word_hint;
  return nullptr;
#endif
}

SensorStream rfl_read_packed_sensor(const std::vector<char>& bytes) {
  auto res = rfl::capnproto::read<SensorStream>(bytes, get_sensor_schema());
  if (!res) {
    throw std::runtime_error("rfl::capnproto::read<SensorStream> failed: " +
                             res.error().what());
  }
  return std::move(*res);
}

SensorStream rfl_read_unpacked_sensor(kj::ArrayPtr<const capnp::word> words) {
#ifdef WB_CAPNP_HAS_UNPACKED
  auto res =
      rfl::capnproto::read_unpacked<SensorStream>(words, get_sensor_schema());
  if (!res) {
    throw std::runtime_error(
        "rfl::capnproto::read_unpacked<SensorStream> failed: " +
        res.error().what());
  }
  return std::move(*res);
#else
  (void)words;
  throw std::runtime_error("rfl::capnproto::read_unpacked not available");
#endif
}

BatchDigest rfl_read_unpacked_zerocopy_sensor(
    kj::ArrayPtr<const capnp::word> words) {
#ifdef WB_CAPNP_HAS_VIEW
  auto view = rfl::capnproto::view_unpacked<SensorStream>(words);
  return traverse_sensor_view(view.root());
#else
  (void)words;
  throw std::runtime_error("rfl::capnproto::view_unpacked not available");
#endif
}

std::vector<char> rfl_write_packed_tree(const HierarchyTree& t) {
  return rfl::capnproto::write(t, get_tree_schema());
}

kj::Array<capnp::word> rfl_write_unpacked_tree(const HierarchyTree& t,
                                               std::size_t word_hint) {
#ifdef WB_CAPNP_HAS_UNPACKED
  return call_write_unpacked(t, get_tree_schema(), word_hint);
#else
  (void)t;
  (void)word_hint;
  return nullptr;
#endif
}

HierarchyTree rfl_read_packed_tree(const std::vector<char>& bytes) {
  auto res = rfl::capnproto::read<HierarchyTree>(bytes, get_tree_schema());
  if (!res) {
    throw std::runtime_error("rfl::capnproto::read<HierarchyTree> failed: " +
                             res.error().what());
  }
  return std::move(*res);
}

HierarchyTree rfl_read_unpacked_tree(kj::ArrayPtr<const capnp::word> words) {
#ifdef WB_CAPNP_HAS_UNPACKED
  auto res =
      rfl::capnproto::read_unpacked<HierarchyTree>(words, get_tree_schema());
  if (!res) {
    throw std::runtime_error(
        "rfl::capnproto::read_unpacked<HierarchyTree> failed: " +
        res.error().what());
  }
  return std::move(*res);
#else
  (void)words;
  throw std::runtime_error("rfl::capnproto::read_unpacked not available");
#endif
}

BatchDigest rfl_read_unpacked_zerocopy_tree(
    kj::ArrayPtr<const capnp::word> words) {
#ifdef WB_CAPNP_HAS_VIEW
  auto view = rfl::capnproto::view_unpacked<HierarchyTree>(words);
  return traverse_tree_view(view.root());
#else
  (void)words;
  throw std::runtime_error("rfl::capnproto::view_unpacked not available");
#endif
}

}  // namespace wb_capnp
