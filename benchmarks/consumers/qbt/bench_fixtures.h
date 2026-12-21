#pragma once

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <optional>
#include <string>
#include <string_view>
#include <utility>
#include <variant>
#include <vector>

#include <QByteArray>
#include <QHash>
#include <QJsonDocument>
#include <QJsonObject>
#include <QString>
#include <QStringList>
#include <QVariant>

#include "bench_common.h"

namespace qbt::bench {

// ---------------------------------------------------------------------------
// Neutral Qt-native application data for Preferences (240 read fields)
// Matches real qBittorrent Preferences / BitTorrent::Session getter types.
// ---------------------------------------------------------------------------

struct AppPrefsData {
#define QBT_BENCH_PREFS_READ_FIELDS
#define PREF_R_STR(name, val) QString name;
#define PREF_R_BOOL(name, val) bool name = false;
#define PREF_R_INT(name, val) int name = 0;
#define PREF_R_I64(name, val) std::int64_t name = 0;
#define PREF_R_OPT_DBL(name, val) double name = -1.0;
#define PREF_R_ENUM(name, etype, val) QString name;
#define PREF_R_SCANDIRS(name) QHash<QString, QVariant> name;
#include "bench_prefs_schema.inc"
#undef PREF_R_STR
#undef PREF_R_BOOL
#undef PREF_R_INT
#undef PREF_R_I64
#undef PREF_R_OPT_DBL
#undef PREF_R_ENUM
#undef PREF_R_SCANDIRS
#undef QBT_BENCH_PREFS_READ_FIELDS

    // Matching appcontroller.cpp's real QStringList::join(u'\n') work:
    QStringList excluded_file_names_list;
    QStringList banned_IPs_list;
    QStringList auth_subnet_whitelist_list;
    QStringList rss_smart_episode_filters_list;
};

inline AppPrefsData makeSyntheticPrefsData()
{
    AppPrefsData d;
#define QBT_BENCH_PREFS_READ_FIELDS
#define PREF_R_STR(name, val) d.name = QString::fromUtf8(val);
#define PREF_R_BOOL(name, val) d.name = (val);
#define PREF_R_INT(name, val) d.name = (val);
#define PREF_R_I64(name, val) d.name = (val);
#define PREF_R_OPT_DBL(name, val) d.name = (val);
#define PREF_R_ENUM(name, etype, val) d.name = QString::fromLatin1(#val);
#define PREF_R_SCANDIRS(name)                                                       \
    d.name.insert(QStringLiteral("/tmp/qbt-bench/watch-local"), QVariant(0));       \
    d.name.insert(QStringLiteral("/tmp/qbt-bench/watch-default"), QVariant(1));     \
    d.name.insert(QStringLiteral("/tmp/qbt-bench/watch-custom"),                    \
                  QVariant(QStringLiteral("/tmp/qbt-bench/custom-save-dir")));
#include "bench_prefs_schema.inc"
#undef PREF_R_STR
#undef PREF_R_BOOL
#undef PREF_R_INT
#undef PREF_R_I64
#undef PREF_R_OPT_DBL
#undef PREF_R_ENUM
#undef PREF_R_SCANDIRS
#undef QBT_BENCH_PREFS_READ_FIELDS

    d.excluded_file_names_list = d.excluded_file_names.split(u'\n');
    d.banned_IPs_list = d.banned_IPs.split(u'\n');
    d.auth_subnet_whitelist_list = d.bypass_auth_subnet_whitelist.split(u'\n');
    d.rss_smart_episode_filters_list = d.rss_smart_episode_filters.split(u'\n');
    return d;
}

// ---------------------------------------------------------------------------
// SetPreferences test payloads & deterministic cross-variant decode digest
// ---------------------------------------------------------------------------

struct SetPrefsPayloads {
    QString sparse_8;
    QString full_241;
    QString legacy_compat;
};

inline SetPrefsPayloads makeSetPrefsPayloads()
{
    SetPrefsPayloads p;

    // 1. Realistic 8-field sparse update (matching bench_runtime.py)
    p.sparse_8 = QStringLiteral(
        "{\"dl_limit\":102400,\"up_limit\":51200,\"queueing_enabled\":true,"
        "\"max_active_downloads\":4,\"torrent_content_layout\":\"Subfolder\","
        "\"encryption\":1,\"max_ratio_enabled\":true,\"max_ratio\":1.75}");

    // 2. Full 241-field valid JSON patch (all writable fields incl. validators & enums)
    QJsonObject fullObj;
#define QBT_BENCH_PREFS_PATCH_FIELDS
#define PREF_P_STR(name, val) fullObj.insert(QStringLiteral(#name), QString::fromUtf8(val));
#define PREF_P_BOOL(name, val) fullObj.insert(QStringLiteral(#name), (val));
#define PREF_P_INT(name, val) fullObj.insert(QStringLiteral(#name), (val));
#define PREF_P_I64(name, val) fullObj.insert(QStringLiteral(#name), static_cast<qint64>(val));
#define PREF_P_DBL(name, val) fullObj.insert(QStringLiteral(#name), (val));
#define PREF_P_ENUM(name, etype, val, defval) fullObj.insert(QStringLiteral(#name), QStringLiteral(#val));
#define PREF_P_INT_VAL(name, vtype, val) fullObj.insert(QStringLiteral(#name), (val));
#define PREF_P_STR_VAL(name, vtype, val) fullObj.insert(QStringLiteral(#name), QString::fromUtf8(val));
#define PREF_P_SCANDIRS(name)                                                       \
    {                                                                               \
        QJsonObject sd;                                                             \
        sd.insert(QStringLiteral("/tmp/qbt-bench/watch-local"), 0);                 \
        sd.insert(QStringLiteral("/tmp/qbt-bench/watch-default"), 1);               \
        sd.insert(QStringLiteral("/tmp/qbt-bench/watch-custom"),                    \
                  QStringLiteral("/tmp/qbt-bench/custom-save-dir"));                \
        fullObj.insert(QStringLiteral(#name), sd);                                  \
    }
#include "bench_prefs_schema.inc"
#undef PREF_P_STR
#undef PREF_P_BOOL
#undef PREF_P_INT
#undef PREF_P_I64
#undef PREF_P_DBL
#undef PREF_P_ENUM
#undef PREF_P_INT_VAL
#undef PREF_P_STR_VAL
#undef PREF_P_SCANDIRS
#undef QBT_BENCH_PREFS_PATCH_FIELDS
    // Ensure web_ui_port is in valid range 1..65535 for clean valid payload
    fullObj.insert(QStringLiteral("web_ui_port"), 8080);
    p.full_241 = QString::fromUtf8(QJsonDocument(fullObj).toJson(QJsonDocument::Compact));

    // 3. Legacy/compatibility payload: mixes valid keys, Qt string->int coercion,
    //    out-of-range validated ints (rawOverrides), unknown enum fallback,
    //    null->0 coercion, unknown key, read-only key, and valid username.
    p.legacy_compat = QStringLiteral(
        "{\"dl_limit\":\"12345\",\"up_limit\":65536,\"queueing_enabled\":\"true\","
        "\"encryption\":99,\"disk_io_type\":99,\"schedule_from_hour\":-1,"
        "\"schedule_from_min\":-1,\"web_ui_port\":\"4464\","
        "\"torrent_content_layout\":\"BogusLegacyLayout\","
        "\"proxy_type\":\"UnknownProxy\","
        "\"max_ratio\":null,\"max_ratio_enabled\":true,"
        "\"web_ui_username\":\"bench_user_ok\","
        "\"web_ui_api_key\":\"ignored-readonly\","
        "\"legacy_unknown_extra_key\":42}");

    return p;
}

// Deterministic hash accumulator verifying identical semantic decode across orig/C6/C7/C8+
struct SetPrefsDigest {
    std::uint32_t matched_count = 0;
    std::uint32_t raw_override_count = 0;
    std::uint64_t digest = 14695981039346656037ULL;

    void addBool(const std::string_view key, const bool v) noexcept
    {
        ++matched_count;
        digest = fnv1a64(key.data(), key.size(), digest);
        digest = hashMix(digest, v ? 0xB001ULL : 0xB000ULL);
    }
    void addInt(const std::string_view key, const int v) noexcept
    {
        ++matched_count;
        digest = fnv1a64(key.data(), key.size(), digest);
        digest = hashMix(digest, static_cast<std::uint64_t>(static_cast<std::int64_t>(v)));
    }
    void addI64(const std::string_view key, const std::int64_t v) noexcept
    {
        ++matched_count;
        digest = fnv1a64(key.data(), key.size(), digest);
        digest = hashMix(digest, static_cast<std::uint64_t>(v));
    }
    void addDouble(const std::string_view key, const double v) noexcept
    {
        ++matched_count;
        digest = fnv1a64(key.data(), key.size(), digest);
        // Normalize -0.0 to +0.0 for bit hashing
        const double norm = (v == 0.0) ? 0.0 : v;
        std::uint64_t bits = 0;
        std::memcpy(&bits, &norm, sizeof(bits));
        digest = hashMix(digest, bits);
    }
    void addStr(const std::string_view key, const std::string_view v) noexcept
    {
        ++matched_count;
        digest = fnv1a64(key.data(), key.size(), digest);
        digest = hashMix(digest, static_cast<std::uint64_t>(v.size()));
        digest = fnv1a64(v.data(), v.size(), digest);
    }
    void addQStr(const std::string_view key, const QString &v)
    {
        const QByteArray u = v.toUtf8();
        addStr(key, std::string_view(u.constData(), static_cast<std::size_t>(u.size())));
    }
};

// ---------------------------------------------------------------------------
// Neutral Qt-native application data for Sync MainData (1, 50, 500, 5000)
// ---------------------------------------------------------------------------

struct AppCategoryData {
    QString name;
    QString savePath;
    // std::nullopt => null, false => false, QString => custom path
    std::optional<std::variant<bool, QString>> downloadPath;
    double ratioLimit = -2.0;
    int seedingTimeLimit = -2;
    int inactiveSeedingTimeLimit = -2;
    int shareLimitAction = 0;  // 0=Default, 1=Stop, 2=Remove, 3=EnableSuperSeeding, 4=RemoveWithContent
    int shareLimitsMode = 0;   // 0=Default, 1=MatchAny, 2=MatchAll
};

struct AppTorrentData {
    QString hash;
    QString infohash_v1;
    QString infohash_v2;
    QString name;
    QString magnet_uri;
    QString category;
    QString comment;
    QString content_path;
    QString created_by;
    QString download_path;
    QString error;
    QString root_path;
    QString save_path;
    QStringList tags;
    QString tracker;

    std::int64_t added_on = 1700000000;
    std::int64_t amount_left = 0;
    std::int64_t completed = 0;
    std::int64_t completion_on = -1;
    std::int64_t connections_count = 0;
    std::int64_t connections_limit = 100;
    std::int64_t creation_date = 1699990000;
    std::int64_t downloaded = 0;
    std::int64_t downloaded_session = 0;
    std::int64_t eta = 8640000;
    std::int64_t last_activity = 1700001000;
    std::int64_t piece_size = 262144;
    std::int64_t pieces_have = 0;
    std::int64_t pieces_num = 100;
    std::int64_t reannounce = 0;
    std::int64_t seeding_time = 0;
    std::int64_t seen_complete = -1;
    std::int64_t size = 26214400;
    std::int64_t time_active = 120;
    std::int64_t total_size = 26214400;
    std::int64_t total_wasted = 0;
    std::int64_t trackers_count = 1;
    std::int64_t uploaded = 0;
    std::int64_t uploaded_session = 0;

    int dl_limit = 0;
    int dlspeed = 0;
    int inactive_seeding_time_limit = -2;
    int max_inactive_seeding_time = -1;
    int max_seeding_time = -1;
    int num_complete = 0;
    int num_incomplete = 0;
    int num_leechs = 0;
    int num_seeds = 0;
    int priority = 0;
    int seeding_time_limit = -2;
    int up_limit = 0;
    int upspeed = 0;
    int state = 11;  // stoppedDL
    int share_limit_action = 0;
    int share_limits_mode = 0;

    double availability = 0.0;
    double max_ratio = -1.0;
    double popularity = 0.0;
    double progress = 0.0;
    double ratio = 0.0;
    double ratio_limit = -2.0;

    bool auto_tmm = false;
    bool f_l_piece_prio = false;
    bool force_start = false;
    bool has_metadata = true;
    bool has_other_announce_error = false;
    bool has_tracker_error = false;
    bool has_tracker_warning = false;
    bool is_private = true;
    bool seq_dl = false;
    bool super_seeding = false;
};

struct AppServerStateData {
    std::int64_t alltime_dl = 104857600;
    std::int64_t alltime_ul = 52428800;
    std::int64_t average_time_queue = 0;
    int connection_status = 2;  // 0=connected, 1=firewalled, 2=disconnected
    std::int64_t dht_nodes = 0;
    std::int64_t dl_info_data = 1048576;
    std::int64_t dl_info_speed = 0;
    int dl_rate_limit = 0;
    std::int64_t free_space_on_disk = 8589934592LL;
    QString global_ratio = QStringLiteral("0.50");
    QString last_external_address_v4 = QStringLiteral("127.0.0.1");
    QString last_external_address_v6;
    std::int64_t queued_io_jobs = 0;
    std::int64_t queued_tracker_announces = 0;
    bool queueing = true;
    QString read_cache_hits = QStringLiteral("0");
    QString read_cache_overload = QStringLiteral("0");
    int refresh_interval = 1500;
    std::int64_t request_latency = 0;
    bool session_state = false;
    std::int64_t total_buffers_size = 0;
    std::int64_t total_peer_connections = 0;
    std::int64_t total_queued_size = 0;
    std::int64_t total_wasted_session = 0;
    std::int64_t up_info_data = 524288;
    std::int64_t up_info_speed = 0;
    int up_rate_limit = 0;
    bool use_alt_speed_limits = false;
    QString write_cache_overload = QStringLiteral("0");
};

struct AppSyncData {
    std::vector<AppCategoryData> categories;
    QStringList tags;
    std::vector<AppTorrentData> torrents;
    std::vector<std::pair<QString, QStringList>> trackers;
    AppServerStateData serverState;
};

inline QString makeDeterministicHash40(const int index)
{
    char buf[41];
    std::snprintf(
        buf,
        sizeof(buf),
        "a1b2c3d4e5f60718293a4b5c6d7e8f90%08x",
        static_cast<unsigned>(index + 1));
    return QString::fromLatin1(buf, 40);
}

inline AppSyncData makeSyntheticSyncData(const int numTorrents)
{
    AppSyncData d;

    // 5 categories covering all 3 tri-state download_path forms
    d.categories.reserve(5);
    for (int c = 0; c < 5; ++c)
    {
        AppCategoryData cat;
        cat.name = QStringLiteral("cat-%1").arg(c);
        cat.savePath = QStringLiteral("/tmp/qbt-bench/downloads/cat-%1").arg(c);
        if (c == 0 || c == 3)
            cat.downloadPath = std::nullopt;
        else if (c == 1)
            cat.downloadPath = std::variant<bool, QString>(false);
        else
            cat.downloadPath = std::variant<bool, QString>(QStringLiteral("/tmp/qbt-bench/temp/cat-%1").arg(c));
        cat.ratioLimit = (c == 2) ? 1.5 : -2.0;
        cat.seedingTimeLimit = (c == 2) ? 1440 : -2;
        cat.inactiveSeedingTimeLimit = -2;
        cat.shareLimitAction = (c == 2) ? 1 : 0;
        cat.shareLimitsMode = (c == 2) ? 1 : 0;
        d.categories.push_back(std::move(cat));
    }

    for (int t = 0; t < 10; ++t)
        d.tags.append(QStringLiteral("tag-%1").arg(t));

    std::array<QStringList, 5> trackerTorrents;
    d.torrents.reserve(static_cast<std::size_t>(numTorrents));

    for (int i = 0; i < numTorrents; ++i)
    {
        AppTorrentData tor;
        tor.hash = makeDeterministicHash40(i);
        tor.infohash_v1 = tor.hash;
        tor.infohash_v2 = QString();
        tor.name = QStringLiteral("bench-tor-%1.bin").arg(i, 4, 10, QLatin1Char('0'));
        const int trIdx = i % 5;
        const QString trackerUrl = QStringLiteral("http://127.0.0.1:1/announce/%1").arg(trIdx);
        tor.tracker = trackerUrl;
        trackerTorrents[static_cast<std::size_t>(trIdx)].append(tor.hash);

        tor.magnet_uri = QStringLiteral("magnet:?xt=urn:btih:%1&dn=%2&tr=http%3A%2F%2F127.0.0.1%3A1%2Fannounce%2F%3")
                             .arg(tor.hash, tor.name)
                             .arg(trIdx);
        tor.category = QStringLiteral("cat-%1").arg(i % 5);
        tor.tags = QStringList{QStringLiteral("tag-%1").arg(i % 10)};
        tor.save_path = QStringLiteral("/tmp/qbt-bench/downloads/cat-%1").arg(i % 5);
        tor.download_path = QString();
        tor.content_path = QStringLiteral("/tmp/qbt-bench/downloads/cat-%1/%2").arg(i % 5).arg(tor.name);
        tor.root_path = QString();
        tor.created_by = QStringLiteral("qbt-bench-synthetic");
        tor.comment = (i % 7 == 0) ? QStringLiteral("Synthetic torrent %1").arg(i) : QString();
        tor.error = QString();

        tor.added_on = 1700000000LL + i * 3;
        tor.size = 10485760LL + static_cast<std::int64_t>(i % 64) * 262144LL;
        tor.total_size = tor.size;
        tor.pieces_num = tor.size / tor.piece_size;
        tor.pieces_have = (i % 4 == 0) ? tor.pieces_num : (tor.pieces_num / 2);
        tor.completed = tor.pieces_have * tor.piece_size;
        tor.downloaded = tor.completed;
        tor.amount_left = tor.size - tor.completed;
        tor.progress = static_cast<double>(tor.completed) / static_cast<double>(tor.size);
        tor.uploaded = tor.completed / 2;
        tor.ratio = (tor.downloaded > 0) ? static_cast<double>(tor.uploaded) / static_cast<double>(tor.downloaded) : 0.0;
        tor.priority = (i % 4 == 0) ? 0 : (i + 1);
        tor.state = (i % 4 == 0) ? 3 : 11;  // stoppedUP or stoppedDL
        tor.num_complete = 10 + (i % 20);
        tor.num_incomplete = 2 + (i % 5);
        tor.last_activity = tor.added_on + 60;
        tor.time_active = 60 + (i % 300);

        // Exercise metadata-less magnet (private: null) on the last torrent when N >= 50
        if (numTorrents >= 50 && i == numTorrents - 1)
        {
            tor.has_metadata = false;
            tor.is_private = false;
            tor.size = 0;
            tor.total_size = 0;
            tor.pieces_num = 0;
            tor.pieces_have = 0;
            tor.completed = 0;
            tor.amount_left = 0;
            tor.progress = 0.0;
        }
        else
        {
            tor.has_metadata = true;
            tor.is_private = true;
        }

        d.torrents.push_back(std::move(tor));
    }

    for (int t = 0; t < 5; ++t)
    {
        if (!trackerTorrents[static_cast<std::size_t>(t)].isEmpty())
        {
            d.trackers.emplace_back(
                QStringLiteral("http://127.0.0.1:1/announce/%1").arg(t),
                std::move(trackerTorrents[static_cast<std::size_t>(t)]));
        }
    }

    return d;
}

inline int sparseDirtyCount(const int numTorrents) noexcept
{
    return std::max(1, numTorrents / 50);
}

inline void applySparseDeltaToSource(AppSyncData &d, const int step)
{
    const int dirtyCount = sparseDirtyCount(static_cast<int>(d.torrents.size()));
    for (int i = 0; i < dirtyCount; ++i)
    {
        auto &t = d.torrents[static_cast<std::size_t>(i)];
        t.dlspeed = 51200 + ((step + i) % 100) * 1024;
        t.downloaded += 131072;
        t.downloaded_session += 131072;
        if (t.amount_left > 131072)
            t.amount_left -= 131072;
        t.eta = 120 + (step % 300);
        t.progress = (t.size > 0)
            ? std::min(1.0, static_cast<double>(t.downloaded) / static_cast<double>(t.size))
            : 0.0;
        t.name = QStringLiteral("bench-tor-%1-s%2.bin").arg(i, 4, 10, QLatin1Char('0')).arg(step);
    }
    d.serverState.dl_info_speed = 51200LL * dirtyCount + step * 1024LL;
    d.serverState.dl_info_data += 131072LL * dirtyCount;
    if (!d.categories.empty())
        d.categories[0].ratioLimit = 1.25 + (step % 5) * 0.25;
}

}  // namespace qbt::bench
