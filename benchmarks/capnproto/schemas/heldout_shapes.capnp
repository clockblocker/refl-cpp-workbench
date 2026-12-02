@0xc91a037203f66210;

using Cxx = import "/capnp/c++.capnp";
$Cxx.namespace("wb_capnp::heldout_wire");

# ============================================================================
# Workload 1: ServiceManifest
# ============================================================================

struct CongestionProfile {
  algorithm @0 :Text;
  initialCwndKb @1 :UInt32;
  maxCwndKb @2 :UInt32;
  pacingGain @3 :Float32;
  enableEcn @4 :Bool;
}

struct RetryPolicy {
  maxAttempts @0 :UInt32;
  initialBackoffMs @1 :UInt64;
  maxBackoffMs @2 :UInt64;
  jitterRatio @3 :Float32;
  retryIdempotentOnly @4 :Bool;
}

struct TransportTuning {
  connectTimeoutMs @0 :UInt32;
  idleTimeoutMs @1 :UInt32;
  maxStreams @2 :UInt32;
  readBufferKb @3 :UInt32;
  writeBufferKb @4 :UInt32;
  tcpNodelay @5 :Bool;
  enableTls @6 :Bool;
  alpnProtocol @7 :Text;

  maxSessionBytes :union {
    some @8 :UInt64;
    none @9 :Void;
  }
  keepaliveIntervalMs :union {
    some @10 :UInt64;
    none @11 :Void;
  }
  handshakeDeadlineMs :union {
    some @12 :UInt64;
    none @13 :Void;
  }
  drainGraceMs :union {
    some @14 :UInt64;
    none @15 :Void;
  }
  maxDatagramKb :union {
    some @16 :UInt32;
    none @17 :Void;
  }
  sendWindowKb :union {
    some @18 :UInt32;
    none @19 :Void;
  }
  recvWindowKb :union {
    some @20 :UInt32;
    none @21 :Void;
  }
  dscpMark :union {
    some @22 :UInt32;
    none @23 :Void;
  }
  bandwidthHeadroom :union {
    some @24 :Float32;
    none @25 :Void;
  }
  lossThreshold :union {
    some @26 :Float32;
    none @27 :Void;
  }
  enableZeroRtt :union {
    some @28 :Bool;
    none @29 :Void;
  }
  enableCompression :union {
    some @30 :Bool;
    none @31 :Void;
  }
  tlsCipherSuite :union {
    some @32 :Text;
    none @33 :Void;
  }
  bindInterface :union {
    some @34 :Text;
    none @35 :Void;
  }
  congestion :union {
    some @36 :CongestionProfile;
    none @37 :Void;
  }
  retry :union {
    some @38 :RetryPolicy;
    none @39 :Void;
  }
}

enum MatchMode {
  exact @0;
  prefix @1;
  regex @2;
  glob @3;
}

struct RouteRule {
  mode @0 :MatchMode;
  pattern @1 :Text;
  rewrite :union {
    some @2 :Text;
    none @3 :Void;
  }
  tags @4 :List(Text);
}

struct StrMapEntry {
  key @0 :Text;
  value @1 :Text;
}

struct Int32MapEntry {
  key @0 :Text;
  value @1 :Int32;
}

struct EndpointConfig {
  name @0 :Text;
  address @1 :Text;
  port @2 :UInt32;
  tuning :union {
    some @3 :TransportTuning;
    none @4 :Void;
  }
  routes @5 :List(RouteRule);
  headers @6 :List(StrMapEntry);
  limits @7 :List(Int32MapEntry);
  allowList :union {
    some @8 :List(Text);
    none @9 :Void;
  }
}

struct EndpointMapEntry {
  key @0 :Text;
  value @1 :EndpointConfig;
}

struct ServiceManifest {
  manifestId @0 :Text;
  environment @1 :Text;
  revision @2 :UInt64;
  defaults :union {
    some @3 :TransportTuning;
    none @4 :Void;
  }
  endpoints @5 :List(EndpointMapEntry);
  fallbackChain @6 :List(EndpointConfig);
}

# ============================================================================
# Workload 2: ProtocolBatch
# ============================================================================

struct GridPos {
  row @0 :UInt32;
  col @1 :UInt32;
}

struct GridRange {
  start @0 :GridPos;
  end @1 :GridPos;
}

struct SourceRef {
  uri @0 :Text;
  range @1 :GridRange;
}

enum DiagLevel {
  info @0;
  warning @1;
  error @2;
  fatal @3;
}

struct DiagnosticItem {
  loc @0 :SourceRef;
  level @1 :DiagLevel;
  code @2 :UInt32;
  message @3 :Text;
  hint :union {
    some @4 :Text;
    none @5 :Void;
  }
  related @6 :List(SourceRef);
}

struct PatchOp {
  range @0 :GridRange;
  replacement @1 :Text;
  priority :union {
    some @2 :UInt32;
    none @3 :Void;
  }
}

struct PatchMapEntry {
  key @0 :Text;
  value @1 :List(PatchOp);
}

struct PingPayload {
  nonce @0 :UInt64;
  clientClockUs @1 :UInt64;
}

struct QueryPayload {
  target @0 :SourceRef;
  symbolFilter @1 :Text;
  includeIndirect @2 :Bool;
}

struct DiagnosticsPayload {
  documentUri @0 :Text;
  version @1 :UInt32;
  items @2 :List(DiagnosticItem);
}

struct EditPayload {
  transactionId @0 :Text;
  filePatches @1 :List(PatchMapEntry);
}

struct StatusPayload {
  activeWorkers @0 :UInt32;
  queuedJobs @1 :UInt32;
  loadAvg @2 :Float32;
  stateLabel @3 :Text;
}

enum ChannelKind {
  control @0;
  query @1;
  diagnostic @2;
  mutation @3;
}

struct RpcEnvelope {
  seq @0 :UInt64;
  tsUs @1 :UInt64;
  channel @2 :ChannelKind;
  replyTo :union {
    some @3 :UInt64;
    none @4 :Void;
  }
  traceId :union {
    some @5 :Text;
    none @6 :Void;
  }
  body :union {
    ping @7 :PingPayload;
    query @8 :QueryPayload;
    diagnostics @9 :DiagnosticsPayload;
    edit @10 :EditPayload;
    status @11 :StatusPayload;
  }
}

struct ProtocolBatch {
  sessionId @0 :Text;
  messages @1 :List(RpcEnvelope);
}

# ============================================================================
# Workload 3: SensorStream
# ============================================================================

enum PacketKind {
  telemetry @0;
  calibration @1;
  heartbeat @2;
  alert @3;
}

struct PacketHeader {
  seq @0 :UInt64;
  tickNs @1 :UInt64;
  deviceId @2 :UInt32;
  kind @3 :PacketKind;
  statusWords @4 :List(UInt32);
}

struct SensorPacket {
  header @0 :PacketHeader;
  jointPos @1 :List(Float32);
  pose @2 :List(Float64);
  matrixRows @3 :List(List(Float32));
  rawBlob @4 :Data;
  faultNote :union {
    some @5 :Text;
    none @6 :Void;
  }
}

struct SensorStream {
  streamId @0 :Text;
  sourceTag @1 :Text;
  packets @2 :List(SensorPacket);
}

# ============================================================================
# Workload 4: HierarchyTree
# ============================================================================

enum NodeKind {
  root @0;
  group @1;
  leaf @2;
  alias @3;
}

struct LeafMetric {
  value @0 :Float64;
  count @1 :UInt64;
  unit @2 :Text;
}

struct GroupStats {
  childBudget @0 :UInt32;
  aggregateWeight @1 :Float64;
  sealed @2 :Bool;
}

struct LinkTarget {
  targetNodeId @0 :UInt64;
  aliasPath @1 :Text;
}

struct TreeNode {
  nodeId @0 :UInt64;
  name @1 :Text;
  kind @2 :NodeKind;
  annotation :union {
    some @3 :Text;
    none @4 :Void;
  }
  payload :union {
    leafMetric @5 :LeafMetric;
    groupStats @6 :GroupStats;
    linkTarget @7 :LinkTarget;
  }
  children @8 :List(TreeNode);
  overrideNode :union {
    some @9 :TreeNode;
    none @10 :Void;
  }
}

struct HierarchyTree {
  treeName @0 :Text;
  maxDepth @1 :UInt32;
  root @2 :TreeNode;
}
