// Unit test for Patch 2 zero-copy sync_codec: verifies byte-exact wire parity
// between serializeFullMainDataJson / serializeDeltaMainDataJson /
// materializeFullSyncBuf vs C7's MainDataResponse path across:
//   - empty snapshot, populated snapshot with tri-state Category.download_path,
//   - metadata-less magnet (private: null on full, omitted on incremental add),
//   - non-finite ratio_limit / max_ratio -> explicit null,
//   - Case 3 lazy materializeFullSyncBuf (rid=1 -> rid=0 full -> re-send rid=1).

#include <cassert>
#include <iostream>
#include <limits>
#include <optional>
#include <string>

#include <QByteArray>
#include <QJsonDocument>
#include <QJsonObject>

#include "sync_codec.h"

namespace dto = qbt::api::dto;
namespace adapter = qbt::api::adapter;

static QByteArray asBytes(QByteArray b) { return b; }
static QByteArray asBytes(const std::string &s) { return QByteArray(s.data(), static_cast<qsizetype>(s.size())); }

static dto::MainDataResponse referenceFromBuf(int rid, bool fullUpdate, const adapter::MainDataSyncBuf &buf) {
    dto::MainDataResponse r;
    r.rid = rid;
    if (fullUpdate) r.full_update = true;
    if (!buf.categories.empty()) r.categories = buf.categories;
    if (!buf.removedCategories.empty()) r.categories_removed = buf.removedCategories;
    if (!buf.tags.empty()) r.tags = buf.tags;
    if (!buf.removedTags.empty()) r.tags_removed = buf.removedTags;
    if (!buf.torrents.empty()) r.torrents = buf.torrents;
    if (!buf.removedTorrents.empty()) r.torrents_removed = buf.removedTorrents;
    if (!buf.trackers.empty()) r.trackers = buf.trackers;
    if (!buf.removedTrackers.empty()) r.trackers_removed = buf.removedTrackers;
    if (!adapter::isPatchEmpty(buf.serverState)) r.server_state = buf.serverState;
    return r;
}

int main() {
    // 1. Empty snapshot full update (omits empty torrents/categories/tags/trackers)
    {
        adapter::MainDataSnapshot snap;
        snap.serverState.global_ratio = "-";
        snap.serverState.read_cache_hits = "0";
        snap.serverState.read_cache_overload = "0";
        snap.serverState.write_cache_overload = "0";

        adapter::MainDataSyncBuf refBuf;
        adapter::materializeFullSyncBuf(snap, refBuf);
        const QByteArray expected = asBytes(adapter::serializeMainDataJson(referenceFromBuf(1, true, refBuf)));
        const QByteArray got = asBytes(adapter::serializeFullMainDataJson(1, snap));
        assert(expected == got);
        const QJsonObject obj = QJsonDocument::fromJson(got).object();
        assert(obj.value(QStringLiteral("full_update")).toBool() == true);
        assert(!obj.contains(QStringLiteral("torrents")));
        assert(!obj.contains(QStringLiteral("categories")));
        assert(!obj.contains(QStringLiteral("tags")));
        assert(!obj.contains(QStringLiteral("trackers")));
        assert(obj.contains(QStringLiteral("server_state")));
    }

    // 2. Populated snapshot with metadata-less magnet (private: null) + non-finite ratio -> null + tri-state categories
    {
        adapter::MainDataSnapshot snap;
        snap.serverState.global_ratio = "1.25";
        snap.serverState.dl_info_speed = 4096;

        dto::CategoryInfo c0;
        c0.name = "c0"; c0.savePath = "/dl/c0"; c0.download_path = std::nullopt; c0.ratio_limit = std::nullopt;
        dto::CategoryInfo c1;
        c1.name = "c1"; c1.savePath = "/dl/c1"; c1.download_path = dto::CategoryDownloadPathValue(std::in_place, false); c1.ratio_limit = 1.5;
        dto::CategoryInfo c2;
        c2.name = "c2"; c2.savePath = "/dl/c2"; c2.download_path = dto::CategoryDownloadPathValue(std::in_place, std::string("/tmp/c2"));
        snap.categories["c0"] = c0;
        snap.categories["c1"] = c1;
        snap.categories["c2"] = c2;
        snap.tags = {"t0", "t1"};
        snap.trackers["http://127.0.0.1:1/a"] = {"h1", "h2"};

        dto::SyncTorrentInfo t1;
        t1.name = "with-meta"; t1.has_metadata = true; t1.is_private = true; t1.max_ratio = std::nullopt; t1.ratio_limit = std::nullopt;
        dto::SyncTorrentInfo t2;
        t2.name = "no-meta-magnet"; t2.has_metadata = false; t2.is_private = std::nullopt;
        snap.torrents["h1"] = t1;
        snap.torrents["h2"] = t2;

        adapter::MainDataSyncBuf refBuf;
        adapter::materializeFullSyncBuf(snap, refBuf);
        const QByteArray expectedFull = asBytes(adapter::serializeMainDataJson(referenceFromBuf(7, true, refBuf)));
        const QByteArray gotFull = asBytes(adapter::serializeFullMainDataJson(7, snap));
        assert(expectedFull == gotFull);

        // Verify metadata-less torrent emits explicit `"private": null` on full_update
        const QJsonObject fullObj = QJsonDocument::fromJson(gotFull).object();
        const QJsonObject t2Full = fullObj.value(QStringLiteral("torrents")).toObject().value(QStringLiteral("h2")).toObject();
        assert(t2Full.contains(QStringLiteral("private")) && t2Full.value(QStringLiteral("private")).isNull());

        // Verify non-finite-converted max_ratio/ratio_limit emit explicit null
        const QJsonObject t1Full = fullObj.value(QStringLiteral("torrents")).toObject().value(QStringLiteral("h1")).toObject();
        assert(t1Full.contains(QStringLiteral("max_ratio")) && t1Full.value(QStringLiteral("max_ratio")).isNull());
        assert(t1Full.contains(QStringLiteral("ratio_limit")) && t1Full.value(QStringLiteral("ratio_limit")).isNull());

        // 3. Incremental add of metadata-less magnet omits "private"
        adapter::MainDataSyncBuf incBuf;
        incBuf.torrents["h2"] = adapter::newTorrentToPatch(t2);
        const QByteArray gotInc = asBytes(adapter::serializeDeltaMainDataJson(8, incBuf));
        const QByteArray expInc = asBytes(adapter::serializeMainDataJson(referenceFromBuf(8, false, incBuf)));
        assert(gotInc == expInc);
        const QJsonObject incObj = QJsonDocument::fromJson(gotInc).object();
        assert(!incObj.contains(QStringLiteral("full_update")));
        const QJsonObject t2Inc = incObj.value(QStringLiteral("torrents")).toObject().value(QStringLiteral("h2")).toObject();
        assert(!t2Inc.contains(QStringLiteral("private")));

        // 4. Case 3 lazy materializeFullSyncBuf (re-sending old rid after full_update) + extra mutation
        adapter::MainDataSyncBuf lazyBuf;
        adapter::materializeFullSyncBuf(snap, lazyBuf);
        dto::SyncTorrentInfo t1Next = t1;
        t1Next.dlspeed = 99999;
        bool changed = false;
        lazyBuf.torrents["h1"] = adapter::diffToPatch(t1, t1Next, lazyBuf.torrents["h1"], changed);
        assert(changed);
        const QByteArray gotCase3 = asBytes(adapter::serializeDeltaMainDataJson(9, lazyBuf));
        const QByteArray expCase3 = asBytes(adapter::serializeMainDataJson(referenceFromBuf(9, false, lazyBuf)));
        assert(gotCase3 == expCase3);
        const QJsonObject c3Obj = QJsonDocument::fromJson(gotCase3).object();
        assert(!c3Obj.contains(QStringLiteral("full_update")));
        assert(c3Obj.value(QStringLiteral("torrents")).toObject().value(QStringLiteral("h1")).toObject().value(QStringLiteral("dlspeed")).toInt() == 99999);
        assert(c3Obj.value(QStringLiteral("torrents")).toObject().value(QStringLiteral("h2")).toObject().value(QStringLiteral("private")).isNull());

        // 5. Pure idle delta -> {"rid":10}
        adapter::MainDataSyncBuf idleBuf;
        const QByteArray gotIdle = asBytes(adapter::serializeDeltaMainDataJson(10, idleBuf));
        assert(gotIdle == "{\"rid\":10}");
    }

    // 6. Reserve threshold edge check: 599 / 600 / 601 torrents with BOTH short
    //    AND long/escaped strings (forces DirectJsonBuf bind_output spill > estBytes!)
    for (const int nTor : {599, 600, 601}) {
        for (const bool longEscaped : {false, true}) {
            adapter::MainDataSnapshot snap;
            snap.serverState.global_ratio = "1.00";
            snap.serverState.read_cache_hits = "0";
            snap.serverState.read_cache_overload = "0";
            snap.serverState.write_cache_overload = "0";

            const std::string longPayload = longEscaped
                ? (std::string(1400, 'x') + "\"quote\\slash\nnewline\ttab\xF0\x9F\x9A\x80" + std::string(1400, 'y'))
                : std::string("s");

            for (int i = 0; i < nTor; ++i) {
                char hbuf[41];
                std::snprintf(hbuf, sizeof(hbuf), "0123456789abcdef0123456789abcdef%08x", static_cast<unsigned>(i));
                dto::SyncTorrentInfo t;
                t.infohash_v1 = hbuf;
                t.name = longEscaped ? ("name_" + std::to_string(i) + "_\"quoted\"\\path\n\xF0\x9F\x9A\x80") : ("t" + std::to_string(i));
                t.comment = longPayload;
                t.save_path = longEscaped ? ("/tmp/\"esc\"/\\dir/" + std::to_string(i)) : "/d";
                t.has_metadata = (i != nTor - 1);
                t.is_private = t.has_metadata ? std::optional<bool>(true) : std::nullopt;
                snap.torrents.emplace(std::string(hbuf, 40), std::move(t));
            }

            // Build reference via un-hinted fullToPatch + serializeMainDataJson?
            // Note serializeMainDataJson also uses writeWithSizeHint, so verify BOTH:
            //   (a) byte-exact equality between serializeFullMainDataJson and serializeMainDataJson(fullToPatch), AND
            //   (b) valid strict JSON parsing via QJsonDocument with exact torrent count & intact escaped content!
            adapter::MainDataSyncBuf refBuf;
            adapter::materializeFullSyncBuf(snap, refBuf);
            const QByteArray expBytes = asBytes(adapter::serializeMainDataJson(referenceFromBuf(100 + nTor, true, refBuf)));
            const QByteArray gotBytes = asBytes(adapter::serializeFullMainDataJson(100 + nTor, snap));
            assert(expBytes == gotBytes);

            QJsonParseError err{};
            const QJsonDocument parsed = QJsonDocument::fromJson(gotBytes, &err);
            assert(err.error == QJsonParseError::NoError);
            const QJsonObject root = parsed.object();
            assert(root.value(QStringLiteral("rid")).toInt() == 100 + nTor);
            assert(root.value(QStringLiteral("full_update")).toBool() == true);
            const QJsonObject tors = root.value(QStringLiteral("torrents")).toObject();
            assert(tors.size() == nTor);
            // Spot-check first & last torrents (including escaped comment & null private on last)
            const QJsonObject firstT = tors.value(QStringLiteral("0123456789abcdef0123456789abcdef00000000")).toObject();
            assert(firstT.value(QStringLiteral("comment")).toString().toUtf8() == QByteArray(longPayload.data(), static_cast<qsizetype>(longPayload.size())));
            char lastH[41];
            std::snprintf(lastH, sizeof(lastH), "0123456789abcdef0123456789abcdef%08x", static_cast<unsigned>(nTor - 1));
            const QJsonObject lastT = tors.value(QString::fromLatin1(lastH, 40)).toObject();
            assert(lastT.contains(QStringLiteral("private")) && lastT.value(QStringLiteral("private")).isNull());
            if (longEscaped) {
                // Confirm payload actually exceeded the 4096 + nTor * 2048 estimate (exercising spill!)
                assert(static_cast<std::size_t>(gotBytes.size()) > 4096U + static_cast<std::size_t>(nTor) * 2048U);
            }
        }
    }

    std::cout << "ALL 11/11 SYNC ZERO-COPY, CASE-3 LAZY MATERIALIZATION & 599/600/601 RESERVE-SPILL PARITY TESTS PASSED!\n";
    return 0;
}
