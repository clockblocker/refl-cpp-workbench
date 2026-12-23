#include "suite_internal.hpp"

#include <rfl.hpp>
#include <rfl/Generic.hpp>
#include <rfl/json.hpp>

#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace json_guinea_pigs {

// Faithful V0_main-compatible extract of clockblocker/obs-websocket#1
// (src/protocol/ProtocolTypes.h): preserves all 9 WebSocket v5 OpCodes, the
// 9-alternative untagged rfl::Variant WebSocketMessage (with EqualTo<op>
// validators), and the validator-heavy RPC request/response structs.
// Replaces nlohmann::json with rfl::Generic and strips showcase-only
// DefaultVal/Deprecated wrappers so V0_main, V1_uq, and perf/json-maxxing
// share identical wire format.
namespace obs_ws {

enum class WebSocketOpCode : uint8_t {
  Hello = 0,
  Identify = 1,
  Identified = 2,
  Reidentify = 3,
  Event = 5,
  Request = 6,
  RequestResponse = 7,
  RequestBatch = 8,
  RequestBatchResponse = 9,
};

using NonEmptyString = rfl::Validator<std::string, rfl::Size<rfl::Minimum<1>>>;
using SleepMillis = rfl::Validator<int64_t, rfl::Minimum<0>, rfl::Maximum<50000>>;
using SleepFrames = rfl::Validator<int64_t, rfl::Minimum<0>, rfl::Maximum<10000>>;
using MonitorIndex = rfl::Validator<int, rfl::Minimum<-1>, rfl::Maximum<9>>;

using JsonObject = rfl::Object<rfl::Generic>;
using NonEmptyJsonObject = rfl::Validator<JsonObject, rfl::Size<rfl::Minimum<1>>>;

using VideoMixType = rfl::Literal<
    "OBS_WEBSOCKET_VIDEO_MIX_TYPE_PREVIEW",
    "OBS_WEBSOCKET_VIDEO_MIX_TYPE_PROGRAM",
    "OBS_WEBSOCKET_VIDEO_MIX_TYPE_MULTIVIEW">;

struct HelloAuthentication {
  rfl::Description<"Base64-encoded challenge string", std::string> challenge;
  rfl::Description<"Base64-encoded salt string", std::string> salt;
};

struct HelloData {
  rfl::Description<"Current OBS Studio version", std::string> obsStudioVersion;
  rfl::Description<"Current obs-websocket version", std::string> obsWebSocketVersion;
  rfl::Description<"Current obs-websocket RPC version", uint8_t> rpcVersion;
  rfl::Description<"Authentication parameters", std::optional<HelloAuthentication>> authentication;
};

struct IdentifyData {
  rfl::Description<"Requested RPC version", uint8_t> rpcVersion;
  rfl::Description<"Authentication string", std::optional<std::string>> authentication;
  rfl::Description<"EventSubscription bitmask", uint64_t> eventSubscriptions = 1023;
};

struct IdentifiedData {
  rfl::Description<"Negotiated RPC version", uint8_t> negotiatedRpcVersion;
};

struct ReidentifyData {
  rfl::Description<"Updated EventSubscription bitmask", uint64_t> eventSubscriptions = 1023;
};

struct EventData {
  rfl::Description<"Name of emitted event", NonEmptyString> eventType;
  rfl::Description<"EventSubscription bit", uint64_t> eventIntent;
  rfl::Description<"Event-specific data object", std::optional<JsonObject>> eventData;
};

struct RequestMessageData {
  rfl::Description<"Request name", NonEmptyString> requestType;
  rfl::Description<"Client requestId", std::string> requestId;
  rfl::Description<"Request parameters", std::optional<JsonObject>> requestData;
};

struct RequestStatusPayload {
  rfl::Description<"True if succeeded", bool> result;
  rfl::Description<"RequestStatus code", int> code;
  rfl::Description<"Optional error detail", std::optional<std::string>> comment;
};

struct RequestResponseData {
  rfl::Description<"Mirrored requestType", std::string> requestType;
  rfl::Description<"Mirrored requestId", std::string> requestId;
  rfl::Description<"Result status", RequestStatusPayload> requestStatus;
  rfl::Description<"Response data", std::optional<JsonObject>> responseData;
};

struct RequestBatchItem {
  rfl::Description<"Request name", std::string> requestType;
  rfl::Description<"Optional requestId", std::optional<std::string>> requestId;
  rfl::Description<"Request parameters", std::optional<JsonObject>> requestData;
  rfl::Description<"Input variable substitutions", std::optional<JsonObject>> inputVariables;
  rfl::Description<"Output variable captures", std::optional<JsonObject>> outputVariables;
};

struct RequestBatchData {
  rfl::Description<"Client requestId", std::string> requestId;
  rfl::Description<"Halt on first failure", bool> haltOnFailure = false;
  rfl::Description<"ExecutionType mode", int8_t> executionType = 0;
  rfl::Description<"Initial batch variables", std::optional<JsonObject>> variables;
  rfl::Description<"Ordered requests", std::vector<RequestBatchItem>> requests;
};

struct RequestBatchResultItem {
  rfl::Description<"Mirrored requestType", std::string> requestType;
  rfl::Description<"Mirrored requestId", std::optional<std::string>> requestId;
  rfl::Description<"Result status", RequestStatusPayload> requestStatus;
  rfl::Description<"Response data", std::optional<JsonObject>> responseData;
};

struct RequestBatchResponseData {
  rfl::Description<"Mirrored requestId", std::string> requestId;
  rfl::Description<"Per-request results", std::vector<RequestBatchResultItem>> results;
};

struct HelloMessage {
  rfl::Validator<uint8_t, rfl::EqualTo<static_cast<uint8_t>(WebSocketOpCode::Hello)>> op =
      static_cast<uint8_t>(WebSocketOpCode::Hello);
  HelloData d;
};

struct IdentifyMessage {
  rfl::Validator<uint8_t, rfl::EqualTo<static_cast<uint8_t>(WebSocketOpCode::Identify)>> op =
      static_cast<uint8_t>(WebSocketOpCode::Identify);
  IdentifyData d;
};

struct IdentifiedMessage {
  rfl::Validator<uint8_t, rfl::EqualTo<static_cast<uint8_t>(WebSocketOpCode::Identified)>> op =
      static_cast<uint8_t>(WebSocketOpCode::Identified);
  IdentifiedData d;
};

struct ReidentifyMessage {
  rfl::Validator<uint8_t, rfl::EqualTo<static_cast<uint8_t>(WebSocketOpCode::Reidentify)>> op =
      static_cast<uint8_t>(WebSocketOpCode::Reidentify);
  ReidentifyData d;
};

struct EventMessage {
  rfl::Validator<uint8_t, rfl::EqualTo<static_cast<uint8_t>(WebSocketOpCode::Event)>> op =
      static_cast<uint8_t>(WebSocketOpCode::Event);
  EventData d;
};

struct RequestMessage {
  rfl::Validator<uint8_t, rfl::EqualTo<static_cast<uint8_t>(WebSocketOpCode::Request)>> op =
      static_cast<uint8_t>(WebSocketOpCode::Request);
  RequestMessageData d;
};

struct RequestResponseMessage {
  rfl::Validator<uint8_t, rfl::EqualTo<static_cast<uint8_t>(WebSocketOpCode::RequestResponse)>> op =
      static_cast<uint8_t>(WebSocketOpCode::RequestResponse);
  RequestResponseData d;
};

struct RequestBatchMessage {
  rfl::Validator<uint8_t, rfl::EqualTo<static_cast<uint8_t>(WebSocketOpCode::RequestBatch)>> op =
      static_cast<uint8_t>(WebSocketOpCode::RequestBatch);
  RequestBatchData d;
};

struct RequestBatchResponseMessage {
  rfl::Validator<uint8_t,
                 rfl::EqualTo<static_cast<uint8_t>(WebSocketOpCode::RequestBatchResponse)>>
      op = static_cast<uint8_t>(WebSocketOpCode::RequestBatchResponse);
  RequestBatchResponseData d;
};

// 9-alternative untagged rfl::Variant (discriminated only by EqualTo<op> validator!)
using WebSocketMessage = rfl::Variant<
    HelloMessage, IdentifyMessage, IdentifiedMessage, ReidentifyMessage, EventMessage,
    RequestMessage, RequestResponseMessage, RequestBatchMessage, RequestBatchResponseMessage>;

// Typed RPC payloads exercising 14 Validators, Literal, Description, float/double/uint64
struct GetVersionResponse {
  rfl::Description<"OBS version", std::string> obsVersion;
  rfl::Description<"obs-websocket version", std::string> obsWebSocketVersion;
  rfl::Description<"RPC version", int> rpcVersion;
  rfl::Description<"Available requests", std::vector<std::string>> availableRequests;
  rfl::Description<"Supported image formats", std::vector<std::string>> supportedImageFormats;
  rfl::Description<"Platform", std::string> platform;
  rfl::Description<"Platform description", std::string> platformDescription;
};

struct GetStatsResponse {
  rfl::Description<"CPU usage", double> cpuUsage;
  rfl::Description<"Memory MB", double> memoryUsage;
  rfl::Description<"Disk space", double> availableDiskSpace;
  rfl::Description<"Active FPS", double> activeFps;
  rfl::Description<"Avg render ms", double> averageFrameRenderTime;
  rfl::Description<"Render skipped", uint64_t> renderSkippedFrames;
  rfl::Description<"Render total", uint64_t> renderTotalFrames;
  rfl::Description<"Output skipped", uint64_t> outputSkippedFrames;
  rfl::Description<"Output total", uint64_t> outputTotalFrames;
  rfl::Description<"WS incoming", uint64_t> webSocketSessionIncomingMessages;
  rfl::Description<"WS outgoing", uint64_t> webSocketSessionOutgoingMessages;
};

struct GetStreamStatusResponse {
  rfl::Description<"Active", bool> outputActive;
  rfl::Description<"Reconnecting", bool> outputReconnecting;
  rfl::Description<"Timecode", std::string> outputTimecode;
  rfl::Description<"Duration ms", uint64_t> outputDuration;
  rfl::Description<"Congestion", float> outputCongestion;
  rfl::Description<"Bytes", uint64_t> outputBytes;
  rfl::Description<"Skipped", int> outputSkippedFrames;
  rfl::Description<"Total", int> outputTotalFrames;
};

struct GetRecordStatusResponse {
  rfl::Description<"Active", bool> outputActive;
  rfl::Description<"Paused", bool> outputPaused;
  rfl::Description<"Timecode", std::string> outputTimecode;
  rfl::Description<"Duration ms", uint64_t> outputDuration;
  rfl::Description<"Bytes", uint64_t> outputBytes;
};

struct MonitorInfo {
  rfl::Description<"Monitor name", std::string> monitorName;
  rfl::Description<"Index", int> monitorIndex;
  rfl::Description<"Width", int> monitorWidth;
  rfl::Description<"Height", int> monitorHeight;
  rfl::Description<"Pos X", int> monitorPositionX;
  rfl::Description<"Pos Y", int> monitorPositionY;
};

struct GetMonitorListResponse {
  rfl::Description<"Detected monitors", std::vector<MonitorInfo>> monitors;
};

struct KeyModifiers {
  rfl::Description<"Shift", bool> shift = false;
  rfl::Description<"CTRL", bool> control = false;
  rfl::Description<"ALT", bool> alt = false;
  rfl::Description<"CMD", bool> command = false;
};

struct TriggerHotkeyByKeySequenceRequest {
  rfl::Description<"OBS key ID", std::optional<NonEmptyString>> keyId;
  rfl::Description<"Key modifiers", std::optional<KeyModifiers>> keyModifiers;
};

struct SleepRequest {
  rfl::Description<"Sleep ms", std::optional<SleepMillis>> sleepMillis;
  rfl::Description<"Sleep frames", std::optional<SleepFrames>> sleepFrames;
};

struct OpenVideoMixProjectorRequest {
  rfl::Description<"Mix type", VideoMixType> videoMixType;
  rfl::Description<"Monitor index", MonitorIndex> monitorIndex = MonitorIndex(-1);
  rfl::Description<"Geometry", std::optional<NonEmptyString>> projectorGeometry;
};

struct OpenSourceProjectorRequest {
  rfl::Description<"Canvas UUID", std::optional<NonEmptyString>> canvasUuid;
  rfl::Description<"Source name", std::optional<NonEmptyString>> sourceName;
  rfl::Description<"Source UUID", std::optional<NonEmptyString>> sourceUuid;
  rfl::Description<"Monitor index", MonitorIndex> monitorIndex = MonitorIndex(-1);
  rfl::Description<"Geometry", std::optional<NonEmptyString>> projectorGeometry;
};

struct GetCurrentProgramSceneResponse {
  rfl::Description<"Scene name", std::string> sceneName;
  rfl::Description<"Scene UUID", std::string> sceneUuid;
  rfl::Description<"Deprecated scene name", std::string> currentProgramSceneName;
  rfl::Description<"Deprecated scene UUID", std::string> currentProgramSceneUuid;
};

struct RpcBatch {
  GetVersionResponse version;
  GetStatsResponse stats;
  GetStreamStatusResponse stream_status;
  GetRecordStatusResponse record_status;
  GetMonitorListResponse monitors;
  TriggerHotkeyByKeySequenceRequest hotkey;
  SleepRequest sleep_req;
  OpenVideoMixProjectorRequest mix_proj;
  OpenSourceProjectorRequest src_proj;
  GetCurrentProgramSceneResponse cur_scene;
};

}  // namespace obs_ws

namespace {

obs_ws::JsonObject make_kv(std::initializer_list<std::pair<const char*, rfl::Generic>> kvs) {
  obs_ws::JsonObject obj;
  for (const auto& [k, v] : kvs) {
    obj[k] = v;
  }
  return obj;
}

std::vector<obs_ws::WebSocketMessage> make_ws_frames() {
  std::vector<obs_ws::WebSocketMessage> frames;
  frames.reserve(12);

  // Op 0: Hello (alt 0)
  frames.push_back(obs_ws::HelloMessage{
      .d = obs_ws::HelloData{
          .obsStudioVersion = "31.0.2",
          .obsWebSocketVersion = "5.5.4",
          .rpcVersion = 1,
          .authentication = obs_ws::HelloAuthentication{
              .challenge = "s4f29+8xK1mPqR7vN3wYzA==",
              .salt = "9bE1dF3gH5jK7lM9nP1qRs==",
          },
      },
  });

  // Op 1: Identify (alt 1)
  frames.push_back(obs_ws::IdentifyMessage{
      .d = obs_ws::IdentifyData{
          .rpcVersion = 1,
          .authentication = "base64hashvalue0123456789abcdef==",
          .eventSubscriptions = 2047,
      },
  });

  // Op 2: Identified (alt 2)
  frames.push_back(obs_ws::IdentifiedMessage{
      .d = obs_ws::IdentifiedData{.negotiatedRpcVersion = 1},
  });

  // Op 3: Reidentify (alt 3)
  frames.push_back(obs_ws::ReidentifyMessage{
      .d = obs_ws::ReidentifyData{.eventSubscriptions = 1023},
  });

  // Op 5: Event (alt 4)
  frames.push_back(obs_ws::EventMessage{
      .d = obs_ws::EventData{
          .eventType = obs_ws::NonEmptyString("CurrentProgramSceneChanged"),
          .eventIntent = 4,
          .eventData = make_kv({{"sceneName", std::string("Gaming Scene")},
                                {"sceneUuid", std::string("9f8e7d6c-5b4a-3210-fedc-ba9876543210")}}),
      },
  });

  // Op 6: Request (alt 5)
  frames.push_back(obs_ws::RequestMessage{
      .d = obs_ws::RequestMessageData{
          .requestType = obs_ws::NonEmptyString("SetCurrentProgramScene"),
          .requestId = "req-00042",
          .requestData = make_kv({{"sceneName", std::string("BRB Scene")}}),
      },
  });

  // Op 7: RequestResponse (alt 6 — probes 6 earlier alts!)
  frames.push_back(obs_ws::RequestResponseMessage{
      .d = obs_ws::RequestResponseData{
          .requestType = "GetStats",
          .requestId = "req-00043",
          .requestStatus = obs_ws::RequestStatusPayload{.result = true, .code = 100, .comment = std::nullopt},
          .responseData = make_kv({{"cpuUsage", 14.25}, {"activeFps", 59.94}, {"renderTotalFrames", 180420}}),
      },
  });

  // Op 8: RequestBatch (alt 7 — probes 7 earlier alts!)
  std::vector<obs_ws::RequestBatchItem> batch_items;
  for (int i = 0; i < 4; ++i) {
    batch_items.push_back(obs_ws::RequestBatchItem{
        .requestType = (i % 2 == 0) ? "SetSceneItemEnabled" : "Sleep",
        .requestId = "sub-" + std::to_string(i),
        .requestData = make_kv({{"sceneName", std::string("Main")}, {"sceneItemId", i + 10}, {"sceneItemEnabled", (i % 2 == 0)}}),
        .inputVariables = std::nullopt,
        .outputVariables = std::nullopt,
    });
  }
  frames.push_back(obs_ws::RequestBatchMessage{
      .d = obs_ws::RequestBatchData{
          .requestId = "batch-001",
          .haltOnFailure = true,
          .executionType = 1,
          .variables = make_kv({{"scene", std::string("Main")}}),
          .requests = std::move(batch_items),
      },
  });

  // Op 9: RequestBatchResponse (alt 8 — worst-case last alt, probes ALL 8 earlier alts!)
  std::vector<obs_ws::RequestBatchResultItem> batch_results;
  for (int i = 0; i < 4; ++i) {
    batch_results.push_back(obs_ws::RequestBatchResultItem{
        .requestType = (i % 2 == 0) ? "SetSceneItemEnabled" : "Sleep",
        .requestId = "sub-" + std::to_string(i),
        .requestStatus = obs_ws::RequestStatusPayload{.result = true, .code = 100, .comment = std::nullopt},
        .responseData = make_kv({{"ok", true}, {"idx", i}}),
    });
  }
  frames.push_back(obs_ws::RequestBatchResponseMessage{
      .d = obs_ws::RequestBatchResponseData{
          .requestId = "batch-001",
          .results = std::move(batch_results),
      },
  });

  return frames;
}

obs_ws::RpcBatch make_rpc_batch() {
  std::vector<std::string> avail;
  avail.reserve(32);
  for (int i = 0; i < 32; ++i) {
    avail.push_back("GetObsResourceMethod_" + std::to_string(i));
  }
  return obs_ws::RpcBatch{
      .version = obs_ws::GetVersionResponse{
          .obsVersion = "31.0.2",
          .obsWebSocketVersion = "5.5.4",
          .rpcVersion = 1,
          .availableRequests = std::move(avail),
          .supportedImageFormats = std::vector<std::string>{"png", "jpg", "jpeg", "bmp", "webp"},
          .platform = "ubuntu",
          .platformDescription = "Ubuntu 24.04.1 LTS",
      },
      .stats = obs_ws::GetStatsResponse{
          .cpuUsage = 12.84,
          .memoryUsage = 842.65,
          .availableDiskSpace = 512048.125,
          .activeFps = 60.0,
          .averageFrameRenderTime = 1.875,
          .renderSkippedFrames = 3,
          .renderTotalFrames = 360000,
          .outputSkippedFrames = 1,
          .outputTotalFrames = 359999,
          .webSocketSessionIncomingMessages = 4821,
          .webSocketSessionOutgoingMessages = 9104,
      },
      .stream_status = obs_ws::GetStreamStatusResponse{
          .outputActive = true,
          .outputReconnecting = false,
          .outputTimecode = "01:40:12.500",
          .outputDuration = 6012500,
          .outputCongestion = 0.025f,
          .outputBytes = 4509375000ULL,
          .outputSkippedFrames = 2,
          .outputTotalFrames = 360750,
      },
      .record_status = obs_ws::GetRecordStatusResponse{
          .outputActive = true,
          .outputPaused = false,
          .outputTimecode = "00:45:10.000",
          .outputDuration = 2710000,
          .outputBytes = 2180400000ULL,
      },
      .monitors = obs_ws::GetMonitorListResponse{
          .monitors = std::vector<obs_ws::MonitorInfo>{
              obs_ws::MonitorInfo{.monitorName = "DP-1 (0)", .monitorIndex = 0, .monitorWidth = 2560, .monitorHeight = 1440, .monitorPositionX = 0, .monitorPositionY = 0},
              obs_ws::MonitorInfo{.monitorName = "HDMI-1 (1)", .monitorIndex = 1, .monitorWidth = 1920, .monitorHeight = 1080, .monitorPositionX = 2560, .monitorPositionY = 180},
          },
      },
      .hotkey = obs_ws::TriggerHotkeyByKeySequenceRequest{
          .keyId = obs_ws::NonEmptyString("OBS_KEY_F9"),
          .keyModifiers = obs_ws::KeyModifiers{.shift = true, .control = true, .alt = false, .command = false},
      },
      .sleep_req = obs_ws::SleepRequest{
          .sleepMillis = obs_ws::SleepMillis(250),
          .sleepFrames = obs_ws::SleepFrames(15),
      },
      .mix_proj = obs_ws::OpenVideoMixProjectorRequest{
          .videoMixType = obs_ws::VideoMixType::make<"OBS_WEBSOCKET_VIDEO_MIX_TYPE_PROGRAM">(),
          .monitorIndex = obs_ws::MonitorIndex(1),
          .projectorGeometry = std::nullopt,
      },
      .src_proj = obs_ws::OpenSourceProjectorRequest{
          .canvasUuid = std::nullopt,
          .sourceName = obs_ws::NonEmptyString("Camera 1"),
          .sourceUuid = obs_ws::NonEmptyString("11223344-5566-7788-99aa-bbccddeeff00"),
          .monitorIndex = obs_ws::MonitorIndex(0),
          .projectorGeometry = std::nullopt,
      },
      .cur_scene = obs_ws::GetCurrentProgramSceneResponse{
          .sceneName = "Main Studio",
          .sceneUuid = "abcdef01-2345-6789-abcd-ef0123456789",
          .currentProgramSceneName = "Main Studio",
          .currentProgramSceneUuid = "abcdef01-2345-6789-abcd-ef0123456789",
      },
  };
}

struct ObsWsFixtures {
  std::vector<obs_ws::WebSocketMessage> frames_obj;
  std::vector<std::string> frames_json;
  std::string frames_concat;

  obs_ws::RpcBatch rpc_obj;
  std::string rpc_json;
};

ObsWsFixtures g_obs;

}  // namespace

void init_obs_ws(const SuitePaths&) {
  g_obs.frames_obj = make_ws_frames();
  double frames_bytes = 0.0;
  for (std::size_t i = 0; i < g_obs.frames_obj.size(); ++i) {
    auto s = rfl::json::write(g_obs.frames_obj[i]);
    auto re = rfl::json::read<obs_ws::WebSocketMessage>(s);
    if (!re) {
      throw std::runtime_error("obs_ws frame " + std::to_string(i) + " read failed: " +
                               re.error().what());
    }
    if (re->index() != g_obs.frames_obj[i].index()) {
      throw std::runtime_error("obs_ws frame " + std::to_string(i) + " variant index mismatch");
    }
    frames_bytes += static_cast<double>(s.size());
    if (i > 0) g_obs.frames_concat.push_back('\n');
    g_obs.frames_concat.append(s);
    g_obs.frames_json.push_back(std::move(s));
  }
  const std::string frames_hash = fnv1a_64_hex(g_obs.frames_concat);

  g_obs.rpc_obj = make_rpc_batch();
  g_obs.rpc_json = rfl::json::write(g_obs.rpc_obj);
  auto rpc_re = rfl::json::read<obs_ws::RpcBatch>(g_obs.rpc_json);
  if (!rpc_re) {
    throw std::runtime_error("obs_ws RpcBatch read failed: " + rpc_re.error().what());
  }
  if (rpc_re->version.availableRequests.value().size() != 32 ||
      rpc_re->monitors.monitors.value().size() != 2) {
    throw std::runtime_error("obs_ws RpcBatch field mismatch");
  }
  const std::string rpc_hash = fnv1a_64_hex(g_obs.rpc_json);

  add_case("obs_ws_frames_read", "guinea-pig", "obs-websocket", "read", frames_bytes, frames_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               for (const auto& s : g_obs.frames_json) {
                 auto r = rfl::json::read<obs_ws::WebSocketMessage>(s);
                 sink += r ? (r->index() + 1) : 0;
               }
             }
             return sink;
           });

  add_case("obs_ws_frames_write", "guinea-pig", "obs-websocket", "write", frames_bytes, frames_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               for (const auto& m : g_obs.frames_obj) {
                 sink += rfl::json::write(m).size();
               }
             }
             return sink;
           });

  add_case("obs_ws_rpc_read", "guinea-pig", "obs-websocket", "read",
           static_cast<double>(g_obs.rpc_json.size()), rpc_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r = rfl::json::read<obs_ws::RpcBatch>(g_obs.rpc_json);
               sink += r->version.availableRequests.value().size() +
                       static_cast<uint64_t>(r->stats.renderTotalFrames.value());
             }
             return sink;
           });

  add_case("obs_ws_rpc_write", "guinea-pig", "obs-websocket", "write",
           static_cast<double>(g_obs.rpc_json.size()), rpc_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               sink += rfl::json::write(g_obs.rpc_obj).size();
             }
             return sink;
           });
}

}  // namespace json_guinea_pigs
