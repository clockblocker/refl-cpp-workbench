// SPDX-License-Identifier: GPL-2.0-or-later
// Adapted for synthetic benchmarks from qBittorrent 06b83d49, 2026-12-21.
// Copyright (C) 2006-2012 Christophe Dumez and Ishan Arora
// Copyright (C) 2018-2026 Vladimir Golovnev
// Copyright (C) 2024 Jonathan Ketchker
// See COPYING.GPLv2. Distributed without warranty.

// In-process benchmark & allocation-audit driver for FROZEN ORIGINAL Qt paths
// (matches src-orig/src/webui/api/{appcontroller,synccontroller,serialize/serialize_torrent}.cpp
// and src-orig/src/webui/webapplication.cpp:447 QJsonDocument::toJson(Compact)).
//
// Zero reflect-cpp headers or libraries linked.

#include "bench_common.h"
#include "bench_fixtures.h"

#include <algorithm>
#include <array>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <optional>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include <QByteArray>
#include <QHash>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QString>
#include <QStringList>
#include <QVariant>
#include <QVariantHash>
#include <QVariantList>
#include <QVariantMap>

using namespace Qt::Literals::StringLiterals;
using namespace qbt::bench;

namespace {

// ---------------------------------------------------------------------------
// Exact production Qt helpers from src-orig/src/webui/api/synccontroller.cpp
// & serialize/serialize_torrent.cpp
// ---------------------------------------------------------------------------

const QString KEY_RESPONSE_ID = u"rid"_s;
const QString KEY_FULL_UPDATE = u"full_update"_s;
const QString KEY_CATEGORIES = u"categories"_s;
const QString KEY_CATEGORIES_REMOVED = u"categories_removed"_s;
const QString KEY_TAGS = u"tags"_s;
const QString KEY_TAGS_REMOVED = u"tags_removed"_s;
const QString KEY_TORRENTS = u"torrents"_s;
const QString KEY_TORRENTS_REMOVED = u"torrents_removed"_s;
const QString KEY_TRACKERS = u"trackers"_s;
const QString KEY_TRACKERS_REMOVED = u"trackers_removed"_s;
const QString KEY_SERVER_STATE = u"server_state"_s;

// Exact production processMap (flat scalar/nested QVariantMap diff from src-orig synccontroller.cpp:210-273)
QVariantMap origProcessMap(const QVariantMap &prevData, const QVariantMap &data, const QVariantMap &initialSyncData)
{
    QVariantMap syncData;
    for (auto i = data.cbegin(); i != data.cend(); ++i)
    {
        const QString &key = i.key();
        const QVariant &value = i.value();

        switch (value.typeId())
        {
        case QMetaType::QVariantMap:
        {
            const QVariantMap map = origProcessMap(prevData[key].toMap(), value.toMap(), initialSyncData[key].toMap());
            if (!map.isEmpty())
                syncData[key] = map;
            break;
        }
        case QMetaType::QString:
        case QMetaType::LongLong:
        case QMetaType::Float:
        case QMetaType::Int:
        case QMetaType::Bool:
        case QMetaType::Double:
        case QMetaType::ULongLong:
        case QMetaType::UInt:
        case QMetaType::QDateTime:
        case QMetaType::Nullptr:
        case QMetaType::UnknownType:
            if (prevData[key] != value)
            {
                syncData[key] = value;
            }
            else
            {
                const auto it = initialSyncData.find(key);
                if (it != initialSyncData.cend())
                    syncData[key] = *it;
            }
            break;
        default:
            if (prevData[key] != value)
                syncData[key] = value;
            break;
        }
    }
    return syncData;
}

struct OrigMaindataSyncBuf {
    QHash<QString, QVariantMap> categories;
    QStringList removedCategories;
    QVariantList tags;
    QStringList removedTags;
    QHash<QString, QVariantMap> torrents;
    QStringList removedTorrents;
    QHash<QString, QStringList> trackers;
    QStringList removedTrackers;
    QVariantMap serverState;
};

QString origShareLimitActionStr(const int v)
{
    switch (v)
    {
    case 1: return u"Stop"_s;
    case 2: return u"Remove"_s;
    case 3: return u"EnableSuperSeeding"_s;
    case 4: return u"RemoveWithContent"_s;
    default: return u"Default"_s;
    }
}

QString origShareLimitsModeStr(const int v)
{
    switch (v)
    {
    case 1: return u"MatchAny"_s;
    case 2: return u"MatchAll"_s;
    default: return u"Default"_s;
    }
}

QString origConnectionStatusStr(const int v)
{
    switch (v)
    {
    case 0: return u"connected"_s;
    case 1: return u"firewalled"_s;
    default: return u"disconnected"_s;
    }
}

QString origTorrentStateStr(const int v)
{
    switch (v)
    {
    case 0: return u"error"_s;
    case 1: return u"missingFiles"_s;
    case 2: return u"uploading"_s;
    case 3: return u"stoppedUP"_s;
    case 4: return u"queuedUP"_s;
    case 5: return u"stalledUP"_s;
    case 6: return u"checkingUP"_s;
    case 7: return u"forcedUP"_s;
    case 8: return u"downloading"_s;
    case 9: return u"metaDL"_s;
    case 10: return u"forcedMetaDL"_s;
    case 11: return u"stoppedDL"_s;
    case 12: return u"queuedDL"_s;
    case 13: return u"stalledDL"_s;
    case 14: return u"checkingDL"_s;
    case 15: return u"forcedDL"_s;
    case 16: return u"checkingResumeData"_s;
    case 17: return u"moving"_s;
    default: return u"unknown"_s;
    }
}

// Exact production src-orig appcontroller.cpp:152-541 QJsonObject construction
QJsonObject buildOrigPrefsObject(const AppPrefsData &src)
{
    QJsonObject data;
#define QBT_BENCH_PREFS_READ_FIELDS
#define PREF_R_STR(name, val) data[u"" #name ""_s] = src.name;
#define PREF_R_BOOL(name, val) data[u"" #name ""_s] = src.name;
#define PREF_R_INT(name, val) data[u"" #name ""_s] = src.name;
#define PREF_R_I64(name, val) data[u"" #name ""_s] = static_cast<qint64>(src.name);
#define PREF_R_OPT_DBL(name, val) data[u"" #name ""_s] = src.name;
#define PREF_R_ENUM(name, etype, val) data[u"" #name ""_s] = src.name;
#define PREF_R_SCANDIRS(name)                                                       \
    {                                                                               \
        QJsonObject nativeDirs;                                                     \
        for (auto it = src.name.cbegin(); it != src.name.cend(); ++it)              \
        {                                                                           \
            if (it.value().typeId() == QMetaType::Int)                              \
                nativeDirs.insert(it.key(), it.value().toInt());                    \
            else                                                                    \
                nativeDirs.insert(it.key(), it.value().toString());                 \
        }                                                                           \
        data[u"" #name ""_s] = nativeDirs;                                          \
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
    data[u"excluded_file_names"_s] = src.excluded_file_names_list.join(u'\n');
    data[u"banned_IPs"_s] = src.banned_IPs_list.join(u'\n');
    data[u"bypass_auth_subnet_whitelist"_s] = src.auth_subnet_whitelist_list.join(u'\n');
    data[u"rss_smart_episode_filters"_s] = src.rss_smart_episode_filters_list.join(u'\n');
    return data;
}

// Match Utils::String::toEnum fallback behavior in orig setPreferencesAction
QString origMatchEnum(const QString &in, const std::string_view etype, const QString &defVal)
{
    if (etype == "TorrentContentLayout")
    {
        if (in == u"Original"_s || in == u"Subfolder"_s || in == u"NoSubfolder"_s)
            return in;
    }
    else if (etype == "TorrentStopCondition")
    {
        if (in == u"None"_s || in == u"MetadataReceived"_s || in == u"FilesChecked"_s)
            return in;
    }
    else if (etype == "SMTPEncryptionType")
    {
        if (in == u"None"_s || in == u"STARTTLS"_s || in == u"SMTPS"_s)
            return in;
    }
    else if (etype == "ProxyType")
    {
        if (in == u"None"_s || in == u"HTTP"_s || in == u"SOCKS5"_s || in == u"SOCKS4"_s)
            return in;
    }
    else if (etype == "GlobalShareLimitsMode")
    {
        if (in == u"MatchAny"_s || in == u"MatchAll"_s)
            return in;
    }
    else if (etype == "ResumeDataStorageType")
    {
        if (in == u"Legacy"_s || in == u"SQLite"_s)
            return in;
    }
    else if (etype == "TorrentContentRemoveOption")
    {
        if (in == u"Delete"_s || in == u"MoveToTrash"_s)
            return in;
    }
    return defVal;
}

// Exact production src-orig appcontroller.cpp:550-1390 setPreferences decode + 241 hasKey probes
SetPrefsDigest runOrigSetPreferences(const QString &rawParam)
{
    const QVariantHash m = QJsonDocument::fromJson(rawParam.toUtf8()).toVariant().toHash();
    SetPrefsDigest out;
    if (m.isEmpty())
        return out;

    QVariantHash::ConstIterator it;
    const auto hasKey = [&it, &m](const QString &key) -> bool
    {
        it = m.constFind(key);
        return (it != m.constEnd());
    };

#define QBT_BENCH_PREFS_PATCH_FIELDS
#define PREF_P_STR(name, val) \
    if (hasKey(u"" #name ""_s)) out.addQStr(#name, it.value().toString());
#define PREF_P_BOOL(name, val) \
    if (hasKey(u"" #name ""_s)) out.addBool(#name, it.value().toBool());
#define PREF_P_INT(name, val) \
    if (hasKey(u"" #name ""_s)) out.addInt(#name, it.value().toInt());
#define PREF_P_I64(name, val) \
    if (hasKey(u"" #name ""_s)) out.addI64(#name, static_cast<std::int64_t>(it.value().toLongLong()));
#define PREF_P_DBL(name, val) \
    if (hasKey(u"" #name ""_s)) out.addDouble(#name, static_cast<double>(it.value().toReal()));
#define PREF_P_ENUM(name, etype, val, defval) \
    if (hasKey(u"" #name ""_s)) out.addQStr(#name, origMatchEnum(it.value().toString(), #etype, u"" #defval ""_s));
#define PREF_P_INT_VAL(name, vtype, val) \
    if (hasKey(u"" #name ""_s)) out.addInt(#name, it.value().toInt());
#define PREF_P_STR_VAL(name, vtype, val) \
    if (hasKey(u"" #name ""_s)) out.addQStr(#name, it.value().toString());
#define PREF_P_SCANDIRS(name)                                                       \
    if (hasKey(u"" #name ""_s))                                                     \
    {                                                                               \
        const QVariantHash sd = it.value().toHash();                                \
        std::vector<std::pair<std::string, std::string>> entries;                   \
        entries.reserve(static_cast<std::size_t>(sd.size()));                       \
        for (auto jt = sd.cbegin(); jt != sd.cend(); ++jt)                          \
        {                                                                           \
            bool isInt = false;                                                     \
            const int iv = jt.value().toInt(&isInt);                                \
            const QByteArray ku = jt.key().toUtf8();                                \
            if (isInt)                                                              \
                entries.emplace_back(std::string(ku.constData(), ku.size()), "I:" + std::to_string(iv)); \
            else                                                                    \
            {                                                                       \
                const QByteArray vu = jt.value().toString().toUtf8();               \
                entries.emplace_back(std::string(ku.constData(), ku.size()), "S:" + std::string(vu.constData(), vu.size())); \
            }                                                                       \
        }                                                                           \
        std::sort(entries.begin(), entries.end());                                  \
        for (const auto &[k, v] : entries)                                          \
            out.addStr("scan_dirs:" + k, v);                                        \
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

// Exact production src-orig serialize(*torrent) + remove("hash") + addAnnounceStats (70 keys)
QVariantMap buildOrigTorrentMap(const AppTorrentData &t)
{
    QVariantMap m {
        {u"hash"_s, t.hash},
        {u"infohash_v1"_s, t.infohash_v1},
        {u"infohash_v2"_s, t.infohash_v2},
        {u"name"_s, t.name},
        {u"has_metadata"_s, t.has_metadata},
        {u"created_by"_s, t.created_by},
        {u"creation_date"_s, static_cast<qlonglong>(t.creation_date)},
        {u"private"_s, (t.has_metadata ? QVariant(t.is_private) : QVariant())},
        {u"total_size"_s, static_cast<qlonglong>(t.total_size)},
        {u"pieces_num"_s, static_cast<qlonglong>(t.pieces_num)},
        {u"piece_size"_s, static_cast<qlonglong>(t.piece_size)},
        {u"magnet_uri"_s, t.magnet_uri},
        {u"size"_s, static_cast<qlonglong>(t.size)},
        {u"progress"_s, t.progress},
        {u"total_wasted"_s, static_cast<qlonglong>(t.total_wasted)},
        {u"pieces_have"_s, static_cast<qlonglong>(t.pieces_have)},
        {u"dlspeed"_s, t.dlspeed},
        {u"upspeed"_s, t.upspeed},
        {u"priority"_s, t.priority},
        {u"num_seeds"_s, t.num_seeds},
        {u"num_complete"_s, t.num_complete},
        {u"num_leechs"_s, t.num_leechs},
        {u"num_incomplete"_s, t.num_incomplete},
        {u"state"_s, origTorrentStateStr(t.state)},
        {u"error"_s, t.error},
        {u"eta"_s, static_cast<qlonglong>(t.eta)},
        {u"seq_dl"_s, t.seq_dl},
        {u"f_l_piece_prio"_s, t.f_l_piece_prio},
        {u"category"_s, t.category},
        {u"tags"_s, t.tags.join(u", "_s)},
        {u"super_seeding"_s, t.super_seeding},
        {u"force_start"_s, t.force_start},
        {u"save_path"_s, t.save_path},
        {u"download_path"_s, t.download_path},
        {u"content_path"_s, t.content_path},
        {u"root_path"_s, t.root_path},
        {u"added_on"_s, static_cast<qlonglong>(t.added_on)},
        {u"completion_on"_s, static_cast<qlonglong>(t.completion_on)},
        {u"tracker"_s, t.tracker},
        {u"trackers_count"_s, static_cast<qlonglong>(t.trackers_count)},
        {u"dl_limit"_s, t.dl_limit},
        {u"up_limit"_s, t.up_limit},
        {u"downloaded"_s, static_cast<qlonglong>(t.downloaded)},
        {u"uploaded"_s, static_cast<qlonglong>(t.uploaded)},
        {u"downloaded_session"_s, static_cast<qlonglong>(t.downloaded_session)},
        {u"uploaded_session"_s, static_cast<qlonglong>(t.uploaded_session)},
        {u"amount_left"_s, static_cast<qlonglong>(t.amount_left)},
        {u"completed"_s, static_cast<qlonglong>(t.completed)},
        {u"connections_count"_s, static_cast<qlonglong>(t.connections_count)},
        {u"connections_limit"_s, static_cast<qlonglong>(t.connections_limit)},
        {u"max_ratio"_s, t.max_ratio},
        {u"max_seeding_time"_s, t.max_seeding_time},
        {u"max_inactive_seeding_time"_s, t.max_inactive_seeding_time},
        {u"ratio"_s, t.ratio},
        {u"ratio_limit"_s, t.ratio_limit},
        {u"popularity"_s, t.popularity},
        {u"seeding_time_limit"_s, t.seeding_time_limit},
        {u"inactive_seeding_time_limit"_s, t.inactive_seeding_time_limit},
        {u"share_limits_mode"_s, origShareLimitsModeStr(t.share_limits_mode)},
        {u"share_limit_action"_s, origShareLimitActionStr(t.share_limit_action)},
        {u"seen_complete"_s, static_cast<qlonglong>(t.seen_complete)},
        {u"auto_tmm"_s, t.auto_tmm},
        {u"time_active"_s, static_cast<qlonglong>(t.time_active)},
        {u"seeding_time"_s, static_cast<qlonglong>(t.seeding_time)},
        {u"last_activity"_s, static_cast<qlonglong>(t.last_activity)},
        {u"availability"_s, t.availability},
        {u"reannounce"_s, static_cast<qlonglong>(t.reannounce)},
        {u"comment"_s, t.comment},
    };
    // Exact production synccontroller.cpp:559-560
    m.remove(u"hash"_s);
    m[u"has_tracker_warning"_s] = t.has_tracker_warning;
    m[u"has_tracker_error"_s] = t.has_tracker_error;
    m[u"has_other_announce_error"_s] = t.has_other_announce_error;
    return m;
}

QVariantMap buildOrigCategoryMap(const AppCategoryData &c)
{
    QJsonObject obj;
    obj.insert(u"save_path"_s, c.savePath);
    if (c.downloadPath)
    {
        if (std::holds_alternative<bool>(*c.downloadPath))
            obj.insert(u"download_path"_s, std::get<bool>(*c.downloadPath));
        else
            obj.insert(u"download_path"_s, std::get<QString>(*c.downloadPath));
    }
    else
    {
        obj.insert(u"download_path"_s, QJsonValue::Null);
    }
    obj.insert(u"ratio_limit"_s, c.ratioLimit);
    obj.insert(u"seeding_time_limit"_s, c.seedingTimeLimit);
    obj.insert(u"inactive_seeding_time_limit"_s, c.inactiveSeedingTimeLimit);
    obj.insert(u"share_limit_action"_s, origShareLimitActionStr(c.shareLimitAction));
    obj.insert(u"share_limits_mode"_s, origShareLimitsModeStr(c.shareLimitsMode));
    // Exact synccontroller.cpp:574-576
    obj[u"savePath"_s] = obj.take(u"save_path"_s);
    obj.insert(u"name"_s, c.name);
    return obj.toVariantMap();
}

QVariantMap buildOrigServerStateMap(const AppServerStateData &s)
{
    QVariantMap m;
    m[u"dl_info_speed"_s] = static_cast<qlonglong>(s.dl_info_speed);
    m[u"dl_info_data"_s] = static_cast<qlonglong>(s.dl_info_data);
    m[u"up_info_speed"_s] = static_cast<qlonglong>(s.up_info_speed);
    m[u"up_info_data"_s] = static_cast<qlonglong>(s.up_info_data);
    m[u"dl_rate_limit"_s] = s.dl_rate_limit;
    m[u"up_rate_limit"_s] = s.up_rate_limit;
    m[u"alltime_dl"_s] = static_cast<qlonglong>(s.alltime_dl);
    m[u"alltime_ul"_s] = static_cast<qlonglong>(s.alltime_ul);
    m[u"total_wasted_session"_s] = static_cast<qlonglong>(s.total_wasted_session);
    m[u"global_ratio"_s] = s.global_ratio;
    m[u"total_peer_connections"_s] = static_cast<qlonglong>(s.total_peer_connections);
    m[u"read_cache_hits"_s] = s.read_cache_hits;
    m[u"total_buffers_size"_s] = static_cast<qlonglong>(s.total_buffers_size);
    m[u"write_cache_overload"_s] = s.write_cache_overload;
    m[u"read_cache_overload"_s] = s.read_cache_overload;
    m[u"queued_io_jobs"_s] = static_cast<qlonglong>(s.queued_io_jobs);
    m[u"average_time_queue"_s] = static_cast<qlonglong>(s.average_time_queue);
    m[u"total_queued_size"_s] = static_cast<qlonglong>(s.total_queued_size);
    m[u"request_latency"_s] = static_cast<qlonglong>(s.request_latency);
    m[u"last_external_address_v4"_s] = s.last_external_address_v4;
    m[u"last_external_address_v6"_s] = s.last_external_address_v6;
    m[u"dht_nodes"_s] = static_cast<qlonglong>(s.dht_nodes);
    m[u"connection_status"_s] = origConnectionStatusStr(s.connection_status);
    m[u"queued_tracker_announces"_s] = static_cast<qlonglong>(s.queued_tracker_announces);
    m[u"free_space_on_disk"_s] = static_cast<qlonglong>(s.free_space_on_disk);
    m[u"queueing"_s] = s.queueing;
    m[u"refresh_interval"_s] = s.refresh_interval;
    m[u"session_state"_s] = s.session_state;
    m[u"use_alt_speed_limits"_s] = s.use_alt_speed_limits;
    return m;
}

OrigMaindataSyncBuf buildOrigSnapshot(const AppSyncData &src)
{
    OrigMaindataSyncBuf snap;
    for (const auto &t : src.torrents)
        snap.torrents[t.hash] = buildOrigTorrentMap(t);
    for (const auto &c : src.categories)
        snap.categories[c.name] = buildOrigCategoryMap(c);
    for (const auto &tag : src.tags)
        snap.tags.append(tag);
    for (const auto &[trUrl, hashes] : src.trackers)
        snap.trackers[trUrl] = hashes;
    snap.serverState = buildOrigServerStateMap(src.serverState);
    return snap;
}

// Exact production src-orig synccontroller.cpp:754-800 assembly from MaindataSyncBuf -> QJsonObject
QJsonObject origAssembleSyncJsonObject(const int id, const bool fullUpdate, const OrigMaindataSyncBuf &buf)
{
    QJsonObject syncData;
    syncData[KEY_RESPONSE_ID] = id;
    if (fullUpdate)
        syncData[KEY_FULL_UPDATE] = true;

    if (!buf.categories.isEmpty())
    {
        QJsonObject categories;
        for (auto it = buf.categories.cbegin(); it != buf.categories.cend(); ++it)
            categories[it.key()] = QJsonObject::fromVariantMap(it.value());
        syncData[KEY_CATEGORIES] = categories;
    }
    if (!buf.removedCategories.isEmpty())
        syncData[KEY_CATEGORIES_REMOVED] = QJsonArray::fromStringList(buf.removedCategories);

    if (!buf.tags.isEmpty())
        syncData[KEY_TAGS] = QJsonArray::fromVariantList(buf.tags);
    if (!buf.removedTags.isEmpty())
        syncData[KEY_TAGS_REMOVED] = QJsonArray::fromStringList(buf.removedTags);

    if (!buf.torrents.isEmpty())
    {
        QJsonObject torrents;
        for (auto it = buf.torrents.cbegin(); it != buf.torrents.cend(); ++it)
            torrents[it.key()] = QJsonObject::fromVariantMap(it.value());
        syncData[KEY_TORRENTS] = torrents;
    }
    if (!buf.removedTorrents.isEmpty())
        syncData[KEY_TORRENTS_REMOVED] = QJsonArray::fromStringList(buf.removedTorrents);

    if (!buf.trackers.isEmpty())
    {
        QJsonObject trackers;
        for (auto it = buf.trackers.cbegin(); it != buf.trackers.cend(); ++it)
            trackers[it.key()] = QJsonArray::fromStringList(it.value());
        syncData[KEY_TRACKERS] = trackers;
    }
    if (!buf.removedTrackers.isEmpty())
        syncData[KEY_TRACKERS_REMOVED] = QJsonArray::fromStringList(buf.removedTrackers);

    if (!buf.serverState.isEmpty())
        syncData[KEY_SERVER_STATE] = QJsonObject::fromVariantMap(buf.serverState);

    return syncData;
}

std::pair<std::size_t, std::uint64_t> extractBytes(const QByteArray &b) noexcept
{
    const auto sz = static_cast<std::size_t>(b.size());
    return {sz, fnv1a64(b.constData(), sz)};
}

std::pair<std::size_t, std::uint64_t> extractQJsonObj(const QJsonObject &obj)
{
    // Anti-DCE without serializing to JSON: hash key count + torrents object count.
    // Returns 0 bytes because output is an in-memory QJsonObject DOM, not serialized JSON.
    std::uint64_t h = hashMix(14695981039346656037ULL, static_cast<std::uint64_t>(obj.size()));
    const QJsonValue tv = obj.value(KEY_TORRENTS);
    if (tv.isObject())
        h = hashMix(h, static_cast<std::uint64_t>(tv.toObject().size()));
    return {0, h};
}

std::pair<std::size_t, std::uint64_t> extractVHash(const QVariantHash &vh) noexcept
{
    return {static_cast<std::size_t>(vh.size()), hashMix(14695981039346656037ULL, static_cast<std::uint64_t>(vh.size()))};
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

    std::vector<BlockStats> results;

    // -----------------------------------------------------------------------
    // 1. Preferences Read (240 fields)
    // -----------------------------------------------------------------------
    const AppPrefsData prefsData = makeSyntheticPrefsData();
    const QJsonObject prebuiltPrefsObj = buildOrigPrefsObject(prefsData);
    const QJsonDocument prebuiltPrefsDoc(prebuiltPrefsObj);

    if (!dumpDir.empty())
    {
        const QByteArray b = QJsonDocument(buildOrigPrefsObject(prefsData)).toJson(QJsonDocument::Compact);
        writeDumpFile(dumpDir, "prefs_read.json", std::string_view(b.constData(), static_cast<std::size_t>(b.size())));
    }

    {
        const auto [b, it] = scaleBlocks(15, 50);
        results.push_back(runWorkload(
            "prefs_read_prebuilt_tojson", "prefs_read_layer_a", 240, 20, b, it, allocMode,
            "Counted: QJsonDocument::toJson(Compact) on prebuilt QJsonDocument (no QJsonObject wrap).",
            [&]() { return prebuiltPrefsDoc.toJson(QJsonDocument::Compact); },
            extractBytes));

        results.push_back(runWorkload(
            "prefs_read_qjsonobj_tojson", "prefs_read_layer_a", 240, 20, b, it, allocMode,
            "Counted: QJsonDocument(prebuiltQJsonObject).toJson(Compact) (exact setResult(QJsonObject) boundary).",
            [&]() { return QJsonDocument(prebuiltPrefsObj).toJson(QJsonDocument::Compact); },
            extractBytes));

        results.push_back(runWorkload(
            "prefs_read_construct_and_serialize", "prefs_read_layer_b", 240, 20, b, it, allocMode,
            "Counted: AppPrefsData -> 240-key QJsonObject -> QJsonDocument -> Compact JSON.",
            [&]() {
                const QJsonObject obj = buildOrigPrefsObject(prefsData);
                return QJsonDocument(obj).toJson(QJsonDocument::Compact);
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
        dumpDigest("set_prefs_sparse_8.digest.json", runOrigSetPreferences(setPayloads.sparse_8));
        dumpDigest("set_prefs_full_241.digest.json", runOrigSetPreferences(setPayloads.full_241));
        dumpDigest("set_prefs_legacy_compat.digest.json", runOrigSetPreferences(setPayloads.legacy_compat));
    }

    {
        const auto [b8, it8] = scaleBlocks(15, 50);
        const auto [b241, it241] = scaleBlocks(15, 20);

        const std::size_t sparse8Bytes = static_cast<std::size_t>(setPayloads.sparse_8.toUtf8().size());
        const std::size_t full241Bytes = static_cast<std::size_t>(setPayloads.full_241.toUtf8().size());
        const std::size_t legacyBytes = static_cast<std::size_t>(setPayloads.legacy_compat.toUtf8().size());

        results.push_back(runWorkload(
            "set_prefs_sparse_8_parse_only", "prefs_write_parse", 8, 20, b8, it8, allocMode,
            "Counted: QJsonDocument::fromJson(raw.toUtf8()).toVariant().toHash() on 8-field patch.",
            [&]() { return QJsonDocument::fromJson(setPayloads.sparse_8.toUtf8()).toVariant().toHash(); },
            [sparse8Bytes](const QVariantHash &vh) {
                auto [_, h] = extractVHash(vh);
                return std::pair<std::size_t, std::uint64_t>{sparse8Bytes, h};
            }));

        results.push_back(runWorkload(
            "set_prefs_sparse_8_e2e", "prefs_write_e2e", 8, 20, b8, it8, allocMode,
            "Counted: fromJson->QVariantHash + 241 hasKey probes + Qt coercions (8 keys present).",
            [&]() { return runOrigSetPreferences(setPayloads.sparse_8); },
            [sparse8Bytes](const SetPrefsDigest &d) {
                auto [_, h] = extractDigest(d);
                return std::pair<std::size_t, std::uint64_t>{sparse8Bytes, h};
            }));

        results.push_back(runWorkload(
            "set_prefs_full_241_parse_only", "prefs_write_parse", 241, 10, b241, it241, allocMode,
            "Counted: QJsonDocument::fromJson(raw.toUtf8()).toVariant().toHash() on 241-field patch.",
            [&]() { return QJsonDocument::fromJson(setPayloads.full_241.toUtf8()).toVariant().toHash(); },
            [full241Bytes](const QVariantHash &vh) {
                auto [_, h] = extractVHash(vh);
                return std::pair<std::size_t, std::uint64_t>{full241Bytes, h};
            }));

        results.push_back(runWorkload(
            "set_prefs_full_241_e2e", "prefs_write_e2e", 241, 10, b241, it241, allocMode,
            "Counted: fromJson->QVariantHash + 241 hasKey probes + Qt coercions (all 241 keys present).",
            [&]() { return runOrigSetPreferences(setPayloads.full_241); },
            [full241Bytes](const SetPrefsDigest &d) {
                auto [_, h] = extractDigest(d);
                return std::pair<std::size_t, std::uint64_t>{full241Bytes, h};
            }));

        results.push_back(runWorkload(
            "set_prefs_legacy_compat_parse_only", "prefs_write_parse", 15, 20, b8, it8, allocMode,
            "Counted: fromJson->QVariantHash on mixed valid+legacy/coercion/unknown payload.",
            [&]() { return QJsonDocument::fromJson(setPayloads.legacy_compat.toUtf8()).toVariant().toHash(); },
            [legacyBytes](const QVariantHash &vh) {
                auto [_, h] = extractVHash(vh);
                return std::pair<std::size_t, std::uint64_t>{legacyBytes, h};
            }));

        results.push_back(runWorkload(
            "set_prefs_legacy_compat_e2e", "prefs_write_e2e", 15, 20, b8, it8, allocMode,
            "Counted: fromJson->QVariantHash + 241 hasKey probes + Qt legacy coercions/enum fallbacks.",
            [&]() { return runOrigSetPreferences(setPayloads.legacy_compat); },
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
        const OrigMaindataSyncBuf snapshot = buildOrigSnapshot(syncSrc);
        const QJsonObject prebuiltSyncObj = origAssembleSyncJsonObject(1, true, snapshot);
        const QJsonDocument prebuiltSyncDoc(prebuiltSyncObj);

        AppSyncData mutatedSrc = syncSrc;
        applySparseDeltaToSource(mutatedSrc, 1);
        const int dirtyCount = sparseDirtyCount(N);

        if (!dumpDir.empty())
        {
            const QByteArray fullJson = QJsonDocument(prebuiltSyncObj).toJson(QJsonDocument::Compact);
            writeDumpFile(
                dumpDir,
                "sync_full_" + std::to_string(N) + ".json",
                std::string_view(fullJson.constData(), static_cast<std::size_t>(fullJson.size())));

            // Idle delta dump
            OrigMaindataSyncBuf idleBuf;
            const QVariantMap ssCurr = buildOrigServerStateMap(syncSrc.serverState);
            const QVariantMap ssDiff = origProcessMap(snapshot.serverState, ssCurr, QVariantMap{});
            if (!ssDiff.isEmpty())
                idleBuf.serverState = ssDiff;
            const QByteArray idleJson = QJsonDocument(origAssembleSyncJsonObject(2, false, idleBuf)).toJson(QJsonDocument::Compact);
            writeDumpFile(
                dumpDir,
                "sync_idle_" + std::to_string(N) + ".json",
                std::string_view(idleJson.constData(), static_cast<std::size_t>(idleJson.size())));

            // Sparse delta dump
            OrigMaindataSyncBuf deltaBuf;
            for (int i = 0; i < dirtyCount; ++i)
            {
                const auto &t = mutatedSrc.torrents[static_cast<std::size_t>(i)];
                const QVariantMap currT = buildOrigTorrentMap(t);
                const QVariantMap diffT = origProcessMap(snapshot.torrents.value(t.hash), currT, QVariantMap{});
                if (!diffT.isEmpty())
                    deltaBuf.torrents[t.hash] = diffT;
            }
            if (!mutatedSrc.categories.empty())
            {
                const auto &c = mutatedSrc.categories[0];
                const QVariantMap currC = buildOrigCategoryMap(c);
                const QVariantMap diffC = origProcessMap(snapshot.categories.value(c.name), currC, QVariantMap{});
                if (!diffC.isEmpty())
                    deltaBuf.categories[c.name] = diffC;
            }
            {
                const QVariantMap currS = buildOrigServerStateMap(mutatedSrc.serverState);
                const QVariantMap diffS = origProcessMap(snapshot.serverState, currS, QVariantMap{});
                if (!diffS.isEmpty())
                    deltaBuf.serverState = diffS;
            }
            const QByteArray sparseJson = QJsonDocument(origAssembleSyncJsonObject(3, false, deltaBuf)).toJson(QJsonDocument::Compact);
            writeDumpFile(
                dumpDir,
                "sync_sparse_" + std::to_string(N) + ".json",
                std::string_view(sparseJson.constData(), static_cast<std::size_t>(sparseJson.size())));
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

        // (a1) Pure QJsonDocument::toJson(Compact) on prebuilt QJsonDocument
        results.push_back(runWorkload(
            "sync_full_prebuilt_tojson_" + ns, "sync_full_layer_a_tojson", N, warmup, bFull, itFull, allocMode,
            "Counted: QJsonDocument::toJson(Compact) ONLY on prebuilt QJsonDocument (separated from QVariantMap->QJsonObject).",
            [&]() { return prebuiltSyncDoc.toJson(QJsonDocument::Compact); },
            extractBytes));

        // (a2) QVariantMap -> QJsonObject conversion ONLY (separated from QJsonDocument::toJson!)
        results.push_back(runWorkload(
            "sync_full_vmap_to_qjsonobj_" + ns, "sync_full_layer_a_vmap_conv", N, warmup, bFull, itFull, allocMode,
            "Counted: QHash<QString,QVariantMap> -> QJsonObject::fromVariantMap assembly ONLY (orig synccontroller.cpp:754-800).",
            [&]() { return origAssembleSyncJsonObject(1, true, snapshot); },
            extractQJsonObj));

        // (b1) Full sync E2E from existing snapshot (exact orig generateMaindataSyncData(rid, true) + toJson!)
        results.push_back(runWorkload(
            "sync_full_e2e_" + ns, "sync_full_layer_b_snapshot_e2e", N, warmup, bFull, itFull, allocMode,
            "Counted: orig generateMaindataSyncData(fullUpdate=true) (Qt COW syncBuf=snapshot + QJsonObject::fromVariantMap + QJsonDocument::toJson).",
            [&]() {
                OrigMaindataSyncBuf syncBuf = snapshot;  // exact Qt COW copy in src-orig:758
                const QJsonObject obj = origAssembleSyncJsonObject(1, true, syncBuf);
                return QJsonDocument(obj).toJson(QJsonDocument::Compact);
            },
            extractBytes));

        // (b2) Full cold construction from Qt app data + serialize
        results.push_back(runWorkload(
            "sync_full_construct_and_serialize_" + ns, "sync_full_layer_b_cold_e2e", N, std::max(1, warmup / 2), bFull, itFull, allocMode,
            "Counted: AppSyncData -> QVariantMap snapshot build (serialize + addAnnounceStats) + QJsonObject::fromVariantMap + QJsonDocument::toJson.",
            [&]() {
                const OrigMaindataSyncBuf coldSnap = buildOrigSnapshot(syncSrc);
                const QJsonObject obj = origAssembleSyncJsonObject(1, true, coldSnap);
                return QJsonDocument(obj).toJson(QJsonDocument::Compact);
            },
            extractBytes));

        // (b3) Idle delta (serverState rebuilt & diffed -> unchanged -> {"rid":2})
        results.push_back(runWorkload(
            "sync_idle_delta_" + ns, "sync_idle_layer_b", N, 20, bIdle, itIdle, allocMode,
            "Counted: orig idle poll (build serverState QVariantMap + processMap diff -> unchanged + QJsonObject{rid} + toJson).",
            [&]() {
                OrigMaindataSyncBuf idleBuf;
                const QVariantMap ssCurr = buildOrigServerStateMap(syncSrc.serverState);
                const QVariantMap ssDiff = origProcessMap(snapshot.serverState, ssCurr, QVariantMap{});
                if (!ssDiff.isEmpty())
                    idleBuf.serverState = ssDiff;
                const QJsonObject obj = origAssembleSyncJsonObject(2, false, idleBuf);
                return QJsonDocument(obj).toJson(QJsonDocument::Compact);
            },
            extractBytes));

        // (b4) Sparse delta (2% min 1 dirty torrents + 1 category + 1 server_state)
        results.push_back(runWorkload(
            "sync_sparse_delta_" + ns, "sync_sparse_layer_b", N, dWarm, bDelta, itDelta, allocMode,
            "Counted: orig sparse delta (rebuild " + std::to_string(dirtyCount)
                + " dirty QVariantMaps + processMap diff + QJsonObject::fromVariantMap + toJson).",
            [&]() {
                OrigMaindataSyncBuf deltaBuf;
                for (int i = 0; i < dirtyCount; ++i)
                {
                    const auto &t = mutatedSrc.torrents[static_cast<std::size_t>(i)];
                    const QVariantMap currT = buildOrigTorrentMap(t);
                    const QVariantMap diffT = origProcessMap(snapshot.torrents.value(t.hash), currT, QVariantMap{});
                    if (!diffT.isEmpty())
                        deltaBuf.torrents[t.hash] = diffT;
                }
                if (!mutatedSrc.categories.empty())
                {
                    const auto &c = mutatedSrc.categories[0];
                    const QVariantMap currC = buildOrigCategoryMap(c);
                    const QVariantMap diffC = origProcessMap(snapshot.categories.value(c.name), currC, QVariantMap{});
                    if (!diffC.isEmpty())
                        deltaBuf.categories[c.name] = diffC;
                }
                {
                    const QVariantMap currS = buildOrigServerStateMap(mutatedSrc.serverState);
                    const QVariantMap diffS = origProcessMap(snapshot.serverState, currS, QVariantMap{});
                    if (!diffS.isEmpty())
                        deltaBuf.serverState = diffS;
                }
                const QJsonObject obj = origAssembleSyncJsonObject(3, false, deltaBuf);
                return QJsonDocument(obj).toJson(QJsonDocument::Compact);
            },
            extractBytes));
    }

    printReportJson("orig", allocMode, results);
    return 0;
}
