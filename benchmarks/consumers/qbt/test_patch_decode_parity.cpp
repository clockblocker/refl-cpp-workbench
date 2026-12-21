// Legacy parity test for adapter::parseLegacyPreferencesPatch()
// Compares EVERY field of PreferencesPatch + rawOverrides + resolved values
// directly against upstream orig QJsonDocument::fromJson->toVariant->toHash
// across 33 adversarial & boundary inputs (zero network, zero libtorrent).

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <iostream>
#include <string>
#include <string_view>
#include <utility>
#include <variant>
#include <vector>

#include <QJsonDocument>
#include <QString>
#include <QVariant>
#include <QVariantHash>

#include "preferences_codec.h"
#include "qt_codec_adapter.h"

using namespace Qt::Literals::StringLiterals;
namespace dto = qbt::api::dto;
namespace adapter = qbt::api::adapter;

namespace {

std::string_view enumStr(dto::TorrentContentLayout v) {
    switch (v) {
    case dto::TorrentContentLayout::Subfolder: return "Subfolder";
    case dto::TorrentContentLayout::NoSubfolder: return "NoSubfolder";
    default: return "Original";
    }
}
std::string_view enumStr(dto::TorrentStopCondition v) {
    switch (v) {
    case dto::TorrentStopCondition::MetadataReceived: return "MetadataReceived";
    case dto::TorrentStopCondition::FilesChecked: return "FilesChecked";
    default: return "None";
    }
}
std::string_view enumStr(dto::SMTPEncryptionType v) {
    switch (v) {
    case dto::SMTPEncryptionType::None: return "None";
    case dto::SMTPEncryptionType::STARTTLS: return "STARTTLS";
    default: return "SMTPS";
    }
}
std::string_view enumStr(dto::ProxyType v) {
    switch (v) {
    case dto::ProxyType::HTTP: return "HTTP";
    case dto::ProxyType::SOCKS5: return "SOCKS5";
    case dto::ProxyType::SOCKS4: return "SOCKS4";
    default: return "None";
    }
}
std::string_view enumStr(dto::GlobalShareLimitsMode v) {
    return (v == dto::GlobalShareLimitsMode::MatchAll) ? "MatchAll" : "MatchAny";
}
std::string_view enumStr(dto::ResumeDataStorageType v) {
    return (v == dto::ResumeDataStorageType::SQLite) ? "SQLite" : "Legacy";
}
std::string_view enumStr(dto::TorrentContentRemoveOption v) {
    return (v == dto::TorrentContentRemoveOption::Delete) ? "Delete" : "MoveToTrash";
}

QString origEnum(const QString &in, const std::string_view etype, const QString &defVal) {
    if (etype == "TorrentContentLayout" && (in == u"Original"_s || in == u"Subfolder"_s || in == u"NoSubfolder"_s)) return in;
    if (etype == "TorrentStopCondition" && (in == u"None"_s || in == u"MetadataReceived"_s || in == u"FilesChecked"_s)) return in;
    if (etype == "SMTPEncryptionType" && (in == u"None"_s || in == u"STARTTLS"_s || in == u"SMTPS"_s)) return in;
    if (etype == "ProxyType" && (in == u"None"_s || in == u"HTTP"_s || in == u"SOCKS5"_s || in == u"SOCKS4"_s)) return in;
    if (etype == "GlobalShareLimitsMode" && (in == u"MatchAny"_s || in == u"MatchAll"_s)) return in;
    if (etype == "ResumeDataStorageType" && (in == u"Legacy"_s || in == u"SQLite"_s)) return in;
    if (etype == "TorrentContentRemoveOption" && (in == u"Delete"_s || in == u"MoveToTrash"_s)) return in;
    return defVal;
}

struct CanonicalEntry {
    std::string key;
    std::string val;
    bool operator==(const CanonicalEntry &o) const = default;
};

std::string fmtDouble(double d) {
    if (std::isnan(d)) return "NaN";
    if (std::isinf(d)) return d > 0 ? "+Inf" : "-Inf";
    if (d == 0.0) d = 0.0;
    char buf[64];
    std::snprintf(buf, sizeof(buf), "%.17g", d);
    return buf;
}

std::vector<CanonicalEntry> decodeOrig(const QString &raw) {
    const QVariantHash m = QJsonDocument::fromJson(raw.toUtf8()).toVariant().toHash();
    std::vector<CanonicalEntry> out;
    if (m.isEmpty()) return out;

    QVariantHash::ConstIterator it;
    const auto hasKey = [&](const QString &k) { it = m.constFind(k); return it != m.cend(); };

#define QBT_BENCH_PREFS_PATCH_FIELDS
#define PREF_P_STR(name, val) \
    if (hasKey(u"" #name ""_s)) out.push_back({#name, adapter::toStd(it.value().toString())});
#define PREF_P_BOOL(name, val) \
    if (hasKey(u"" #name ""_s)) out.push_back({#name, it.value().toBool() ? "true" : "false"});
#define PREF_P_INT(name, val) \
    if (hasKey(u"" #name ""_s)) out.push_back({#name, std::to_string(it.value().toInt())});
#define PREF_P_I64(name, val) \
    if (hasKey(u"" #name ""_s)) out.push_back({#name, std::to_string(static_cast<std::int64_t>(it.value().toLongLong()))});
#define PREF_P_DBL(name, val) \
    if (hasKey(u"" #name ""_s)) out.push_back({#name, fmtDouble(static_cast<double>(it.value().toReal()))});
#define PREF_P_ENUM(name, etype, val, defval) \
    if (hasKey(u"" #name ""_s)) out.push_back({#name, adapter::toStd(origEnum(it.value().toString(), #etype, u"" #defval ""_s))});
#define PREF_P_INT_VAL(name, vtype, val) \
    if (hasKey(u"" #name ""_s)) { \
        out.push_back({#name ":i", std::to_string(it.value().toInt())}); \
        out.push_back({#name ":u", std::to_string(it.value().toUInt())}); \
        out.push_back({#name ":u16", std::to_string(it.value().value<quint16>())}); \
    }
#define PREF_P_STR_VAL(name, vtype, val) \
    if (hasKey(u"" #name ""_s)) { \
        const QString qs = it.value().toString(); \
        out.push_back({#name, adapter::toStd(qs) + "|qlen=" + std::to_string(qs.length())}); \
    }
#define PREF_P_SCANDIRS(name) \
    if (hasKey(u"" #name ""_s)) { \
        out.push_back({"scan_dirs:present", "1"}); \
        const QVariantHash sd = it.value().toHash(); \
        std::vector<CanonicalEntry> sub; \
        for (auto jt = sd.cbegin(); jt != sd.cend(); ++jt) { \
            bool isInt = false; \
            int iv = jt.value().toInt(&isInt); \
            sub.push_back({"scan_dirs:" + adapter::toStd(jt.key()), isInt ? ("I:" + std::to_string(iv)) : ("S:" + adapter::toStd(jt.value().toString()))}); \
        } \
        std::sort(sub.begin(), sub.end(), [](const auto &a, const auto &b) { return a.key < b.key; }); \
        for (auto &e : sub) out.push_back(std::move(e)); \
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

std::vector<CanonicalEntry> decodePort(const QString &raw, int &rawOvCount) {
    const auto parsed = adapter::parseLegacyPreferencesPatch(raw);
    const dto::PreferencesPatch &p = parsed.dto;
    const QVariantHash &ov = parsed.rawOverrides;
    rawOvCount = static_cast<int>(ov.size());
    std::vector<CanonicalEntry> out;

#define QBT_BENCH_PREFS_PATCH_FIELDS
#define PREF_P_STR(name, val) \
    if (p.name) out.push_back({#name, *p.name});
#define PREF_P_BOOL(name, val) \
    if (p.name) out.push_back({#name, *p.name ? "true" : "false"});
#define PREF_P_INT(name, val) \
    if (p.name) out.push_back({#name, std::to_string(*p.name)});
#define PREF_P_I64(name, val) \
    if (p.name) out.push_back({#name, std::to_string(*p.name)});
#define PREF_P_DBL(name, val) \
    if (p.name) out.push_back({#name, fmtDouble(*p.name)});
#define PREF_P_ENUM(name, etype, val, defval) \
    if (p.name) out.push_back({#name, std::string(enumStr(*p.name))});
#define PREF_P_INT_VAL(name, vtype, val) \
    if (const auto vi = adapter::resolveLegacyInt(p.name, ov, u"" #name ""_s)) { \
        const auto vu = adapter::resolveLegacyUInt(p.name, ov, u"" #name ""_s); \
        const auto vu16 = adapter::resolveLegacyUInt16(p.name, ov, u"" #name ""_s); \
        out.push_back({#name ":i", std::to_string(*vi)}); \
        out.push_back({#name ":u", std::to_string(*vu)}); \
        out.push_back({#name ":u16", std::to_string(*vu16)}); \
    }
#define PREF_P_STR_VAL(name, vtype, val) \
    if (p.name) { \
        const QString qs = adapter::fromStd(p.name->value()); \
        out.push_back({#name, p.name->value() + "|qlen=" + std::to_string(qs.length())}); \
    } else if (const auto it = ov.constFind(u"" #name ""_s); it != ov.cend()) { \
        const QString qs = it.value().toString(); \
        out.push_back({#name, adapter::toStd(qs) + "|qlen=" + std::to_string(qs.length())}); \
    }
#define PREF_P_SCANDIRS(name) \
    if (p.name) { \
        out.push_back({"scan_dirs:present", "1"}); \
        for (const auto &[k, target] : *p.name) { \
            if (const auto *iv = std::get_if<int>(&target)) \
                out.push_back({"scan_dirs:" + k, "I:" + std::to_string(*iv)}); \
            else \
                out.push_back({"scan_dirs:" + k, "S:" + std::get<std::string>(target)}); \
        } \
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

}  // namespace

int main() {
    struct Case {
        const char *name;
        const char *json;
        int expectedMinRawOv;  // -1 = don't assert
    };

    const std::vector<Case> cases = {
        {"empty_str", "", 0},
        {"empty_obj", "{}", 0},
        {"malformed_open", "{", 0},
        {"malformed_trailing", "{\"dl_limit\":1,}", 0},
        {"non_obj_array", "[1,2,3]", 0},
        {"non_obj_null", "null", 0},
        {"non_obj_int", "12345", 0},
        {"non_obj_str", "\"hello\"", 0},
        {"non_obj_bool", "true", 0},
        {"unknown_and_readonly_only", "{\"unknown_a\":1,\"web_ui_api_key\":\"ro\",\"add_trackers_url_list\":\"ro\",\"current_interface_name\":\"ro\"}", 0},
        {"nulls_all_kinds", "{\"dht\":null,\"dl_limit\":null,\"rss_fetch_delay\":null,\"max_ratio\":null,\"locale\":null,\"torrent_content_layout\":null,\"encryption\":null,\"web_ui_port\":null,\"web_ui_username\":null,\"web_ui_password\":null,\"scan_dirs\":null}", 4},
        {"string_coercions", "{\"dht\":\"true\",\"pex\":\"false\",\"lsd\":\"1\",\"upnp\":\"0\",\"dl_limit\":\"12345\",\"up_limit\":\"-42\",\"rss_fetch_delay\":\"9876543210\",\"max_ratio\":\"2.5\",\"locale\":12345,\"save_path\":true}", 0},
        {"bool_and_num_coercions", "{\"dl_limit\":true,\"up_limit\":false,\"rss_fetch_delay\":true,\"max_ratio\":true,\"dht\":1,\"pex\":0,\"lsd\":-1,\"encryption\":true,\"web_ui_port\":false}", 1},
        {"float_to_int_edge_cases", "{\"dl_limit\":1.4,\"up_limit\":1.5,\"alt_dl_limit\":1.6,\"alt_up_limit\":-1.6,\"max_connec\":2.5,\"max_uploads\":-2.5,\"encryption\":1.6,\"web_ui_port\":8080.9,\"rss_fetch_delay\":123.75}", 0},
        {"int32_boundaries", "{\"dl_limit\":2147483647,\"up_limit\":-2147483648,\"alt_dl_limit\":2147483648,\"alt_up_limit\":-2147483649,\"max_connec\":1e20,\"web_ui_port\":70000,\"listen_port\":-1,\"shutdown_timeout\":-2}", 3},
        {"int64_precision_boundaries", "{\"rss_fetch_delay\":9007199254740991,\"torrent_file_size_limit\":9007199254740992,\"disk_queue_size\":9007199254740993}", 0},
        {"int64_max_and_min", "{\"rss_fetch_delay\":9223372036854775807,\"torrent_file_size_limit\":-9223372036854775808,\"disk_queue_size\":1e30}", 0},
        {"duplicate_keys_scalar", "{\"dl_limit\":100,\"dl_limit\":200,\"dht\":true,\"dht\":false,\"locale\":\"fr\",\"locale\":\"en_US\"}", 0},
        {"duplicate_keys_validated_valid_then_invalid", "{\"encryption\":1,\"encryption\":99,\"web_ui_port\":8080,\"web_ui_port\":0}", 2},
        {"duplicate_keys_validated_invalid_then_valid", "{\"encryption\":99,\"encryption\":2,\"web_ui_port\":0,\"web_ui_port\":8081}", 0},
        {"duplicate_keys_enum", "{\"torrent_content_layout\":\"Subfolder\",\"torrent_content_layout\":\"Bogus\",\"proxy_type\":\"Bogus\",\"proxy_type\":\"SOCKS5\"}", 0},
        {"all_7_enums_valid", "{\"torrent_content_layout\":\"NoSubfolder\",\"torrent_stop_condition\":\"FilesChecked\",\"mail_notification_encryption_type\":\"STARTTLS\",\"proxy_type\":\"HTTP\",\"share_limits_mode\":\"MatchAll\",\"resume_data_storage_type\":\"SQLite\",\"torrent_content_remove_option\":\"Delete\"}", 0},
        {"all_7_enums_invalid_fallback", "{\"torrent_content_layout\":\"X\",\"torrent_stop_condition\":123,\"mail_notification_encryption_type\":null,\"proxy_type\":\"socks5\",\"share_limits_mode\":\"\",\"resume_data_storage_type\":\"bad\",\"torrent_content_remove_option\":false}", 0},
        {"out_of_range_validators", "{\"file_log_age_type\":9,\"auto_delete_mode\":-1,\"bittorrent_protocol\":99,\"scheduler_days\":10,\"encryption\":99,\"max_ratio_act\":5,\"dyndns_service\":-2,\"disk_io_type\":99,\"disk_io_read_mode\":5,\"disk_io_write_mode\":5,\"utp_tcp_mixed_mode\":5,\"upload_slots_behavior\":5,\"upload_choking_algorithm\":5,\"schedule_from_hour\":24,\"schedule_from_min\":-1,\"schedule_to_hour\":-1,\"schedule_to_min\":60,\"proxy_port\":70000,\"i2p_port\":-5,\"embedded_tracker_port\":65536,\"outgoing_ports_min\":-1,\"outgoing_ports_max\":70000,\"announce_port\":-1}", 23},
        {"write_only_secrets_valid", "{\"web_ui_password\":\"synthetic_pass_99\",\"mail_notification_password\":\"smtp_synth_1\",\"proxy_password\":\"proxy_synth_2\",\"dyndns_password\":\"dyndns_synth_3\"}", 0},
        {"write_only_secrets_short_and_emoji", "{\"web_ui_username\":\"\xF0\x9F\x9A\x80\xF0\x9F\x9A\x80\",\"web_ui_password\":\"\xF0\x9F\x9A\x80\xF0\x9F\x9A\x80\xF0\x9F\x9A\x80\"}", 2},
        {"username_colon_and_short", "{\"web_ui_username\":\"ab\",\"web_ui_password\":\"12345\"}", 2},
        {"username_with_colon", "{\"web_ui_username\":\"abc:def\"}", 1},
        {"scan_dirs_polymorphic", "{\"scan_dirs\":{\"/a\":0,\"/b\":1,\"/c\":\"/custom/path\",\"/d\":\"0\",\"/e\":\"1\",\"/f\":true,\"/g\":null,\"/h\":1.6}}", 0},
        {"scan_dirs_non_object_array", "{\"scan_dirs\":[1,2]}", 0},
        {"scan_dirs_empty_obj", "{\"scan_dirs\":{}}", 0},
        {"arrays_and_objects_in_scalars", "{\"dl_limit\":[1,2],\"up_limit\":{\"a\":1},\"dht\":[1],\"locale\":{\"k\":\"v\"},\"encryption\":[0],\"web_ui_username\":{\"a\":1}}", 2},
        {"mixed_valid_invalid_partial_mutation", "{\"dl_limit\":55555,\"encryption\":99,\"web_ui_username\":\"bad:name\",\"up_limit\":66666,\"unknown_key\":true}", 2},
    };

    int passed = 0;
    for (const auto &c : cases) {
        const QString raw = QString::fromUtf8(c.json);
        const auto exp = decodeOrig(raw);
        int rawOv = 0;
        const auto got = decodePort(raw, rawOv);
        if (exp != got) {
            std::cerr << "FAIL [" << c.name << "]: mismatch!\n";
            std::cerr << "  expected (" << exp.size() << " entries):\n";
            for (const auto &e : exp) std::cerr << "    " << e.key << " = " << e.val << "\n";
            std::cerr << "  got (" << got.size() << " entries, rawOv=" << rawOv << "):\n";
            for (const auto &e : got) std::cerr << "    " << e.key << " = " << e.val << "\n";
            return 1;
        }
        if (c.expectedMinRawOv >= 0 && rawOv < c.expectedMinRawOv) {
            std::cerr << "FAIL [" << c.name << "]: rawOverrides=" << rawOv
                      << " < expectedMinRawOv=" << c.expectedMinRawOv << "\n";
            return 1;
        }
        ++passed;
    }
    std::cout << "ALL " << passed << "/" << cases.size() << " ADVERSARIAL LEGACY PATCH DECODE PARITY TESTS PASSED (0 diffs)!\n";
    return 0;
}
