#include "suite_internal.hpp"

#include <rfl.hpp>
#include <rfl/Generic.hpp>
#include <rfl/json.hpp>

#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <variant>
#include <vector>

namespace json_guinea_pigs {

// Faithful V0_main-compatible extract of clockblocker/transmission#1
// (libtransmission/rpc-schema.h): preserves exact struct layouts, 82-field
// TorrentInfo, 28-field TorrentTrackerStats, 20-field TorrentPeerInfo,
// 52-field SessionSetParams, and 63-field flattened SessionGetResult.
// Only rfl::Deprecated<Reason, Desc, T> (showcase-only) is mapped to
// rfl::Description<Desc, T> so V0_main, V1_uq, and perf/json-maxxing share
// identical wire format.
namespace tr_rpc {

using TorrentIdElement = std::variant<int64_t, std::string>;
using TorrentIds = std::variant<int64_t, std::string, std::vector<TorrentIdElement>>;

using IpProtocol = rfl::Literal<"ipv4", "ipv6">;
using EncryptionMode = rfl::Literal<"required", "preferred", "allowed">;
using TransportProtocol = rfl::Literal<"utp", "tcp">;
using TorrentGetFormat = rfl::Literal<"objects", "object", "table">;

struct TorrentFileInfo {
  int64_t begin_piece = 0;
  int64_t bytes_completed = 0;
  int64_t end_piece = 0;
  int64_t length = 0;
  std::string name{};
};

struct TorrentFileStats {
  int64_t bytes_completed = 0;
  int64_t priority = 0;
  bool wanted = false;
};

struct TorrentWebseedEx {
  std::string url{};
  bool is_downloading = false;
  int64_t download_bytes_per_second = 0;
};

struct TorrentTrackerInfo {
  std::string announce{};
  int64_t id = 0;
  std::string scrape{};
  std::string sitename{};
  int64_t tier = 0;
};

// 28 fields
struct TorrentTrackerStats {
  std::string announce{};
  int64_t announce_state = 0;
  int64_t download_count = 0;
  int64_t downloader_count = 0;
  bool has_announced = false;
  bool has_scraped = false;
  std::string host{};
  int64_t id = 0;
  bool is_backup = false;
  int64_t last_announce_peer_count = 0;
  std::string last_announce_result{};
  int64_t last_announce_start_time = 0;
  bool last_announce_succeeded = false;
  int64_t last_announce_time = 0;
  bool last_announce_timed_out = false;
  std::string last_scrape_result{};
  int64_t last_scrape_start_time = 0;
  bool last_scrape_succeeded = false;
  int64_t last_scrape_time = 0;
  bool last_scrape_timed_out = false;
  int64_t leecher_count = 0;
  int64_t next_announce_time = 0;
  int64_t next_scrape_time = 0;
  std::string scrape{};
  int64_t scrape_state = 0;
  int64_t seeder_count = 0;
  std::string sitename{};
  int64_t tier = 0;
};

// 20 fields
struct TorrentPeerInfo {
  std::string address{};
  bool client_is_choked = false;
  bool client_is_interested = false;
  std::string client_name{};
  std::string peer_id{};
  std::string flag_str{};
  bool is_downloading_from = false;
  bool is_encrypted = false;
  bool is_incoming = false;
  bool is_utp = false;
  bool is_uploading_to = false;
  bool supports_holepunch = false;
  bool peer_is_choked = false;
  bool peer_is_interested = false;
  int64_t port = 0;
  double progress = 0.0;
  int64_t rate_to_client = 0;
  int64_t rate_to_peer = 0;
  int64_t bytes_to_peer = 0;
  int64_t bytes_to_client = 0;
};

// 8 fields
struct TorrentPeersFrom {
  int64_t from_cache = 0;
  int64_t from_dht = 0;
  int64_t from_holepunch = 0;
  int64_t from_incoming = 0;
  int64_t from_lpd = 0;
  int64_t from_ltep = 0;
  int64_t from_pex = 0;
  int64_t from_tracker = 0;
};

// 82 fields
struct TorrentInfo {
  std::optional<int64_t> activity_date{};
  std::optional<int64_t> added_date{};
  std::optional<std::vector<int64_t>> availability{};
  std::optional<int64_t> bandwidth_priority{};
  std::optional<std::vector<int64_t>> bytes_completed{};
  std::optional<std::string> comment{};
  std::optional<int64_t> corrupt_ever{};
  std::optional<std::string> creator{};
  std::optional<int64_t> date_created{};
  std::optional<int64_t> desired_available{};
  std::optional<int64_t> done_date{};
  std::optional<std::string> download_dir{};
  std::optional<int64_t> download_limit{};
  std::optional<bool> download_limited{};
  std::optional<int64_t> downloaded_ever{};
  std::optional<int64_t> edit_date{};
  std::optional<int64_t> error{};
  std::optional<std::string> error_string{};
  std::optional<int64_t> eta{};
  std::optional<int64_t> eta_idle{};
  std::optional<int64_t> file_count{};
  std::optional<std::vector<TorrentFileStats>> file_stats{};
  std::optional<std::vector<TorrentFileInfo>> files{};
  std::optional<std::string> group{};
  std::optional<std::string> hash_string{};
  std::optional<int64_t> have_unchecked{};
  std::optional<int64_t> have_valid{};
  std::optional<bool> honors_session_limits{};
  std::optional<int64_t> id{};
  std::optional<bool> is_finished{};
  std::optional<bool> is_private{};
  std::optional<bool> is_stalled{};
  std::optional<std::vector<std::string>> labels{};
  std::optional<int64_t> left_until_done{};
  std::optional<std::string> magnet_link{};
  rfl::Description<"Next manual announce time.", std::optional<int64_t>> manual_announce_time{};
  std::optional<int64_t> max_connected_peers{};
  std::optional<double> metadata_percent_complete{};
  std::optional<std::string> name{};
  std::optional<int64_t> peer_limit{};
  std::optional<std::vector<TorrentPeerInfo>> peers{};
  std::optional<int64_t> peers_connected{};
  std::optional<TorrentPeersFrom> peers_from{};
  std::optional<int64_t> peers_getting_from_us{};
  std::optional<int64_t> peers_sending_to_us{};
  std::optional<double> percent_complete{};
  std::optional<double> percent_done{};
  std::optional<int64_t> piece_count{};
  std::optional<int64_t> piece_size{};
  std::optional<std::string> pieces{};
  std::optional<std::string> primary_mime_type{};
  std::optional<std::vector<int64_t>> priorities{};
  std::optional<int64_t> queue_position{};
  std::optional<int64_t> rate_download{};
  std::optional<int64_t> rate_upload{};
  std::optional<double> recheck_progress{};
  std::optional<int64_t> seconds_downloading{};
  std::optional<int64_t> seconds_seeding{};
  std::optional<int64_t> seed_idle_limit{};
  std::optional<int64_t> seed_idle_mode{};
  std::optional<double> seed_ratio_limit{};
  std::optional<int64_t> seed_ratio_mode{};
  std::optional<bool> sequential_download{};
  std::optional<int64_t> sequential_download_from_piece{};
  std::optional<int64_t> size_when_done{};
  std::optional<std::string> source{};
  std::optional<int64_t> start_date{};
  std::optional<int64_t> status{};
  std::optional<std::string> torrent_file{};
  std::optional<int64_t> total_size{};
  std::optional<std::string> tracker_list{};
  std::optional<std::vector<TorrentTrackerStats>> tracker_stats{};
  std::optional<std::vector<TorrentTrackerInfo>> trackers{};
  std::optional<int64_t> upload_limit{};
  std::optional<bool> upload_limited{};
  std::optional<double> upload_ratio{};
  std::optional<int64_t> uploaded_ever{};
  std::optional<std::vector<bool>> wanted{};
  rfl::Description<"Webseed URLs.", std::optional<std::vector<std::string>>> webseeds{};
  std::optional<std::vector<TorrentWebseedEx>> webseeds_ex{};
  std::optional<int64_t> webseeds_sending_to_us{};
};

struct TorrentGetResult {
  rfl::Description<
      "Array of torrent objects (format=\"objects\") or table rows (format=\"table\").",
      std::variant<std::vector<TorrentInfo>, std::vector<std::vector<rfl::Generic>>>>
      torrents{};
  rfl::Description<"Recently removed torrent IDs when ids=\"recently_active\".",
                   std::optional<std::vector<int64_t>>>
      removed{};
};

struct SessionUnits {
  int64_t memory_bytes = 0;
  std::vector<std::string> memory_units{};
  int64_t size_bytes = 0;
  std::vector<std::string> size_units{};
  int64_t speed_bytes = 0;
  std::vector<std::string> speed_units{};
};

// 52 fields
struct SessionSetParams {
  std::optional<int64_t> alt_speed_down{};
  std::optional<bool> alt_speed_enabled{};
  std::optional<int64_t> alt_speed_time_begin{};
  std::optional<int64_t> alt_speed_time_day{};
  std::optional<bool> alt_speed_time_enabled{};
  std::optional<int64_t> alt_speed_time_end{};
  std::optional<int64_t> alt_speed_up{};
  std::optional<bool> anti_brute_force_enabled{};
  std::optional<int64_t> anti_brute_force_threshold{};
  std::optional<bool> blocklist_enabled{};
  std::optional<std::string> blocklist_url{};
  rfl::Description<"Unused memory cache size in MiB.", std::optional<int64_t>> cache_size_mib{};
  std::optional<std::string> default_trackers{};
  std::optional<bool> dht_enabled{};
  std::optional<std::string> download_dir{};
  std::optional<bool> download_queue_enabled{};
  std::optional<int64_t> download_queue_size{};
  std::optional<EncryptionMode> encryption{};
  std::optional<int64_t> idle_seeding_limit{};
  std::optional<bool> idle_seeding_limit_enabled{};
  std::optional<std::string> incomplete_dir{};
  std::optional<bool> incomplete_dir_enabled{};
  std::optional<bool> lpd_enabled{};
  std::optional<int64_t> peer_limit_global{};
  std::optional<int64_t> peer_limit_per_torrent{};
  std::optional<int64_t> peer_port{};
  std::optional<bool> peer_port_random_on_start{};
  std::optional<bool> pex_enabled{};
  std::optional<bool> port_forwarding_enabled{};
  std::optional<std::vector<TransportProtocol>> preferred_transports{};
  std::optional<bool> queue_stalled_enabled{};
  std::optional<int64_t> queue_stalled_minutes{};
  std::optional<bool> rename_partial_files{};
  std::optional<int64_t> reqq{};
  std::optional<bool> script_torrent_added_enabled{};
  std::optional<std::string> script_torrent_added_filename{};
  std::optional<bool> script_torrent_done_enabled{};
  std::optional<std::string> script_torrent_done_filename{};
  std::optional<bool> script_torrent_done_seeding_enabled{};
  std::optional<std::string> script_torrent_done_seeding_filename{};
  std::optional<bool> seed_queue_enabled{};
  std::optional<int64_t> seed_queue_size{};
  std::optional<double> seed_ratio_limit{};
  std::optional<bool> seed_ratio_limited{};
  std::optional<bool> sequential_download{};
  std::optional<int64_t> speed_limit_down{};
  std::optional<bool> speed_limit_down_enabled{};
  std::optional<int64_t> speed_limit_up{};
  std::optional<bool> speed_limit_up_enabled{};
  std::optional<bool> start_added_torrents{};
  std::optional<bool> trash_original_torrent_files{};
  rfl::Description<"Enable uTP transport.", std::optional<bool>> utp_enabled{};
};

// 52 flattened + 11 own = 63 fields
struct SessionGetResult {
  rfl::Flatten<SessionSetParams> mutable_settings{};
  std::optional<int64_t> blocklist_size{};
  std::optional<std::string> config_dir{};
  rfl::Description<"Free space in download_dir in bytes.", std::optional<int64_t>>
      download_dir_free_space{};
  rfl::Description<"Integer RPC API version.", std::optional<int64_t>> rpc_version{};
  rfl::Description<"Minimum supported integer RPC API version.", std::optional<int64_t>>
      rpc_version_minimum{};
  std::optional<std::string> rpc_version_semver{};
  std::optional<std::string> session_id{};
  rfl::Description<"Whether TCP transport is enabled.", std::optional<bool>> tcp_enabled{};
  std::optional<SessionUnits> units{};
  std::optional<std::string> version{};
};

struct TorrentSetParams {
  rfl::Description<"Target torrent selector.", std::optional<TorrentIds>> ids{};
  rfl::Description<"Bandwidth priority.", std::optional<int64_t>> bandwidth_priority{};
  rfl::Description<"Download limit.", std::optional<int64_t>> download_limit{};
  rfl::Description<"Download limited.", std::optional<bool>> download_limited{};
  rfl::Description<"Files unwanted.", std::optional<std::vector<int64_t>>> files_unwanted{};
  rfl::Description<"Files wanted.", std::optional<std::vector<int64_t>>> files_wanted{};
  rfl::Description<"Group.", std::optional<std::string>> group{};
  rfl::Description<"Honors session limits.", std::optional<bool>> honors_session_limits{};
  rfl::Description<"Labels.", std::optional<std::vector<std::string>>> labels{};
  rfl::Description<"Peer limit.", std::optional<int64_t>> peer_limit{};
  rfl::Description<"Priority high.", std::optional<std::vector<int64_t>>> priority_high{};
  rfl::Description<"Priority low.", std::optional<std::vector<int64_t>>> priority_low{};
  rfl::Description<"Priority normal.", std::optional<std::vector<int64_t>>> priority_normal{};
  rfl::Description<"Queue position.", std::optional<int64_t>> queue_position{};
  rfl::Description<"Seed idle limit.", std::optional<int64_t>> seed_idle_limit{};
  rfl::Description<"Seed idle mode.", std::optional<int64_t>> seed_idle_mode{};
  rfl::Description<"Seed ratio limit.", std::optional<double>> seed_ratio_limit{};
  rfl::Description<"Seed ratio mode.", std::optional<int64_t>> seed_ratio_mode{};
  rfl::Description<"Sequential download.", std::optional<bool>> sequential_download{};
  rfl::Description<"Sequential start piece.", std::optional<int64_t>>
      sequential_download_from_piece{};
  rfl::Description<"Tracker list.", std::optional<std::string>> tracker_list{};
  rfl::Description<"Upload limit.", std::optional<int64_t>> upload_limit{};
  rfl::Description<"Upload limited.", std::optional<bool>> upload_limited{};
};

struct SessionTransferStats {
  rfl::Description<"Total bytes downloaded.", int64_t> downloaded_bytes = 0;
  rfl::Description<"Total number of torrents added.", int64_t> files_added = 0;
  rfl::Description<"Total seconds Transmission has been active.", int64_t> seconds_active = 0;
  rfl::Description<"Number of sessions counted.", int64_t> session_count = 0;
  rfl::Description<"Total bytes uploaded.", int64_t> uploaded_bytes = 0;
};

struct SessionStatsResult {
  rfl::Description<"Active torrents.", int64_t> active_torrent_count = 0;
  rfl::Description<"Cumulative stats.", SessionTransferStats> cumulative_stats{};
  rfl::Description<"Current stats.", SessionTransferStats> current_stats{};
  rfl::Description<"Download speed.", int64_t> download_speed = 0;
  rfl::Description<"Paused torrents.", int64_t> paused_torrent_count = 0;
  rfl::Description<"Total torrents.", int64_t> torrent_count = 0;
  rfl::Description<"Upload speed.", int64_t> upload_speed = 0;
};

}  // namespace tr_rpc

namespace {

tr_rpc::TorrentGetResult make_torrent_get_result() {
  std::vector<tr_rpc::TorrentInfo> list;
  list.reserve(32);
  for (int i = 0; i < 32; ++i) {
    tr_rpc::TorrentInfo t{};
    t.id = i + 1;
    t.name = "ubuntu-24.04." + std::to_string(i % 5) + "-desktop-amd64-" + std::to_string(i) + ".iso";
    t.hash_string = "0123456789abcdef0123456789abcdef012345" + std::to_string(10 + i);
    t.activity_date = 1733900000 + i * 17;
    t.added_date = 1733800000 + i * 31;
    t.bandwidth_priority = (i % 3) - 1;
    t.comment = "Official Linux distribution ISO release mirror #" + std::to_string(i);
    t.corrupt_ever = (i % 4 == 0) ? 65536 : 0;
    t.creator = "mktorrent 1.1";
    t.date_created = 1733000000 + i * 100;
    t.desired_available = 1048576LL * (100 - i);
    t.done_date = (i % 2 == 0) ? (1733850000 + i * 13) : 0;
    t.download_dir = "/srv/downloads/linux-isos";
    t.download_limit = 5000;
    t.download_limited = (i % 2 == 0);
    t.downloaded_ever = 4294967296LL + i * 1048576LL;
    t.edit_date = 1733900100 + i;
    t.error = 0;
    t.error_string = "";
    t.eta = (i % 2 == 0) ? -1 : (360 + i * 15);
    t.eta_idle = -1;
    t.file_count = 3;
    t.group = (i % 2 == 0) ? "isos" : "archives";
    t.have_unchecked = 0;
    t.have_valid = 4294967296LL;
    t.honors_session_limits = true;
    t.is_finished = (i % 2 == 0);
    t.is_private = false;
    t.is_stalled = false;
    t.labels = std::vector<std::string>{"linux", "iso", (i % 2 == 0) ? "seeding" : "active"};
    t.left_until_done = (i % 2 == 0) ? 0 : 524288000LL;
    t.magnet_link = "magnet:?xt=urn:btih:" + *t.hash_string + "&dn=" + *t.name;
    t.max_connected_peers = 60;
    t.metadata_percent_complete = 1.0;
    t.peer_limit = 60;
    t.peers_connected = 12 + (i % 8);
    t.peers_from = tr_rpc::TorrentPeersFrom{
        .from_cache = 2, .from_dht = 5, .from_holepunch = 0, .from_incoming = 3,
        .from_lpd = 0, .from_ltep = 1, .from_pex = 4, .from_tracker = 6};
    t.peers_getting_from_us = 4;
    t.peers_sending_to_us = (i % 2 == 0) ? 0 : 8;
    t.percent_complete = (i % 2 == 0) ? 1.0 : (0.75 + (i % 10) * 0.02);
    t.percent_done = *t.percent_complete;
    t.piece_count = 2048;
    t.piece_size = 2097152;
    t.pieces = "/////////w==";
    t.primary_mime_type = "application/x-iso9660-image";
    t.priorities = std::vector<int64_t>{0, 0, 1};
    t.queue_position = i;
    t.rate_download = (i % 2 == 0) ? 0 : (1250000 + i * 4096);
    t.rate_upload = 450000 + i * 2048;
    t.recheck_progress = 0.0;
    t.seconds_downloading = 1800 + i * 25;
    t.seconds_seeding = 86400 + i * 300;
    t.seed_idle_limit = 30;
    t.seed_idle_mode = 0;
    t.seed_ratio_limit = 2.0;
    t.seed_ratio_mode = 1;
    t.sequential_download = false;
    t.sequential_download_from_piece = 0;
    t.size_when_done = 4294967296LL;
    t.source = "official";
    t.start_date = 1733800050 + i * 19;
    t.status = (i % 2 == 0) ? 6 : 4;
    t.torrent_file = "/var/lib/transmission/torrents/" + *t.hash_string + ".torrent";
    t.total_size = 4294967296LL;
    t.tracker_list = "https://torrent.ubuntu.com/announce\n\nhttps://ipv6.torrent.ubuntu.com/announce";
    t.upload_limit = 2000;
    t.upload_limited = true;
    t.upload_ratio = 1.425 + (i % 7) * 0.125;
    t.uploaded_ever = 6120328396LL + i * 2097152LL;
    t.wanted = std::vector<bool>{true, true, (i % 3 != 0)};
    t.webseeds_sending_to_us = 0;
    t.bytes_completed = std::vector<int64_t>{2097152000LL, 2097152000LL, 100663296LL};
    t.availability = std::vector<int64_t>{8, 9, 10, 7, 6, 8, 9, 11};

    std::vector<tr_rpc::TorrentFileInfo> files;
    std::vector<tr_rpc::TorrentFileStats> fstats;
    for (int f = 0; f < 3; ++f) {
      files.push_back(tr_rpc::TorrentFileInfo{
          .begin_piece = f * 680,
          .bytes_completed = 1431655765LL,
          .end_piece = (f + 1) * 680,
          .length = 1431655765LL,
          .name = "release/part_" + std::to_string(f) + ".bin",
      });
      fstats.push_back(tr_rpc::TorrentFileStats{
          .bytes_completed = 1431655765LL,
          .priority = (f == 2) ? 1 : 0,
          .wanted = true,
      });
    }
    t.files = std::move(files);
    t.file_stats = std::move(fstats);

    std::vector<tr_rpc::TorrentPeerInfo> peers;
    for (int p = 0; p < 3; ++p) {
      peers.push_back(tr_rpc::TorrentPeerInfo{
          .address = "198.51.100." + std::to_string((i * 3 + p) % 250 + 1),
          .client_is_choked = false,
          .client_is_interested = true,
          .client_name = (p % 2 == 0) ? "Transmission 4.1.0" : "qBittorrent 5.0.2",
          .peer_id = "-TR4100-abcdefghijkl",
          .flag_str = "TDEI",
          .is_downloading_from = (p == 0),
          .is_encrypted = true,
          .is_incoming = (p == 2),
          .is_utp = true,
          .is_uploading_to = (p != 0),
          .supports_holepunch = true,
          .peer_is_choked = false,
          .peer_is_interested = true,
          .port = 51413 + p,
          .progress = 0.5 + p * 0.25,
          .rate_to_client = 320000 * (p + 1),
          .rate_to_peer = 150000 * (p + 1),
          .bytes_to_peer = 104857600LL * (p + 1),
          .bytes_to_client = 209715200LL * (p + 1),
      });
    }
    t.peers = std::move(peers);

    std::vector<tr_rpc::TorrentTrackerStats> tstats;
    std::vector<tr_rpc::TorrentTrackerInfo> tinfo;
    for (int tr = 0; tr < 2; ++tr) {
      const std::string host = (tr == 0) ? "torrent.ubuntu.com" : "ipv6.torrent.ubuntu.com";
      tinfo.push_back(tr_rpc::TorrentTrackerInfo{
          .announce = "https://" + host + "/announce",
          .id = tr,
          .scrape = "https://" + host + "/scrape",
          .sitename = "ubuntu",
          .tier = tr,
      });
      tstats.push_back(tr_rpc::TorrentTrackerStats{
          .announce = "https://" + host + "/announce",
          .announce_state = 1,
          .download_count = 48210 + i * 10,
          .downloader_count = 142,
          .has_announced = true,
          .has_scraped = true,
          .host = "https://" + host + ":443",
          .id = tr,
          .is_backup = (tr > 0),
          .last_announce_peer_count = 50,
          .last_announce_result = "Success",
          .last_announce_start_time = 1733899000,
          .last_announce_succeeded = true,
          .last_announce_time = 1733899001,
          .last_announce_timed_out = false,
          .last_scrape_result = "Success",
          .last_scrape_start_time = 1733898000,
          .last_scrape_succeeded = true,
          .last_scrape_time = 1733898001,
          .last_scrape_timed_out = false,
          .leecher_count = 142,
          .next_announce_time = 1733900800,
          .next_scrape_time = 1733901600,
          .scrape = "https://" + host + "/scrape",
          .scrape_state = 1,
          .seeder_count = 2850 + i,
          .sitename = "ubuntu",
          .tier = tr,
      });
    }
    t.trackers = std::move(tinfo);
    t.tracker_stats = std::move(tstats);
    t.webseeds_ex = std::vector<tr_rpc::TorrentWebseedEx>{
        tr_rpc::TorrentWebseedEx{
            .url = "https://releases.ubuntu.com/24.04/ubuntu-24.04.iso",
            .is_downloading = false,
            .download_bytes_per_second = 0,
        },
    };
    list.push_back(std::move(t));
  }

  tr_rpc::TorrentGetResult res{};
  res.torrents = std::move(list);
  res.removed = std::vector<int64_t>{99, 104, 117};
  return res;
}

struct SessionBundle {
  tr_rpc::SessionGetResult session_get;
  tr_rpc::SessionStatsResult session_stats;
  tr_rpc::TorrentSetParams torrent_set;
};

SessionBundle make_session_bundle() {
  tr_rpc::SessionSetParams sp{};
  sp.alt_speed_down = 50;
  sp.alt_speed_enabled = false;
  sp.alt_speed_time_begin = 540;
  sp.alt_speed_time_day = 127;
  sp.alt_speed_time_enabled = false;
  sp.alt_speed_time_end = 1020;
  sp.alt_speed_up = 50;
  sp.anti_brute_force_enabled = true;
  sp.anti_brute_force_threshold = 100;
  sp.blocklist_enabled = true;
  sp.blocklist_url = "https://example.org/blocklist.gz";
  sp.cache_size_mib = 64;
  sp.default_trackers = "udp://tracker.opentrackr.org:1337/announce";
  sp.dht_enabled = true;
  sp.download_dir = "/srv/downloads";
  sp.download_queue_enabled = true;
  sp.download_queue_size = 5;
  sp.encryption = tr_rpc::EncryptionMode::make<"preferred">();
  sp.idle_seeding_limit = 30;
  sp.idle_seeding_limit_enabled = false;
  sp.incomplete_dir = "/srv/incomplete";
  sp.incomplete_dir_enabled = true;
  sp.lpd_enabled = false;
  sp.peer_limit_global = 240;
  sp.peer_limit_per_torrent = 60;
  sp.peer_port = 51413;
  sp.peer_port_random_on_start = false;
  sp.pex_enabled = true;
  sp.port_forwarding_enabled = true;
  sp.preferred_transports = std::vector<tr_rpc::TransportProtocol>{
      tr_rpc::TransportProtocol::make<"utp">(),
      tr_rpc::TransportProtocol::make<"tcp">(),
  };
  sp.queue_stalled_enabled = true;
  sp.queue_stalled_minutes = 30;
  sp.rename_partial_files = true;
  sp.reqq = 2000;
  sp.script_torrent_added_enabled = false;
  sp.script_torrent_added_filename = "";
  sp.script_torrent_done_enabled = true;
  sp.script_torrent_done_filename = "/usr/local/bin/on-done.sh";
  sp.script_torrent_done_seeding_enabled = false;
  sp.script_torrent_done_seeding_filename = "";
  sp.seed_queue_enabled = false;
  sp.seed_queue_size = 10;
  sp.seed_ratio_limit = 2.0;
  sp.seed_ratio_limited = true;
  sp.sequential_download = false;
  sp.speed_limit_down = 10000;
  sp.speed_limit_down_enabled = false;
  sp.speed_limit_up = 2000;
  sp.speed_limit_up_enabled = true;
  sp.start_added_torrents = true;
  sp.trash_original_torrent_files = false;
  sp.utp_enabled = true;

  tr_rpc::SessionGetResult sg{};
  sg.mutable_settings = rfl::Flatten<tr_rpc::SessionSetParams>{std::move(sp)};
  sg.blocklist_size = 245012;
  sg.config_dir = "/etc/transmission-daemon";
  sg.download_dir_free_space = 1099511627776LL;
  sg.rpc_version = 18;
  sg.rpc_version_minimum = 14;
  sg.rpc_version_semver = "5.4.0";
  sg.session_id = "AbCdEf0123456789GhIjKlMnOpQrStUvWxYz";
  sg.tcp_enabled = true;
  sg.units = tr_rpc::SessionUnits{
      .memory_bytes = 1024,
      .memory_units = {"KiB", "MiB", "GiB", "TiB"},
      .size_bytes = 1000,
      .size_units = {"kB", "MB", "GB", "TB"},
      .speed_bytes = 1000,
      .speed_units = {"kB/s", "MB/s", "GB/s", "TB/s"},
  };
  sg.version = "4.1.0-beta.2 (abc12345)";

  tr_rpc::SessionStatsResult stats{
      .active_torrent_count = 16,
      .cumulative_stats = tr_rpc::SessionTransferStats{
          .downloaded_bytes = 8796093022208LL,
          .files_added = 1420,
          .seconds_active = 12345678,
          .session_count = 42,
          .uploaded_bytes = 17592186044416LL,
      },
      .current_stats = tr_rpc::SessionTransferStats{
          .downloaded_bytes = 137438953472LL,
          .files_added = 32,
          .seconds_active = 86400,
          .session_count = 1,
          .uploaded_bytes = 274877906944LL,
      },
      .download_speed = 24500000,
      .paused_torrent_count = 4,
      .torrent_count = 32,
      .upload_speed = 8200000,
  };

  tr_rpc::TorrentSetParams tset{};
  tset.ids = tr_rpc::TorrentIds{std::vector<tr_rpc::TorrentIdElement>{
      int64_t{1}, int64_t{2}, std::string{"0123456789abcdef0123456789abcdef01234510"}}};
  tset.bandwidth_priority = 1;
  tset.download_limit = 5000;
  tset.download_limited = true;
  tset.files_wanted = std::vector<int64_t>{0, 1, 2};
  tset.files_unwanted = std::vector<int64_t>{};
  tset.group = "isos";
  tset.honors_session_limits = true;
  tset.labels = std::vector<std::string>{"linux", "verified"};
  tset.peer_limit = 80;
  tset.priority_high = std::vector<int64_t>{0};
  tset.priority_normal = std::vector<int64_t>{1, 2};
  tset.queue_position = 0;
  tset.seed_idle_limit = 60;
  tset.seed_idle_mode = 1;
  tset.seed_ratio_limit = 2.5;
  tset.seed_ratio_mode = 1;
  tset.sequential_download = false;
  tset.sequential_download_from_piece = 0;
  tset.tracker_list = "https://torrent.ubuntu.com/announce";
  tset.upload_limit = 2500;
  tset.upload_limited = true;

  return SessionBundle{std::move(sg), std::move(stats), std::move(tset)};
}

struct TransmissionFixtures {
  tr_rpc::TorrentGetResult tget_obj;
  std::string tget_json;
  SessionBundle sess_obj;
  std::string sg_json, stats_json, tset_json;
};

TransmissionFixtures g_tr;

}  // namespace

void init_transmission(const SuitePaths&) {
  g_tr.tget_obj = make_torrent_get_result();
  g_tr.tget_json = rfl::json::write(g_tr.tget_obj);
  auto tget_re = rfl::json::read<tr_rpc::TorrentGetResult>(g_tr.tget_json);
  if (!tget_re) {
    throw std::runtime_error("transmission TorrentGetResult read failed: " +
                             tget_re.error().what());
  }
  const auto* vec = std::get_if<std::vector<tr_rpc::TorrentInfo>>(&tget_re->torrents.value());
  if (!vec || vec->size() != 32 || !(*vec)[0].peers || (*vec)[0].peers->size() != 3) {
    throw std::runtime_error("transmission TorrentGetResult round-trip mismatch");
  }
  const std::string tget_hash = fnv1a_64_hex(g_tr.tget_json);

  g_tr.sess_obj = make_session_bundle();
  g_tr.sg_json = rfl::json::write(g_tr.sess_obj.session_get);
  g_tr.stats_json = rfl::json::write(g_tr.sess_obj.session_stats);
  g_tr.tset_json = rfl::json::write(g_tr.sess_obj.torrent_set);

  auto sg_re = rfl::json::read<tr_rpc::SessionGetResult>(g_tr.sg_json);
  auto st_re = rfl::json::read<tr_rpc::SessionStatsResult>(g_tr.stats_json);
  auto ts_re = rfl::json::read<tr_rpc::TorrentSetParams>(g_tr.tset_json);
  if (!sg_re || !st_re || !ts_re) {
    throw std::runtime_error("transmission session bundle read failed");
  }
  if (!sg_re->mutable_settings.value_.peer_port || *sg_re->mutable_settings.value_.peer_port != 51413) {
    throw std::runtime_error("transmission SessionGetResult flattened field mismatch");
  }
  const std::string sess_hash =
      fnv1a_64_hex(g_tr.sg_json + "\n" + g_tr.stats_json + "\n" + g_tr.tset_json);
  const double sess_bytes = static_cast<double>(
      g_tr.sg_json.size() + g_tr.stats_json.size() + g_tr.tset_json.size());

  add_case("transmission_torrent_get_read", "guinea-pig", "transmission", "read",
           static_cast<double>(g_tr.tget_json.size()), tget_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r = rfl::json::read<tr_rpc::TorrentGetResult>(g_tr.tget_json);
               const auto* v = std::get_if<std::vector<tr_rpc::TorrentInfo>>(&r->torrents.value());
               sink += v ? v->size() : 0;
             }
             return sink;
           });

  add_case("transmission_torrent_get_write", "guinea-pig", "transmission", "write",
           static_cast<double>(g_tr.tget_json.size()), tget_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto s = rfl::json::write(g_tr.tget_obj);
               sink += s.size();
             }
             return sink;
           });

  add_case("transmission_session_rpc_read", "guinea-pig", "transmission", "read",
           sess_bytes, sess_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r1 = rfl::json::read<tr_rpc::SessionGetResult>(g_tr.sg_json);
               auto r2 = rfl::json::read<tr_rpc::SessionStatsResult>(g_tr.stats_json);
               auto r3 = rfl::json::read<tr_rpc::TorrentSetParams>(g_tr.tset_json);
               sink += static_cast<uint64_t>(r1->blocklist_size.value_or(0) +
                                             r2->torrent_count.value() +
                                             r3->peer_limit.value().value_or(0));
             }
             return sink;
           });

  add_case("transmission_session_rpc_write", "guinea-pig", "transmission", "write",
           sess_bytes, sess_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               sink += rfl::json::write(g_tr.sess_obj.session_get).size() +
                       rfl::json::write(g_tr.sess_obj.session_stats).size() +
                       rfl::json::write(g_tr.sess_obj.torrent_set).size();
             }
             return sink;
           });
}

}  // namespace json_guinea_pigs
