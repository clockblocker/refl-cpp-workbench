#include "suite_internal.hpp"

#include "state/serialised_config.hpp"

#include <rfl.hpp>
#include <rfl/Generic.hpp>
#include <rfl/json.hpp>

#include <array>
#include <cstddef>
#include <cstdint>
#include <future>
#include <map>
#include <memory>
#include <optional>
#include <stdexcept>
#include <string>
#include <type_traits>
#include <utility>
#include <vector>

// Exact wire-format mirrors of Wolf's REST API, event, reflector, and OpenAPI structs
// (reproduced standalone without Boost.Asio / Immer / GStreamer runtime deps;
// reuses wolf::config::{ClientSettings, ControllerType, AppCMD, AppDocker} verbatim
// from state/serialised_config.hpp).
//
// Sources in .work/repos/wolf/:
// - src/core/src/core/virtual-display.hpp:11-15      (DisplayMode)
// - src/core/src/core/audio.hpp:25-45                (AudioMode)
// - src/moonlight-server/events/events.hpp:46,141-198,227-284
//     (RunnerTypes, VideoSettings, AudioSettings, JoinLobbyEvent, LeaveLobbyEvent,
//      StopLobbyEvent, ColorRange, ColorSpace, VideoSession, AudioSession)
// - src/moonlight-server/events/reflectors.hpp:45-61,95-101,142-159,177-187
//     (App::ReflType, Profile::ReflType, StreamSession::ReflType, Lobby::ReflType)
// - src/moonlight-server/api/api.hpp:15-176          (REST API request/response structs)
// - src/moonlight-server/api/openapi.cpp:5-108       (OpenAPIComponents, OpenAPISchema, JSONSchema)
// - src/moonlight-server/api/unix_socket_server.cpp:34-321 (endpoint schema registry)
namespace wolf_api_wire {

using RunnerTypes = rfl::TaggedUnion<"type", wolf::config::AppCMD, wolf::config::AppDocker>;

// src/core/src/core/virtual-display.hpp:11-15
struct DisplayMode {
  int width;
  int height;
  int refreshRate;
};

// src/core/src/core/audio.hpp:25-45
struct AudioMode {
  enum class Speakers {
    FRONT_LEFT,
    FRONT_RIGHT,
    FRONT_CENTER,
    LOW_FREQUENCY,
    BACK_LEFT,
    BACK_RIGHT,
    SIDE_LEFT,
    SIDE_RIGHT,
    MAX_SPEAKERS,
  };

  int channels{};
  int streams{};
  int coupled_streams{};
  std::vector<Speakers> speakers;
  int bitrate{};
  int sample_rate = 48000;
};

// src/moonlight-server/events/events.hpp:141-152
struct VideoSettings {
  int width;
  int height;
  int refresh_rate;
  std::string wayland_render_node;
  std::string runner_render_node;
  std::string video_producer_buffer_caps;
};

struct AudioSettings {
  int channel_count;
};

// src/moonlight-server/events/events.hpp:180-198
struct JoinLobbyEvent {
  const std::string lobby_id;
  const std::size_t moonlight_session_id;
  std::optional<std::vector<short>> pin = std::nullopt;
  rfl::Skip<std::shared_ptr<std::promise<std::string>>> error_message =
      std::make_shared<std::promise<std::string>>();
};

struct LeaveLobbyEvent {
  const std::string lobby_id;
  const std::size_t moonlight_session_id;
};

struct StopLobbyEvent {
  const std::string lobby_id;
  std::optional<std::vector<short>> pin = std::nullopt;
};

// src/moonlight-server/events/events.hpp:227-284
enum class ColorRange {
  JPEG,
  MPEG
};

enum class ColorSpace : int {
  BT601,
  BT709,
  BT2020
};

struct VideoSession {
  DisplayMode display_mode;
  std::string gst_pipeline;
  std::string render_node;
  std::size_t session_id;
  std::uint16_t port;
  int timeout_ms;
  bool wait_for_ping = true;
  int packet_size;
  int frames_with_invalid_ref_threshold;
  int fec_percentage;
  int min_required_fec_packets;
  long bitrate_kbps;
  int slices_per_frame;
  ColorRange color_range;
  ColorSpace color_space;
  std::string client_ip;
  std::array<char, 16> rtp_secret_payload;
};

struct AudioSession {
  std::string gst_pipeline;
  std::size_t session_id;
  bool encrypt_audio;
  std::string aes_key;
  std::string aes_iv;
  std::uint16_t port;
  bool wait_for_ping = true;
  std::string client_ip;
  std::array<char, 16> rtp_secret_payload;
  int packet_duration;
  AudioMode audio_mode;
};

// src/moonlight-server/events/reflectors.hpp:45-61
struct AppRefl {
  const std::string title;
  const std::string id;
  const bool support_hdr;
  std::optional<std::string> icon_png_path;
  std::string h264_gst_pipeline;
  std::string hevc_gst_pipeline;
  std::string av1_gst_pipeline;
  std::string render_node;
  std::string opus_gst_pipeline;
  bool start_virtual_compositor;
  bool start_audio_server;
  RunnerTypes runner;
};

// src/moonlight-server/events/reflectors.hpp:95-101
struct ProfileRefl {
  std::string name;
  std::string id;
  std::string icon_png_path;
  std::optional<std::vector<short>> pin;
  std::vector<AppRefl> apps;
};

// src/moonlight-server/events/reflectors.hpp:142-159
struct StreamSessionRefl {
  std::string client_ip;
  std::string aes_key;
  std::string aes_iv;
  std::string rtsp_fake_ip;
  int video_width;
  int video_height;
  int video_refresh_rate;
  int audio_channel_count;
  std::optional<std::string> app_id;
  std::optional<std::string> client_id;
  std::optional<wolf::config::ClientSettings> client_settings;
};

// src/moonlight-server/events/reflectors.hpp:177-187
struct LobbyRefl {
  std::string id;
  std::string name;
  std::optional<std::string> icon_png_path;
  bool multi_user;
  std::string started_by_profile_id;
  bool pin_required;
  bool stop_when_everyone_leaves;
  RunnerTypes runner;
  std::vector<std::string> connected_sessions;
};

// src/moonlight-server/api/api.hpp:15-176
struct PendingPairClient {
  std::string pair_secret;
  rfl::Description<"The IP of the remote Moonlight client", std::string> client_ip;
};

struct PairRequest {
  std::string pair_secret;
  rfl::Description<"The PIN created by the remote Moonlight client", std::string> pin;
};

struct UnpairClientRequest {
  rfl::Description<"The client ID to unpair", std::string> client_id;
};

struct GenericSuccessResponse {
  bool success = true;
};

struct GenericErrorResponse {
  bool success = false;
  std::string error;
};

struct PendingPairRequestsResponse {
  bool success = true;
  std::vector<PendingPairClient> requests;
};

struct PairedClient {
  std::string client_id;
  std::string app_state_folder;
  wolf::config::ClientSettings settings = {};
};

struct PairedClientsResponse {
  bool success = true;
  std::vector<PairedClient> clients;
};

struct PartialClientSettings {
  std::optional<uint> run_uid;
  std::optional<uint> run_gid;
  std::optional<std::vector<wolf::config::ControllerType>> controllers_override;
  std::optional<float> mouse_acceleration;
  std::optional<float> v_scroll_acceleration;
  std::optional<float> h_scroll_acceleration;
  std::optional<wolf::config::ControllerType> motion_controller_override;
};

struct UpdateClientSettingsRequest {
  rfl::Description<"The client ID to identify the client (derived from certificate)", std::string>
      client_id;
  rfl::Description<"New app state folder path (optional)", std::optional<std::string>>
      app_state_folder;
  rfl::Description<"Client settings to update (only specified fields will be updated)",
                   std::optional<PartialClientSettings>>
      settings;
};

struct AppListResponse {
  bool success = true;
  std::vector<AppRefl> apps;
};

struct AppDeleteRequest {
  std::string id;
};

struct ProfileListResponse {
  bool success = true;
  std::vector<ProfileRefl> profiles;
};

struct ProfileRemoveRequest {
  std::string id;
};

struct StreamSessionCreated {
  bool success = true;
  std::string session_id;
};

struct StreamSessionListResponse {
  bool success = true;
  std::vector<StreamSessionRefl> sessions;
};

struct StreamSessionStartRequest {
  std::string session_id;
  VideoSession video_session;
  AudioSession audio_session;
};

struct StreamSessionPauseRequest {
  std::string session_id;
};

struct StreamSessionStopRequest {
  std::string session_id;
};

struct StreamSessionHandleInputRequest {
  std::string session_id;
  rfl::Description<"A HEX encoded Moonlight input packet, for the full format see: "
                   "games-on-whales.github.io/wolf/stable/protocols/input-data.html",
                   std::string>
      input_packet_hex;
};

struct CreateLobbyRequest {
  rfl::Description<"The profile that originally created the lobby", std::string> profile_id;
  std::string name;
  std::optional<std::string> icon_png_path;
  bool multi_user = true;
  rfl::Description<"If present, the pin that is required to join the lobby."
                   "If this is not set, then the lobby is open to everyone",
                   std::optional<std::vector<short>>>
      pin;
  bool stop_when_everyone_leaves = true;
  VideoSettings video_settings;
  AudioSettings audio_settings;
  rfl::Description<"Client settings to update (only specified fields will be updated)",
                   std::optional<PartialClientSettings>>
      client_settings;
  std::string runner_state_folder;
  RunnerTypes runner;
};

struct LobbiesResponse {
  bool success = true;
  std::vector<LobbyRefl> lobbies;
};

struct LobbyCreateResponse {
  bool success = true;
  std::string lobby_id;
};

struct RunnerStartRequest {
  bool stop_stream_when_over;
  RunnerTypes runner;
  std::string session_id;
};

struct DockerPullImageRequest {
  std::string image_name;
};

struct DockerPullImageResponse {
  bool success = true;
};

// src/moonlight-server/api/openapi.cpp:5-22
struct OpenAPIComponents {
  std::map<std::string, rfl::Object<rfl::Generic>> schemas;
};

struct OpenAPISchema {
  std::string openapi = "3.1.0";
  rfl::Object<rfl::Generic> info = {};
  std::vector<rfl::Object<rfl::Generic>> servers = {};
  rfl::Object<rfl::Object<rfl::Generic>> paths = {};
  OpenAPIComponents components = {};
};

struct JSONSchema {
  rfl::Rename<"$schema", std::string> schema;
  rfl::Rename<"$ref", std::string> ref;
  rfl::Rename<"$defs", std::optional<std::map<std::string, rfl::Object<rfl::Generic>>>> defs;
  std::optional<std::map<std::string, rfl::Object<rfl::Generic>>> definitions;
};

}  // namespace wolf_api_wire

namespace json_maxxing {
namespace {

struct WolfApiBatch {
  wolf_api_wire::StreamSessionStartRequest start_req;
  wolf_api_wire::StreamSessionListResponse sessions_resp;
  wolf_api_wire::CreateLobbyRequest create_lobby_req;
  wolf_api_wire::AppListResponse apps_resp;
  wolf_api_wire::ProfileListResponse profiles_resp;
  wolf_api_wire::LobbiesResponse lobbies_resp;
  wolf_api_wire::PairedClientsResponse clients_resp;
  wolf_api_wire::UpdateClientSettingsRequest update_client_req;
  wolf_api_wire::JoinLobbyEvent join_lobby_ev;
  wolf_api_wire::RunnerStartRequest runner_start_req;
};

struct WolfFixtures {
  std::string raw_json;
  std::optional<wolf::config::WolfConfig> obj;
  std::string ser_json;

  // OpenAPI & live REST API fixtures
  std::string openapi_json;
  std::optional<WolfApiBatch> api_obj;
  std::string api_start_json;
  std::string api_sessions_json;
  std::string api_create_lobby_json;
  std::string api_apps_json;
  std::string api_profiles_json;
  std::string api_lobbies_json;
  std::string api_clients_json;
  std::string api_update_client_json;
  std::string api_join_lobby_json;
  std::string api_runner_start_json;
};

WolfFixtures g_wolf;

wolf::config::AppDocker make_wolf_docker_runner(int idx) {
  return wolf::config::AppDocker{
      .name = "wolf-app-" + std::to_string(idx),
      .image = (idx % 2 == 0) ? "ghcr.io/games-on-whales/steam:edge"
                              : "ghcr.io/games-on-whales/retroarch:edge",
      .mounts = {"/etc/wolf/state:/home/retro:rw", "/dev/shm:/dev/shm:rw"},
      .env = {"RUN_SWAY=true", "GOW_REQUIRED_DEVICES=/dev/input/* /dev/dri/*",
              "TZ=UTC", "NVIDIA_DRIVER_CAPABILITIES=all"},
      .devices = {"/dev/dri/renderD128", "/dev/uinput"},
      .ports = {"47984:47984/tcp", "47998:47998/udp"},
      .base_create_json =
          R"({"HostConfig":{"IpcMode":"host","CapAdd":["SYS_ADMIN","NET_RAW"]}})",
  };
}

wolf_api_wire::AppRefl make_wolf_app_refl(int idx) {
  wolf_api_wire::RunnerTypes runner =
      (idx % 3 == 0)
          ? wolf_api_wire::RunnerTypes{wolf::config::AppCMD{
                .run_cmd = "sh -c \"exec /usr/bin/gamescope --expose-wayland -W 2560 -H 1440\""}}
          : wolf_api_wire::RunnerTypes{make_wolf_docker_runner(idx)};
  return wolf_api_wire::AppRefl{
      .title = "Wolf App " + std::to_string(idx),
      .id = "wolf-app-id-" + std::to_string(100 + idx),
      .support_hdr = (idx % 2 == 0),
      .icon_png_path = "/etc/wolf/icons/app_" + std::to_string(idx) + ".png",
      .h264_gst_pipeline =
          "nvh264enc preset=low-latency-hq zerolatency=true bitrate=20000 ! rtph264pay",
      .hevc_gst_pipeline =
          "nvh265enc preset=low-latency-hq zerolatency=true bitrate=20000 ! rtph265pay",
      .av1_gst_pipeline = "nvav1enc preset=p4 bitrate=15000 ! rtpav1pay",
      .render_node = "/dev/dri/renderD128",
      .opus_gst_pipeline = "opusenc bitrate=128000 frame-size=5 ! rtpopuspay",
      .start_virtual_compositor = true,
      .start_audio_server = true,
      .runner = std::move(runner),
  };
}

WolfApiBatch make_wolf_api_batch() {
  using namespace wolf_api_wire;
  using wolf::config::ClientSettings;
  using wolf::config::ControllerType;

  constexpr std::array<char, 16> kRtpSecret = {
      17, 34, 51, 68, 85, 102, 119, 12, 29, 46, 63, 80, 97, 114, 15, 31};

  StreamSessionStartRequest start_req{
      .session_id = "1844674407370955101",
      .video_session =
          VideoSession{
              .display_mode = DisplayMode{.width = 2560, .height = 1440, .refreshRate = 120},
              .gst_pipeline =
                  "interpipesrc name=video_101 ! videoconvert ! nvh265enc bitrate=35000 ! "
                  "h265parse ! rtph265pay config-interval=-1 ! udpsink",
              .render_node = "/dev/dri/renderD128",
              .session_id = 900100200301ULL,
              .port = 48100,
              .timeout_ms = 10000,
              .wait_for_ping = true,
              .packet_size = 1392,
              .frames_with_invalid_ref_threshold = 0,
              .fec_percentage = 20,
              .min_required_fec_packets = 2,
              .bitrate_kbps = 35000,
              .slices_per_frame = 1,
              .color_range = ColorRange::JPEG,
              .color_space = ColorSpace::BT709,
              .client_ip = "192.168.10.42",
              .rtp_secret_payload = kRtpSecret,
          },
      .audio_session =
          AudioSession{
              .gst_pipeline =
                  "pulsesrc device=virtual_sink_101.monitor ! audio/x-raw,channels=6,rate=48000 ! "
                  "opusenc bitrate=256000 ! rtpopuspay ! udpsink",
              .session_id = 900100200301ULL,
              .encrypt_audio = true,
              .aes_key = "00112233445566778899aabbccddeeff",
              .aes_iv = "ffeeddccbbaa99887766554433221100",
              .port = 48200,
              .wait_for_ping = true,
              .client_ip = "192.168.10.42",
              .rtp_secret_payload = kRtpSecret,
              .packet_duration = 5,
              .audio_mode =
                  AudioMode{
                      .channels = 6,
                      .streams = 4,
                      .coupled_streams = 2,
                      .speakers =
                          {AudioMode::Speakers::FRONT_LEFT, AudioMode::Speakers::FRONT_RIGHT,
                           AudioMode::Speakers::FRONT_CENTER, AudioMode::Speakers::LOW_FREQUENCY,
                           AudioMode::Speakers::BACK_LEFT, AudioMode::Speakers::BACK_RIGHT},
                      .bitrate = 256000,
                      .sample_rate = 48000,
                  },
          },
  };

  StreamSessionListResponse sessions_resp{.success = true, .sessions = {}};
  for (int i = 0; i < 4; ++i) {
    sessions_resp.sessions.push_back(StreamSessionRefl{
        .client_ip = "192.168.10." + std::to_string(40 + i),
        .aes_key = "a1b2c3d4e5f60718293a4b5c6d7e8f0" + std::to_string(i),
        .aes_iv = "102030405060708090a0b0c0d0e0f00" + std::to_string(i),
        .rtsp_fake_ip = "10.0.0." + std::to_string(10 + i),
        .video_width = (i % 2 == 0) ? 2560 : 1920,
        .video_height = (i % 2 == 0) ? 1440 : 1080,
        .video_refresh_rate = (i % 2 == 0) ? 120 : 60,
        .audio_channel_count = (i % 2 == 0) ? 6 : 2,
        .app_id = "wolf-app-id-" + std::to_string(100 + i),
        .client_id = "client-cert-" + std::to_string(1000 + i),
        .client_settings =
            ClientSettings{
                .run_uid = 1000u,
                .run_gid = 1000u,
                .controllers_override = {ControllerType::XBOX, ControllerType::PS},
                .mouse_acceleration = 1.25f,
                .v_scroll_acceleration = 1.0f,
                .h_scroll_acceleration = 1.0f,
                .motion_controller_override = ControllerType::PS,
            },
    });
  }

  CreateLobbyRequest create_lobby_req{
      .profile_id = "profile-main-01",
      .name = "Couch Co-Op Friday Night",
      .icon_png_path = "/etc/wolf/icons/steam.png",
      .multi_user = true,
      .pin = std::vector<short>{1, 4, 9, 2},
      .stop_when_everyone_leaves = true,
      .video_settings =
          VideoSettings{
              .width = 2560,
              .height = 1440,
              .refresh_rate = 120,
              .wayland_render_node = "/dev/dri/renderD128",
              .runner_render_node = "/dev/dri/renderD128",
              .video_producer_buffer_caps =
                  "video/x-raw(memory:DMABuf),format=DMA_DRM,drm-format=XR24",
          },
      .audio_settings = AudioSettings{.channel_count = 6},
      .client_settings =
          PartialClientSettings{
              .run_uid = 1000u,
              .run_gid = 1000u,
              .controllers_override =
                  std::vector<ControllerType>{ControllerType::PS, ControllerType::XBOX},
              .mouse_acceleration = 1.15f,
              .v_scroll_acceleration = 1.0f,
              .h_scroll_acceleration = 0.85f,
              .motion_controller_override = ControllerType::PS,
          },
      .runner_state_folder = "/etc/wolf/lobbies/coop-01",
      .runner = RunnerTypes{make_wolf_docker_runner(0)},
  };

  AppListResponse apps_resp{.success = true, .apps = {}};
  for (int i = 0; i < 6; ++i) {
    apps_resp.apps.push_back(make_wolf_app_refl(i));
  }

  ProfileListResponse profiles_resp{.success = true, .profiles = {}};
  for (int p = 0; p < 2; ++p) {
    ProfileRefl prof{
        .name = "Player " + std::to_string(p + 1),
        .id = "profile-id-" + std::to_string(p + 1),
        .icon_png_path = "/etc/wolf/icons/profile_" + std::to_string(p) + ".png",
        .pin = std::vector<short>{static_cast<short>(p + 1), 2, 3, 4},
        .apps = {},
    };
    prof.apps.push_back(make_wolf_app_refl(p * 2));
    prof.apps.push_back(make_wolf_app_refl(p * 2 + 1));
    profiles_resp.profiles.push_back(std::move(prof));
  }

  LobbiesResponse lobbies_resp{.success = true, .lobbies = {}};
  for (int i = 0; i < 3; ++i) {
    lobbies_resp.lobbies.push_back(LobbyRefl{
        .id = "lobby-uuid-" + std::to_string(i),
        .name = "Lobby #" + std::to_string(i + 1),
        .icon_png_path = "/etc/wolf/icons/lobby.png",
        .multi_user = true,
        .started_by_profile_id = "profile-id-1",
        .pin_required = (i % 2 == 0),
        .stop_when_everyone_leaves = true,
        .runner = RunnerTypes{make_wolf_docker_runner(i)},
        .connected_sessions = {"900100200301", "900100200302", "900100200303"},
    });
  }

  PairedClientsResponse clients_resp{.success = true, .clients = {}};
  for (int i = 0; i < 4; ++i) {
    clients_resp.clients.push_back(PairedClient{
        .client_id = "1289347198234" + std::to_string(i),
        .app_state_folder = "/etc/wolf/clients/client_" + std::to_string(i),
        .settings =
            ClientSettings{
                .run_uid = 1000u,
                .run_gid = 1000u,
                .controllers_override = {ControllerType::AUTO},
                .mouse_acceleration = 1.0f + 0.1f * static_cast<float>(i),
                .v_scroll_acceleration = 1.0f,
                .h_scroll_acceleration = 1.0f,
                .motion_controller_override = ControllerType::AUTO,
            },
    });
  }

  UpdateClientSettingsRequest update_client_req{
      .client_id = "12893471982340",
      .app_state_folder = std::string("/etc/wolf/clients/living_room_tv"),
      .settings =
          PartialClientSettings{
              .run_uid = 1000u,
              .run_gid = 1000u,
              .controllers_override =
                  std::vector<ControllerType>{ControllerType::NINTENDO, ControllerType::PS},
              .mouse_acceleration = 1.5f,
              .v_scroll_acceleration = 1.2f,
              .h_scroll_acceleration = 1.0f,
              .motion_controller_override = ControllerType::PS,
          },
  };

  JoinLobbyEvent join_lobby_ev{
      .lobby_id = "lobby-uuid-0",
      .moonlight_session_id = 900100200301ULL,
      .pin = std::vector<short>{1, 4, 9, 2},
  };

  RunnerStartRequest runner_start_req{
      .stop_stream_when_over = true,
      .runner = RunnerTypes{make_wolf_docker_runner(1)},
      .session_id = "900100200301",
  };

  return WolfApiBatch{
      .start_req = std::move(start_req),
      .sessions_resp = std::move(sessions_resp),
      .create_lobby_req = std::move(create_lobby_req),
      .apps_resp = std::move(apps_resp),
      .profiles_resp = std::move(profiles_resp),
      .lobbies_resp = std::move(lobbies_resp),
      .clients_resp = std::move(clients_resp),
      .update_client_req = std::move(update_client_req),
      .join_lobby_ev = std::move(join_lobby_ev),
      .runner_start_req = std::move(runner_start_req),
  };
}

// Faithfully mirrors wolf/src/moonlight-server/api/unix_socket_server.cpp:34-321
// + wolf/src/moonlight-server/api/openapi.cpp:24-103:
// Calls rfl::json::to_schema<T>() across all Wolf REST API structs, parses each
// schema back via rfl::json::read<JSONSchema>() into rfl::Object<rfl::Generic>,
// assembles components.schemas + paths, and serializes via rfl::json::write().
std::string build_wolf_openapi_json() {
  using namespace wolf_api_wire;

  OpenAPISchema schema{};
  schema.info["title"] = "Wolf API";
  schema.info["description"] = "API for the Wolf server";
  schema.info["version"] = "0.1";

  rfl::Object<rfl::Generic> server{};
  server["url"] = "http://localhost/";
  server["description"] = "Local development server";
  schema.servers.push_back(std::move(server));

  auto set_json_schema = [&schema](const std::string& schema_str) {
    JSONSchema request_schema = rfl::json::read<JSONSchema>(schema_str).value();
    if (request_schema.defs.value().has_value()) {
      for (const auto& [name, cur_schema] : request_schema.defs.value().value()) {
        schema.components.schemas[name] = cur_schema;
      }
    }
    if (request_schema.definitions.has_value()) {
      for (const auto& [name, cur_schema] : request_schema.definitions.value()) {
        schema.components.schemas[name] = cur_schema;
      }
    }
    auto reference = rfl::Generic::Object();
    reference["$ref"] = request_schema.ref.value();

    auto request_json = rfl::Generic::Object();
    request_json["schema"] = std::move(reference);

    auto request_content = rfl::Generic::Object();
    request_content["application/json"] = std::move(request_json);
    return request_content;
  };

  auto desc_to_json = [&set_json_schema](const char* description,
                                         const std::optional<std::string>& json_schema) {
    auto obj = rfl::Generic::Object();
    if (json_schema.has_value()) {
      obj["content"] = set_json_schema(*json_schema);
    }
    obj["description"] = std::string(description);
    return obj;
  };

  auto add_endpoint = [&](const char* method, const char* path, const char* summary,
                          const char* description,
                          const std::optional<std::string>& req_schema,
                          const std::vector<std::pair<int, std::string>>& resp_schemas) {
    rfl::Object<rfl::Generic> path_obj{};
    path_obj["summary"] = std::string(summary);
    path_obj["description"] = std::string(description);
    if (req_schema.has_value()) {
      auto req = desc_to_json("", req_schema);
      req["required"] = true;
      path_obj["requestBody"] = std::move(req);
    }
    auto responses = rfl::Generic::Object();
    for (const auto& [code, rschema] : resp_schemas) {
      responses[std::to_string(code)] = desc_to_json("", rschema);
    }
    path_obj["responses"] = std::move(responses);
    schema.paths[path][method] = std::move(path_obj);
  };

  const std::string ok_schema = rfl::json::to_schema<GenericSuccessResponse>();
  const std::string err_schema = rfl::json::to_schema<GenericErrorResponse>();

  add_endpoint("get", "/api/v1/pair/pending", "Get pending pair requests",
               "Returns Moonlight clients waiting to be paired.", std::nullopt,
               {{200, rfl::json::to_schema<PendingPairRequestsResponse>()}});
  add_endpoint("post", "/api/v1/pair/client", "Pair a client", "",
               rfl::json::to_schema<PairRequest>(), {{200, ok_schema}, {500, err_schema}});
  add_endpoint("post", "/api/v1/unpair/client", "Unpair a client", "",
               rfl::json::to_schema<UnpairClientRequest>(),
               {{200, ok_schema}, {500, err_schema}});
  add_endpoint("get", "/api/v1/clients", "Get paired clients",
               "Returns a list of all paired clients.", std::nullopt,
               {{200, rfl::json::to_schema<PairedClientsResponse>()}});
  add_endpoint("post", "/api/v1/clients/settings", "Update client settings",
               "Update a client's settings.", rfl::json::to_schema<UpdateClientSettingsRequest>(),
               {{200, ok_schema}, {400, err_schema}, {404, err_schema}, {500, err_schema}});
  add_endpoint("get", "/api/v1/apps", "Get all Moonlight apps",
               "Returns all apps shown in Moonlight.", std::nullopt,
               {{200, rfl::json::to_schema<AppListResponse>()}, {500, err_schema}});
  add_endpoint("post", "/api/v1/apps/add", "Add a Moonlight app", "",
               rfl::json::to_schema<AppRefl>(), {{200, ok_schema}, {500, err_schema}});
  add_endpoint("post", "/api/v1/apps/delete", "Remove a Moonlight app", "",
               rfl::json::to_schema<AppDeleteRequest>(), {{200, ok_schema}, {500, err_schema}});
  add_endpoint("get", "/api/v1/profiles", "Get all profiles", "Returns all profiles.",
               std::nullopt, {{200, rfl::json::to_schema<ProfileListResponse>()}});
  add_endpoint("post", "/api/v1/profiles/add", "Create a new profile", "",
               rfl::json::to_schema<ProfileRefl>(), {{200, ok_schema}, {500, err_schema}});
  add_endpoint("post", "/api/v1/profiles/remove", "Remove a profile", "",
               rfl::json::to_schema<ProfileRemoveRequest>(),
               {{200, ok_schema}, {500, err_schema}});
  add_endpoint("get", "/api/v1/sessions", "Get all stream sessions",
               "Returns all active stream sessions.", std::nullopt,
               {{200, rfl::json::to_schema<StreamSessionListResponse>()}});
  add_endpoint("post", "/api/v1/sessions/add", "Create a new stream session", "",
               rfl::json::to_schema<StreamSessionRefl>(),
               {{200, rfl::json::to_schema<StreamSessionCreated>()}, {500, err_schema}});
  add_endpoint("post", "/api/v1/sessions/start", "Start a stream session", "",
               rfl::json::to_schema<StreamSessionStartRequest>(),
               {{200, ok_schema}, {500, err_schema}});
  add_endpoint("post", "/api/v1/sessions/pause", "Pause a stream session", "",
               rfl::json::to_schema<StreamSessionPauseRequest>(),
               {{200, ok_schema}, {500, err_schema}});
  add_endpoint("post", "/api/v1/sessions/stop", "Stop a stream session", "",
               rfl::json::to_schema<StreamSessionStopRequest>(),
               {{200, ok_schema}, {500, err_schema}});
  add_endpoint("post", "/api/v1/sessions/input", "Handle input for a stream session", "",
               rfl::json::to_schema<StreamSessionHandleInputRequest>(),
               {{200, ok_schema}, {500, err_schema}});
  add_endpoint("post", "/api/v1/runners/start", "Start a runner in a given session", "",
               rfl::json::to_schema<RunnerStartRequest>(), {{200, ok_schema}, {500, err_schema}});
  add_endpoint("get", "/api/v1/lobbies", "List all lobbies", "", std::nullopt,
               {{200, rfl::json::to_schema<LobbiesResponse>()}, {500, err_schema}});
  add_endpoint("post", "/api/v1/lobbies/create", "Create a new lobby", "",
               rfl::json::to_schema<CreateLobbyRequest>(),
               {{200, rfl::json::to_schema<LobbyCreateResponse>()}, {500, err_schema}});
  add_endpoint("post", "/api/v1/lobbies/join", "Join a lobby", "",
               rfl::json::to_schema<JoinLobbyEvent>(), {{200, ok_schema}, {500, err_schema}});
  add_endpoint("post", "/api/v1/lobbies/leave", "Leave a lobby", "",
               rfl::json::to_schema<LeaveLobbyEvent>(), {{200, ok_schema}, {500, err_schema}});
  add_endpoint("post", "/api/v1/lobbies/stop", "Stop a lobby", "",
               rfl::json::to_schema<StopLobbyEvent>(), {{200, ok_schema}, {500, err_schema}});
  add_endpoint("post", "/api/v1/docker/images/pull", "Pull a Docker image", "",
               rfl::json::to_schema<DockerPullImageRequest>(),
               {{200, rfl::json::to_schema<DockerPullImageResponse>()}, {500, err_schema}});

  return rfl::json::write(schema);
}

std::pair<std::size_t, std::size_t> count_runners(const wolf::config::WolfConfig& cfg) {
  std::size_t n_cmd = 0;
  std::size_t n_docker = 0;
  for (const auto& prof : cfg.profiles) {
    for (const auto& app : prof.apps) {
      rfl::visit(
          [&](const auto& runner) {
            using R = std::decay_t<decltype(runner)>;
            if constexpr (std::is_same_v<R, wolf::config::AppCMD>) {
              ++n_cmd;
            } else if constexpr (std::is_same_v<R, wolf::config::AppDocker>) {
              ++n_docker;
            }
          },
          app.runner);
    }
  }
  return {n_cmd, n_docker};
}

}  // namespace

void init_wolf(const SuitePaths& paths) {
  g_wolf.raw_json = read_file_all(join_path(paths.data_dir, "wolf_config.json"));
  auto parsed = rfl::json::read<wolf::config::WolfConfig, rfl::DefaultIfMissing>(g_wolf.raw_json);
  if (!parsed) {
    throw std::runtime_error("wolf_config.json read failed: " + parsed.error().what());
  }
  if (parsed->profiles.empty() || parsed->gstreamer.video.h264_encoders.empty()) {
    throw std::runtime_error("wolf_config.json parsed empty profiles or h264_encoders");
  }
  const auto [cmd1, docker1] = count_runners(*parsed);
  if (cmd1 == 0 || docker1 == 0) {
    throw std::runtime_error("wolf_config.json expected both AppCMD and AppDocker runners");
  }

  g_wolf.obj = std::move(*parsed);
  g_wolf.ser_json = rfl::json::write(*g_wolf.obj);
  auto reparsed = rfl::json::read<wolf::config::WolfConfig, rfl::DefaultIfMissing>(g_wolf.ser_json);
  if (!reparsed ||
      reparsed->profiles.size() != g_wolf.obj->profiles.size() ||
      reparsed->gstreamer.video.h264_encoders.size() !=
          g_wolf.obj->gstreamer.video.h264_encoders.size() ||
      count_runners(*reparsed) != std::make_pair(cmd1, docker1)) {
    throw std::runtime_error("wolf_config.json round-trip field/runner count mismatch");
  }

  const std::string wolf_hash = fnv1a_64_hex(g_wolf.ser_json);

  add_case("wolf_config_read", "consumer", "wolf", "read",
           static_cast<double>(g_wolf.raw_json.size()), wolf_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r = rfl::json::read<wolf::config::WolfConfig, rfl::DefaultIfMissing>(
                   g_wolf.raw_json);
               sink += r->profiles.size() + r->gstreamer.video.h264_encoders.size();
             }
             return sink;
           });
  add_case("wolf_config_write", "consumer", "wolf", "write",
           static_cast<double>(g_wolf.ser_json.size()), wolf_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               sink += RFL_BENCH_WRITE_LEN(*g_wolf.obj, buf);
             }
             return sink;
           });

  // OpenAPI assembly: to_schema<T>() -> read<JSONSchema>() -> OpenAPISchema write()
  g_wolf.openapi_json = build_wolf_openapi_json();
  auto oa_chk = rfl::json::read<rfl::Generic>(g_wolf.openapi_json);
  if (!oa_chk || g_wolf.openapi_json.find("/api/v1/sessions/start") == std::string::npos ||
      g_wolf.openapi_json.find("VideoSession") == std::string::npos) {
    throw std::runtime_error("wolf_openapi_build verification failed");
  }
  // Normalize TaggedUnion "oneOf" (upstream-queue #375 / a4cb1bfd) to "anyOf"
  // only for cross-baseline golden hash comparison against upstream/main.
  std::string oa_canon = g_wolf.openapi_json;
  for (std::size_t pos = 0;
       (pos = oa_canon.find("\"oneOf\":", pos)) != std::string::npos;
       pos += 8) {
    oa_canon.replace(pos, 8, "\"anyOf\":");
  }
  const std::string openapi_hash = fnv1a_64_hex(oa_canon);

  add_case("wolf_openapi_build", "consumer", "wolf", "write",
           static_cast<double>(g_wolf.openapi_json.size()), openapi_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto s = build_wolf_openapi_json();
               sink += s.size();
             }
             return sink;
           });

  // Live REST API & event structs (StreamSession, VideoSession, AudioSession,
  // CreateLobbyRequest, App, Profile, Lobby, PairedClients, RunnerStartRequest)
  g_wolf.api_obj.emplace(make_wolf_api_batch());
  const auto& api = *g_wolf.api_obj;
  g_wolf.api_start_json = rfl::json::write(api.start_req);
  g_wolf.api_sessions_json = rfl::json::write(api.sessions_resp);
  g_wolf.api_create_lobby_json = rfl::json::write(api.create_lobby_req);
  g_wolf.api_apps_json = rfl::json::write(api.apps_resp);
  g_wolf.api_profiles_json = rfl::json::write(api.profiles_resp);
  g_wolf.api_lobbies_json = rfl::json::write(api.lobbies_resp);
  g_wolf.api_clients_json = rfl::json::write(api.clients_resp);
  g_wolf.api_update_client_json = rfl::json::write(api.update_client_req);
  g_wolf.api_join_lobby_json = rfl::json::write(api.join_lobby_ev);
  g_wolf.api_runner_start_json = rfl::json::write(api.runner_start_req);

  auto a1 = rfl::json::read<wolf_api_wire::StreamSessionStartRequest>(g_wolf.api_start_json);
  auto a2 = rfl::json::read<wolf_api_wire::StreamSessionListResponse>(g_wolf.api_sessions_json);
  auto a3 = rfl::json::read<wolf_api_wire::CreateLobbyRequest>(g_wolf.api_create_lobby_json);
  auto a4 = rfl::json::read<wolf_api_wire::AppListResponse>(g_wolf.api_apps_json);
  auto a5 = rfl::json::read<wolf_api_wire::ProfileListResponse>(g_wolf.api_profiles_json);
  auto a6 = rfl::json::read<wolf_api_wire::LobbiesResponse>(g_wolf.api_lobbies_json);
  auto a7 = rfl::json::read<wolf_api_wire::PairedClientsResponse>(g_wolf.api_clients_json);
  auto a8 =
      rfl::json::read<wolf_api_wire::UpdateClientSettingsRequest>(g_wolf.api_update_client_json);
  auto a9 = rfl::json::read<wolf_api_wire::JoinLobbyEvent>(g_wolf.api_join_lobby_json);
  auto a10 = rfl::json::read<wolf_api_wire::RunnerStartRequest>(g_wolf.api_runner_start_json);
  if (!a1 || !a2 || !a3 || !a4 || !a5 || !a6 || !a7 || !a8 || !a9 || !a10 ||
      a2->sessions.size() != 4 || a4->apps.size() != 6 || a5->profiles.size() != 2 ||
      a6->lobbies.size() != 3 || a7->clients.size() != 4) {
    throw std::runtime_error("wolf_api JSON round-trip failed");
  }

  const std::string api_all =
      rfl::json::write(*a1) + "\n" + rfl::json::write(*a2) + "\n" + rfl::json::write(*a3) + "\n" +
      rfl::json::write(*a4) + "\n" + rfl::json::write(*a5) + "\n" + rfl::json::write(*a6) + "\n" +
      rfl::json::write(*a7) + "\n" + rfl::json::write(*a8) + "\n" + rfl::json::write(*a9) + "\n" +
      rfl::json::write(*a10);
  const std::string api_hash = fnv1a_64_hex(api_all);
  const double api_bytes = static_cast<double>(
      g_wolf.api_start_json.size() + g_wolf.api_sessions_json.size() +
      g_wolf.api_create_lobby_json.size() + g_wolf.api_apps_json.size() +
      g_wolf.api_profiles_json.size() + g_wolf.api_lobbies_json.size() +
      g_wolf.api_clients_json.size() + g_wolf.api_update_client_json.size() +
      g_wolf.api_join_lobby_json.size() + g_wolf.api_runner_start_json.size());

  add_case("wolf_api_read", "consumer", "wolf", "read", api_bytes, api_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r1 = rfl::json::read<wolf_api_wire::StreamSessionStartRequest>(
                   g_wolf.api_start_json);
               auto r2 = rfl::json::read<wolf_api_wire::StreamSessionListResponse>(
                   g_wolf.api_sessions_json);
               auto r3 = rfl::json::read<wolf_api_wire::CreateLobbyRequest>(
                   g_wolf.api_create_lobby_json);
               auto r4 = rfl::json::read<wolf_api_wire::AppListResponse>(g_wolf.api_apps_json);
               auto r5 =
                   rfl::json::read<wolf_api_wire::ProfileListResponse>(g_wolf.api_profiles_json);
               auto r6 =
                   rfl::json::read<wolf_api_wire::LobbiesResponse>(g_wolf.api_lobbies_json);
               auto r7 =
                   rfl::json::read<wolf_api_wire::PairedClientsResponse>(g_wolf.api_clients_json);
               auto r8 = rfl::json::read<wolf_api_wire::UpdateClientSettingsRequest>(
                   g_wolf.api_update_client_json);
               auto r9 =
                   rfl::json::read<wolf_api_wire::JoinLobbyEvent>(g_wolf.api_join_lobby_json);
               auto r10 = rfl::json::read<wolf_api_wire::RunnerStartRequest>(
                   g_wolf.api_runner_start_json);
               sink += static_cast<uint64_t>(r1->video_session.bitrate_kbps) +
                       r2->sessions.size() + r3->name.size() + r4->apps.size() +
                       r5->profiles.size() + r6->lobbies.size() + r7->clients.size() +
                       r8->client_id.value().size() + r9->moonlight_session_id +
                       r10->session_id.size();
             }
             return sink;
           });

  add_case("wolf_api_write", "consumer", "wolf", "write", api_bytes, api_hash,
           [](int iters) -> uint64_t {
             const auto& b = *g_wolf.api_obj;
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               sink += RFL_BENCH_WRITE_LEN(b.start_req, buf) +
                       RFL_BENCH_WRITE_LEN(b.sessions_resp, buf) +
                       RFL_BENCH_WRITE_LEN(b.create_lobby_req, buf) +
                       RFL_BENCH_WRITE_LEN(b.apps_resp, buf) +
                       RFL_BENCH_WRITE_LEN(b.profiles_resp, buf) +
                       RFL_BENCH_WRITE_LEN(b.lobbies_resp, buf) +
                       RFL_BENCH_WRITE_LEN(b.clients_resp, buf) +
                       RFL_BENCH_WRITE_LEN(b.update_client_req, buf) +
                       RFL_BENCH_WRITE_LEN(b.join_lobby_ev, buf) +
                       RFL_BENCH_WRITE_LEN(b.runner_start_req, buf);
             }
             return sink;
           });
}

}  // namespace json_maxxing
