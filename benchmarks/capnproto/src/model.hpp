#pragma once

#include <bit>
#include <charconv>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <map>
#include <optional>
#include <string>
#include <string_view>
#include <variant>
#include <vector>

namespace wb_capnp {

enum class ZoneKind { inbound, sorting, packing, outbound };

enum class ParcelState { routed, delayed, rerouted, held };

struct KeyVal {
  std::string key;
  std::string val;
  bool operator==(const KeyVal&) const = default;
};

struct FacilityHeader {
  std::string facility_id;
  std::string region;
  std::string firmware_rev;
  std::uint64_t shift_start_us = 0;
  std::uint64_t shift_end_us = 0;
  std::map<std::string, std::string> labels;
  bool operator==(const FacilityHeader&) const = default;
};

struct CatalogEntry {
  std::uint32_t id = 0;
  std::string code;
  std::string aisle;
  ZoneKind zone_kind = ZoneKind::inbound;
  bool operator==(const CatalogEntry&) const = default;
};

struct TransferNote {
  std::uint32_t from_chute = 0;
  std::uint32_t to_chute = 0;
  std::uint32_t distance_mm = 0;
  bool operator==(const TransferNote&) const = default;
};

struct AuditNote {
  std::uint32_t inspector_id = 0;
  double score = 0.0;
  bool passed = false;
  bool operator==(const AuditNote&) const = default;
};

struct HoldNote {
  std::uint32_t reason_code = 0;
  std::uint64_t retry_after_us = 0;
  bool escalated = false;
  bool operator==(const HoldNote&) const = default;
};

using ParcelNote = std::variant<TransferNote, AuditNote, HoldNote>;

struct ParcelEvent {
  std::uint64_t record_id = 0;
  std::uint64_t parent_id = 0;
  std::uint64_t enter_us = 0;
  std::uint64_t dwell_us = 0;
  std::uint32_t catalog_idx = 0;
  std::uint32_t chute_id = 0;
  std::uint32_t tier = 0;
  ParcelState state = ParcelState::routed;
  double weight_kg = 0.0;
  bool priority = false;
  std::optional<std::string> barcode;
  ParcelNote note;
  std::vector<KeyVal> tags;
  bool operator==(const ParcelEvent&) const = default;
};

struct BeltReading {
  std::uint64_t tick_us = 0;
  std::uint32_t sensor_idx = 0;
  std::uint32_t load_grams = 0;
  float speed_mmps = 0.0f;
  float temp_c = 0.0f;
  bool operator==(const BeltReading&) const = default;
};

struct LaneBatch {
  std::uint32_t lane_id = 0;
  std::string lane_name;
  bool active = true;
  std::vector<ParcelEvent> records;
  std::vector<BeltReading> readings;
  bool operator==(const LaneBatch&) const = default;
};

struct LogisticsBatch {
  FacilityHeader header;
  std::vector<CatalogEntry> catalog;
  std::vector<LaneBatch> lanes;
  bool operator==(const LogisticsBatch&) const = default;
};

struct FlatReadingsBatch {
  std::uint64_t batch_id = 0;
  std::string facility_code;
  std::vector<BeltReading> readings;
  bool operator==(const FlatReadingsBatch&) const = default;
};

struct BatchDigest {
  std::uint64_t hash = 14695981039346656037ULL;
  std::uint64_t record_count = 0;
  std::uint64_t reading_count = 0;
  std::uint64_t total_dwell_us = 0;

  bool operator==(const BatchDigest&) const = default;

  void mix_u64(std::uint64_t v) noexcept {
    hash ^= v;
    hash *= 1099511628211ULL;
  }

  void mix_u32(std::uint32_t v) noexcept { mix_u64(static_cast<std::uint64_t>(v)); }

  void mix_i32(std::int32_t v) noexcept {
    mix_u32(static_cast<std::uint32_t>(v));
  }

  void mix_f64(double v) noexcept { mix_u64(std::bit_cast<std::uint64_t>(v)); }

  void mix_f32(float v) noexcept { mix_u32(std::bit_cast<std::uint32_t>(v)); }

  void mix_bool(bool v) noexcept { mix_u64(v ? 1ULL : 0ULL); }

  void mix_str(std::string_view s) noexcept {
    mix_u64(static_cast<std::uint64_t>(s.size()));
    for (unsigned char c : s) {
      hash ^= static_cast<std::uint64_t>(c);
      hash *= 1099511628211ULL;
    }
  }

  void mix_bytes(const void* data, std::size_t len) noexcept {
    mix_u64(static_cast<std::uint64_t>(len));
    const auto* p = static_cast<const unsigned char*>(data);
    for (std::size_t i = 0; i < len; ++i) {
      hash ^= static_cast<std::uint64_t>(p[i]);
      hash *= 1099511628211ULL;
    }
  }
};

struct ScaleSpec {
  const char* name;
  std::size_t lanes;
  std::size_t catalog_size;
  std::size_t total_records;
  std::size_t total_readings;
  std::size_t flat_readings;
};

inline std::uint64_t splitmix64(std::uint64_t& state) noexcept {
  std::uint64_t z = (state += 0x9e3779b97f4a7c15ULL);
  z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
  z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
  return z ^ (z >> 31);
}

inline std::string_view fmt_sku_code(char (&buf)[48], std::size_t i) noexcept {
  char* p = buf;
  std::memcpy(p, "SKU-", 4);
  p += 4;
  p = std::to_chars(p, buf + sizeof(buf), 100000 + i).ptr;
  std::memcpy(p, "-Z", 2);
  p += 2;
  p = std::to_chars(p, buf + sizeof(buf), i % 16).ptr;
  return std::string_view(buf, static_cast<std::size_t>(p - buf));
}

inline std::string_view fmt_lane_name(char (&buf)[48],
                                      std::uint32_t lane_id) noexcept {
  char* p = buf;
  std::memcpy(p, "conveyor-lane-", 14);
  p += 14;
  p = std::to_chars(p, buf + sizeof(buf), lane_id).ptr;
  return std::string_view(buf, static_cast<std::size_t>(p - buf));
}

inline std::string_view fmt_barcode(char (&buf)[48], std::uint32_t lane_id,
                                    std::uint64_t rec_id) noexcept {
  char* p = buf;
  std::memcpy(p, "PKG-", 4);
  p += 4;
  p = std::to_chars(p, buf + sizeof(buf), lane_id).ptr;
  *p++ = '-';
  p = std::to_chars(p, buf + sizeof(buf), rec_id).ptr;
  return std::string_view(buf, static_cast<std::size_t>(p - buf));
}

inline LogisticsBatch make_logistics_batch(const ScaleSpec& spec,
                                           std::uint64_t seed = 0x51a7c0deULL) {
  std::uint64_t rng = seed ^ (spec.total_records * 0x100000001b3ULL);
  const std::uint64_t base_us = 1733000000000000ULL;

  LogisticsBatch batch;
  batch.header = FacilityHeader{
      .facility_id = "HUB-DE-04",
      .region = "eu-central-2",
      .firmware_rev = "4.18.2-rc1",
      .shift_start_us = base_us,
      .shift_end_us = base_us + 28800ULL * 1000000ULL,
      .labels =
          {
              {"building", "north-annex"},
              {"conveyor_gen", "mk4"},
              {"operator_group", "shift-b"},
              {"run_profile", spec.name},
              {"sorter_mode", "high-throughput"},
              {"weather_zone", "temperate"},
          },
  };

  static constexpr const char* kAisles[] = {"A1", "A2", "B1", "B2",
                                            "C1", "C2", "D1", "D2"};
  static constexpr const char* kTagKeys[] = {"carrier", "bay", "route",
                                             "batch", "hazmat", "pallet"};
  static constexpr const char* kTagVals[] = {"dhl", "ups", "fedex", "express",
                                             "std", "bulk", "fragile", "cold"};

  batch.catalog.reserve(spec.catalog_size);
  for (std::size_t i = 0; i < spec.catalog_size; ++i) {
    batch.catalog.push_back(CatalogEntry{
        .id = static_cast<std::uint32_t>(i),
        .code = "SKU-" + std::to_string(100000 + i) + "-Z" +
                std::to_string(i % 16),
        .aisle = kAisles[i % 8],
        .zone_kind = static_cast<ZoneKind>(i % 4),
    });
  }

  batch.lanes.reserve(spec.lanes);
  const std::size_t base_rec_per_lane = spec.total_records / spec.lanes;
  const std::size_t rem_rec = spec.total_records % spec.lanes;
  const std::size_t base_rd_per_lane = spec.total_readings / spec.lanes;
  const std::size_t rem_rd = spec.total_readings % spec.lanes;

  std::uint64_t next_record_id = 1;
  for (std::size_t l = 0; l < spec.lanes; ++l) {
    const std::size_t n_rec = base_rec_per_lane + (l < rem_rec ? 1 : 0);
    const std::size_t n_rd = base_rd_per_lane + (l < rem_rd ? 1 : 0);

    LaneBatch lane;
    lane.lane_id = static_cast<std::uint32_t>(l + 1);
    lane.lane_name = "conveyor-lane-" + std::to_string(l + 1);
    lane.active = (l != spec.lanes - 1) || (spec.lanes <= 4);
    lane.records.reserve(n_rec);
    lane.readings.reserve(n_rd);

    std::uint64_t cursor_us = base_us + l * 500ULL;
    std::uint64_t stack_ids[6] = {0, 0, 0, 0, 0, 0};

    for (std::size_t i = 0; i < n_rec; ++i) {
      const std::uint64_t r0 = splitmix64(rng);
      const std::uint64_t r1 = splitmix64(rng);
      const std::uint32_t tier = static_cast<std::uint32_t>(r0 % 6);
      const std::uint64_t rec_id = next_record_id++;
      const std::uint64_t parent_id = (tier == 0) ? 0ULL : stack_ids[tier - 1];
      stack_ids[tier] = rec_id;

      cursor_us += 15ULL + (r0 & 0xFFULL);
      const std::uint64_t dwell = 50ULL + ((r0 >> 8) & 0x3FFFULL);

      ParcelEvent ev;
      ev.record_id = rec_id;
      ev.parent_id = parent_id;
      ev.enter_us = cursor_us;
      ev.dwell_us = dwell;
      ev.catalog_idx = static_cast<std::uint32_t>(r1 % spec.catalog_size);
      ev.chute_id = static_cast<std::uint32_t>((r1 >> 16) % 64);
      ev.tier = tier;
      ev.state = static_cast<ParcelState>((r1 >> 24) % 4);
      ev.weight_kg = 0.25 + static_cast<double>((r1 >> 32) % 2500) * 0.01;
      ev.priority = ((r1 >> 48) & 0x7ULL) == 0;

      if ((r0 & 0x3ULL) == 0) {
        ev.barcode = "PKG-" + std::to_string(lane.lane_id) + "-" +
                     std::to_string(rec_id);
      }

      switch ((r0 >> 28) % 3) {
        case 0:
          ev.note = TransferNote{
              .from_chute = ev.chute_id,
              .to_chute = (ev.chute_id + 7U) % 64U,
              .distance_mm = static_cast<std::uint32_t>(1200 + (r0 % 8500)),
          };
          break;
        case 1:
          ev.note = AuditNote{
              .inspector_id = static_cast<std::uint32_t>(100 + (r0 % 40)),
              .score = 0.5 + static_cast<double>(r1 % 500) * 0.001,
              .passed = (r0 & 0x10ULL) != 0,
          };
          break;
        default:
          ev.note = HoldNote{
              .reason_code = static_cast<std::uint32_t>(400 + (r0 % 25)),
              .retry_after_us = cursor_us + 60000000ULL,
              .escalated = (r0 & 0x20ULL) != 0,
          };
          break;
      }

      const std::size_t n_tags = ((r0 >> 36) % 10 < 3) ? (1 + ((r0 >> 40) % 2)) : 0;
      ev.tags.reserve(n_tags);
      for (std::size_t t = 0; t < n_tags; ++t) {
        ev.tags.push_back(KeyVal{
            .key = kTagKeys[(i + t) % 6],
            .val = kTagVals[(r1 + t) % 8],
        });
      }

      lane.records.push_back(std::move(ev));
    }

    std::uint64_t rd_us = base_us;
    for (std::size_t i = 0; i < n_rd; ++i) {
      const std::uint64_t r = splitmix64(rng);
      rd_us += 1000ULL + (r & 0x1FFULL);
      lane.readings.push_back(BeltReading{
          .tick_us = rd_us,
          .sensor_idx = static_cast<std::uint32_t>(i % 16),
          .load_grams = static_cast<std::uint32_t>(500 + (r % 45000)),
          .speed_mmps = 800.0f + static_cast<float>((r >> 16) % 1200) * 0.5f,
          .temp_c = 18.0f + static_cast<float>((r >> 32) % 240) * 0.1f,
      });
    }

    batch.lanes.push_back(std::move(lane));
  }

  return batch;
}

inline FlatReadingsBatch make_flat_readings_batch(
    std::size_t count, std::uint64_t seed = 0x7711aa33ULL) {
  std::uint64_t rng = seed ^ count;
  FlatReadingsBatch out;
  out.batch_id = 42000ULL + count;
  out.facility_code = "HUB-DE-04";
  out.readings.reserve(count);
  std::uint64_t t = 1733000000000000ULL;
  for (std::size_t i = 0; i < count; ++i) {
    const std::uint64_t r = splitmix64(rng);
    t += 500ULL + (r & 0xFFULL);
    out.readings.push_back(BeltReading{
        .tick_us = t,
        .sensor_idx = static_cast<std::uint32_t>(i % 32),
        .load_grams = static_cast<std::uint32_t>(250 + (r % 60000)),
        .speed_mmps = 600.0f + static_cast<float>((r >> 16) % 1600) * 0.5f,
        .temp_c = 16.0f + static_cast<float>((r >> 32) % 280) * 0.1f,
    });
  }
  return out;
}

inline BatchDigest compute_digest(const LogisticsBatch& b) noexcept {
  BatchDigest d;
  d.mix_str(b.header.facility_id);
  d.mix_str(b.header.region);
  d.mix_str(b.header.firmware_rev);
  d.mix_u64(b.header.shift_start_us);
  d.mix_u64(b.header.shift_end_us);
  d.mix_u64(b.header.labels.size());
  for (const auto& [k, v] : b.header.labels) {
    d.mix_str(k);
    d.mix_str(v);
  }
  d.mix_u64(b.catalog.size());
  for (const auto& c : b.catalog) {
    d.mix_u32(c.id);
    d.mix_str(c.code);
    d.mix_str(c.aisle);
    d.mix_u32(static_cast<std::uint32_t>(c.zone_kind));
  }
  d.mix_u64(b.lanes.size());
  for (const auto& lane : b.lanes) {
    d.mix_u32(lane.lane_id);
    d.mix_str(lane.lane_name);
    d.mix_bool(lane.active);
    d.mix_u64(lane.records.size());
    d.record_count += lane.records.size();
    for (const auto& ev : lane.records) {
      d.mix_u64(ev.record_id);
      d.mix_u64(ev.parent_id);
      d.mix_u64(ev.enter_us);
      d.mix_u64(ev.dwell_us);
      d.total_dwell_us += ev.dwell_us;
      d.mix_u32(ev.catalog_idx);
      d.mix_u32(ev.chute_id);
      d.mix_u32(ev.tier);
      d.mix_u32(static_cast<std::uint32_t>(ev.state));
      d.mix_f64(ev.weight_kg);
      d.mix_bool(ev.priority);
      if (ev.barcode.has_value()) {
        d.mix_bool(true);
        d.mix_str(*ev.barcode);
      } else {
        d.mix_bool(false);
      }
      d.mix_u64(ev.note.index());
      std::visit(
          [&](const auto& n) {
            using T = std::decay_t<decltype(n)>;
            if constexpr (std::is_same_v<T, TransferNote>) {
              d.mix_u32(n.from_chute);
              d.mix_u32(n.to_chute);
              d.mix_u32(n.distance_mm);
            } else if constexpr (std::is_same_v<T, AuditNote>) {
              d.mix_u32(n.inspector_id);
              d.mix_f64(n.score);
              d.mix_bool(n.passed);
            } else {
              d.mix_u32(n.reason_code);
              d.mix_u64(n.retry_after_us);
              d.mix_bool(n.escalated);
            }
          },
          ev.note);
      d.mix_u64(ev.tags.size());
      for (const auto& kv : ev.tags) {
        d.mix_str(kv.key);
        d.mix_str(kv.val);
      }
    }
    d.mix_u64(lane.readings.size());
    d.reading_count += lane.readings.size();
    for (const auto& rd : lane.readings) {
      d.mix_u64(rd.tick_us);
      d.mix_u32(rd.sensor_idx);
      d.mix_u32(rd.load_grams);
      d.mix_f32(rd.speed_mmps);
      d.mix_f32(rd.temp_c);
    }
  }
  return d;
}

inline BatchDigest compute_digest(const FlatReadingsBatch& b) noexcept {
  BatchDigest d;
  d.mix_u64(b.batch_id);
  d.mix_str(b.facility_code);
  d.mix_u64(b.readings.size());
  d.reading_count = b.readings.size();
  for (const auto& rd : b.readings) {
    d.mix_u64(rd.tick_us);
    d.mix_u32(rd.sensor_idx);
    d.mix_u32(rd.load_grams);
    d.mix_f32(rd.speed_mmps);
    d.mix_f32(rd.temp_c);
  }
  return d;
}

}  // namespace wb_capnp
