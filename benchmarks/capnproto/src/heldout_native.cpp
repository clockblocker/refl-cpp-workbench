#include "heldout_native.hpp"

#include <capnp/message.h>
#include <capnp/serialize-packed.h>
#include <capnp/serialize.h>
#include <kj/io.h>

#include <cstring>
#include <memory>
#include <stdexcept>
#include <string>
#include <string_view>

#include "heldout_shapes.capnp.h"

namespace wb_capnp {
namespace {

namespace hw = heldout_wire;

inline kj::StringPtr to_kj(const std::string& s) noexcept {
  return kj::StringPtr(s.data(), s.size());
}

inline std::string_view to_sv(capnp::Text::Reader t) noexcept {
  return std::string_view(t.cStr(), t.size());
}

inline std::string to_str(capnp::Text::Reader t) {
  return std::string(t.cStr(), t.size());
}

inline capnp::ReaderOptions high_limit_opts() noexcept {
  capnp::ReaderOptions opts;
  opts.traversalLimitInWords = 1ULL << 30;
  return opts;
}

template <class BuildFn>
std::vector<char> write_packed_impl(BuildFn&& build_fn) {
  capnp::MallocMessageBuilder mb;
  build_fn(mb);
  kj::VectorOutputStream out;
  capnp::writePackedMessage(out, mb);
  auto arr = out.getArray();
  const auto* p = reinterpret_cast<const char*>(arr.begin());
  return std::vector<char>(p, p + arr.size());
}

template <class BuildFn>
kj::Array<capnp::word> write_unpacked_impl(std::size_t word_hint,
                                           BuildFn&& build_fn) {
  capnp::MallocMessageBuilder mb(static_cast<unsigned int>(word_hint));
  build_fn(mb);
  return capnp::messageToFlatArray(mb);
}

// ============================================================================
// Workload 1: ServiceManifest
// ============================================================================

void write_transport_tuning(const TransportTuning& src,
                            hw::TransportTuning::Builder dst) {
  dst.setConnectTimeoutMs(src.connect_timeout_ms);
  dst.setIdleTimeoutMs(src.idle_timeout_ms);
  dst.setMaxStreams(src.max_streams);
  dst.setReadBufferKb(src.read_buffer_kb);
  dst.setWriteBufferKb(src.write_buffer_kb);
  dst.setTcpNodelay(src.tcp_nodelay);
  dst.setEnableTls(src.enable_tls);
  dst.setAlpnProtocol(to_kj(src.alpn_protocol));

  if (src.max_session_bytes)
    dst.getMaxSessionBytes().setSome(*src.max_session_bytes);
  else
    dst.getMaxSessionBytes().setNone();

  if (src.keepalive_interval_ms)
    dst.getKeepaliveIntervalMs().setSome(*src.keepalive_interval_ms);
  else
    dst.getKeepaliveIntervalMs().setNone();

  if (src.handshake_deadline_ms)
    dst.getHandshakeDeadlineMs().setSome(*src.handshake_deadline_ms);
  else
    dst.getHandshakeDeadlineMs().setNone();

  if (src.drain_grace_ms)
    dst.getDrainGraceMs().setSome(*src.drain_grace_ms);
  else
    dst.getDrainGraceMs().setNone();

  if (src.max_datagram_kb)
    dst.getMaxDatagramKb().setSome(*src.max_datagram_kb);
  else
    dst.getMaxDatagramKb().setNone();

  if (src.send_window_kb)
    dst.getSendWindowKb().setSome(*src.send_window_kb);
  else
    dst.getSendWindowKb().setNone();

  if (src.recv_window_kb)
    dst.getRecvWindowKb().setSome(*src.recv_window_kb);
  else
    dst.getRecvWindowKb().setNone();

  if (src.dscp_mark)
    dst.getDscpMark().setSome(*src.dscp_mark);
  else
    dst.getDscpMark().setNone();

  if (src.bandwidth_headroom)
    dst.getBandwidthHeadroom().setSome(*src.bandwidth_headroom);
  else
    dst.getBandwidthHeadroom().setNone();

  if (src.loss_threshold)
    dst.getLossThreshold().setSome(*src.loss_threshold);
  else
    dst.getLossThreshold().setNone();

  if (src.enable_zero_rtt)
    dst.getEnableZeroRtt().setSome(*src.enable_zero_rtt);
  else
    dst.getEnableZeroRtt().setNone();

  if (src.enable_compression)
    dst.getEnableCompression().setSome(*src.enable_compression);
  else
    dst.getEnableCompression().setNone();

  if (src.tls_cipher_suite)
    dst.getTlsCipherSuite().setSome(to_kj(*src.tls_cipher_suite));
  else
    dst.getTlsCipherSuite().setNone();

  if (src.bind_interface)
    dst.getBindInterface().setSome(to_kj(*src.bind_interface));
  else
    dst.getBindInterface().setNone();

  if (src.congestion) {
    auto c = dst.getCongestion().initSome();
    c.setAlgorithm(to_kj(src.congestion->algorithm));
    c.setInitialCwndKb(src.congestion->initial_cwnd_kb);
    c.setMaxCwndKb(src.congestion->max_cwnd_kb);
    c.setPacingGain(src.congestion->pacing_gain);
    c.setEnableEcn(src.congestion->enable_ecn);
  } else {
    dst.getCongestion().setNone();
  }

  if (src.retry) {
    auto r = dst.getRetry().initSome();
    r.setMaxAttempts(src.retry->max_attempts);
    r.setInitialBackoffMs(src.retry->initial_backoff_ms);
    r.setMaxBackoffMs(src.retry->max_backoff_ms);
    r.setJitterRatio(src.retry->jitter_ratio);
    r.setRetryIdempotentOnly(src.retry->retry_idempotent_only);
  } else {
    dst.getRetry().setNone();
  }
}

void write_endpoint_config(const EndpointConfig& src,
                           hw::EndpointConfig::Builder dst) {
  dst.setName(to_kj(src.name));
  dst.setAddress(to_kj(src.address));
  dst.setPort(src.port);

  if (src.tuning) {
    write_transport_tuning(*src.tuning, dst.getTuning().initSome());
  } else {
    dst.getTuning().setNone();
  }

  auto routes = dst.initRoutes(static_cast<unsigned int>(src.routes.size()));
  for (unsigned int i = 0; i < src.routes.size(); ++i) {
    const auto& sr = src.routes[i];
    auto dr = routes[i];
    dr.setMode(static_cast<hw::MatchMode>(sr.mode));
    dr.setPattern(to_kj(sr.pattern));
    if (sr.rewrite)
      dr.getRewrite().setSome(to_kj(*sr.rewrite));
    else
      dr.getRewrite().setNone();
    auto tags = dr.initTags(static_cast<unsigned int>(sr.tags.size()));
    for (unsigned int t = 0; t < sr.tags.size(); ++t) {
      tags.set(t, to_kj(sr.tags[t]));
    }
  }

  auto headers = dst.initHeaders(static_cast<unsigned int>(src.headers.size()));
  unsigned int hidx = 0;
  for (const auto& [k, v] : src.headers) {
    auto kv = headers[hidx++];
    kv.setKey(to_kj(k));
    kv.setValue(to_kj(v));
  }

  auto limits = dst.initLimits(static_cast<unsigned int>(src.limits.size()));
  unsigned int lidx = 0;
  for (const auto& [k, v] : src.limits) {
    auto kv = limits[lidx++];
    kv.setKey(to_kj(k));
    kv.setValue(v);
  }

  if (src.allow_list) {
    auto al =
        dst.getAllowList().initSome(static_cast<unsigned int>(src.allow_list->size()));
    for (unsigned int a = 0; a < src.allow_list->size(); ++a) {
      al.set(a, to_kj((*src.allow_list)[a]));
    }
  } else {
    dst.getAllowList().setNone();
  }
}

void build_manifest_message(const ServiceManifest& src,
                            capnp::MessageBuilder& mb) {
  auto root = mb.initRoot<hw::ServiceManifest>();
  root.setManifestId(to_kj(src.manifest_id));
  root.setEnvironment(to_kj(src.environment));
  root.setRevision(src.revision);
  if (src.defaults) {
    write_transport_tuning(*src.defaults, root.getDefaults().initSome());
  } else {
    root.getDefaults().setNone();
  }

  auto eps = root.initEndpoints(static_cast<unsigned int>(src.endpoints.size()));
  unsigned int eidx = 0;
  for (const auto& [k, ep] : src.endpoints) {
    auto entry = eps[eidx++];
    entry.setKey(to_kj(k));
    write_endpoint_config(ep, entry.initValue());
  }

  auto fb =
      root.initFallbackChain(static_cast<unsigned int>(src.fallback_chain.size()));
  for (unsigned int i = 0; i < src.fallback_chain.size(); ++i) {
    write_endpoint_config(src.fallback_chain[i], fb[i]);
  }
}

TransportTuning materialize_transport_tuning(hw::TransportTuning::Reader src) {
  TransportTuning out;
  out.connect_timeout_ms = src.getConnectTimeoutMs();
  out.idle_timeout_ms = src.getIdleTimeoutMs();
  out.max_streams = src.getMaxStreams();
  out.read_buffer_kb = src.getReadBufferKb();
  out.write_buffer_kb = src.getWriteBufferKb();
  out.tcp_nodelay = src.getTcpNodelay();
  out.enable_tls = src.getEnableTls();
  out.alpn_protocol = to_str(src.getAlpnProtocol());

  if (src.getMaxSessionBytes().isSome())
    out.max_session_bytes = src.getMaxSessionBytes().getSome();
  if (src.getKeepaliveIntervalMs().isSome())
    out.keepalive_interval_ms = src.getKeepaliveIntervalMs().getSome();
  if (src.getHandshakeDeadlineMs().isSome())
    out.handshake_deadline_ms = src.getHandshakeDeadlineMs().getSome();
  if (src.getDrainGraceMs().isSome())
    out.drain_grace_ms = src.getDrainGraceMs().getSome();
  if (src.getMaxDatagramKb().isSome())
    out.max_datagram_kb = src.getMaxDatagramKb().getSome();
  if (src.getSendWindowKb().isSome())
    out.send_window_kb = src.getSendWindowKb().getSome();
  if (src.getRecvWindowKb().isSome())
    out.recv_window_kb = src.getRecvWindowKb().getSome();
  if (src.getDscpMark().isSome()) out.dscp_mark = src.getDscpMark().getSome();
  if (src.getBandwidthHeadroom().isSome())
    out.bandwidth_headroom = src.getBandwidthHeadroom().getSome();
  if (src.getLossThreshold().isSome())
    out.loss_threshold = src.getLossThreshold().getSome();
  if (src.getEnableZeroRtt().isSome())
    out.enable_zero_rtt = src.getEnableZeroRtt().getSome();
  if (src.getEnableCompression().isSome())
    out.enable_compression = src.getEnableCompression().getSome();
  if (src.getTlsCipherSuite().isSome())
    out.tls_cipher_suite = to_str(src.getTlsCipherSuite().getSome());
  if (src.getBindInterface().isSome())
    out.bind_interface = to_str(src.getBindInterface().getSome());
  if (src.getCongestion().isSome()) {
    auto c = src.getCongestion().getSome();
    out.congestion = CongestionProfile{
        .algorithm = to_str(c.getAlgorithm()),
        .initial_cwnd_kb = c.getInitialCwndKb(),
        .max_cwnd_kb = c.getMaxCwndKb(),
        .pacing_gain = c.getPacingGain(),
        .enable_ecn = c.getEnableEcn(),
    };
  }
  if (src.getRetry().isSome()) {
    auto r = src.getRetry().getSome();
    out.retry = RetryPolicy{
        .max_attempts = r.getMaxAttempts(),
        .initial_backoff_ms = r.getInitialBackoffMs(),
        .max_backoff_ms = r.getMaxBackoffMs(),
        .jitter_ratio = r.getJitterRatio(),
        .retry_idempotent_only = r.getRetryIdempotentOnly(),
    };
  }
  return out;
}

EndpointConfig materialize_endpoint_config(hw::EndpointConfig::Reader src) {
  EndpointConfig out;
  out.name = to_str(src.getName());
  out.address = to_str(src.getAddress());
  out.port = src.getPort();
  if (src.getTuning().isSome()) {
    out.tuning = materialize_transport_tuning(src.getTuning().getSome());
  }

  auto routes = src.getRoutes();
  out.routes.reserve(routes.size());
  for (auto sr : routes) {
    RouteRule rule;
    rule.mode = static_cast<MatchMode>(sr.getMode());
    rule.pattern = to_str(sr.getPattern());
    if (sr.getRewrite().isSome()) {
      rule.rewrite = to_str(sr.getRewrite().getSome());
    }
    auto tags = sr.getTags();
    rule.tags.reserve(tags.size());
    for (auto t : tags) {
      rule.tags.push_back(to_str(t));
    }
    out.routes.push_back(std::move(rule));
  }

  for (auto kv : src.getHeaders()) {
    out.headers.emplace(to_str(kv.getKey()), to_str(kv.getValue()));
  }
  for (auto kv : src.getLimits()) {
    out.limits.emplace(to_str(kv.getKey()), kv.getValue());
  }

  if (src.getAllowList().isSome()) {
    auto al = src.getAllowList().getSome();
    std::vector<std::string> vec;
    vec.reserve(al.size());
    for (auto s : al) vec.push_back(to_str(s));
    out.allow_list = std::move(vec);
  }
  return out;
}

ServiceManifest materialize_manifest(hw::ServiceManifest::Reader root) {
  ServiceManifest out;
  out.manifest_id = to_str(root.getManifestId());
  out.environment = to_str(root.getEnvironment());
  out.revision = root.getRevision();
  if (root.getDefaults().isSome()) {
    out.defaults = materialize_transport_tuning(root.getDefaults().getSome());
  }
  for (auto entry : root.getEndpoints()) {
    out.endpoints.emplace(to_str(entry.getKey()),
                          materialize_endpoint_config(entry.getValue()));
  }
  auto fb = root.getFallbackChain();
  out.fallback_chain.reserve(fb.size());
  for (auto ep : fb) {
    out.fallback_chain.push_back(materialize_endpoint_config(ep));
  }
  return out;
}

void traverse_transport_tuning(BatchDigest& d,
                               hw::TransportTuning::Reader t) noexcept {
  d.mix_u32(t.getConnectTimeoutMs());
  d.mix_u32(t.getIdleTimeoutMs());
  d.mix_u32(t.getMaxStreams());
  d.mix_u32(t.getReadBufferKb());
  d.mix_u32(t.getWriteBufferKb());
  d.mix_bool(t.getTcpNodelay());
  d.mix_bool(t.getEnableTls());
  d.mix_str(to_sv(t.getAlpnProtocol()));

  auto mix_u64_u = [&](auto u) {
    const bool has = u.isSome();
    d.mix_bool(has);
    if (has) d.mix_u64(u.getSome());
  };
  auto mix_u32_u = [&](auto u) {
    const bool has = u.isSome();
    d.mix_bool(has);
    if (has) d.mix_u32(u.getSome());
  };
  auto mix_f32_u = [&](auto u) {
    const bool has = u.isSome();
    d.mix_bool(has);
    if (has) d.mix_f32(u.getSome());
  };
  auto mix_bool_u = [&](auto u) {
    const bool has = u.isSome();
    d.mix_bool(has);
    if (has) d.mix_bool(u.getSome());
  };
  auto mix_str_u = [&](auto u) {
    const bool has = u.isSome();
    d.mix_bool(has);
    if (has) d.mix_str(to_sv(u.getSome()));
  };

  mix_u64_u(t.getMaxSessionBytes());
  mix_u64_u(t.getKeepaliveIntervalMs());
  mix_u64_u(t.getHandshakeDeadlineMs());
  mix_u64_u(t.getDrainGraceMs());
  mix_u32_u(t.getMaxDatagramKb());
  mix_u32_u(t.getSendWindowKb());
  mix_u32_u(t.getRecvWindowKb());
  mix_u32_u(t.getDscpMark());
  mix_f32_u(t.getBandwidthHeadroom());
  mix_f32_u(t.getLossThreshold());
  mix_bool_u(t.getEnableZeroRtt());
  mix_bool_u(t.getEnableCompression());
  mix_str_u(t.getTlsCipherSuite());
  mix_str_u(t.getBindInterface());

  const bool has_cong = t.getCongestion().isSome();
  d.mix_bool(has_cong);
  if (has_cong) {
    auto c = t.getCongestion().getSome();
    d.mix_str(to_sv(c.getAlgorithm()));
    d.mix_u32(c.getInitialCwndKb());
    d.mix_u32(c.getMaxCwndKb());
    d.mix_f32(c.getPacingGain());
    d.mix_bool(c.getEnableEcn());
  }

  const bool has_retry = t.getRetry().isSome();
  d.mix_bool(has_retry);
  if (has_retry) {
    auto r = t.getRetry().getSome();
    d.mix_u32(r.getMaxAttempts());
    d.mix_u64(r.getInitialBackoffMs());
    d.mix_u64(r.getMaxBackoffMs());
    d.mix_f32(r.getJitterRatio());
    d.mix_bool(r.getRetryIdempotentOnly());
  }
}

void traverse_endpoint_config(BatchDigest& d,
                              hw::EndpointConfig::Reader ep) noexcept {
  d.record_count += 1;
  d.mix_str(to_sv(ep.getName()));
  d.mix_str(to_sv(ep.getAddress()));
  d.mix_u32(ep.getPort());
  const bool has_tuning = ep.getTuning().isSome();
  d.mix_bool(has_tuning);
  if (has_tuning) traverse_transport_tuning(d, ep.getTuning().getSome());

  auto routes = ep.getRoutes();
  d.mix_u64(routes.size());
  for (auto r : routes) {
    d.mix_u32(static_cast<std::uint32_t>(r.getMode()));
    d.mix_str(to_sv(r.getPattern()));
    const bool has_rw = r.getRewrite().isSome();
    d.mix_bool(has_rw);
    if (has_rw) d.mix_str(to_sv(r.getRewrite().getSome()));
    auto tags = r.getTags();
    d.mix_u64(tags.size());
    for (auto t : tags) d.mix_str(to_sv(t));
  }

  auto headers = ep.getHeaders();
  d.mix_u64(headers.size());
  for (auto kv : headers) {
    d.mix_str(to_sv(kv.getKey()));
    d.mix_str(to_sv(kv.getValue()));
  }

  auto limits = ep.getLimits();
  d.mix_u64(limits.size());
  for (auto kv : limits) {
    d.mix_str(to_sv(kv.getKey()));
    d.mix_i32(kv.getValue());
  }

  const bool has_al = ep.getAllowList().isSome();
  d.mix_bool(has_al);
  if (has_al) {
    auto al = ep.getAllowList().getSome();
    d.mix_u64(al.size());
    for (auto s : al) d.mix_str(to_sv(s));
  }
}

BatchDigest traverse_manifest(hw::ServiceManifest::Reader root) noexcept {
  BatchDigest d;
  d.mix_str(to_sv(root.getManifestId()));
  d.mix_str(to_sv(root.getEnvironment()));
  d.mix_u64(root.getRevision());
  const bool has_def = root.getDefaults().isSome();
  d.mix_bool(has_def);
  if (has_def) traverse_transport_tuning(d, root.getDefaults().getSome());

  auto eps = root.getEndpoints();
  d.mix_u64(eps.size());
  for (auto entry : eps) {
    d.mix_str(to_sv(entry.getKey()));
    traverse_endpoint_config(d, entry.getValue());
  }

  auto fb = root.getFallbackChain();
  d.mix_u64(fb.size());
  for (auto ep : fb) {
    traverse_endpoint_config(d, ep);
  }
  return d;
}

// ============================================================================
// Workload 2: ProtocolBatch
// ============================================================================

void write_grid_range(const GridRange& src, hw::GridRange::Builder dst) {
  auto st = dst.initStart();
  st.setRow(src.start.row);
  st.setCol(src.start.col);
  auto en = dst.initEnd();
  en.setRow(src.end.row);
  en.setCol(src.end.col);
}

void write_source_ref(const SourceRef& src, hw::SourceRef::Builder dst) {
  dst.setUri(to_kj(src.uri));
  write_grid_range(src.range, dst.initRange());
}

void build_protocol_message(const ProtocolBatch& src,
                            capnp::MessageBuilder& mb) {
  auto root = mb.initRoot<hw::ProtocolBatch>();
  root.setSessionId(to_kj(src.session_id));
  auto msgs = root.initMessages(static_cast<unsigned int>(src.messages.size()));
  for (unsigned int i = 0; i < src.messages.size(); ++i) {
    const auto& env = src.messages[i];
    auto dst = msgs[i];
    dst.setSeq(env.seq);
    dst.setTsUs(env.ts_us);
    dst.setChannel(static_cast<hw::ChannelKind>(env.channel));
    if (env.reply_to)
      dst.getReplyTo().setSome(*env.reply_to);
    else
      dst.getReplyTo().setNone();
    if (env.trace_id)
      dst.getTraceId().setSome(to_kj(*env.trace_id));
    else
      dst.getTraceId().setNone();

    auto body = dst.getBody();
    std::visit(
        [&](const auto& p) {
          using T = std::decay_t<decltype(p)>;
          if constexpr (std::is_same_v<T, PingPayload>) {
            auto b = body.initPing();
            b.setNonce(p.nonce);
            b.setClientClockUs(p.client_clock_us);
          } else if constexpr (std::is_same_v<T, QueryPayload>) {
            auto b = body.initQuery();
            write_source_ref(p.target, b.initTarget());
            b.setSymbolFilter(to_kj(p.symbol_filter));
            b.setIncludeIndirect(p.include_indirect);
          } else if constexpr (std::is_same_v<T, DiagnosticsPayload>) {
            auto b = body.initDiagnostics();
            b.setDocumentUri(to_kj(p.document_uri));
            b.setVersion(p.version);
            auto items = b.initItems(static_cast<unsigned int>(p.items.size()));
            for (unsigned int d = 0; d < p.items.size(); ++d) {
              const auto& si = p.items[d];
              auto di = items[d];
              write_source_ref(si.loc, di.initLoc());
              di.setLevel(static_cast<hw::DiagLevel>(si.level));
              di.setCode(si.code);
              di.setMessage(to_kj(si.message));
              if (si.hint)
                di.getHint().setSome(to_kj(*si.hint));
              else
                di.getHint().setNone();
              auto rel =
                  di.initRelated(static_cast<unsigned int>(si.related.size()));
              for (unsigned int k = 0; k < si.related.size(); ++k) {
                write_source_ref(si.related[k], rel[k]);
              }
            }
          } else if constexpr (std::is_same_v<T, EditPayload>) {
            auto b = body.initEdit();
            b.setTransactionId(to_kj(p.transaction_id));
            auto patches =
                b.initFilePatches(static_cast<unsigned int>(p.file_patches.size()));
            unsigned int fidx = 0;
            for (const auto& [path, ops] : p.file_patches) {
              auto entry = patches[fidx++];
              entry.setKey(to_kj(path));
              auto dops = entry.initValue(static_cast<unsigned int>(ops.size()));
              for (unsigned int o = 0; o < ops.size(); ++o) {
                write_grid_range(ops[o].range, dops[o].initRange());
                dops[o].setReplacement(to_kj(ops[o].replacement));
                if (ops[o].priority)
                  dops[o].getPriority().setSome(*ops[o].priority);
                else
                  dops[o].getPriority().setNone();
              }
            }
          } else {
            auto b = body.initStatus();
            b.setActiveWorkers(p.active_workers);
            b.setQueuedJobs(p.queued_jobs);
            b.setLoadAvg(p.load_avg);
            b.setStateLabel(to_kj(p.state_label));
          }
        },
        env.body);
  }
}

GridRange materialize_grid_range(hw::GridRange::Reader r) noexcept {
  return GridRange{
      .start = GridPos{.row = r.getStart().getRow(), .col = r.getStart().getCol()},
      .end = GridPos{.row = r.getEnd().getRow(), .col = r.getEnd().getCol()},
  };
}

SourceRef materialize_source_ref(hw::SourceRef::Reader r) {
  return SourceRef{
      .uri = to_str(r.getUri()),
      .range = materialize_grid_range(r.getRange()),
  };
}

ProtocolBatch materialize_protocol(hw::ProtocolBatch::Reader root) {
  ProtocolBatch out;
  out.session_id = to_str(root.getSessionId());
  auto msgs = root.getMessages();
  out.messages.reserve(msgs.size());
  for (auto env : msgs) {
    RpcEnvelope dst;
    dst.seq = env.getSeq();
    dst.ts_us = env.getTsUs();
    dst.channel = static_cast<ChannelKind>(env.getChannel());
    if (env.getReplyTo().isSome()) dst.reply_to = env.getReplyTo().getSome();
    if (env.getTraceId().isSome())
      dst.trace_id = to_str(env.getTraceId().getSome());

    auto body = env.getBody();
    switch (body.which()) {
      case hw::RpcEnvelope::Body::PING: {
        auto b = body.getPing();
        dst.body = PingPayload{
            .nonce = b.getNonce(),
            .client_clock_us = b.getClientClockUs(),
        };
        break;
      }
      case hw::RpcEnvelope::Body::QUERY: {
        auto b = body.getQuery();
        dst.body = QueryPayload{
            .target = materialize_source_ref(b.getTarget()),
            .symbol_filter = to_str(b.getSymbolFilter()),
            .include_indirect = b.getIncludeIndirect(),
        };
        break;
      }
      case hw::RpcEnvelope::Body::DIAGNOSTICS: {
        auto b = body.getDiagnostics();
        DiagnosticsPayload dp;
        dp.document_uri = to_str(b.getDocumentUri());
        dp.version = b.getVersion();
        auto items = b.getItems();
        dp.items.reserve(items.size());
        for (auto it : items) {
          DiagnosticItem di;
          di.loc = materialize_source_ref(it.getLoc());
          di.level = static_cast<DiagLevel>(it.getLevel());
          di.code = it.getCode();
          di.message = to_str(it.getMessage());
          if (it.getHint().isSome()) di.hint = to_str(it.getHint().getSome());
          auto rel = it.getRelated();
          di.related.reserve(rel.size());
          for (auto sr : rel) di.related.push_back(materialize_source_ref(sr));
          dp.items.push_back(std::move(di));
        }
        dst.body = std::move(dp);
        break;
      }
      case hw::RpcEnvelope::Body::EDIT: {
        auto b = body.getEdit();
        EditPayload ep;
        ep.transaction_id = to_str(b.getTransactionId());
        for (auto entry : b.getFilePatches()) {
          auto v = entry.getValue();
          std::vector<PatchOp> ops;
          ops.reserve(v.size());
          for (auto op : v) {
            PatchOp po;
            po.range = materialize_grid_range(op.getRange());
            po.replacement = to_str(op.getReplacement());
            if (op.getPriority().isSome())
              po.priority = op.getPriority().getSome();
            ops.push_back(std::move(po));
          }
          ep.file_patches.emplace(to_str(entry.getKey()), std::move(ops));
        }
        dst.body = std::move(ep);
        break;
      }
      case hw::RpcEnvelope::Body::STATUS: {
        auto b = body.getStatus();
        dst.body = StatusPayload{
            .active_workers = b.getActiveWorkers(),
            .queued_jobs = b.getQueuedJobs(),
            .load_avg = b.getLoadAvg(),
            .state_label = to_str(b.getStateLabel()),
        };
        break;
      }
    }
    out.messages.push_back(std::move(dst));
  }
  return out;
}

void traverse_grid_range(BatchDigest& d, hw::GridRange::Reader r) noexcept {
  d.mix_u32(r.getStart().getRow());
  d.mix_u32(r.getStart().getCol());
  d.mix_u32(r.getEnd().getRow());
  d.mix_u32(r.getEnd().getCol());
}

void traverse_source_ref(BatchDigest& d, hw::SourceRef::Reader ref) noexcept {
  d.mix_str(to_sv(ref.getUri()));
  traverse_grid_range(d, ref.getRange());
}

BatchDigest traverse_protocol(hw::ProtocolBatch::Reader root) noexcept {
  BatchDigest d;
  d.mix_str(to_sv(root.getSessionId()));
  auto msgs = root.getMessages();
  d.mix_u64(msgs.size());
  d.record_count = msgs.size();
  for (auto env : msgs) {
    d.mix_u64(env.getSeq());
    d.mix_u64(env.getTsUs());
    d.mix_u32(static_cast<std::uint32_t>(env.getChannel()));
    const bool has_reply = env.getReplyTo().isSome();
    d.mix_bool(has_reply);
    if (has_reply) d.mix_u64(env.getReplyTo().getSome());
    const bool has_trace = env.getTraceId().isSome();
    d.mix_bool(has_trace);
    if (has_trace) d.mix_str(to_sv(env.getTraceId().getSome()));

    auto body = env.getBody();
    switch (body.which()) {
      case hw::RpcEnvelope::Body::PING: {
        d.mix_u64(0);
        auto b = body.getPing();
        d.mix_u64(b.getNonce());
        d.mix_u64(b.getClientClockUs());
        break;
      }
      case hw::RpcEnvelope::Body::QUERY: {
        d.mix_u64(1);
        auto b = body.getQuery();
        traverse_source_ref(d, b.getTarget());
        d.mix_str(to_sv(b.getSymbolFilter()));
        d.mix_bool(b.getIncludeIndirect());
        break;
      }
      case hw::RpcEnvelope::Body::DIAGNOSTICS: {
        d.mix_u64(2);
        auto b = body.getDiagnostics();
        d.mix_str(to_sv(b.getDocumentUri()));
        d.mix_u32(b.getVersion());
        auto items = b.getItems();
        d.mix_u64(items.size());
        for (auto it : items) {
          traverse_source_ref(d, it.getLoc());
          d.mix_u32(static_cast<std::uint32_t>(it.getLevel()));
          d.mix_u32(it.getCode());
          d.mix_str(to_sv(it.getMessage()));
          const bool has_hint = it.getHint().isSome();
          d.mix_bool(has_hint);
          if (has_hint) d.mix_str(to_sv(it.getHint().getSome()));
          auto rel = it.getRelated();
          d.mix_u64(rel.size());
          for (auto sr : rel) traverse_source_ref(d, sr);
        }
        break;
      }
      case hw::RpcEnvelope::Body::EDIT: {
        d.mix_u64(3);
        auto b = body.getEdit();
        d.mix_str(to_sv(b.getTransactionId()));
        auto patches = b.getFilePatches();
        d.mix_u64(patches.size());
        for (auto entry : patches) {
          d.mix_str(to_sv(entry.getKey()));
          auto ops = entry.getValue();
          d.mix_u64(ops.size());
          for (auto op : ops) {
            traverse_grid_range(d, op.getRange());
            d.mix_str(to_sv(op.getReplacement()));
            const bool has_prio = op.getPriority().isSome();
            d.mix_bool(has_prio);
            if (has_prio) d.mix_u32(op.getPriority().getSome());
          }
        }
        break;
      }
      case hw::RpcEnvelope::Body::STATUS: {
        d.mix_u64(4);
        auto b = body.getStatus();
        d.mix_u32(b.getActiveWorkers());
        d.mix_u32(b.getQueuedJobs());
        d.mix_f32(b.getLoadAvg());
        d.mix_str(to_sv(b.getStateLabel()));
        break;
      }
    }
  }
  return d;
}

// ============================================================================
// Workload 3: SensorStream
// ============================================================================

void build_sensor_message(const SensorStream& src, capnp::MessageBuilder& mb) {
  auto root = mb.initRoot<hw::SensorStream>();
  root.setStreamId(to_kj(src.stream_id));
  root.setSourceTag(to_kj(src.source_tag));
  auto pkts = root.initPackets(static_cast<unsigned int>(src.packets.size()));
  for (unsigned int i = 0; i < src.packets.size(); ++i) {
    const auto& sp = src.packets[i];
    auto dp = pkts[i];

    auto hdr = dp.initHeader();
    hdr.setSeq(sp.header.seq);
    hdr.setTickNs(sp.header.tick_ns);
    hdr.setDeviceId(sp.header.device_id);
    hdr.setKind(static_cast<hw::PacketKind>(sp.header.kind));
    auto sw = hdr.initStatusWords(4);
    for (unsigned int w = 0; w < 4; ++w) {
      sw.set(w, sp.header.status_words[w]);
    }

    auto jp = dp.initJointPos(9);
    for (unsigned int j = 0; j < 9; ++j) jp.set(j, sp.joint_pos[j]);

    auto pose = dp.initPose(6);
    for (unsigned int p = 0; p < 6; ++p) pose.set(p, sp.pose[p]);

    auto rows =
        dp.initMatrixRows(static_cast<unsigned int>(sp.matrix_rows.size()));
    for (unsigned int r = 0; r < sp.matrix_rows.size(); ++r) {
      auto row = rows.init(r, 4);
      for (unsigned int c = 0; c < 4; ++c) row.set(c, sp.matrix_rows[r][c]);
    }

    dp.setRawBlob(capnp::Data::Reader(
        reinterpret_cast<const kj::byte*>(sp.raw_blob.data()),
        sp.raw_blob.size()));

    if (sp.fault_note)
      dp.getFaultNote().setSome(to_kj(*sp.fault_note));
    else
      dp.getFaultNote().setNone();
  }
}

SensorStream materialize_sensor(hw::SensorStream::Reader root) {
  SensorStream out;
  out.stream_id = to_str(root.getStreamId());
  out.source_tag = to_str(root.getSourceTag());
  auto pkts = root.getPackets();
  out.packets.reserve(pkts.size());
  for (auto sp : pkts) {
    SensorPacket dp;
    auto hdr = sp.getHeader();
    dp.header.seq = hdr.getSeq();
    dp.header.tick_ns = hdr.getTickNs();
    dp.header.device_id = hdr.getDeviceId();
    dp.header.kind = static_cast<PacketKind>(hdr.getKind());
    auto sw = hdr.getStatusWords();
    for (unsigned int w = 0; w < 4 && w < sw.size(); ++w) {
      dp.header.status_words[w] = sw[w];
    }

    auto jp = sp.getJointPos();
    for (unsigned int j = 0; j < 9 && j < jp.size(); ++j) {
      dp.joint_pos[j] = jp[j];
    }

    auto pose = sp.getPose();
    for (unsigned int p = 0; p < 6 && p < pose.size(); ++p) {
      dp.pose[p] = pose[p];
    }

    auto rows = sp.getMatrixRows();
    dp.matrix_rows.reserve(rows.size());
    for (auto row : rows) {
      std::array<float, 4> arr{};
      for (unsigned int c = 0; c < 4 && c < row.size(); ++c) arr[c] = row[c];
      dp.matrix_rows.push_back(arr);
    }

    auto blob = sp.getRawBlob();
    dp.raw_blob.resize(blob.size());
    if (blob.size() > 0) {
      std::memcpy(dp.raw_blob.data(), blob.begin(), blob.size());
    }

    if (sp.getFaultNote().isSome()) {
      dp.fault_note = to_str(sp.getFaultNote().getSome());
    }
    out.packets.push_back(std::move(dp));
  }
  return out;
}

BatchDigest traverse_sensor(hw::SensorStream::Reader root) noexcept {
  BatchDigest d;
  d.mix_str(to_sv(root.getStreamId()));
  d.mix_str(to_sv(root.getSourceTag()));
  auto pkts = root.getPackets();
  d.mix_u64(pkts.size());
  d.record_count = pkts.size();
  for (auto sp : pkts) {
    auto hdr = sp.getHeader();
    d.mix_u64(hdr.getSeq());
    d.mix_u64(hdr.getTickNs());
    d.mix_u32(hdr.getDeviceId());
    d.mix_u32(static_cast<std::uint32_t>(hdr.getKind()));
    for (auto w : hdr.getStatusWords()) d.mix_u32(w);
    for (auto v : sp.getJointPos()) d.mix_f32(v);
    for (auto v : sp.getPose()) d.mix_f64(v);
    auto rows = sp.getMatrixRows();
    d.mix_u64(rows.size());
    for (auto row : rows) {
      for (auto v : row) d.mix_f32(v);
    }
    auto blob = sp.getRawBlob();
    d.mix_bytes(blob.begin(), blob.size());
    const bool has_fn = sp.getFaultNote().isSome();
    d.mix_bool(has_fn);
    if (has_fn) d.mix_str(to_sv(sp.getFaultNote().getSome()));
  }
  return d;
}

// ============================================================================
// Workload 4: HierarchyTree
// ============================================================================

void write_tree_node(const TreeNode& src, hw::TreeNode::Builder dst) {
  dst.setNodeId(src.node_id);
  dst.setName(to_kj(src.name));
  dst.setKind(static_cast<hw::NodeKind>(src.kind));
  if (src.annotation)
    dst.getAnnotation().setSome(to_kj(*src.annotation));
  else
    dst.getAnnotation().setNone();

  auto payload = dst.getPayload();
  std::visit(
      [&](const auto& p) {
        using T = std::decay_t<decltype(p)>;
        if constexpr (std::is_same_v<T, LeafMetric>) {
          auto lm = payload.initLeafMetric();
          lm.setValue(p.value);
          lm.setCount(p.count);
          lm.setUnit(to_kj(p.unit));
        } else if constexpr (std::is_same_v<T, GroupStats>) {
          auto gs = payload.initGroupStats();
          gs.setChildBudget(p.child_budget);
          gs.setAggregateWeight(p.aggregate_weight);
          gs.setSealed(p.sealed);
        } else {
          auto lt = payload.initLinkTarget();
          lt.setTargetNodeId(p.target_node_id);
          lt.setAliasPath(to_kj(p.alias_path));
        }
      },
      src.payload);

  if (!src.children.empty()) {
    auto ch = dst.initChildren(static_cast<unsigned int>(src.children.size()));
    for (unsigned int i = 0; i < src.children.size(); ++i) {
      write_tree_node(src.children[i], ch[i]);
    }
  }

  if (src.override_node) {
    write_tree_node(*src.override_node, dst.getOverrideNode().initSome());
  } else {
    dst.getOverrideNode().setNone();
  }
}

void build_tree_message(const HierarchyTree& src, capnp::MessageBuilder& mb) {
  auto root = mb.initRoot<hw::HierarchyTree>();
  root.setTreeName(to_kj(src.tree_name));
  root.setMaxDepth(src.max_depth);
  write_tree_node(src.root, root.initRoot());
}

TreeNode materialize_tree_node(hw::TreeNode::Reader src) {
  TreeNode out;
  out.node_id = src.getNodeId();
  out.name = to_str(src.getName());
  out.kind = static_cast<NodeKind>(src.getKind());
  if (src.getAnnotation().isSome()) {
    out.annotation = to_str(src.getAnnotation().getSome());
  }

  auto payload = src.getPayload();
  switch (payload.which()) {
    case hw::TreeNode::Payload::LEAF_METRIC: {
      auto lm = payload.getLeafMetric();
      out.payload = LeafMetric{
          .value = lm.getValue(),
          .count = lm.getCount(),
          .unit = to_str(lm.getUnit()),
      };
      break;
    }
    case hw::TreeNode::Payload::GROUP_STATS: {
      auto gs = payload.getGroupStats();
      out.payload = GroupStats{
          .child_budget = gs.getChildBudget(),
          .aggregate_weight = gs.getAggregateWeight(),
          .sealed = gs.getSealed(),
      };
      break;
    }
    case hw::TreeNode::Payload::LINK_TARGET: {
      auto lt = payload.getLinkTarget();
      out.payload = LinkTarget{
          .target_node_id = lt.getTargetNodeId(),
          .alias_path = to_str(lt.getAliasPath()),
      };
      break;
    }
  }

  auto ch = src.getChildren();
  if (ch.size() > 0) {
    out.children.reserve(ch.size());
    for (auto c : ch) {
      out.children.push_back(materialize_tree_node(c));
    }
  }

  if (src.getOverrideNode().isSome()) {
    out.override_node = std::make_unique<TreeNode>(
        materialize_tree_node(src.getOverrideNode().getSome()));
  }
  return out;
}

HierarchyTree materialize_tree(hw::HierarchyTree::Reader root) {
  HierarchyTree out;
  out.tree_name = to_str(root.getTreeName());
  out.max_depth = root.getMaxDepth();
  out.root = materialize_tree_node(root.getRoot());
  return out;
}

void traverse_tree_node(BatchDigest& d, hw::TreeNode::Reader n) noexcept {
  d.record_count += 1;
  d.mix_u64(n.getNodeId());
  d.mix_str(to_sv(n.getName()));
  d.mix_u32(static_cast<std::uint32_t>(n.getKind()));
  const bool has_ann = n.getAnnotation().isSome();
  d.mix_bool(has_ann);
  if (has_ann) d.mix_str(to_sv(n.getAnnotation().getSome()));

  auto payload = n.getPayload();
  switch (payload.which()) {
    case hw::TreeNode::Payload::LEAF_METRIC: {
      d.mix_u64(0);
      auto lm = payload.getLeafMetric();
      d.mix_f64(lm.getValue());
      d.mix_u64(lm.getCount());
      d.mix_str(to_sv(lm.getUnit()));
      break;
    }
    case hw::TreeNode::Payload::GROUP_STATS: {
      d.mix_u64(1);
      auto gs = payload.getGroupStats();
      d.mix_u32(gs.getChildBudget());
      d.mix_f64(gs.getAggregateWeight());
      d.mix_bool(gs.getSealed());
      break;
    }
    case hw::TreeNode::Payload::LINK_TARGET: {
      d.mix_u64(2);
      auto lt = payload.getLinkTarget();
      d.mix_u64(lt.getTargetNodeId());
      d.mix_str(to_sv(lt.getAliasPath()));
      break;
    }
  }

  auto ch = n.getChildren();
  d.mix_u64(ch.size());
  for (auto c : ch) {
    traverse_tree_node(d, c);
  }

  const bool has_ovr = n.getOverrideNode().isSome();
  d.mix_bool(has_ovr);
  if (has_ovr) {
    traverse_tree_node(d, n.getOverrideNode().getSome());
  }
}

BatchDigest traverse_tree(hw::HierarchyTree::Reader root) noexcept {
  BatchDigest d;
  d.mix_str(to_sv(root.getTreeName()));
  d.mix_u32(root.getMaxDepth());
  traverse_tree_node(d, root.getRoot());
  return d;
}

}  // namespace

// --- ServiceManifest ---
std::vector<char> native_write_packed_manifest(const ServiceManifest& m) {
  return write_packed_impl([&](capnp::MessageBuilder& mb) {
    build_manifest_message(m, mb);
  });
}

kj::Array<capnp::word> native_write_unpacked_manifest(const ServiceManifest& m,
                                                      std::size_t word_hint) {
  return write_unpacked_impl(word_hint, [&](capnp::MessageBuilder& mb) {
    build_manifest_message(m, mb);
  });
}

ServiceManifest native_read_packed_materialize_manifest(
    const std::vector<char>& bytes) {
  kj::ArrayPtr<const kj::byte> ptr(
      reinterpret_cast<const kj::byte*>(bytes.data()), bytes.size());
  kj::ArrayInputStream in(ptr);
  capnp::PackedMessageReader reader(in, high_limit_opts());
  return materialize_manifest(reader.getRoot<hw::ServiceManifest>());
}

BatchDigest native_read_unpacked_zerocopy_manifest(
    kj::ArrayPtr<const capnp::word> words) {
  capnp::FlatArrayMessageReader reader(words, high_limit_opts());
  return traverse_manifest(reader.getRoot<hw::ServiceManifest>());
}

// --- ProtocolBatch ---
std::vector<char> native_write_packed_protocol(const ProtocolBatch& b) {
  return write_packed_impl([&](capnp::MessageBuilder& mb) {
    build_protocol_message(b, mb);
  });
}

kj::Array<capnp::word> native_write_unpacked_protocol(const ProtocolBatch& b,
                                                      std::size_t word_hint) {
  return write_unpacked_impl(word_hint, [&](capnp::MessageBuilder& mb) {
    build_protocol_message(b, mb);
  });
}

ProtocolBatch native_read_packed_materialize_protocol(
    const std::vector<char>& bytes) {
  kj::ArrayPtr<const kj::byte> ptr(
      reinterpret_cast<const kj::byte*>(bytes.data()), bytes.size());
  kj::ArrayInputStream in(ptr);
  capnp::PackedMessageReader reader(in, high_limit_opts());
  return materialize_protocol(reader.getRoot<hw::ProtocolBatch>());
}

BatchDigest native_read_unpacked_zerocopy_protocol(
    kj::ArrayPtr<const capnp::word> words) {
  capnp::FlatArrayMessageReader reader(words, high_limit_opts());
  return traverse_protocol(reader.getRoot<hw::ProtocolBatch>());
}

// --- SensorStream ---
std::vector<char> native_write_packed_sensor(const SensorStream& s) {
  return write_packed_impl([&](capnp::MessageBuilder& mb) {
    build_sensor_message(s, mb);
  });
}

kj::Array<capnp::word> native_write_unpacked_sensor(const SensorStream& s,
                                                    std::size_t word_hint) {
  return write_unpacked_impl(word_hint, [&](capnp::MessageBuilder& mb) {
    build_sensor_message(s, mb);
  });
}

SensorStream native_read_packed_materialize_sensor(
    const std::vector<char>& bytes) {
  kj::ArrayPtr<const kj::byte> ptr(
      reinterpret_cast<const kj::byte*>(bytes.data()), bytes.size());
  kj::ArrayInputStream in(ptr);
  capnp::PackedMessageReader reader(in, high_limit_opts());
  return materialize_sensor(reader.getRoot<hw::SensorStream>());
}

BatchDigest native_read_unpacked_zerocopy_sensor(
    kj::ArrayPtr<const capnp::word> words) {
  capnp::FlatArrayMessageReader reader(words, high_limit_opts());
  return traverse_sensor(reader.getRoot<hw::SensorStream>());
}

// --- HierarchyTree ---
std::vector<char> native_write_packed_tree(const HierarchyTree& t) {
  return write_packed_impl([&](capnp::MessageBuilder& mb) {
    build_tree_message(t, mb);
  });
}

kj::Array<capnp::word> native_write_unpacked_tree(const HierarchyTree& t,
                                                  std::size_t word_hint) {
  return write_unpacked_impl(word_hint, [&](capnp::MessageBuilder& mb) {
    build_tree_message(t, mb);
  });
}

HierarchyTree native_read_packed_materialize_tree(
    const std::vector<char>& bytes) {
  kj::ArrayPtr<const kj::byte> ptr(
      reinterpret_cast<const kj::byte*>(bytes.data()), bytes.size());
  kj::ArrayInputStream in(ptr);
  capnp::PackedMessageReader reader(in, high_limit_opts());
  return materialize_tree(reader.getRoot<hw::HierarchyTree>());
}

BatchDigest native_read_unpacked_zerocopy_tree(
    kj::ArrayPtr<const capnp::word> words) {
  capnp::FlatArrayMessageReader reader(words, high_limit_opts());
  return traverse_tree(reader.getRoot<hw::HierarchyTree>());
}

}  // namespace wb_capnp
