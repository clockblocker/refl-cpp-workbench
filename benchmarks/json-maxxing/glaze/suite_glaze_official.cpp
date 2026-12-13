#include "glaze_common.hpp"

#include <array>
#include <cmath>
#include <cstdint>
#include <map>
#include <optional>
#include <stdexcept>
#include <string>
#include <tuple>
#include <utility>
#include <variant>
#include <vector>

namespace json_maxxing::glaze_bench {

// =========================================================================
// 1. CITM Catalog (mirrors suite_official.cpp verbatim)
// =========================================================================
struct CitmArea {
  std::int64_t areaId = 0;
  std::vector<std::int64_t> blockIds;
};
struct CitmSeatCategory {
  std::vector<CitmArea> areas;
  std::int64_t seatCategoryId = 0;
};
struct CitmPrice {
  std::int64_t amount = 0;
  std::int64_t audienceSubCategoryId = 0;
  std::int64_t seatCategoryId = 0;
};
struct CitmEvent {
  std::optional<std::string> description;
  std::int64_t id = 0;
  std::optional<std::string> logo;
  std::string name;
  std::vector<std::int64_t> subTopicIds;
  std::optional<std::string> subjectCode;
  std::optional<std::string> subtitle;
  std::vector<std::int64_t> topicIds;
};
struct CitmPerformance {
  std::int64_t eventId = 0;
  std::int64_t id = 0;
  std::optional<std::string> logo;
  std::optional<std::string> name;
  std::vector<CitmPrice> prices;
  std::vector<CitmSeatCategory> seatCategories;
  std::optional<std::string> seatMapImage;
  std::int64_t start = 0;
  std::string venueCode;
};
struct CitmCatalog {
  std::map<std::string, std::string> areaNames;
  std::map<std::string, std::string> audienceSubCategoryNames;
  std::map<std::string, std::string> blockNames;
  std::map<std::string, CitmEvent> events;
  std::vector<CitmPerformance> performances;
  std::map<std::string, std::string> seatCategoryNames;
  std::map<std::string, std::string> subTopicNames;
  std::map<std::string, std::string> subjectNames;
  std::map<std::string, std::string> topicNames;
  std::map<std::string, std::vector<std::int64_t>> topicSubTopics;
  std::map<std::string, std::string> venueNames;
};

// =========================================================================
// 2. Canada (replaces 3 rfl::Literal<"..."> tags with single-value Glaze
//    enumerated tags so invalid tags are rejected on read)
// =========================================================================
namespace canada {
enum class PolygonTag : std::uint8_t { Polygon };
enum class FeatureTag : std::uint8_t { Feature };
enum class FeatureCollectionTag : std::uint8_t { FeatureCollection };

struct Property {
  std::string name;
};
struct Geometry {
  PolygonTag type = PolygonTag::Polygon;
  std::vector<std::vector<std::tuple<double, double>>> coordinates;
};
struct Feature {
  FeatureTag type = FeatureTag::Feature;
  Property properties;
  Geometry geometry;
};
struct FeatureCollection {
  FeatureCollectionTag type = FeatureCollectionTag::FeatureCollection;
  std::vector<Feature> features;
};
}  // namespace canada

// =========================================================================
// 3. Licenses (mirrors suite_official.cpp verbatim)
// =========================================================================
namespace licenses {
struct Identifier {
  std::string identifier;
  std::string scheme;
};
struct Link {
  std::string note;
  std::string url;
};
struct OtherName {
  std::string name;
  std::optional<std::string> note;
};
struct Text {
  std::string media_type;
  std::string title;
  std::string url;
};
struct License {
  std::string id;
  std::vector<Identifier> identifiers;
  std::vector<Link> links;
  std::string name;
  std::vector<OtherName> other_names;
  std::optional<std::string> superseded_by;
  std::vector<std::string> keywords;
  std::vector<Text> text;
};
struct Licenses {
  std::vector<License> licenses;
};
}  // namespace licenses

// =========================================================================
// 4. Person (mirrors suite_official.cpp verbatim)
// =========================================================================
namespace person_bench {
static const std::string kPersonJson = R"(
    {
        "first_name": "Homer",
        "last_name": "Simpson",
        "children": [
            {
                "first_name": "Bart",
                "last_name": "Simpson",
                "children": []
            },
            {
                "first_name": "Lisa",
                "last_name": "Simpson",
                "children": []
            },
            {
                "first_name": "Maggie",
                "last_name": "Simpson",
                "children": []
            }
        ]
    }
)";
struct Person {
  std::string first_name;
  std::string last_name;
  std::vector<Person> children;
};
}  // namespace person_bench

// =========================================================================
// 5. Record2 & Record16 (mirrors suite_official.cpp verbatim)
// =========================================================================
namespace parser_inlining {
struct Record2 {
  float field0 = 0;
  float field1 = 1;
  bool operator==(const Record2&) const = default;
};
struct Record16 {
  float field0 = 0;
  float field1 = 1;
  float field2 = 2;
  float field3 = 3;
  float field4 = 4;
  float field5 = 5;
  float field6 = 6;
  float field7 = 7;
  float field8 = 8;
  float field9 = 9;
  float field10 = 10;
  float field11 = 11;
  float field12 = 12;
  float field13 = 13;
  float field14 = 14;
  float field15 = 15;
  bool operator==(const Record16&) const = default;
};
template <class Record>
struct Data {
  std::vector<Record> records;
  bool operator==(const Data&) const = default;
};
template <class Record>
Data<Record> make_data(std::size_t n) {
  Data<Record> data;
  data.records.resize(n);
  for (std::size_t i = 0; i < n; ++i) {
    data.records[i].field0 = static_cast<float>(i) * 0.5f;
    data.records[i].field1 = -static_cast<float>(i) * 0.25f;
  }
  return data;
}
}  // namespace parser_inlining

// =========================================================================
// 6. TelemetryEnvelope (Tier 2: Glaze equivalents of rfl::Flatten,
//    rfl::Rename, rfl::TaggedUnion, rfl::ExtraFields, and rfl::Validator)
// =========================================================================
namespace telemetry {
enum class Severity { Trace, Debug, Info, Warn, Error };

struct Endpoint {
  std::string host;
  int port = 0;
  bool tls = true;
};

struct MetricSample {
  std::int64_t timestamp_ns = 0;
  double value = 0.0;
  std::optional<std::string> unit;
};

struct RetryPolicy {
  int max_attempts = 3;
  int backoff_ms = 50;
};

struct HttpAction {
  std::string method;
  std::string url;
  std::map<std::string, std::string> headers;
};

struct QueueAction {
  std::string topic;
  int partition = 0;
};

using Action = std::variant<HttpAction, QueueAction>;

struct ServiceMeta {
  std::string service_name;
  std::string version;
  Severity log_level = Severity::Info;
};

struct TelemetryEnvelope {
  ServiceMeta meta;
  Endpoint endpoint;
  RetryPolicy retry;
  Action action;
  std::vector<MetricSample> samples;
  std::optional<std::string> trace_id;
  std::map<std::string, std::string> tags;
};

TelemetryEnvelope make_fixture() {
  TelemetryEnvelope env{
      .meta = ServiceMeta{"bench-svc", "1.0.0", Severity::Info},
      .endpoint = Endpoint{"127.0.0.1", 9090, false},
      .retry = RetryPolicy{4, 100},
      .action = Action{QueueAction{"events.v2", 3}},
      .samples = {},
      .trace_id = "trace-99999",
      .tags = {},
  };
  env.samples.reserve(32);
  for (int i = 0; i < 32; ++i) {
    env.samples.push_back(MetricSample{
        1700000000000LL + i * 1000LL,
        static_cast<double>(i) * 3.14159,
        (i % 2 == 0) ? std::optional<std::string>("us") : std::nullopt,
    });
  }
  env.tags["cluster"] = "alpha";
  env.tags["rack"] = "r12";
  return env;
}
}  // namespace telemetry

}  // namespace json_maxxing::glaze_bench

// --- Glaze metadata specializations ---

template <>
struct glz::meta<json_maxxing::glaze_bench::canada::PolygonTag> {
  using enum json_maxxing::glaze_bench::canada::PolygonTag;
  static constexpr auto value = glz::enumerate(Polygon);
};

template <>
struct glz::meta<json_maxxing::glaze_bench::canada::FeatureTag> {
  using enum json_maxxing::glaze_bench::canada::FeatureTag;
  static constexpr auto value = glz::enumerate(Feature);
};

template <>
struct glz::meta<json_maxxing::glaze_bench::canada::FeatureCollectionTag> {
  using enum json_maxxing::glaze_bench::canada::FeatureCollectionTag;
  static constexpr auto value = glz::enumerate(FeatureCollection);
};

template <>
struct glz::meta<json_maxxing::glaze_bench::telemetry::Severity> {
  using enum json_maxxing::glaze_bench::telemetry::Severity;
  static constexpr auto value = glz::enumerate(Trace, Debug, Info, Warn, Error);
};

template <>
struct glz::meta<json_maxxing::glaze_bench::telemetry::Endpoint> {
  using T = json_maxxing::glaze_bench::telemetry::Endpoint;
  static constexpr auto valid_port = [](const T&, const int& p) noexcept -> bool {
    return p >= 1 && p <= 65535;
  };
  static constexpr auto value = glz::object(
      "host", &T::host,
      "port", glz::read_constraint<&T::port, valid_port, "port must be in [1, 65535]">,
      "tls", &T::tls);
};

template <>
struct glz::meta<json_maxxing::glaze_bench::telemetry::MetricSample> {
  using T = json_maxxing::glaze_bench::telemetry::MetricSample;
  static constexpr auto value = glz::object(
      "ts_ns", &T::timestamp_ns,
      "value", &T::value,
      "unit", &T::unit);
};

template <>
struct glz::meta<json_maxxing::glaze_bench::telemetry::Action> {
  static constexpr std::string_view tag = "kind";
  static constexpr auto ids = std::array{"HttpAction", "QueueAction"};
};

template <>
struct glz::meta<json_maxxing::glaze_bench::telemetry::TelemetryEnvelope> {
  using T = json_maxxing::glaze_bench::telemetry::TelemetryEnvelope;
  static constexpr auto value = glz::object(
      "service_name", [](auto&& self) -> auto& { return self.meta.service_name; },
      "version", [](auto&& self) -> auto& { return self.meta.version; },
      "log_level", [](auto&& self) -> auto& { return self.meta.log_level; },
      "endpoint", &T::endpoint,
      "retry", &T::retry,
      "action", &T::action,
      "samples", &T::samples,
      "trace_id", &T::trace_id);
  static constexpr auto unknown_read = &T::tags;
  static constexpr auto unknown_write = &T::tags;
};

namespace json_maxxing::glaze_bench {
namespace {

struct OfficialFixtures {
  std::string citm_raw;
  CitmCatalog citm_obj;
  std::string citm_ser;

  std::string canada_raw;
  canada::FeatureCollection canada_obj;
  std::string canada_ser;

  std::string licenses_raw;
  licenses::Licenses licenses_obj;
  std::string licenses_ser;

  person_bench::Person person_obj;
  std::string person_ser;

  parser_inlining::Data<parser_inlining::Record2> rec2_obj;
  std::string rec2_ser;
  parser_inlining::Data<parser_inlining::Record16> rec16_obj;
  std::string rec16_ser;

  std::optional<telemetry::TelemetryEnvelope> tel_obj;
  std::string tel_ser;
};

OfficialFixtures g_fix;

}  // namespace

void init_glaze_official(const SuitePaths& paths) {
  // 1. CITM
  g_fix.citm_raw = read_file_all(paths.citm_json);
  g_fix.citm_obj = read_checked<kReadOpts, CitmCatalog>(g_fix.citm_raw, "citm");
  if (g_fix.citm_obj.events.empty() || g_fix.citm_obj.performances.empty() ||
      g_fix.citm_obj.areaNames.empty()) {
    throw std::runtime_error("citm parsed empty collections");
  }
  g_fix.citm_ser = write_checked<kWriteOpts>(g_fix.citm_obj, "citm");
  auto citm_re = read_checked<kReadOpts, CitmCatalog>(g_fix.citm_ser, "citm_rt");
  if (citm_re.events.size() != g_fix.citm_obj.events.size() ||
      citm_re.performances.size() != g_fix.citm_obj.performances.size() ||
      citm_re.areaNames.size() != g_fix.citm_obj.areaNames.size() ||
      citm_re.venueNames.size() != g_fix.citm_obj.venueNames.size()) {
    throw std::runtime_error("citm round-trip mismatch");
  }
  const std::string citm_hash = fnv1a_64_hex(g_fix.citm_ser);

  // 2. Canada
  g_fix.canada_raw = read_file_all(paths.canada_json);
  g_fix.canada_obj = read_checked<kReadOpts, canada::FeatureCollection>(g_fix.canada_raw, "canada");
  if (g_fix.canada_obj.features.empty() ||
      g_fix.canada_obj.features[0].geometry.coordinates.empty() ||
      g_fix.canada_obj.features[0].properties.name.empty()) {
    throw std::runtime_error("canada parsed empty features/coordinates");
  }
  // Verify invalid literal tag is rejected
  {
    canada::Geometry bad_geo{};
    const std::string bad_json = R"({"type":"Point","coordinates":[]})";
    auto bad_ec = glz::read<kReadOpts>(bad_geo, bad_json);
    if (!bad_ec) {
      throw std::runtime_error("canada literal tag validation failed to reject 'Point'");
    }
  }
  g_fix.canada_ser = write_checked<kWriteOpts>(g_fix.canada_obj, "canada");
  auto can_re = read_checked<kReadOpts, canada::FeatureCollection>(g_fix.canada_ser, "canada_rt");
  if (can_re.features.size() != g_fix.canada_obj.features.size() ||
      can_re.features[0].geometry.coordinates.size() !=
          g_fix.canada_obj.features[0].geometry.coordinates.size()) {
    throw std::runtime_error("canada round-trip mismatch");
  }
  const std::string can_hash = fnv1a_64_hex(g_fix.canada_ser);

  // 3. Licenses
  g_fix.licenses_raw = read_file_all(paths.licenses_json);
  g_fix.licenses_obj = read_checked<kReadOpts, licenses::Licenses>(g_fix.licenses_raw, "licenses");
  if (g_fix.licenses_obj.licenses.empty() || g_fix.licenses_obj.licenses[0].id.empty()) {
    throw std::runtime_error("licenses parsed empty list");
  }
  g_fix.licenses_ser = write_checked<kWriteOpts>(g_fix.licenses_obj, "licenses");
  auto lic_re = read_checked<kReadOpts, licenses::Licenses>(g_fix.licenses_ser, "licenses_rt");
  if (lic_re.licenses.size() != g_fix.licenses_obj.licenses.size() ||
      lic_re.licenses[0].id != g_fix.licenses_obj.licenses[0].id ||
      lic_re.licenses[0].name != g_fix.licenses_obj.licenses[0].name) {
    throw std::runtime_error("licenses round-trip mismatch");
  }
  const std::string lic_hash = fnv1a_64_hex(g_fix.licenses_ser);

  // 4. Person
  g_fix.person_obj = read_checked<kReadOpts, person_bench::Person>(person_bench::kPersonJson, "person");
  if (g_fix.person_obj.first_name != "Homer" || g_fix.person_obj.last_name != "Simpson" ||
      g_fix.person_obj.children.size() != 3 ||
      g_fix.person_obj.children[0].first_name != "Bart") {
    throw std::runtime_error("person parsed unexpected fields");
  }
  g_fix.person_ser = write_checked<kWriteOpts>(g_fix.person_obj, "person");
  auto per_re = read_checked<kReadOpts, person_bench::Person>(g_fix.person_ser, "person_rt");
  if (per_re.first_name != "Homer" || per_re.children.size() != 3) {
    throw std::runtime_error("person round-trip mismatch");
  }
  const std::string per_hash = fnv1a_64_hex(g_fix.person_ser);

  // 5. Record2 & Record16 (10,000 records each)
  g_fix.rec2_obj = parser_inlining::make_data<parser_inlining::Record2>(10000);
  g_fix.rec2_ser = write_checked<kWriteOpts>(g_fix.rec2_obj, "record2");
  auto rec2_re = read_checked<kReadOpts, parser_inlining::Data<parser_inlining::Record2>>(
      g_fix.rec2_ser, "record2_rt");
  if (!(rec2_re == g_fix.rec2_obj)) {
    throw std::runtime_error("record2 round-trip mismatch");
  }
  const std::string rec2_hash = fnv1a_64_hex(g_fix.rec2_ser);

  g_fix.rec16_obj = parser_inlining::make_data<parser_inlining::Record16>(10000);
  g_fix.rec16_ser = write_checked<kWriteOpts>(g_fix.rec16_obj, "record16");
  auto rec16_re = read_checked<kReadOpts, parser_inlining::Data<parser_inlining::Record16>>(
      g_fix.rec16_ser, "record16_rt");
  if (!(rec16_re == g_fix.rec16_obj)) {
    throw std::runtime_error("record16 round-trip mismatch");
  }
  const std::string rec16_hash = fnv1a_64_hex(g_fix.rec16_ser);

  // 6. Telemetry (Tier 2: Flatten + Rename + TaggedUnion + ExtraFields + Validator)
  g_fix.tel_obj = telemetry::make_fixture();
  g_fix.tel_ser = write_checked<kWriteOpts>(*g_fix.tel_obj, "telemetry");
  // Verify wire-format properties: flattened keys, renamed ts_ns, tagged kind, omitted null unit, extra tags
  if (g_fix.tel_ser.find("\"service_name\":\"bench-svc\"") == std::string::npos ||
      g_fix.tel_ser.find("\"ts_ns\":1700000000000") == std::string::npos ||
      g_fix.tel_ser.find("\"kind\":\"QueueAction\"") == std::string::npos ||
      g_fix.tel_ser.find("\"cluster\":\"alpha\"") == std::string::npos ||
      g_fix.tel_ser.find("\"rack\":\"r12\"") == std::string::npos ||
      g_fix.tel_ser.find("\"unit\":null") != std::string::npos) {
    throw std::runtime_error("telemetry serialized wire format mismatch: " + g_fix.tel_ser);
  }
  auto tel_re = read_checked<kReadAllowUnknownOpts, telemetry::TelemetryEnvelope>(
      g_fix.tel_ser, "telemetry_rt");
  if (tel_re.meta.service_name != "bench-svc" ||
      tel_re.meta.version != "1.0.0" ||
      tel_re.meta.log_level != telemetry::Severity::Info ||
      tel_re.endpoint.host != "127.0.0.1" ||
      tel_re.endpoint.port != 9090 ||
      tel_re.endpoint.tls != false ||
      tel_re.retry.max_attempts != 4 ||
      tel_re.retry.backoff_ms != 100 ||
      !std::holds_alternative<telemetry::QueueAction>(tel_re.action) ||
      std::get<telemetry::QueueAction>(tel_re.action).topic != "events.v2" ||
      std::get<telemetry::QueueAction>(tel_re.action).partition != 3 ||
      tel_re.samples.size() != 32 ||
      tel_re.samples[0].timestamp_ns != 1700000000000LL ||
      tel_re.samples[0].unit != std::optional<std::string>("us") ||
      tel_re.samples[1].unit.has_value() ||
      std::abs(tel_re.samples[1].value - 3.14159) > 1e-9 ||
      tel_re.trace_id != std::optional<std::string>("trace-99999") ||
      tel_re.tags.size() != 2 ||
      tel_re.tags.at("cluster") != "alpha" ||
      tel_re.tags.at("rack") != "r12") {
    throw std::runtime_error("telemetry round-trip field mismatch");
  }
  // Verify Endpoint port validator enforces [1, 65535] on read
  {
    telemetry::Endpoint bad_ep{};
    const std::string bad_low = R"({"host":"127.0.0.1","port":0,"tls":false})";
    const std::string bad_high = R"({"host":"127.0.0.1","port":65536,"tls":false})";
    if (!glz::read<kReadOpts>(bad_ep, bad_low) || !glz::read<kReadOpts>(bad_ep, bad_high)) {
      throw std::runtime_error("telemetry Endpoint port validator failed to reject out-of-range port");
    }
  }
  const std::string tel_hash = fnv1a_64_hex(g_fix.tel_ser);

  // Register 14 workloads (7 read + 7 write)
  add_case("citm_read", "official", "official", "read",
           static_cast<double>(g_fix.citm_raw.size()), citm_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               CitmCatalog r{};
               auto ec = glz::read<kReadOpts>(r, g_fix.citm_raw);
               if (!ec) sink += r.performances.size();
             }
             return sink;
           });
  add_case("citm_write", "official", "official", "write",
           static_cast<double>(g_fix.citm_ser.size()), citm_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto s = glz::write_json(g_fix.citm_obj);
               if (s) sink += s->size();
             }
             return sink;
           });

  add_case("canada_read", "official", "official", "read",
           static_cast<double>(g_fix.canada_raw.size()), can_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               canada::FeatureCollection r{};
               auto ec = glz::read<kReadOpts>(r, g_fix.canada_raw);
               if (!ec) sink += r.features.size();
             }
             return sink;
           });
  add_case("canada_write", "official", "official", "write",
           static_cast<double>(g_fix.canada_ser.size()), can_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto s = glz::write_json(g_fix.canada_obj);
               if (s) sink += s->size();
             }
             return sink;
           });

  add_case("licenses_read", "official", "official", "read",
           static_cast<double>(g_fix.licenses_raw.size()), lic_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               licenses::Licenses r{};
               auto ec = glz::read<kReadOpts>(r, g_fix.licenses_raw);
               if (!ec) sink += r.licenses.size();
             }
             return sink;
           });
  add_case("licenses_write", "official", "official", "write",
           static_cast<double>(g_fix.licenses_ser.size()), lic_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto s = glz::write_json(g_fix.licenses_obj);
               if (s) sink += s->size();
             }
             return sink;
           });

  add_case("person_read", "official", "official", "read",
           static_cast<double>(person_bench::kPersonJson.size()), per_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               person_bench::Person r{};
               auto ec = glz::read<kReadOpts>(r, person_bench::kPersonJson);
               if (!ec) sink += r.children.size();
             }
             return sink;
           });
  add_case("person_write", "official", "official", "write",
           static_cast<double>(g_fix.person_ser.size()), per_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto s = glz::write_json(g_fix.person_obj);
               if (s) sink += s->size();
             }
             return sink;
           });

  add_case("record2_read", "official", "official", "read",
           static_cast<double>(g_fix.rec2_ser.size()), rec2_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               parser_inlining::Data<parser_inlining::Record2> r{};
               auto ec = glz::read<kReadOpts>(r, g_fix.rec2_ser);
               if (!ec) sink += r.records.size();
             }
             return sink;
           });
  add_case("record2_write", "official", "official", "write",
           static_cast<double>(g_fix.rec2_ser.size()), rec2_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto s = glz::write_json(g_fix.rec2_obj);
               if (s) sink += s->size();
             }
             return sink;
           });

  add_case("record16_read", "official", "official", "read",
           static_cast<double>(g_fix.rec16_ser.size()), rec16_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               parser_inlining::Data<parser_inlining::Record16> r{};
               auto ec = glz::read<kReadOpts>(r, g_fix.rec16_ser);
               if (!ec) sink += r.records.size();
             }
             return sink;
           });
  add_case("record16_write", "official", "official", "write",
           static_cast<double>(g_fix.rec16_ser.size()), rec16_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto s = glz::write_json(g_fix.rec16_obj);
               if (s) sink += s->size();
             }
             return sink;
           });

  add_case("telemetry_read", "synthetic", "synthetic", "read",
           static_cast<double>(g_fix.tel_ser.size()), tel_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               telemetry::TelemetryEnvelope r{};
               auto ec = glz::read<kReadAllowUnknownOpts>(r, g_fix.tel_ser);
               if (!ec) sink += r.samples.size();
             }
             return sink;
           });
  add_case("telemetry_write", "synthetic", "synthetic", "write",
           static_cast<double>(g_fix.tel_ser.size()), tel_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto s = glz::write_json(*g_fix.tel_obj);
               if (s) sink += s->size();
             }
             return sink;
           });
}

}  // namespace json_maxxing::glaze_bench
