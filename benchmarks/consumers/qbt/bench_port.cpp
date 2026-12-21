// In-process benchmark & allocation-audit driver for reflect-cpp port variants
// (C6 handwritten, C7 public wide-writer + members.hpp, and future C8+ iterations).
//
// Links directly against each variant's ACTUAL compiled production codec .o files:
//   - preferences_write_codec.cpp.o  (adapter::serializePreferencesJson)
//   - preferences_patch_codec.cpp.o  (adapter::parseLegacyPreferencesPatch)
//   - sync_codec.cpp.o               (adapter::serializeMainDataJson, fullToPatch, diffToPatch, isPatchEmpty)
// plus that variant's libreflectcpp.a and Qt6Core.

#include "bench_common.h"
#include "bench_fixtures.h"

#include <algorithm>
#include <cstdlib>
#include <filesystem>
#include <map>
#include <optional>
#include <sstream>
#include <string>
#include <string_view>
#include <utility>
#include <variant>
#include <vector>

#include <QByteArray>
#include <QString>
#include <QVariantHash>

#include "preferences_codec.h"
#include "qt_codec_adapter.h"
#include "sync_codec.h"

#ifndef QBT_BENCH_VARIANT_NAME
#define QBT_BENCH_VARIANT_NAME "port"
#endif

using namespace Qt::Literals::StringLiterals;
using namespace qbt::bench;
namespace dto = qbt::api::dto;
namespace adapter = qbt::api::adapter;

namespace {

// ---------------------------------------------------------------------------
// Enum conversions matching production appcontroller.cpp / serialize_torrent.cpp
// ---------------------------------------------------------------------------

dto::TorrentContentLayout toTorrentContentLayout(const QString &s)
{
    if (s == u"Subfolder"_s) return dto::TorrentContentLayout::Subfolder;
    if (s == u"NoSubfolder"_s) return dto::TorrentContentLayout::NoSubfolder;
    return dto::TorrentContentLayout::Original;
}
std::string_view enumToSv(const dto::TorrentContentLayout v) noexcept
{
    switch (v)
    {
    case dto::TorrentContentLayout::Subfolder: return "Subfolder";
    case dto::TorrentContentLayout::NoSubfolder: return "NoSubfolder";
    default: return "Original";
    }
}

dto::TorrentStopCondition toTorrentStopCondition(const QString &s)
{
    if (s == u"MetadataReceived"_s) return dto::TorrentStopCondition::MetadataReceived;
    if (s == u"FilesChecked"_s) return dto::TorrentStopCondition::FilesChecked;
    return dto::TorrentStopCondition::None;
}
std::string_view enumToSv(const dto::TorrentStopCondition v) noexcept
{
    switch (v)
    {
    case dto::TorrentStopCondition::MetadataReceived: return "MetadataReceived";
    case dto::TorrentStopCondition::FilesChecked: return "FilesChecked";
    default: return "None";
    }
}

dto::SMTPEncryptionType toSMTPEncryptionType(const QString &s)
{
    if (s == u"None"_s) return dto::SMTPEncryptionType::None;
    if (s == u"STARTTLS"_s) return dto::SMTPEncryptionType::STARTTLS;
    return dto::SMTPEncryptionType::SMTPS;
}
std::string_view enumToSv(const dto::SMTPEncryptionType v) noexcept
{
    switch (v)
    {
    case dto::SMTPEncryptionType::None: return "None";
    case dto::SMTPEncryptionType::STARTTLS: return "STARTTLS";
    default: return "SMTPS";
    }
}

dto::ProxyType toProxyType(const QString &s)
{
    if (s == u"HTTP"_s) return dto::ProxyType::HTTP;
    if (s == u"SOCKS5"_s) return dto::ProxyType::SOCKS5;
    if (s == u"SOCKS4"_s) return dto::ProxyType::SOCKS4;
    return dto::ProxyType::None;
}
std::string_view enumToSv(const dto::ProxyType v) noexcept
{
    switch (v)
    {
    case dto::ProxyType::HTTP: return "HTTP";
    case dto::ProxyType::SOCKS5: return "SOCKS5";
    case dto::ProxyType::SOCKS4: return "SOCKS4";
    default: return "None";
    }
}

dto::GlobalShareLimitsMode toGlobalShareLimitsMode(const QString &s)
{
    if (s == u"MatchAll"_s) return dto::GlobalShareLimitsMode::MatchAll;
    return dto::GlobalShareLimitsMode::MatchAny;
}
std::string_view enumToSv(const dto::GlobalShareLimitsMode v) noexcept
{
    switch (v)
    {
    case dto::GlobalShareLimitsMode::MatchAll: return "MatchAll";
    default: return "MatchAny";
    }
}

dto::ResumeDataStorageType toResumeDataStorageType(const QString &s)
{
    if (s == u"SQLite"_s) return dto::ResumeDataStorageType::SQLite;
    return dto::ResumeDataStorageType::Legacy;
}
std::string_view enumToSv(const dto::ResumeDataStorageType v) noexcept
{
    switch (v)
    {
    case dto::ResumeDataStorageType::SQLite: return "SQLite";
    default: return "Legacy";
    }
}

dto::TorrentContentRemoveOption toTorrentContentRemoveOption(const QString &s)
{
    if (s == u"Delete"_s) return dto::TorrentContentRemoveOption::Delete;
    return dto::TorrentContentRemoveOption::MoveToTrash;
}
std::string_view enumToSv(const dto::TorrentContentRemoveOption v) noexcept
{
    switch (v)
    {
    case dto::TorrentContentRemoveOption::Delete: return "Delete";
    default: return "MoveToTrash";
    }
}

dto::ShareLimitAction toShareLimitAction(const int v) noexcept
{
    switch (v)
    {
    case 1: return dto::ShareLimitAction::Stop;
    case 2: return dto::ShareLimitAction::Remove;
    case 3: return dto::ShareLimitAction::EnableSuperSeeding;
    case 4: return dto::ShareLimitAction::RemoveWithContent;
    default: return dto::ShareLimitAction::Default;
    }
}

dto::ShareLimitsMode toShareLimitsMode(const int v) noexcept
{
    switch (v)
    {
    case 1: return dto::ShareLimitsMode::MatchAny;
    case 2: return dto::ShareLimitsMode::MatchAll;
    default: return dto::ShareLimitsMode::Default;
    }
}

dto::ConnectionStatus toConnectionStatus(const int v) noexcept
{
    switch (v)
    {
    case 0: return dto::ConnectionStatus::connected;
    case 1: return dto::ConnectionStatus::firewalled;
    default: return dto::ConnectionStatus::disconnected;
    }
}

dto::TorrentState toTorrentState(const int v) noexcept
{
    switch (v)
    {
    case 0: return dto::TorrentState::error;
    case 1: return dto::TorrentState::missingFiles;
    case 2: return dto::TorrentState::uploading;
    case 3: return dto::TorrentState::stoppedUP;
    case 4: return dto::TorrentState::queuedUP;
    case 5: return dto::TorrentState::stalledUP;
    case 6: return dto::TorrentState::checkingUP;
    case 7: return dto::TorrentState::forcedUP;
    case 8: return dto::TorrentState::downloading;
    case 9: return dto::TorrentState::metaDL;
    case 10: return dto::TorrentState::forcedMetaDL;
    case 11: return dto::TorrentState::stoppedDL;
    case 12: return dto::TorrentState::queuedDL;
    case 13: return dto::TorrentState::stalledDL;
    case 14: return dto::TorrentState::checkingDL;
    case 15: return dto::TorrentState::forcedDL;
    case 16: return dto::TorrentState::checkingResumeData;
    case 17: return dto::TorrentState::moving;
    default: return dto::TorrentState::unknown;
    }
}

// ---------------------------------------------------------------------------
// Exact production DTO population from neutral AppPrefsData
// (mirrors src-port-c7/src/webui/api/appcontroller.cpp:350-639)
// ---------------------------------------------------------------------------

dto::PreferencesResponse buildPortPrefsDto(const AppPrefsData &src)
{
    dto::PreferencesResponse data;
#define QBT_BENCH_PREFS_READ_FIELDS
#define PREF_R_STR(name, val) data.name = adapter::toStd(src.name);
#define PREF_R_BOOL(name, val) data.name = src.name;
#define PREF_R_INT(name, val) data.name = src.name;
#define PREF_R_I64(name, val) data.name = src.name;
#define PREF_R_OPT_DBL(name, val) data.name = adapter::finiteOrNull(src.name);
#define PREF_R_ENUM(name, etype, val) data.name = to##etype(src.name);
#define PREF_R_SCANDIRS(name)                                                       \
    for (auto it = src.name.cbegin(); it != src.name.cend(); ++it)                  \
    {                                                                               \
        const std::string key = adapter::toStd(it.key());                           \
        if (it.value().typeId() == QMetaType::Int)                                  \
            data.name.emplace(key, dto::ScanDirTarget(it.value().toInt()));         \
        else                                                                        \
            data.name.emplace(key, dto::ScanDirTarget(adapter::toStd(it.value().toString()))); \
    }
#include "bench_prefs_schema.inc"
#undef PREF_R_STR
#undef PREF_R_BOOL
#undef PREF_R_INT
#undef PREF_R_I64
#undef PREF_R_OPT_DBL
#undef PREF_R_ENUM
#undef PREF_R_SCANDIRS
#undef QBT_BENCH_PREFS_READ_FIELDS

    // Reproduce the 4 QStringList::join(u'\n') calls performed in appcontroller.cpp
    data.excluded_file_names = adapter::toStd(src.excluded_file_names_list.join(u'\n'));
    data.banned_IPs = adapter::toStd(src.banned_IPs_list.join(u'\n'));
    data.bypass_auth_subnet_whitelist = adapter::toStd(src.auth_subnet_whitelist_list.join(u'\n'));
    data.rss_smart_episode_filters = adapter::toStd(src.rss_smart_episode_filters_list.join(u'\n'));
    return data;
}

// Exact production setPreferences decode + controller dispatch into identical SetPrefsDigest
SetPrefsDigest runPortSetPreferences(const QString &rawParam)
{
    const auto parsed = adapter::parseLegacyPreferencesPatch(rawParam);
    const dto::PreferencesPatch &p = parsed.dto;
    const QVariantHash &raw = parsed.rawOverrides;

    SetPrefsDigest out;
    out.raw_override_count = static_cast<std::uint32_t>(raw.size());

#define QBT_BENCH_PREFS_PATCH_FIELDS
#define PREF_P_STR(name, val) \
    if (p.name) out.addStr(#name, *p.name);
#define PREF_P_BOOL(name, val) \
    if (p.name) out.addBool(#name, *p.name);
#define PREF_P_INT(name, val) \
    if (p.name) out.addInt(#name, *p.name);
#define PREF_P_I64(name, val) \
    if (p.name) out.addI64(#name, *p.name);
#define PREF_P_DBL(name, val) \
    if (p.name) out.addDouble(#name, *p.name);
#define PREF_P_ENUM(name, etype, val, defval) \
    if (p.name) out.addStr(#name, enumToSv(*p.name));
#define PREF_P_INT_VAL(name, vtype, val) \
    if (const auto v = adapter::resolveLegacyInt(p.name, raw, u"" #name ""_s)) out.addInt(#name, *v);
#define PREF_P_STR_VAL(name, vtype, val)                                            \
    if (p.name)                                                                     \
        out.addStr(#name, p.name->value());                                         \
    else if (const auto it = raw.constFind(u"" #name ""_s); it != raw.cend())       \
        out.addQStr(#name, it.value().toString());
#define PREF_P_SCANDIRS(name)                                                       \
    if (p.name)                                                                     \
    {                                                                               \
        for (const auto &[k, target] : *p.name)                                     \
        {                                                                           \
            if (const auto *iv = std::get_if<int>(&target))                         \
                out.addStr("scan_dirs:" + k, "I:" + std::to_string(*iv));           \
            else                                                                    \
                out.addStr("scan_dirs:" + k, "S:" + std::get<std::string>(target)); \
        }                                                                           \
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

    return out;
}

// ---------------------------------------------------------------------------
// Exact production Sync DTO builders & MaindataState
// (mirrors src-port-c7/src/webui/api/{synccontroller,serialize/serialize_torrent}.cpp)
// ---------------------------------------------------------------------------

dto::SyncTorrentInfo buildPortTorrent(const AppTorrentData &t)
{
    dto::SyncTorrentInfo out;
    out.added_on = t.added_on;
    out.amount_left = t.amount_left;
    out.auto_tmm = t.auto_tmm;
    out.availability = adapter::finiteOrZero(t.availability);
    out.category = adapter::toStd(t.category);
    out.comment = adapter::toStd(t.comment);
    out.completed = t.completed;
    out.completion_on = t.completion_on;
    out.connections_count = t.connections_count;
    out.connections_limit = t.connections_limit;
    out.content_path = adapter::toStd(t.content_path);
    out.created_by = adapter::toStd(t.created_by);
    out.creation_date = t.creation_date;
    out.dl_limit = t.dl_limit;
    out.dlspeed = t.dlspeed;
    out.download_path = adapter::toStd(t.download_path);
    out.downloaded = t.downloaded;
    out.downloaded_session = t.downloaded_session;
    out.error = adapter::toStd(t.error);
    out.eta = t.eta;
    out.f_l_piece_prio = t.f_l_piece_prio;
    out.force_start = t.force_start;
    out.has_metadata = t.has_metadata;
    out.has_other_announce_error = t.has_other_announce_error;
    out.has_tracker_error = t.has_tracker_error;
    out.has_tracker_warning = t.has_tracker_warning;
    out.inactive_seeding_time_limit = t.inactive_seeding_time_limit;
    out.infohash_v1 = adapter::toStd(t.infohash_v1);
    out.infohash_v2 = adapter::toStd(t.infohash_v2);
    out.last_activity = t.last_activity;
    out.magnet_uri = adapter::toStd(t.magnet_uri);
    out.max_inactive_seeding_time = t.max_inactive_seeding_time;
    out.max_ratio = adapter::finiteOrNull(t.max_ratio);
    out.max_seeding_time = t.max_seeding_time;
    out.name = adapter::toStd(t.name);
    out.num_complete = t.num_complete;
    out.num_incomplete = t.num_incomplete;
    out.num_leechs = t.num_leechs;
    out.num_seeds = t.num_seeds;
    out.piece_size = t.piece_size;
    out.pieces_have = t.pieces_have;
    out.pieces_num = t.pieces_num;
    out.popularity = adapter::finiteOrZero(t.popularity);
    out.priority = t.priority;
    out.is_private = t.has_metadata ? std::optional<bool>(t.is_private) : std::nullopt;
    out.progress = adapter::finiteOrZero(t.progress);
    out.ratio = adapter::finiteOrZero(t.ratio);
    out.ratio_limit = adapter::finiteOrNull(t.ratio_limit);
    out.reannounce = t.reannounce;
    out.root_path = adapter::toStd(t.root_path);
    out.save_path = adapter::toStd(t.save_path);
    out.seeding_time = t.seeding_time;
    out.seeding_time_limit = t.seeding_time_limit;
    out.seen_complete = t.seen_complete;
    out.seq_dl = t.seq_dl;
    out.share_limit_action = toShareLimitAction(t.share_limit_action);
    out.share_limits_mode = toShareLimitsMode(t.share_limits_mode);
    out.size = t.size;
    out.state = toTorrentState(t.state);
    out.super_seeding = t.super_seeding;
    out.tags = adapter::toStd(t.tags.join(u", "_s));
    out.time_active = t.time_active;
    out.total_size = t.total_size;
    out.total_wasted = t.total_wasted;
    out.tracker = adapter::toStd(t.tracker);
    out.trackers_count = t.trackers_count;
    out.up_limit = t.up_limit;
    out.uploaded = t.uploaded;
    out.uploaded_session = t.uploaded_session;
    out.upspeed = t.upspeed;
    return out;
}

dto::CategoryInfo buildPortCategory(const AppCategoryData &c)
{
    dto::CategoryInfo out;
    out.name = adapter::toStd(c.name);
    out.savePath = adapter::toStd(c.savePath);
    if (c.downloadPath)
    {
        if (std::holds_alternative<bool>(*c.downloadPath))
            out.download_path = dto::CategoryDownloadPathValue(std::in_place, std::get<bool>(*c.downloadPath));
        else
            out.download_path = dto::CategoryDownloadPathValue(std::in_place, adapter::toStd(std::get<QString>(*c.downloadPath)));
    }
    else
    {
        out.download_path = std::nullopt;
    }
    out.ratio_limit = adapter::finiteOrNull(c.ratioLimit);
    out.seeding_time_limit = c.seedingTimeLimit;
    out.inactive_seeding_time_limit = c.inactiveSeedingTimeLimit;
    out.share_limit_action = toShareLimitAction(c.shareLimitAction);
    out.share_limits_mode = toShareLimitsMode(c.shareLimitsMode);
    return out;
}

dto::ServerState buildPortServerState(const AppServerStateData &s)
{
    dto::ServerState st;
    st.dl_info_speed = s.dl_info_speed;
    st.dl_info_data = s.dl_info_data;
    st.up_info_speed = s.up_info_speed;
    st.up_info_data = s.up_info_data;
    st.dl_rate_limit = s.dl_rate_limit;
    st.up_rate_limit = s.up_rate_limit;
    st.alltime_dl = s.alltime_dl;
    st.alltime_ul = s.alltime_ul;
    st.total_wasted_session = s.total_wasted_session;
    st.global_ratio = adapter::toStd(s.global_ratio);
    st.total_peer_connections = s.total_peer_connections;
    st.read_cache_hits = adapter::toStd(s.read_cache_hits);
    st.total_buffers_size = s.total_buffers_size;
    st.write_cache_overload = adapter::toStd(s.write_cache_overload);
    st.read_cache_overload = adapter::toStd(s.read_cache_overload);
    st.queued_io_jobs = s.queued_io_jobs;
    st.average_time_queue = s.average_time_queue;
    st.total_queued_size = s.total_queued_size;
    st.request_latency = s.request_latency;
    st.last_external_address_v4 = adapter::toStd(s.last_external_address_v4);
    st.last_external_address_v6 = adapter::toStd(s.last_external_address_v6);
    st.dht_nodes = s.dht_nodes;
    st.connection_status = toConnectionStatus(s.connection_status);
    st.queued_tracker_announces = s.queued_tracker_announces;
    st.free_space_on_disk = s.free_space_on_disk;
    st.queueing = s.queueing;
    st.refresh_interval = s.refresh_interval;
    st.session_state = s.session_state;
    st.use_alt_speed_limits = s.use_alt_speed_limits;
    return st;
}

#if defined(QBT_BENCH_SYNC_ZEROCOPY) && QBT_BENCH_SYNC_ZEROCOPY
using PortSnapshot = adapter::MainDataSnapshot;
using PortSyncBuf = adapter::MainDataSyncBuf;
#else
struct PortSnapshot {
    std::map<std::string, dto::CategoryInfo> categories;
    std::vector<std::string> tags;
    std::map<std::string, dto::SyncTorrentInfo> torrents;
    std::map<std::string, std::vector<std::string>> trackers;
    dto::ServerState serverState;
};

struct PortSyncBuf {
    std::map<std::string, dto::CategoryInfoPatch> categories;
    std::vector<std::string> removedCategories;
    std::vector<std::string> tags;
    std::vector<std::string> removedTags;
    std::map<std::string, dto::SyncTorrentInfoPatch> torrents;
    std::vector<std::string> removedTorrents;
    std::map<std::string, std::vector<std::string>> trackers;
    std::vector<std::string> removedTrackers;
    dto::ServerStatePatch serverState;
};
#endif

PortSnapshot buildPortSnapshot(const AppSyncData &src)
{
    PortSnapshot snap;
    for (const auto &t : src.torrents)
        snap.torrents.insert_or_assign(adapter::toStd(t.hash), buildPortTorrent(t));
    for (const auto &c : src.categories)
        snap.categories.insert_or_assign(adapter::toStd(c.name), buildPortCategory(c));
    snap.tags.reserve(static_cast<std::size_t>(src.tags.size()));
    for (const auto &tag : src.tags)
        snap.tags.emplace_back(adapter::toStd(tag));
    for (const auto &[trUrl, hashes] : src.trackers)
    {
        std::vector<std::string> vec;
        vec.reserve(static_cast<std::size_t>(hashes.size()));
        for (const auto &h : hashes)
            vec.emplace_back(adapter::toStd(h));
        snap.trackers.insert_or_assign(adapter::toStd(trUrl), std::move(vec));
    }
    snap.serverState = buildPortServerState(src.serverState);
    return snap;
}

dto::MainDataResponse buildFullMainDataResponse(const int id, const PortSnapshot &snapshot)
{
    dto::MainDataResponse syncData;
    syncData.rid = id;
    syncData.full_update = true;
    if (!snapshot.categories.empty())
    {
        std::map<std::string, dto::CategoryInfoPatch> cats;
        for (const auto &[k, v] : snapshot.categories)
            cats.emplace(k, adapter::fullToPatch(v));
        syncData.categories = std::move(cats);
    }
    if (!snapshot.tags.empty())
        syncData.tags = snapshot.tags;
    if (!snapshot.torrents.empty())
    {
        std::map<std::string, dto::SyncTorrentInfoPatch> tors;
        for (const auto &[k, v] : snapshot.torrents)
            tors.emplace(k, adapter::fullToPatch(v));
        syncData.torrents = std::move(tors);
    }
    if (!snapshot.trackers.empty())
        syncData.trackers = snapshot.trackers;
    syncData.server_state = adapter::fullToPatch(snapshot.serverState);
    return syncData;
}

QByteArray asQByteArray(QByteArray b) noexcept
{
    return b;
}

QByteArray asQByteArray(const std::string &s)
{
    return QByteArray(s.data(), static_cast<qsizetype>(s.size()));
}

QByteArray runPortGenerateFullSync(const int id, const PortSnapshot &snapshot)
{
#if defined(QBT_BENCH_SYNC_ZEROCOPY) && QBT_BENCH_SYNC_ZEROCOPY
    // Exact production zero-copy fullUpdate path: stream snapshot directly
    // via rfl::Reflector<BorrowRef<T>> with zero fullToPatch or map copies.
    return asQByteArray(adapter::serializeFullMainDataJson(id, snapshot));
#else
    PortSyncBuf syncBuf;
    dto::MainDataResponse syncData;
    syncData.rid = id;

    for (const auto &[k, v] : snapshot.categories)
        syncBuf.categories.emplace(k, adapter::fullToPatch(v));
    syncBuf.tags = snapshot.tags;
    for (const auto &[k, v] : snapshot.torrents)
        syncBuf.torrents.emplace(k, adapter::fullToPatch(v));
    syncBuf.trackers = snapshot.trackers;
    syncBuf.serverState = adapter::fullToPatch(snapshot.serverState);
    syncData.full_update = true;

    if (!syncBuf.categories.empty())
        syncData.categories = syncBuf.categories;
    if (!syncBuf.removedCategories.empty())
        syncData.categories_removed = syncBuf.removedCategories;
    if (!syncBuf.tags.empty())
        syncData.tags = syncBuf.tags;
    if (!syncBuf.removedTags.empty())
        syncData.tags_removed = syncBuf.removedTags;
    if (!syncBuf.torrents.empty())
        syncData.torrents = syncBuf.torrents;
    if (!syncBuf.removedTorrents.empty())
        syncData.torrents_removed = syncBuf.removedTorrents;
    if (!syncBuf.trackers.empty())
        syncData.trackers = syncBuf.trackers;
    if (!syncBuf.removedTrackers.empty())
        syncData.trackers_removed = syncBuf.removedTrackers;
    if (!adapter::isPatchEmpty(syncBuf.serverState))
        syncData.server_state = syncBuf.serverState;

    return asQByteArray(adapter::serializeMainDataJson(syncData));
#endif
}

QByteArray runPortSerializeDelta(const int id, PortSyncBuf &syncBuf)
{
#if defined(QBT_BENCH_SYNC_ZEROCOPY) && QBT_BENCH_SYNC_ZEROCOPY
    return asQByteArray(adapter::serializeDeltaMainDataJson(id, syncBuf));
#else
    dto::MainDataResponse resp;
    resp.rid = id;
    if (!syncBuf.torrents.empty())
        resp.torrents = std::move(syncBuf.torrents);
    if (!syncBuf.categories.empty())
        resp.categories = std::move(syncBuf.categories);
    if (!adapter::isPatchEmpty(syncBuf.serverState))
        resp.server_state = std::move(syncBuf.serverState);
    return asQByteArray(adapter::serializeMainDataJson(resp));
#endif
}

std::pair<std::size_t, std::uint64_t> extractBytes(const QByteArray &b) noexcept
{
    const auto sz = static_cast<std::size_t>(b.size());
    return {sz, fnv1a64(b.constData(), sz)};
}

std::pair<std::size_t, std::uint64_t> extractPatchResult(const adapter::LegacyPreferencesPatchResult &r) noexcept
{
    // Anti-DCE: inspect a few fields + rawOverrides size
    std::uint64_t h = hashMix(14695981039346656037ULL, static_cast<std::uint64_t>(r.rawOverrides.size()));
    h = hashMix(h, r.dto.dl_limit.has_value() ? static_cast<std::uint64_t>(*r.dto.dl_limit) : 0ULL);
    h = hashMix(h, r.dto.locale.has_value() ? r.dto.locale->size() : 0ULL);
    return {static_cast<std::size_t>(r.rawOverrides.size()), h};
}

std::pair<std::size_t, std::uint64_t> extractDigest(const SetPrefsDigest &d) noexcept
{
    return {static_cast<std::size_t>(d.matched_count), hashMix(d.digest, d.matched_count)};
}

}  // namespace

int main(int argc, char **argv)
{
    bool allocMode = false;
#if defined(QBT_BENCH_ALLOC_AUDIT) && QBT_BENCH_ALLOC_AUDIT
    allocMode = true;
#endif
    bool quick = false;
    std::filesystem::path dumpDir;
    std::vector<int> scales = {1, 50, 500, 5000};

    for (int i = 1; i < argc; ++i)
    {
        const std::string_view arg(argv[i]);
        if (arg == "--quick")
            quick = true;
        else if (arg == "--dump-dir" && i + 1 < argc)
            dumpDir = argv[++i];
        else if (arg == "--scales" && i + 1 < argc)
        {
            scales.clear();
            std::string s(argv[++i]);
            std::size_t pos = 0;
            while (pos < s.size())
            {
                const auto comma = s.find(',', pos);
                const auto tok = s.substr(pos, comma == std::string::npos ? std::string::npos : comma - pos);
                if (!tok.empty())
                    scales.push_back(std::stoi(tok));
                if (comma == std::string::npos)
                    break;
                pos = comma + 1;
            }
        }
    }

    const auto scaleBlocks = [quick](const int b, const int it) -> std::pair<int, int> {
        if (!quick)
            return {b, it};
        return {std::max(3, b / 3), std::max(1, it / 5)};
    };

    const std::string variantName(QBT_BENCH_VARIANT_NAME);
    std::vector<BlockStats> results;

    // -----------------------------------------------------------------------
    // 1. Preferences Read (240 fields)
    // -----------------------------------------------------------------------
    const AppPrefsData prefsData = makeSyntheticPrefsData();
    dto::PreferencesResponse prebuiltPrefsDto = buildPortPrefsDto(prefsData);

    if (!dumpDir.empty())
    {
        dto::PreferencesResponse tmp = buildPortPrefsDto(prefsData);
        const QByteArray b = asQByteArray(adapter::serializePreferencesJson(tmp));
        writeDumpFile(dumpDir, "prefs_read.json", std::string_view(b.constData(), static_cast<std::size_t>(b.size())));
    }

    {
        const auto [b, it] = scaleBlocks(15, 50);
        results.push_back(runWorkload(
            "prefs_read_prebuilt_tojson", "prefs_read_layer_a", 240, 20, b, it, allocMode,
            "Counted: production adapter::serializePreferencesJson(prebuiltDto) -> QByteArray (includes internal write buffer + QByteArray return copy).",
            [&]() { return asQByteArray(adapter::serializePreferencesJson(prebuiltPrefsDto)); },
            extractBytes));

        results.push_back(runWorkload(
            "prefs_read_construct_and_serialize", "prefs_read_layer_b", 240, 20, b, it, allocMode,
            "Counted: AppPrefsData -> dto::PreferencesResponse (toStd/finiteOrNull/enums/scan_dirs) + production serializePreferencesJson -> QByteArray.",
            [&]() {
                dto::PreferencesResponse dto = buildPortPrefsDto(prefsData);
                return asQByteArray(adapter::serializePreferencesJson(dto));
            },
            extractBytes));
    }

    // -----------------------------------------------------------------------
    // 2. Preferences Update Decode / Validation + Compatibility (setPreferences)
    // -----------------------------------------------------------------------
    const SetPrefsPayloads setPayloads = makeSetPrefsPayloads();
    if (!dumpDir.empty())
    {
        const auto dumpDigest = [&](const std::string &fname, const SetPrefsDigest &d) {
            std::ostringstream oss;
            oss << "{\"matched_count\":" << d.matched_count
                << ",\"raw_override_count\":" << d.raw_override_count
                << ",\"digest_hex\":\"" << std::hex << d.digest << std::dec << "\"}\n";
            writeDumpFile(dumpDir, fname, oss.str());
        };
        dumpDigest("set_prefs_sparse_8.digest.json", runPortSetPreferences(setPayloads.sparse_8));
        dumpDigest("set_prefs_full_241.digest.json", runPortSetPreferences(setPayloads.full_241));
        dumpDigest("set_prefs_legacy_compat.digest.json", runPortSetPreferences(setPayloads.legacy_compat));
    }

    {
        const auto [b8, it8] = scaleBlocks(15, 50);
        const auto [b241, it241] = scaleBlocks(15, 20);

        const std::size_t sparse8Bytes = static_cast<std::size_t>(setPayloads.sparse_8.toUtf8().size());
        const std::size_t full241Bytes = static_cast<std::size_t>(setPayloads.full_241.toUtf8().size());
        const std::size_t legacyBytes = static_cast<std::size_t>(setPayloads.legacy_compat.toUtf8().size());

        results.push_back(runWorkload(
            "set_prefs_sparse_8_codec_only", "prefs_write_parse", 8, 20, b8, it8, allocMode,
            "Counted: production adapter::parseLegacyPreferencesPatch(sparse_8) (includes QJsonDocument->QVariantHash + 241 reflected decodeLegacyField).",
            [&]() { return adapter::parseLegacyPreferencesPatch(setPayloads.sparse_8); },
            [sparse8Bytes](const adapter::LegacyPreferencesPatchResult &r) {
                auto [_, h] = extractPatchResult(r);
                return std::pair<std::size_t, std::uint64_t>{sparse8Bytes, h};
            }));

        results.push_back(runWorkload(
            "set_prefs_sparse_8_e2e", "prefs_write_e2e", 8, 20, b8, it8, allocMode,
            "Counted: production parseLegacyPreferencesPatch + 241 controller checks/resolveLegacyInt (8 keys present).",
            [&]() { return runPortSetPreferences(setPayloads.sparse_8); },
            [sparse8Bytes](const SetPrefsDigest &d) {
                auto [_, h] = extractDigest(d);
                return std::pair<std::size_t, std::uint64_t>{sparse8Bytes, h};
            }));

        results.push_back(runWorkload(
            "set_prefs_full_241_codec_only", "prefs_write_parse", 241, 10, b241, it241, allocMode,
            "Counted: production adapter::parseLegacyPreferencesPatch(full_241) (all 241 keys incl. 20 Validators + 7 enums + scan_dirs).",
            [&]() { return adapter::parseLegacyPreferencesPatch(setPayloads.full_241); },
            [full241Bytes](const adapter::LegacyPreferencesPatchResult &r) {
                auto [_, h] = extractPatchResult(r);
                return std::pair<std::size_t, std::uint64_t>{full241Bytes, h};
            }));

        results.push_back(runWorkload(
            "set_prefs_full_241_e2e", "prefs_write_e2e", 241, 10, b241, it241, allocMode,
            "Counted: production parseLegacyPreferencesPatch + 241 controller checks (all 241 keys present).",
            [&]() { return runPortSetPreferences(setPayloads.full_241); },
            [full241Bytes](const SetPrefsDigest &d) {
                auto [_, h] = extractDigest(d);
                return std::pair<std::size_t, std::uint64_t>{full241Bytes, h};
            }));

        results.push_back(runWorkload(
            "set_prefs_legacy_compat_codec_only", "prefs_write_parse", 15, 20, b8, it8, allocMode,
            "Counted: production parseLegacyPreferencesPatch(legacy_compat) (4 rawOverrides + enum fallbacks + coercions).",
            [&]() { return adapter::parseLegacyPreferencesPatch(setPayloads.legacy_compat); },
            [legacyBytes](const adapter::LegacyPreferencesPatchResult &r) {
                auto [_, h] = extractPatchResult(r);
                return std::pair<std::size_t, std::uint64_t>{legacyBytes, h};
            }));

        results.push_back(runWorkload(
            "set_prefs_legacy_compat_e2e", "prefs_write_e2e", 15, 20, b8, it8, allocMode,
            "Counted: production parseLegacyPreferencesPatch + controller resolveLegacyInt/rawOverrides fallback.",
            [&]() { return runPortSetPreferences(setPayloads.legacy_compat); },
            [legacyBytes](const SetPrefsDigest &d) {
                auto [_, h] = extractDigest(d);
                return std::pair<std::size_t, std::uint64_t>{legacyBytes, h};
            }));
    }

    // -----------------------------------------------------------------------
    // 3. Sync MainData across scales N in {1, 50, 500, 5000}
    // -----------------------------------------------------------------------
    for (const int N : scales)
    {
        const AppSyncData syncSrc = makeSyntheticSyncData(N);
        const PortSnapshot snapshot = buildPortSnapshot(syncSrc);
        const dto::MainDataResponse prebuiltResp = buildFullMainDataResponse(1, snapshot);

        AppSyncData mutatedSrc = syncSrc;
        applySparseDeltaToSource(mutatedSrc, 1);
        const int dirtyCount = sparseDirtyCount(N);

        if (!dumpDir.empty())
        {
            const QByteArray fullJson = runPortGenerateFullSync(1, snapshot);
            writeDumpFile(
                dumpDir,
                "sync_full_" + std::to_string(N) + ".json",
                std::string_view(fullJson.constData(), static_cast<std::size_t>(fullJson.size())));

            // Idle delta dump
            {
                const dto::ServerState currS = buildPortServerState(syncSrc.serverState);
                bool changed = false;
                const dto::ServerStatePatch emptyS{};
                dto::ServerStatePatch diffS = adapter::diffToPatch(snapshot.serverState, currS, emptyS, changed);
                dto::MainDataResponse resp;
                resp.rid = 2;
                if (changed && !adapter::isPatchEmpty(diffS))
                    resp.server_state = std::move(diffS);
                const QByteArray idleJson = asQByteArray(adapter::serializeMainDataJson(resp));
                writeDumpFile(
                    dumpDir,
                    "sync_idle_" + std::to_string(N) + ".json",
                    std::string_view(idleJson.constData(), static_cast<std::size_t>(idleJson.size())));
            }

            // Sparse delta dump
            {
                dto::MainDataResponse resp;
                resp.rid = 3;
                std::map<std::string, dto::SyncTorrentInfoPatch> diffTorrents;
                const dto::SyncTorrentInfoPatch emptyT{};
                for (int i = 0; i < dirtyCount; ++i)
                {
                    const auto &t = mutatedSrc.torrents[static_cast<std::size_t>(i)];
                    const std::string key = adapter::toStd(t.hash);
                    const dto::SyncTorrentInfo currT = buildPortTorrent(t);
                    bool changed = false;
                    dto::SyncTorrentInfoPatch patch = adapter::diffToPatch(snapshot.torrents.at(key), currT, emptyT, changed);
                    if (changed)
                        diffTorrents.emplace(key, std::move(patch));
                }
                if (!diffTorrents.empty())
                    resp.torrents = std::move(diffTorrents);
                if (!mutatedSrc.categories.empty())
                {
                    const auto &c = mutatedSrc.categories[0];
                    const std::string key = adapter::toStd(c.name);
                    const dto::CategoryInfo currC = buildPortCategory(c);
                    bool changed = false;
                    const dto::CategoryInfoPatch emptyC{};
                    dto::CategoryInfoPatch patch = adapter::diffToPatch(snapshot.categories.at(key), currC, emptyC, changed);
                    if (changed)
                    {
                        std::map<std::string, dto::CategoryInfoPatch> cats;
                        cats.emplace(key, std::move(patch));
                        resp.categories = std::move(cats);
                    }
                }
                {
                    const dto::ServerState currS = buildPortServerState(mutatedSrc.serverState);
                    bool changed = false;
                    const dto::ServerStatePatch emptyS{};
                    dto::ServerStatePatch patch = adapter::diffToPatch(snapshot.serverState, currS, emptyS, changed);
                    if (changed && !adapter::isPatchEmpty(patch))
                        resp.server_state = std::move(patch);
                }
                const QByteArray sparseJson = asQByteArray(adapter::serializeMainDataJson(resp));
                writeDumpFile(
                    dumpDir,
                    "sync_sparse_" + std::to_string(N) + ".json",
                    std::string_view(sparseJson.constData(), static_cast<std::size_t>(sparseJson.size())));
            }
        }

        int warmup = 10, blocks = 15, iters = 15;
        int dWarm = 10, dBlocks = 15, dIters = 30;
        if (N == 1)
        {
            warmup = 20; blocks = 15; iters = 100;
            dWarm = 20; dBlocks = 15; dIters = 100;
        }
        else if (N == 50)
        {
            warmup = 10; blocks = 15; iters = 15;
            dWarm = 10; dBlocks = 15; dIters = 30;
        }
        else if (N == 500)
        {
            warmup = 3; blocks = 11; iters = 2;
            dWarm = 5; dBlocks = 11; dIters = 10;
        }
        else if (N >= 5000)
        {
            warmup = 2; blocks = 7; iters = 1;
            dWarm = 3; dBlocks = 9; dIters = 2;
        }
        const auto [bFull, itFull] = scaleBlocks(blocks, iters);
        const auto [bIdle, itIdle] = scaleBlocks(15, 200);
        const auto [bDelta, itDelta] = scaleBlocks(dBlocks, dIters);
        const std::string ns = std::to_string(N);

        // (a) Prebuilt MainDataResponse -> compact JSON ONLY (production serializeMainDataJson)
        results.push_back(runWorkload(
            "sync_full_prebuilt_tojson_" + ns, "sync_full_layer_a_tojson", N, warmup, bFull, itFull, allocMode,
            "Counted: production adapter::serializeMainDataJson(prebuiltMainDataResponse) -> QByteArray (rfl::json::write + QByteArray copy).",
            [&]() { return asQByteArray(adapter::serializeMainDataJson(prebuiltResp)); },
            extractBytes));

        // (b1) Full sync E2E from existing Snapshot (exact production generateMaindataSyncData(id, true))
        results.push_back(runWorkload(
            "sync_full_e2e_" + ns, "sync_full_layer_b_snapshot_e2e", N, warmup, bFull, itFull, allocMode,
            "Counted: production C6/C7 generateMaindataSyncData(fullUpdate=true): snapshot -> syncBuf (fullToPatch) -> syncData copy -> serializeMainDataJson.",
            [&]() { return runPortGenerateFullSync(1, snapshot); },
            extractBytes));

        // (b2) Full cold construction from Qt app data + generateMaindataSyncData(true) + serialize
        results.push_back(runWorkload(
            "sync_full_construct_and_serialize_" + ns, "sync_full_layer_b_cold_e2e", N, std::max(1, warmup / 2), bFull, itFull, allocMode,
            "Counted: AppSyncData -> PortSnapshot (serializeSyncTorrent + toStd) + generateMaindataSyncData(fullUpdate=true) + serializeMainDataJson.",
            [&]() {
                const PortSnapshot coldSnap = buildPortSnapshot(syncSrc);
                return runPortGenerateFullSync(1, coldSnap);
            },
            extractBytes));

        // (b3) Idle delta (serverState rebuilt & diffed -> unchanged -> {"rid":2})
        results.push_back(runWorkload(
            "sync_idle_delta_" + ns, "sync_idle_layer_b", N, 20, bIdle, itIdle, allocMode,
            "Counted: production idle poll (build ServerState + adapter::diffToPatch -> unchanged + serialize delta).",
            [&]() {
                const dto::ServerState currS = buildPortServerState(syncSrc.serverState);
                bool changed = false;
                const dto::ServerStatePatch emptyS{};
                PortSyncBuf buf;
                dto::ServerStatePatch diffS = adapter::diffToPatch(snapshot.serverState, currS, emptyS, changed);
                if (changed)
                    buf.serverState = std::move(diffS);
                return runPortSerializeDelta(2, buf);
            },
            extractBytes));

        // (b4) Sparse delta (2% min 1 dirty torrents + 1 category + 1 server_state)
        results.push_back(runWorkload(
            "sync_sparse_delta_" + ns, "sync_sparse_layer_b", N, dWarm, bDelta, itDelta, allocMode,
            "Counted: production sparse delta (rebuild " + std::to_string(dirtyCount)
                + " dirty SyncTorrentInfo + adapter::diffToPatch + serialize delta).",
            [&]() {
                PortSyncBuf buf;
                const dto::SyncTorrentInfoPatch emptyT{};
                for (int i = 0; i < dirtyCount; ++i)
                {
                    const auto &t = mutatedSrc.torrents[static_cast<std::size_t>(i)];
                    const std::string key = adapter::toStd(t.hash);
                    const dto::SyncTorrentInfo currT = buildPortTorrent(t);
                    bool changed = false;
                    dto::SyncTorrentInfoPatch patch = adapter::diffToPatch(snapshot.torrents.at(key), currT, emptyT, changed);
                    if (changed)
                        buf.torrents.emplace(key, std::move(patch));
                }
                if (!mutatedSrc.categories.empty())
                {
                    const auto &c = mutatedSrc.categories[0];
                    const std::string key = adapter::toStd(c.name);
                    const dto::CategoryInfo currC = buildPortCategory(c);
                    bool changed = false;
                    const dto::CategoryInfoPatch emptyC{};
                    dto::CategoryInfoPatch patch = adapter::diffToPatch(snapshot.categories.at(key), currC, emptyC, changed);
                    if (changed)
                        buf.categories.emplace(key, std::move(patch));
                }
                {
                    const dto::ServerState currS = buildPortServerState(mutatedSrc.serverState);
                    bool changed = false;
                    const dto::ServerStatePatch emptyS{};
                    dto::ServerStatePatch patch = adapter::diffToPatch(snapshot.serverState, currS, emptyS, changed);
                    if (changed)
                        buf.serverState = std::move(patch);
                }
                return runPortSerializeDelta(3, buf);
            },
            extractBytes));
    }

    printReportJson(variantName, allocMode, results);
    return 0;
}
