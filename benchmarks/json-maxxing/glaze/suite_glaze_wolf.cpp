#include "glaze_common.hpp"

#include <array>
#include <cmath>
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
#include <variant>
#include <vector>

// Pure Glaze mirror of Wolf's config, REST API, event, reflector, and OpenAPI structs
// matching suite_wolf.cpp wire formats 1-for-1 without any reflect-cpp dependency.
namespace wolf_glz {

namespace config {

enum class ControllerType {
  XBOX,
  PS,
  NINTENDO,
  AUTO
};

struct ClientSettings {
  unsigned int run_uid = 1000;
  unsigned int run_gid = 1000;
  std::vector<ControllerType> controllers_override = {};
  float mouse_acceleration = 1.0f;
  float v_scroll_acceleration = 1.0f;
  float h_scroll_acceleration = 1.0f;
  ControllerType motion_controller_override = ControllerType::AUTO;
};

struct PairedClient {
  std::string client_cert;
  std::string app_state_folder;
  ClientSettings settings = {};
};

struct GstEncoderDefault {
  std::string video_params;
  std::string video_params_zero_copy;
};

struct GstEncoder {
  std::string plugin_name;
  std::vector<std::string> check_elements;
  std::optional<std::string> video_params;
  std::optional<std::string> video_params_zero_copy;
  std::string encoder_pipeline;
};

struct GstVideoCfg {
  std::string default_source;
  std::string default_sink;
  std::map<std::string, GstEncoderDefault> defaults;

  std::vector<GstEncoder> av1_encoders;
  std::vector<GstEncoder> hevc_encoders;
  std::vector<GstEncoder> h264_encoders;
};

struct GstAudioCfg {
  std::string default_source;
  std::string default_audio_params;
  std::string default_opus_encoder;
  std::string default_sink;
};

struct GstreamerSettings {
  GstVideoCfg video;
  GstAudioCfg audio;
};

struct AppCMD {
  std::string run_cmd;
};

struct AppDocker {
  std::string name;
  std::string image;
  std::vector<std::string> mounts;
  std::vector<std::string> env;
  std::vector<std::string> devices;
  std::vector<std::string> ports;
  std::optional<std::string> base_create_json;
};

using RunnerTypes = std::variant<AppCMD, AppDocker>;

struct BaseAppVideoOverride {
  std::optional<std::string> source;
  std::optional<std::string> sink;
  std::optional<std::string> producer_buffer_caps;
  std::optional<std::string> video_params;
  std::optional<std::string> video_params_zero_copy;
  std::optional<std::string> h264_encoder;
  std::optional<std::string> hevc_encoder;
  std::optional<std::string> av1_encoder;
};

struct BaseAppAudioOverride {
  std::optional<std::string> source;
  std::optional<std::string> audio_params;
  std::optional<std::string> opus_encoder;
  std::optional<std::string> sink;
};

struct BaseApp {
  std::string title;
  std::optional<std::string> icon_png_path;
  std::optional<std::string> render_node;
  std::optional<BaseAppVideoOverride> video;
  std::optional<BaseAppAudioOverride> audio;
  std::optional<bool> start_virtual_compositor;
  std::optional<bool> start_audio_server;
  RunnerTypes runner = AppCMD{};
};

struct Profile {
  std::string id;
  std::optional<std::string> name;
  std::optional<std::string> icon_png_path;
  std::optional<std::vector<short>> pin;
  std::vector<BaseApp> apps;
};

struct WolfConfig {
  std::string hostname;
  std::string uuid;
  int config_version = 7;
  std::vector<PairedClient> paired_clients;
  std::vector<Profile> profiles;
  GstreamerSettings gstreamer;
};

}  // namespace config

namespace api {

using config::AppCMD;
using config::AppDocker;
using config::ClientSettings;
using config::ControllerType;
using config::RunnerTypes;

struct DisplayMode {
  int width = 0;
  int height = 0;
  int refreshRate = 0;
};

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

struct VideoSettings {
  int width = 0;
  int height = 0;
  int refresh_rate = 0;
  std::string wayland_render_node;
  std::string runner_render_node;
  std::string video_producer_buffer_caps;
};

struct AudioSettings {
  int channel_count = 0;
};

struct JoinLobbyEvent {
  std::string lobby_id;
  std::size_t moonlight_session_id = 0;
  std::optional<std::vector<short>> pin = std::nullopt;
  std::shared_ptr<std::promise<std::string>> error_message =
      std::make_shared<std::promise<std::string>>();
};

struct LeaveLobbyEvent {
  std::string lobby_id;
  std::size_t moonlight_session_id = 0;
};

struct StopLobbyEvent {
  std::string lobby_id;
  std::optional<std::vector<short>> pin = std::nullopt;
};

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
  std::size_t session_id = 0;
  std::uint16_t port = 0;
  int timeout_ms = 0;
  bool wait_for_ping = true;
  int packet_size = 0;
  int frames_with_invalid_ref_threshold = 0;
  int fec_percentage = 0;
  int min_required_fec_packets = 0;
  long bitrate_kbps = 0;
  int slices_per_frame = 0;
  ColorRange color_range = ColorRange::JPEG;
  ColorSpace color_space = ColorSpace::BT601;
  std::string client_ip;
  // Use int8_t[16] so Glaze serializes as a 16-integer JSON array matching reflect-cpp's array<char, 16>
  std::array<std::int8_t, 16> rtp_secret_payload{};
};

struct AudioSession {
  std::string gst_pipeline;
  std::size_t session_id = 0;
  bool encrypt_audio = false;
  std::string aes_key;
  std::string aes_iv;
  std::uint16_t port = 0;
  bool wait_for_ping = true;
  std::string client_ip;
  std::array<std::int8_t, 16> rtp_secret_payload{};
  int packet_duration = 0;
  AudioMode audio_mode;
};

struct AppRefl {
  std::string title;
  std::string id;
  bool support_hdr = false;
  std::optional<std::string> icon_png_path;
  std::string h264_gst_pipeline;
  std::string hevc_gst_pipeline;
  std::string av1_gst_pipeline;
  std::string render_node;
  std::string opus_gst_pipeline;
  bool start_virtual_compositor = false;
  bool start_audio_server = false;
  RunnerTypes runner;
};

struct ProfileRefl {
  std::string name;
  std::string id;
  std::string icon_png_path;
  std::optional<std::vector<short>> pin;
  std::vector<AppRefl> apps;
};

struct StreamSessionRefl {
  std::string client_ip;
  std::string aes_key;
  std::string aes_iv;
  std::string rtsp_fake_ip;
  int video_width = 0;
  int video_height = 0;
  int video_refresh_rate = 0;
  int audio_channel_count = 0;
  std::optional<std::string> app_id;
  std::optional<std::string> client_id;
  std::optional<ClientSettings> client_settings;
};

struct LobbyRefl {
  std::string id;
  std::string name;
  std::optional<std::string> icon_png_path;
  bool multi_user = false;
  std::string started_by_profile_id;
  bool pin_required = false;
  bool stop_when_everyone_leaves = false;
  RunnerTypes runner;
  std::vector<std::string> connected_sessions;
};

struct PendingPairClient {
  std::string pair_secret;
  std::string client_ip;
};

struct PairRequest {
  std::string pair_secret;
  std::string pin;
};

struct UnpairClientRequest {
  std::string client_id;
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
  ClientSettings settings = {};
};

struct PairedClientsResponse {
  bool success = true;
  std::vector<PairedClient> clients;
};

struct PartialClientSettings {
  std::optional<unsigned int> run_uid;
  std::optional<unsigned int> run_gid;
  std::optional<std::vector<ControllerType>> controllers_override;
  std::optional<float> mouse_acceleration;
  std::optional<float> v_scroll_acceleration;
  std::optional<float> h_scroll_acceleration;
  std::optional<ControllerType> motion_controller_override;
};

struct UpdateClientSettingsRequest {
  std::string client_id;
  std::optional<std::string> app_state_folder;
  std::optional<PartialClientSettings> settings;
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
  std::string input_packet_hex;
};

struct CreateLobbyRequest {
  std::string profile_id;
  std::string name;
  std::optional<std::string> icon_png_path;
  bool multi_user = true;
  std::optional<std::vector<short>> pin;
  bool stop_when_everyone_leaves = true;
  VideoSettings video_settings;
  AudioSettings audio_settings;
  std::optional<PartialClientSettings> client_settings;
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
  bool stop_stream_when_over = false;
  RunnerTypes runner;
  std::string session_id;
};

struct DockerPullImageRequest {
  std::string image_name;
};

struct DockerPullImageResponse {
  bool success = true;
};

struct OpenAPIComponents {
  std::map<std::string, glz::generic::object_t> schemas;
};

struct OpenAPISchema {
  std::string openapi = "3.1.0";
  glz::generic::object_t info = {};
  std::vector<glz::generic::object_t> servers = {};
  glz::generic::object_t paths = {};
  OpenAPIComponents components = {};
};

}  // namespace api

}  // namespace wolf_glz

// --- Glaze enum, variant tag, skip, and JSON schema metadata ---

template <>
struct glz::meta<wolf_glz::config::ControllerType> {
  using enum wolf_glz::config::ControllerType;
  static constexpr auto value = glz::enumerate(XBOX, PS, NINTENDO, AUTO);
};

template <>
struct glz::meta<wolf_glz::config::RunnerTypes> {
  static constexpr std::string_view tag = "type";
  static constexpr auto ids = std::array{"process", "docker"};
};

template <>
struct glz::meta<wolf_glz::api::AudioMode::Speakers> {
  using enum wolf_glz::api::AudioMode::Speakers;
  static constexpr auto value = glz::enumerate(
      FRONT_LEFT, FRONT_RIGHT, FRONT_CENTER, LOW_FREQUENCY,
      BACK_LEFT, BACK_RIGHT, SIDE_LEFT, SIDE_RIGHT, MAX_SPEAKERS);
};

template <>
struct glz::meta<wolf_glz::api::ColorRange> {
  using enum wolf_glz::api::ColorRange;
  static constexpr auto value = glz::enumerate(JPEG, MPEG);
};

template <>
struct glz::meta<wolf_glz::api::ColorSpace> {
  using enum wolf_glz::api::ColorSpace;
  static constexpr auto value = glz::enumerate(BT601, BT709, BT2020);
};

template <>
struct glz::meta<wolf_glz::api::JoinLobbyEvent> {
  using T = wolf_glz::api::JoinLobbyEvent;
  static constexpr auto value = glz::object(
      "lobby_id", &T::lobby_id,
      "moonlight_session_id", &T::moonlight_session_id,
      "pin", &T::pin);
};

template <>
struct glz::json_schema<wolf_glz::api::PendingPairClient> {
  glz::schema client_ip{.description = "The IP of the remote Moonlight client"};
};

template <>
struct glz::json_schema<wolf_glz::api::PairRequest> {
  glz::schema pin{.description = "The PIN created by the remote Moonlight client"};
};

template <>
struct glz::json_schema<wolf_glz::api::UnpairClientRequest> {
  glz::schema client_id{.description = "The client ID to unpair"};
};

template <>
struct glz::json_schema<wolf_glz::api::UpdateClientSettingsRequest> {
  glz::schema client_id{
      .description = "The client ID to identify the client (derived from certificate)"};
  glz::schema app_state_folder{.description = "New app state folder path (optional)"};
  glz::schema settings{
      .description = "Client settings to update (only specified fields will be updated)"};
};

template <>
struct glz::json_schema<wolf_glz::api::StreamSessionHandleInputRequest> {
  glz::schema input_packet_hex{
      .description = "A HEX encoded Moonlight input packet, for the full format see: "
                     "games-on-whales.github.io/wolf/stable/protocols/input-data.html"};
};

template <>
struct glz::json_schema<wolf_glz::api::CreateLobbyRequest> {
  glz::schema profile_id{.description = "The profile that originally created the lobby"};
  glz::schema pin{
      .description = "If present, the pin that is required to join the lobby."
                     "If this is not set, then the lobby is open to everyone"};
  glz::schema client_settings{
      .description = "Client settings to update (only specified fields will be updated)"};
};

namespace json_maxxing::glaze_bench {
namespace {

struct WolfApiBatch {
  wolf_glz::api::StreamSessionStartRequest start_req;
  wolf_glz::api::StreamSessionListResponse sessions_resp;
  wolf_glz::api::CreateLobbyRequest create_lobby_req;
  wolf_glz::api::AppListResponse apps_resp;
  wolf_glz::api::ProfileListResponse profiles_resp;
  wolf_glz::api::LobbiesResponse lobbies_resp;
  wolf_glz::api::PairedClientsResponse clients_resp;
  wolf_glz::api::UpdateClientSettingsRequest update_client_req;
  wolf_glz::api::JoinLobbyEvent join_lobby_ev;
  wolf_glz::api::RunnerStartRequest runner_start_req;
};

struct WolfFixtures {
  std::string raw_json;
  std::optional<wolf_glz::config::WolfConfig> obj;
  std::string ser_json;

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

wolf_glz::config::AppDocker make_wolf_docker_runner(int idx) {
  return wolf_glz::config::AppDocker{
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

wolf_glz::api::AppRefl make_wolf_app_refl(int idx) {
  wolf_glz::config::RunnerTypes runner =
      (idx % 3 == 0)
          ? wolf_glz::config::RunnerTypes{wolf_glz::config::AppCMD{
                .run_cmd = "sh -c \"exec /usr/bin/gamescope --expose-wayland -W 2560 -H 1440\""}}
          : wolf_glz::config::RunnerTypes{make_wolf_docker_runner(idx)};
  return wolf_glz::api::AppRefl{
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
  using namespace wolf_glz::api;

  constexpr std::array<std::int8_t, 16> kRtpSecret = {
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

template <class T>
std::string gen_schema() {
  auto s = glz::write_json_schema<T, kReadOpts>();
  if (!s) {
    throw std::runtime_error("glz::write_json_schema failed");
  }
  return std::move(*s);
}

// Mirrors suite_wolf.cpp's build_wolf_openapi_json() pipeline:
//   glz::write_json_schema<T>() -> glz::read_json<glz::generic>() -> assemble
//   components.schemas + paths -> glz::write_json(schema).
std::string build_wolf_openapi_json() {
  using namespace wolf_glz::api;

  OpenAPISchema schema{};
  schema.info["title"] = "Wolf API";
  schema.info["description"] = "API for the Wolf server";
  schema.info["version"] = "0.1";

  glz::generic::object_t server{};
  server["url"] = "http://localhost/";
  server["description"] = "Local development server";
  schema.servers.push_back(std::move(server));

  auto set_json_schema = [&schema](const std::string& schema_str) {
    glz::generic parsed{};
    auto ec = glz::read_json(parsed, schema_str);
    if (ec || !parsed.is_object()) {
      throw std::runtime_error("wolf_openapi_build: failed to re-parse schema JSON");
    }
    auto& root_obj = parsed.get_object();

    // Lift any $defs into components.schemas
    auto defs_it = root_obj.find("$defs");
    if (defs_it != root_obj.end() && defs_it->second.is_object()) {
      for (auto& [name, cur_schema] : defs_it->second.get_object()) {
        if (cur_schema.is_object()) {
          schema.components.schemas[name] = std::move(cur_schema.get_object());
        }
      }
      root_obj.erase("$defs");
    }

    // Store root schema under components.schemas[title] and emit $ref
    std::string ref_target;
    auto title_it = root_obj.find("title");
    if (title_it != root_obj.end() && title_it->second.is_string()) {
      const std::string title = title_it->second.get_string();
      ref_target = "#/components/schemas/" + title;
      schema.components.schemas[title] = std::move(root_obj);
    }

    glz::generic::object_t reference{};
    if (!ref_target.empty()) {
      reference["$ref"] = std::move(ref_target);
    } else {
      reference = std::move(root_obj);
    }

    glz::generic::object_t request_json{};
    request_json["schema"] = glz::generic(std::move(reference));

    glz::generic::object_t request_content{};
    request_content["application/json"] = glz::generic(std::move(request_json));
    return request_content;
  };

  auto desc_to_json = [&set_json_schema](const char* description,
                                         const std::optional<std::string>& json_schema) {
    glz::generic::object_t obj{};
    if (json_schema.has_value()) {
      obj["content"] = glz::generic(set_json_schema(*json_schema));
    }
    obj["description"] = std::string(description);
    return obj;
  };

  auto add_endpoint = [&](const char* method, const char* path, const char* summary,
                          const char* description,
                          const std::optional<std::string>& req_schema,
                          const std::vector<std::pair<int, std::string>>& resp_schemas) {
    glz::generic::object_t path_obj{};
    path_obj["summary"] = std::string(summary);
    path_obj["description"] = std::string(description);
    if (req_schema.has_value()) {
      auto req = desc_to_json("", req_schema);
      req["required"] = true;
      path_obj["requestBody"] = glz::generic(std::move(req));
    }
    glz::generic::object_t responses{};
    for (const auto& [code, rschema] : resp_schemas) {
      responses[std::to_string(code)] = glz::generic(desc_to_json("", rschema));
    }
    path_obj["responses"] = glz::generic(std::move(responses));

    auto& path_entry = schema.paths[path];
    if (!path_entry.is_object()) {
      path_entry = glz::generic::object_t{};
    }
    path_entry.get_object()[method] = glz::generic(std::move(path_obj));
  };

  const std::string ok_schema = gen_schema<GenericSuccessResponse>();
  const std::string err_schema = gen_schema<GenericErrorResponse>();

  add_endpoint("get", "/api/v1/pair/pending", "Get pending pair requests",
               "Returns Moonlight clients waiting to be paired.", std::nullopt,
               {{200, gen_schema<PendingPairRequestsResponse>()}});
  add_endpoint("post", "/api/v1/pair/client", "Pair a client", "",
               gen_schema<PairRequest>(), {{200, ok_schema}, {500, err_schema}});
  add_endpoint("post", "/api/v1/unpair/client", "Unpair a client", "",
               gen_schema<UnpairClientRequest>(),
               {{200, ok_schema}, {500, err_schema}});
  add_endpoint("get", "/api/v1/clients", "Get paired clients",
               "Returns a list of all paired clients.", std::nullopt,
               {{200, gen_schema<PairedClientsResponse>()}});
  add_endpoint("post", "/api/v1/clients/settings", "Update client settings",
               "Update a client's settings.", gen_schema<UpdateClientSettingsRequest>(),
               {{200, ok_schema}, {400, err_schema}, {404, err_schema}, {500, err_schema}});
  add_endpoint("get", "/api/v1/apps", "Get all Moonlight apps",
               "Returns all apps shown in Moonlight.", std::nullopt,
               {{200, gen_schema<AppListResponse>()}, {500, err_schema}});
  add_endpoint("post", "/api/v1/apps/add", "Add a Moonlight app", "",
               gen_schema<AppRefl>(), {{200, ok_schema}, {500, err_schema}});
  add_endpoint("post", "/api/v1/apps/delete", "Remove a Moonlight app", "",
               gen_schema<AppDeleteRequest>(), {{200, ok_schema}, {500, err_schema}});
  add_endpoint("get", "/api/v1/profiles", "Get all profiles", "Returns all profiles.",
               std::nullopt, {{200, gen_schema<ProfileListResponse>()}});
  add_endpoint("post", "/api/v1/profiles/add", "Create a new profile", "",
               gen_schema<ProfileRefl>(), {{200, ok_schema}, {500, err_schema}});
  add_endpoint("post", "/api/v1/profiles/remove", "Remove a profile", "",
               gen_schema<ProfileRemoveRequest>(),
               {{200, ok_schema}, {500, err_schema}});
  add_endpoint("get", "/api/v1/sessions", "Get all stream sessions",
               "Returns all active stream sessions.", std::nullopt,
               {{200, gen_schema<StreamSessionListResponse>()}});
  add_endpoint("post", "/api/v1/sessions/add", "Create a new stream session", "",
               gen_schema<StreamSessionRefl>(),
               {{200, gen_schema<StreamSessionCreated>()}, {500, err_schema}});
  add_endpoint("post", "/api/v1/sessions/start", "Start a stream session", "",
               gen_schema<StreamSessionStartRequest>(),
               {{200, ok_schema}, {500, err_schema}});
  add_endpoint("post", "/api/v1/sessions/pause", "Pause a stream session", "",
               gen_schema<StreamSessionPauseRequest>(),
               {{200, ok_schema}, {500, err_schema}});
  add_endpoint("post", "/api/v1/sessions/stop", "Stop a stream session", "",
               gen_schema<StreamSessionStopRequest>(),
               {{200, ok_schema}, {500, err_schema}});
  add_endpoint("post", "/api/v1/sessions/input", "Handle input for a stream session", "",
               gen_schema<StreamSessionHandleInputRequest>(),
               {{200, ok_schema}, {500, err_schema}});
  add_endpoint("post", "/api/v1/runners/start", "Start a runner in a given session", "",
               gen_schema<RunnerStartRequest>(), {{200, ok_schema}, {500, err_schema}});
  add_endpoint("get", "/api/v1/lobbies", "List all lobbies", "", std::nullopt,
               {{200, gen_schema<LobbiesResponse>()}, {500, err_schema}});
  add_endpoint("post", "/api/v1/lobbies/create", "Create a new lobby", "",
               gen_schema<CreateLobbyRequest>(),
               {{200, gen_schema<LobbyCreateResponse>()}, {500, err_schema}});
  add_endpoint("post", "/api/v1/lobbies/join", "Join a lobby", "",
               gen_schema<JoinLobbyEvent>(), {{200, ok_schema}, {500, err_schema}});
  add_endpoint("post", "/api/v1/lobbies/leave", "Leave a lobby", "",
               gen_schema<LeaveLobbyEvent>(), {{200, ok_schema}, {500, err_schema}});
  add_endpoint("post", "/api/v1/lobbies/stop", "Stop a lobby", "",
               gen_schema<StopLobbyEvent>(), {{200, ok_schema}, {500, err_schema}});
  add_endpoint("post", "/api/v1/docker/images/pull", "Pull a Docker image", "",
               gen_schema<DockerPullImageRequest>(),
               {{200, gen_schema<DockerPullImageResponse>()}, {500, err_schema}});

  return write_checked<kWriteOpts>(schema, "wolf_openapi");
}

std::pair<std::size_t, std::size_t> count_runners(const wolf_glz::config::WolfConfig& cfg) {
  std::size_t n_cmd = 0;
  std::size_t n_docker = 0;
  for (const auto& prof : cfg.profiles) {
    for (const auto& app : prof.apps) {
      std::visit(
          [&](const auto& runner) {
            using R = std::decay_t<decltype(runner)>;
            if constexpr (std::is_same_v<R, wolf_glz::config::AppCMD>) {
              ++n_cmd;
            } else if constexpr (std::is_same_v<R, wolf_glz::config::AppDocker>) {
              ++n_docker;
            }
          },
          app.runner);
    }
  }
  return {n_cmd, n_docker};
}

}  // namespace

void init_glaze_wolf(const SuitePaths& paths) {
  g_wolf.raw_json = read_file_all(join_path(paths.data_dir, "wolf_config.json"));
  auto parsed = read_checked<kReadOpts, wolf_glz::config::WolfConfig>(g_wolf.raw_json, "wolf_config");
  if (parsed.profiles.empty() || parsed.gstreamer.video.h264_encoders.empty() ||
      parsed.hostname != "Wolf" || parsed.config_version != 7) {
    throw std::runtime_error("wolf_config.json parsed unexpected fields");
  }
  const auto [cmd1, docker1] = count_runners(parsed);
  if (cmd1 == 0 || docker1 == 0) {
    throw std::runtime_error("wolf_config.json expected both AppCMD and AppDocker runners");
  }

  g_wolf.obj = std::move(parsed);
  g_wolf.ser_json = write_checked<kWriteOpts>(*g_wolf.obj, "wolf_config");
  auto reparsed = read_checked<kReadOpts, wolf_glz::config::WolfConfig>(
      g_wolf.ser_json, "wolf_config_rt");
  if (reparsed.profiles.size() != g_wolf.obj->profiles.size() ||
      reparsed.gstreamer.video.h264_encoders.size() !=
          g_wolf.obj->gstreamer.video.h264_encoders.size() ||
      reparsed.gstreamer.video.hevc_encoders.size() !=
          g_wolf.obj->gstreamer.video.hevc_encoders.size() ||
      reparsed.gstreamer.video.av1_encoders.size() !=
          g_wolf.obj->gstreamer.video.av1_encoders.size() ||
      count_runners(reparsed) != std::make_pair(cmd1, docker1)) {
    throw std::runtime_error("wolf_config.json round-trip field/runner count mismatch");
  }

  const std::string wolf_hash = fnv1a_64_hex(g_wolf.ser_json);

  add_case("wolf_config_read", "consumer", "wolf", "read",
           static_cast<double>(g_wolf.raw_json.size()), wolf_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               wolf_glz::config::WolfConfig r{};
               auto ec = glz::read<kReadOpts>(r, g_wolf.raw_json);
               if (!ec) sink += r.profiles.size() + r.gstreamer.video.h264_encoders.size();
             }
             return sink;
           });
  add_case("wolf_config_write", "consumer", "wolf", "write",
           static_cast<double>(g_wolf.ser_json.size()), wolf_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               sink += bench_glz_write_len(*g_wolf.obj, buf);
             }
             return sink;
           });

  // OpenAPI assembly: write_json_schema<T>() -> read<glz::generic>() -> OpenAPISchema write()
  g_wolf.openapi_json = build_wolf_openapi_json();
  auto oa_chk = read_checked<kReadOpts, glz::generic>(g_wolf.openapi_json, "wolf_openapi_chk");
  if (!oa_chk.is_object() ||
      g_wolf.openapi_json.find("/api/v1/sessions/start") == std::string::npos ||
      g_wolf.openapi_json.find("StreamSessionStartRequest") == std::string::npos ||
      g_wolf.openapi_json.find("video_session") == std::string::npos ||
      g_wolf.openapi_json.find("bitrate_kbps") == std::string::npos ||
      g_wolf.openapi_json.find("error_message") != std::string::npos ||
      oa_chk.at("paths").get_object().size() != 24 ||
      oa_chk.at("components").at("schemas").get_object().size() < 20) {
    throw std::runtime_error("wolf_openapi_build verification failed");
  }
  const std::string openapi_hash = fnv1a_64_hex(g_wolf.openapi_json);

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

  // Live REST API & event structs
  g_wolf.api_obj.emplace(make_wolf_api_batch());
  const auto& api = *g_wolf.api_obj;
  g_wolf.api_start_json = write_checked<kWriteOpts>(api.start_req, "wolf_api_start");
  g_wolf.api_sessions_json = write_checked<kWriteOpts>(api.sessions_resp, "wolf_api_sessions");
  g_wolf.api_create_lobby_json = write_checked<kWriteOpts>(api.create_lobby_req, "wolf_api_lobby");
  g_wolf.api_apps_json = write_checked<kWriteOpts>(api.apps_resp, "wolf_api_apps");
  g_wolf.api_profiles_json = write_checked<kWriteOpts>(api.profiles_resp, "wolf_api_profiles");
  g_wolf.api_lobbies_json = write_checked<kWriteOpts>(api.lobbies_resp, "wolf_api_lobbies");
  g_wolf.api_clients_json = write_checked<kWriteOpts>(api.clients_resp, "wolf_api_clients");
  g_wolf.api_update_client_json =
      write_checked<kWriteOpts>(api.update_client_req, "wolf_api_update_client");
  g_wolf.api_join_lobby_json = write_checked<kWriteOpts>(api.join_lobby_ev, "wolf_api_join_lobby");
  g_wolf.api_runner_start_json =
      write_checked<kWriteOpts>(api.runner_start_req, "wolf_api_runner_start");

  // Verify wire format details (skip error_message, string enums, int8 array, tagged runner)
  if (g_wolf.api_join_lobby_json.find("error_message") != std::string::npos ||
      g_wolf.api_start_json.find("\"JPEG\"") == std::string::npos ||
      g_wolf.api_start_json.find("\"BT709\"") == std::string::npos ||
      g_wolf.api_start_json.find("[17,34,51,68") == std::string::npos ||
      g_wolf.api_apps_json.find("\"type\":\"process\"") == std::string::npos ||
      g_wolf.api_apps_json.find("\"type\":\"docker\"") == std::string::npos) {
    throw std::runtime_error("wolf_api wire format verification failed");
  }

  auto a1 = read_checked<kReadOpts, wolf_glz::api::StreamSessionStartRequest>(
      g_wolf.api_start_json, "wolf_api_start_rt");
  auto a2 = read_checked<kReadOpts, wolf_glz::api::StreamSessionListResponse>(
      g_wolf.api_sessions_json, "wolf_api_sessions_rt");
  auto a3 = read_checked<kReadOpts, wolf_glz::api::CreateLobbyRequest>(
      g_wolf.api_create_lobby_json, "wolf_api_lobby_rt");
  auto a4 = read_checked<kReadOpts, wolf_glz::api::AppListResponse>(
      g_wolf.api_apps_json, "wolf_api_apps_rt");
  auto a5 = read_checked<kReadOpts, wolf_glz::api::ProfileListResponse>(
      g_wolf.api_profiles_json, "wolf_api_profiles_rt");
  auto a6 = read_checked<kReadOpts, wolf_glz::api::LobbiesResponse>(
      g_wolf.api_lobbies_json, "wolf_api_lobbies_rt");
  auto a7 = read_checked<kReadOpts, wolf_glz::api::PairedClientsResponse>(
      g_wolf.api_clients_json, "wolf_api_clients_rt");
  auto a8 = read_checked<kReadOpts, wolf_glz::api::UpdateClientSettingsRequest>(
      g_wolf.api_update_client_json, "wolf_api_update_client_rt");
  auto a9 = read_checked<kReadOpts, wolf_glz::api::JoinLobbyEvent>(
      g_wolf.api_join_lobby_json, "wolf_api_join_lobby_rt");
  auto a10 = read_checked<kReadOpts, wolf_glz::api::RunnerStartRequest>(
      g_wolf.api_runner_start_json, "wolf_api_runner_start_rt");

  if (a1.video_session.bitrate_kbps != 35000 ||
      a1.video_session.color_range != wolf_glz::api::ColorRange::JPEG ||
      a1.video_session.color_space != wolf_glz::api::ColorSpace::BT709 ||
      a1.video_session.rtp_secret_payload[0] != 17 ||
      a1.audio_session.audio_mode.speakers.size() != 6 ||
      a2.sessions.size() != 4 ||
      a3.name != "Couch Co-Op Friday Night" ||
      a4.apps.size() != 6 || a4.apps[0].title != "Wolf App 0" ||
      !std::holds_alternative<wolf_glz::config::AppCMD>(a4.apps[0].runner) ||
      !std::holds_alternative<wolf_glz::config::AppDocker>(a4.apps[1].runner) ||
      a5.profiles.size() != 2 ||
      a6.lobbies.size() != 3 ||
      a7.clients.size() != 4 ||
      a8.client_id != "12893471982340" ||
      a9.lobby_id != "lobby-uuid-0" || a9.moonlight_session_id != 900100200301ULL ||
      a10.session_id != "900100200301") {
    throw std::runtime_error("wolf_api JSON round-trip field mismatch");
  }

  const std::string api_all =
      write_checked<kWriteOpts>(a1, "a1") + "\n" + write_checked<kWriteOpts>(a2, "a2") + "\n" +
      write_checked<kWriteOpts>(a3, "a3") + "\n" + write_checked<kWriteOpts>(a4, "a4") + "\n" +
      write_checked<kWriteOpts>(a5, "a5") + "\n" + write_checked<kWriteOpts>(a6, "a6") + "\n" +
      write_checked<kWriteOpts>(a7, "a7") + "\n" + write_checked<kWriteOpts>(a8, "a8") + "\n" +
      write_checked<kWriteOpts>(a9, "a9") + "\n" + write_checked<kWriteOpts>(a10, "a10");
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
               wolf_glz::api::StreamSessionStartRequest r1{};
               wolf_glz::api::StreamSessionListResponse r2{};
               wolf_glz::api::CreateLobbyRequest r3{};
               wolf_glz::api::AppListResponse r4{};
               wolf_glz::api::ProfileListResponse r5{};
               wolf_glz::api::LobbiesResponse r6{};
               wolf_glz::api::PairedClientsResponse r7{};
               wolf_glz::api::UpdateClientSettingsRequest r8{};
               wolf_glz::api::JoinLobbyEvent r9{};
               wolf_glz::api::RunnerStartRequest r10{};
               auto e1 = glz::read<kReadOpts>(r1, g_wolf.api_start_json);
               auto e2 = glz::read<kReadOpts>(r2, g_wolf.api_sessions_json);
               auto e3 = glz::read<kReadOpts>(r3, g_wolf.api_create_lobby_json);
               auto e4 = glz::read<kReadOpts>(r4, g_wolf.api_apps_json);
               auto e5 = glz::read<kReadOpts>(r5, g_wolf.api_profiles_json);
               auto e6 = glz::read<kReadOpts>(r6, g_wolf.api_lobbies_json);
               auto e7 = glz::read<kReadOpts>(r7, g_wolf.api_clients_json);
               auto e8 = glz::read<kReadOpts>(r8, g_wolf.api_update_client_json);
               auto e9 = glz::read<kReadOpts>(r9, g_wolf.api_join_lobby_json);
               auto e10 = glz::read<kReadOpts>(r10, g_wolf.api_runner_start_json);
               if (!e1 && !e2 && !e3 && !e4 && !e5 && !e6 && !e7 && !e8 && !e9 && !e10) {
                 sink += static_cast<uint64_t>(r1.video_session.bitrate_kbps) +
                         r2.sessions.size() + r3.name.size() + r4.apps.size() +
                         r5.profiles.size() + r6.lobbies.size() + r7.clients.size() +
                         r8.client_id.size() + r9.moonlight_session_id +
                         r10.session_id.size();
               }
             }
             return sink;
           });

  add_case("wolf_api_write", "consumer", "wolf", "write", api_bytes, api_hash,
           [](int iters) -> uint64_t {
             const auto& b = *g_wolf.api_obj;
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               sink += bench_glz_write_len(b.start_req, buf) +
                       bench_glz_write_len(b.sessions_resp, buf) +
                       bench_glz_write_len(b.create_lobby_req, buf) +
                       bench_glz_write_len(b.apps_resp, buf) +
                       bench_glz_write_len(b.profiles_resp, buf) +
                       bench_glz_write_len(b.lobbies_resp, buf) +
                       bench_glz_write_len(b.clients_resp, buf) +
                       bench_glz_write_len(b.update_client_req, buf) +
                       bench_glz_write_len(b.join_lobby_ev, buf) +
                       bench_glz_write_len(b.runner_start_req, buf);
             }
             return sink;
           });
}

}  // namespace json_maxxing::glaze_bench
