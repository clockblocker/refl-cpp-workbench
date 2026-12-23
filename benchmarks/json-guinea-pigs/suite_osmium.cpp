#include "suite_internal.hpp"

// 100% verbatim unmodified header from clockblocker/osmium-tool#3!
#include "upstream_refs/osmium_extract_config.hpp"

#include <cmath>
#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace json_guinea_pigs {
namespace {

struct OsmiumFixtures {
  std::string raw_json;
  std::optional<osmium_extract::ExtractConfig> obj;
  std::string ser_json;
};

OsmiumFixtures g_osmium;

osmium_extract::ExtractConfig augment_with_polygons(osmium_extract::ExtractConfig base) {
  // Add 8 realistic geographic polygon/multipolygon extracts (32 vertices per ring)
  // to stress nested double coordinate parsing + Size/Minimum/Maximum validators
  // + NoExtraFields on top of the verbatim osmium_extracts.json fixture.
  for (int e = 0; e < 8; ++e) {
    const double base_lon = -120.0 + e * 25.0;
    const double base_lat = -30.0 + e * 10.0;
    std::vector<osmium_extract::Coordinate> ring_pts;
    ring_pts.reserve(33);
    for (int k = 0; k < 32; ++k) {
      const double ang = (2.0 * 3.14159265358979323846 * k) / 32.0;
      const double lon = base_lon + 2.5 * std::cos(ang);
      const double lat = base_lat + 1.5 * std::sin(ang);
      ring_pts.push_back(osmium_extract::Coordinate{lon, lat});
    }
    ring_pts.push_back(ring_pts.front());

    osmium_extract::Ring ring(std::move(ring_pts));
    osmium_extract::InlinePolygon poly(std::vector<osmium_extract::Ring>{std::move(ring)});

    osmium_extract::ExtractItemConfig item{
        .output = "region_" + std::to_string(e) + ".osm.pbf",
        .output_format = std::string("pbf"),
        .description = std::string("Validated inline polygon extract #" + std::to_string(e)),
        .bbox = std::nullopt,
        .polygon = std::nullopt,
        .multipolygon = std::nullopt,
        .output_header = std::nullopt,
    };
    if (e % 2 == 0) {
      item.polygon = osmium_extract::PolygonSpec{std::move(poly)};
    } else {
      item.multipolygon = osmium_extract::MultiPolygonSpec{
          osmium_extract::InlineMultiPolygon(std::vector<osmium_extract::InlinePolygon>{std::move(poly)})};
    }
    base.extracts.value().push_back(std::move(item));
  }
  return base;
}

}  // namespace

void init_osmium(const SuitePaths& paths) {
  const std::string example_raw = read_file_all(join_path(paths.data_dir, "osmium_extracts.json"));
  auto parsed = osmium_extract::read_extract_config(example_raw);
  if (!parsed) {
    throw std::runtime_error("osmium_extracts.json read failed: " + parsed.error().what());
  }
  g_osmium.obj = augment_with_polygons(std::move(*parsed));
  g_osmium.ser_json = rfl::json::write(*g_osmium.obj);
  g_osmium.raw_json = g_osmium.ser_json;

  auto reparsed = osmium_extract::read_extract_config(g_osmium.raw_json);
  if (!reparsed || reparsed->extracts.value().size() != g_osmium.obj->extracts.value().size()) {
    throw std::runtime_error("osmium ExtractConfig round-trip mismatch");
  }
  const std::string hash = fnv1a_64_hex(g_osmium.ser_json);

  add_case("osmium_extract_read", "guinea-pig", "osmium-tool", "read",
           static_cast<double>(g_osmium.raw_json.size()), hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               auto r = osmium_extract::read_extract_config(g_osmium.raw_json);
               sink += r->extracts.value().size();
             }
             return sink;
           });

  add_case("osmium_extract_write", "guinea-pig", "osmium-tool", "write",
           static_cast<double>(g_osmium.ser_json.size()), hash,
           [](int iters) -> uint64_t {
             uint64_t sink = 0;
             for (int i = 0; i < iters; ++i) {
               sink += rfl::json::write(*g_osmium.obj).size();
             }
             return sink;
           });
}

}  // namespace json_guinea_pigs
