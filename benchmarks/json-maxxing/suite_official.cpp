#include "suite_internal.hpp"

#include <rfl.hpp>
#include <rfl/json.hpp>

#include <cstdint>
#include <map>
#include <optional>
#include <stdexcept>
#include <string>
#include <tuple>
#include <utility>
#include <vector>

namespace json_maxxing {
namespace {

// =========================================================================
// 1. CITM Catalog (verbatim benchmarks/src/citm_bench.cpp)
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
// 2. Canada (verbatim benchmarks/json/canada.cpp)
// =========================================================================
namespace canada {
struct Property {
  std::string name;
};
struct Geometry {
  rfl::Literal<"Polygon"> type;
  std::vector<std::vector<std::tuple<double, double>>> coordinates;
};
struct Feature {
  rfl::Literal<"Feature"> type;
  Property properties;
  Geometry geometry;
};
struct FeatureCollection {
  rfl::Literal<"FeatureCollection"> type;
  std::vector<Feature> features;
};
}  // namespace canada

// =========================================================================
// 3. Licenses (verbatim benchmarks/json/licenses.cpp)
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
// 4. Person (verbatim benchmarks/json/person.cpp)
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
// 5. Record2 & Record16 (verbatim benchmarks/all/parser_inlining.hpp)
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
// 6. TelemetryEnvelope (verbatim benchmarks/src/bench_common.hpp)
// =========================================================================
namespace telemetry {
enum class Severity { Trace, Debug, Info, Warn, Error };
struct Endpoint {
  std::string host;
  rfl::Validator<int, rfl::Minimum<1>, rfl::Maximum<65535>> port;
  bool tls = true;
};
struct MetricSample {
  rfl::Rename<"ts_ns", std::int64_t> timestamp_ns;
  double value;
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
using Action = rfl::TaggedUnion<"kind", HttpAction, QueueAction>;
struct ServiceMeta {
  std::string service_name;
  std::string version;
  Severity log_level = Severity::Info;
};
struct TelemetryEnvelope {
  rfl::Flatten<ServiceMeta> meta;
  Endpoint endpoint;
  RetryPolicy retry;
  Action action;
  std::vector<MetricSample> samples;
  std::optional<std::string> trace_id;
  rfl::ExtraFields<std::string> tags;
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

void init_official(const SuitePaths& paths) {
  // 1. CITM
  g_fix.citm_raw = read_file_all(paths.citm_json);
  auto citm_r = rfl::json::read<CitmCatalog>(g_fix.citm_raw);
  if (!citm_r) {
    throw std::runtime_error("citm read failed: " + citm_r.error().what());
  }
  g_fix.citm_obj = std::move(*citm_r);
  g_fix.citm_ser = rfl::json::write(g_fix.citm_obj);
  auto citm_re = rfl::json::read<CitmCatalog>(g_fix.citm_ser);
  if (!citm_re || citm_re->events.size() != g_fix.citm_obj.events.size() ||
      citm_re->performances.size() != g_fix.citm_obj.performances.size()) {
    throw std::runtime_error("citm round-trip mismatch");
  }
  const std::string citm_hash = fnv1a_64_hex(g_fix.citm_ser);

  // 2. Canada
  g_fix.canada_raw = read_file_all(paths.canada_json);
  auto can_r = rfl::json::read<canada::FeatureCollection>(g_fix.canada_raw);
  if (!can_r) {
    throw std::runtime_error("canada read failed: " + can_r.error().what());
  }
  g_fix.canada_obj = std::move(*can_r);
  g_fix.canada_ser = rfl::json::write(g_fix.canada_obj);
  auto can_re = rfl::json::read<canada::FeatureCollection>(g_fix.canada_ser);
  if (!can_re || can_re->features.size() != g_fix.canada_obj.features.size()) {
    throw std::runtime_error("canada round-trip mismatch");
  }
  const std::string can_hash = fnv1a_64_hex(g_fix.canada_ser);

  // 3. Licenses
  g_fix.licenses_raw = read_file_all(paths.licenses_json);
  auto lic_r = rfl::json::read<licenses::Licenses>(g_fix.licenses_raw);
  if (!lic_r) {
    throw std::runtime_error("licenses read failed: " + lic_r.error().what());
  }
  g_fix.licenses_obj = std::move(*lic_r);
  g_fix.licenses_ser = rfl::json::write(g_fix.licenses_obj);
  auto lic_re = rfl::json::read<licenses::Licenses>(g_fix.licenses_ser);
  if (!lic_re || lic_re->licenses.size() != g_fix.licenses_obj.licenses.size()) {
    throw std::runtime_error("licenses round-trip mismatch");
  }
  const std::string lic_hash = fnv1a_64_hex(g_fix.licenses_ser);

  // 4. Person
  auto per_r = rfl::json::read<person_bench::Person>(person_bench::kPersonJson);
  if (!per_r || per_r->children.size() != 3) {
    throw std::runtime_error("person read failed");
  }
  g_fix.person_obj = std::move(*per_r);
  g_fix.person_ser = rfl::json::write(g_fix.person_obj);
  const std::string per_hash = fnv1a_64_hex(g_fix.person_ser);

  // 5. Record2 & Record16 (10,000 records each)
  g_fix.rec2_obj = parser_inlining::make_data<parser_inlining::Record2>(10000);
  g_fix.rec2_ser = rfl::json::write(g_fix.rec2_obj);
  auto rec2_re = rfl::json::read<parser_inlining::Data<parser_inlining::Record2>>(g_fix.rec2_ser);
  if (!rec2_re || !(*rec2_re == g_fix.rec2_obj)) {
    throw std::runtime_error("record2 round-trip mismatch");
  }
  const std::string rec2_hash = fnv1a_64_hex(g_fix.rec2_ser);

  g_fix.rec16_obj = parser_inlining::make_data<parser_inlining::Record16>(10000);
  g_fix.rec16_ser = rfl::json::write(g_fix.rec16_obj);
  auto rec16_re = rfl::json::read<parser_inlining::Data<parser_inlining::Record16>>(g_fix.rec16_ser);
  if (!rec16_re || !(*rec16_re == g_fix.rec16_obj)) {
    throw std::runtime_error("record16 round-trip mismatch");
  }
  const std::string rec16_hash = fnv1a_64_hex(g_fix.rec16_ser);

  // 6. Telemetry
  g_fix.tel_obj = telemetry::make_fixture();
  g_fix.tel_ser = rfl::json::write(*g_fix.tel_obj);
  auto tel_re = rfl::json::read<telemetry::TelemetryEnvelope>(g_fix.tel_ser);
  if (!tel_re || tel_re->samples.size() != 32) {
    throw std::runtime_error("telemetry round-trip mismatch");
  }
  const std::string tel_hash = fnv1a_64_hex(g_fix.tel_ser);

  // Register 14 workloads (7 read + 7 write)
  add_case("citm_read", "official", "official", "read",
           static_cast<double>(g_fix.citm_raw.size()), citm_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r = rfl::json::read<CitmCatalog>(g_fix.citm_raw);
               sink += r->performances.size();
             }
             return sink;
           });
  add_case("citm_write", "official", "official", "write",
           static_cast<double>(g_fix.citm_ser.size()), citm_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               sink += RFL_BENCH_WRITE_LEN(g_fix.citm_obj, buf);
             }
             return sink;
           });

  add_case("canada_read", "official", "official", "read",
           static_cast<double>(g_fix.canada_raw.size()), can_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r = rfl::json::read<canada::FeatureCollection>(g_fix.canada_raw);
               sink += r->features.size();
             }
             return sink;
           });
  add_case("canada_write", "official", "official", "write",
           static_cast<double>(g_fix.canada_ser.size()), can_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               sink += RFL_BENCH_WRITE_LEN(g_fix.canada_obj, buf);
             }
             return sink;
           });

  add_case("licenses_read", "official", "official", "read",
           static_cast<double>(g_fix.licenses_raw.size()), lic_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r = rfl::json::read<licenses::Licenses>(g_fix.licenses_raw);
               sink += r->licenses.size();
             }
             return sink;
           });
  add_case("licenses_write", "official", "official", "write",
           static_cast<double>(g_fix.licenses_ser.size()), lic_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               sink += RFL_BENCH_WRITE_LEN(g_fix.licenses_obj, buf);
             }
             return sink;
           });

  add_case("person_read", "official", "official", "read",
           static_cast<double>(person_bench::kPersonJson.size()), per_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r = rfl::json::read<person_bench::Person>(person_bench::kPersonJson);
               sink += r->children.size();
             }
             return sink;
           });
  add_case("person_write", "official", "official", "write",
           static_cast<double>(g_fix.person_ser.size()), per_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               sink += RFL_BENCH_WRITE_LEN(g_fix.person_obj, buf);
             }
             return sink;
           });

  add_case("record2_read", "official", "official", "read",
           static_cast<double>(g_fix.rec2_ser.size()), rec2_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r = rfl::json::read<parser_inlining::Data<parser_inlining::Record2>>(
                   g_fix.rec2_ser);
               sink += r->records.size();
             }
             return sink;
           });
  add_case("record2_write", "official", "official", "write",
           static_cast<double>(g_fix.rec2_ser.size()), rec2_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               sink += RFL_BENCH_WRITE_LEN(g_fix.rec2_obj, buf);
             }
             return sink;
           });

  add_case("record16_read", "official", "official", "read",
           static_cast<double>(g_fix.rec16_ser.size()), rec16_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r = rfl::json::read<parser_inlining::Data<parser_inlining::Record16>>(
                   g_fix.rec16_ser);
               sink += r->records.size();
             }
             return sink;
           });
  add_case("record16_write", "official", "official", "write",
           static_cast<double>(g_fix.rec16_ser.size()), rec16_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               sink += RFL_BENCH_WRITE_LEN(g_fix.rec16_obj, buf);
             }
             return sink;
           });

  add_case("telemetry_read", "synthetic", "synthetic", "read",
           static_cast<double>(g_fix.tel_ser.size()), tel_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r = rfl::json::read<telemetry::TelemetryEnvelope>(g_fix.tel_ser);
               sink += r->samples.size();
             }
             return sink;
           });
  add_case("telemetry_write", "synthetic", "synthetic", "write",
           static_cast<double>(g_fix.tel_ser.size()), tel_hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             std::string buf;
             for (int i = 0; i < iters; ++i) {
               sink += RFL_BENCH_WRITE_LEN(*g_fix.tel_obj, buf);
             }
             return sink;
           });
}

}  // namespace json_maxxing
