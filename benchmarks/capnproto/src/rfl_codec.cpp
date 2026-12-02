#include "rfl_codec.hpp"

#include <chrono>
#include <optional>
#include <rfl.hpp>
#include <rfl/capnproto.hpp>
#include <stdexcept>
#include <string>

namespace wb_capnp {
namespace {

std::optional<rfl::capnproto::Schema<LogisticsBatch>> g_logistics_schema;
std::optional<rfl::capnproto::Schema<FlatReadingsBatch>> g_flat_schema;

const rfl::capnproto::Schema<LogisticsBatch>& get_logistics_schema() {
  if (!g_logistics_schema.has_value()) {
    g_logistics_schema = rfl::capnproto::to_schema<LogisticsBatch>();
  }
  return *g_logistics_schema;
}

const rfl::capnproto::Schema<FlatReadingsBatch>& get_flat_schema() {
  if (!g_flat_schema.has_value()) {
    g_flat_schema = rfl::capnproto::to_schema<FlatReadingsBatch>();
  }
  return *g_flat_schema;
}

#ifdef WB_CAPNP_HAS_UNPACKED
template <class T, class SchemaT>
kj::Array<capnp::word> call_write_unpacked(const T& obj, const SchemaT& schema,
                                           std::size_t word_hint) {
  if constexpr (requires {
                  rfl::capnproto::write_unpacked(obj, schema, word_hint);
                }) {
    return rfl::capnproto::write_unpacked(obj, schema, word_hint);
  } else {
    (void)word_hint;
    return rfl::capnproto::write_unpacked(obj, schema);
  }
}
#endif

#ifdef WB_CAPNP_HAS_VIEW
BatchDigest traverse_logistics_view(
    rfl::capnproto::StructView<LogisticsBatch> root) {
  BatchDigest d;

  auto hdr = root.get<"header">();
  d.mix_str(hdr.get<"facility_id">());
  d.mix_str(hdr.get<"region">());
  d.mix_str(hdr.get<"firmware_rev">());
  d.mix_u64(hdr.get<"shift_start_us">());
  d.mix_u64(hdr.get<"shift_end_us">());
  auto labels = hdr.get<"labels">();
  d.mix_u64(labels.size());
  for (auto kv : labels) {
    d.mix_str(kv.key());
    d.mix_str(kv.value());
  }

  auto cat = root.get<"catalog">();
  d.mix_u64(cat.size());
  for (auto c : cat) {
    d.mix_u32(c.get<"id">());
    d.mix_str(c.get<"code">());
    d.mix_str(c.get<"aisle">());
    d.mix_u32(static_cast<std::uint32_t>(c.get<"zone_kind">()));
  }

  auto lanes = root.get<"lanes">();
  d.mix_u64(lanes.size());
  for (auto lane : lanes) {
    d.mix_u32(lane.get<"lane_id">());
    d.mix_str(lane.get<"lane_name">());
    d.mix_bool(lane.get<"active">());

    auto recs = lane.get<"records">();
    d.mix_u64(recs.size());
    d.record_count += recs.size();
    for (auto ev : recs) {
      d.mix_u64(ev.get<"record_id">());
      d.mix_u64(ev.get<"parent_id">());
      d.mix_u64(ev.get<"enter_us">());
      const auto dwell = ev.get<"dwell_us">();
      d.mix_u64(dwell);
      d.total_dwell_us += dwell;
      d.mix_u32(ev.get<"catalog_idx">());
      d.mix_u32(ev.get<"chute_id">());
      d.mix_u32(ev.get<"tier">());
      d.mix_u32(static_cast<std::uint32_t>(ev.get<"state">()));
      d.mix_f64(ev.get<"weight_kg">());
      d.mix_bool(ev.get<"priority">());

      auto bc = ev.get<"barcode">();
      if (bc.has_value()) {
        d.mix_bool(true);
        d.mix_str(*bc);
      } else {
        d.mix_bool(false);
      }

      auto note = ev.get<"note">();
      switch (note.index()) {
        case 0: {
          d.mix_u64(0);
          auto t = note.template get<0>();
          d.mix_u32(t.template get<"from_chute">());
          d.mix_u32(t.template get<"to_chute">());
          d.mix_u32(t.template get<"distance_mm">());
          break;
        }
        case 1: {
          d.mix_u64(1);
          auto a = note.template get<1>();
          d.mix_u32(a.template get<"inspector_id">());
          d.mix_f64(a.template get<"score">());
          d.mix_bool(a.template get<"passed">());
          break;
        }
        case 2: {
          d.mix_u64(2);
          auto h = note.template get<2>();
          d.mix_u32(h.template get<"reason_code">());
          d.mix_u64(h.template get<"retry_after_us">());
          d.mix_bool(h.template get<"escalated">());
          break;
        }
        default:
          throw std::runtime_error("Invalid ParcelNote discriminant in view");
      }

      auto tags = ev.get<"tags">();
      d.mix_u64(tags.size());
      for (auto kv : tags) {
        d.mix_str(kv.get<"key">());
        d.mix_str(kv.get<"val">());
      }
    }

    auto rds = lane.get<"readings">();
    d.mix_u64(rds.size());
    d.reading_count += rds.size();
    for (auto rd : rds) {
      d.mix_u64(rd.get<"tick_us">());
      d.mix_u32(rd.get<"sensor_idx">());
      d.mix_u32(rd.get<"load_grams">());
      d.mix_f32(rd.get<"speed_mmps">());
      d.mix_f32(rd.get<"temp_c">());
    }
  }

  return d;
}
#endif

}  // namespace

bool rfl_has_unpacked() noexcept {
#ifdef WB_CAPNP_HAS_UNPACKED
  return true;
#else
  return false;
#endif
}

bool rfl_has_view() noexcept {
#ifdef WB_CAPNP_HAS_VIEW
  return true;
#else
  return false;
#endif
}

bool rfl_has_builder() noexcept {
#ifdef WB_CAPNP_HAS_BUILDER
  return true;
#else
  return false;
#endif
}

kj::Array<capnp::word> rfl_build_direct_unpacked(const ScaleSpec& spec,
                                                 std::size_t word_hint,
                                                 std::uint64_t seed) {
#ifdef WB_CAPNP_HAS_BUILDER
  std::uint64_t rng = seed ^ (spec.total_records * 0x100000001b3ULL);
  const std::uint64_t base_us = 1733000000000000ULL;

  rfl::capnproto::MessageBuilder<LogisticsBatch> mb(word_hint);
  auto root = mb.init_root();

  // Header
  {
    auto hdr = root.init<"header">();
    hdr.set<"facility_id">(std::string_view("HUB-DE-04"));
    hdr.set<"region">(std::string_view("eu-central-2"));
    hdr.set<"firmware_rev">(std::string_view("4.18.2-rc1"));
    hdr.set<"shift_start_us">(base_us);
    hdr.set<"shift_end_us">(base_us + 28800ULL * 1000000ULL);
    auto labels = hdr.init<"labels">(6);
    labels.set(0, "building", std::string_view("north-annex"));
    labels.set(1, "conveyor_gen", std::string_view("mk4"));
    labels.set(2, "operator_group", std::string_view("shift-b"));
    labels.set(3, "run_profile", std::string_view(spec.name));
    labels.set(4, "sorter_mode", std::string_view("high-throughput"));
    labels.set(5, "weather_zone", std::string_view("temperate"));
  }

  static constexpr std::string_view kAisles[] = {"A1", "A2", "B1", "B2",
                                                 "C1", "C2", "D1", "D2"};
  static constexpr std::string_view kTagKeys[] = {"carrier", "bay",    "route",
                                                  "batch",   "hazmat", "pallet"};
  static constexpr std::string_view kTagVals[] = {
      "dhl", "ups", "fedex", "express", "std", "bulk", "fragile", "cold"};

  char str_buf[48];

  // Catalog
  {
    auto cat = root.init<"catalog">(spec.catalog_size);
    for (std::size_t i = 0; i < spec.catalog_size; ++i) {
      auto dst = cat[static_cast<std::uint32_t>(i)];
      dst.set<"id">(static_cast<std::uint32_t>(i));
      dst.set<"code">(fmt_sku_code(str_buf, i));
      dst.set<"aisle">(kAisles[i % 8]);
      dst.set<"zone_kind">(static_cast<ZoneKind>(i % 4));
    }
  }

  // Lanes
  {
    auto lanes = root.init<"lanes">(spec.lanes);
    const std::size_t base_rec_per_lane = spec.total_records / spec.lanes;
    const std::size_t rem_rec = spec.total_records % spec.lanes;
    const std::size_t base_rd_per_lane = spec.total_readings / spec.lanes;
    const std::size_t rem_rd = spec.total_readings % spec.lanes;

    std::uint64_t next_record_id = 1;
    for (std::size_t l = 0; l < spec.lanes; ++l) {
      const std::size_t n_rec = base_rec_per_lane + (l < rem_rec ? 1 : 0);
      const std::size_t n_rd = base_rd_per_lane + (l < rem_rd ? 1 : 0);
      const std::uint32_t lane_id = static_cast<std::uint32_t>(l + 1);

      auto dl = lanes[static_cast<std::uint32_t>(l)];
      dl.set<"lane_id">(lane_id);
      dl.set<"lane_name">(fmt_lane_name(str_buf, lane_id));
      dl.set<"active">((l != spec.lanes - 1) || (spec.lanes <= 4));

      auto recs = dl.init<"records">(n_rec);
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
        const std::uint32_t chute_id = static_cast<std::uint32_t>((r1 >> 16) % 64);

        auto dst = recs[static_cast<std::uint32_t>(i)];
        dst.set<"record_id">(rec_id);
        dst.set<"parent_id">(parent_id);
        dst.set<"enter_us">(cursor_us);
        dst.set<"dwell_us">(dwell);
        dst.set<"catalog_idx">(static_cast<std::uint32_t>(r1 % spec.catalog_size));
        dst.set<"chute_id">(chute_id);
        dst.set<"tier">(tier);
        dst.set<"state">(static_cast<ParcelState>((r1 >> 24) % 4));
        dst.set<"weight_kg">(0.25 +
                             static_cast<double>((r1 >> 32) % 2500) * 0.01);
        dst.set<"priority">(((r1 >> 48) & 0x7ULL) == 0);

        if ((r0 & 0x3ULL) == 0) {
          dst.set<"barcode">(fmt_barcode(str_buf, lane_id, rec_id));
        } else {
          dst.set_none<"barcode">();
        }

        switch ((r0 >> 28) % 3) {
          case 0: {
            auto t = dst.init<"note", TransferNote>();
            t.set<"from_chute">(chute_id);
            t.set<"to_chute">((chute_id + 7U) % 64U);
            t.set<"distance_mm">(static_cast<std::uint32_t>(1200 + (r0 % 8500)));
            break;
          }
          case 1: {
            auto a = dst.init<"note", AuditNote>();
            a.set<"inspector_id">(static_cast<std::uint32_t>(100 + (r0 % 40)));
            a.set<"score">(0.5 + static_cast<double>(r1 % 500) * 0.001);
            a.set<"passed">((r0 & 0x10ULL) != 0);
            break;
          }
          default: {
            auto h = dst.init<"note", HoldNote>();
            h.set<"reason_code">(static_cast<std::uint32_t>(400 + (r0 % 25)));
            h.set<"retry_after_us">(cursor_us + 60000000ULL);
            h.set<"escalated">((r0 & 0x20ULL) != 0);
            break;
          }
        }

        const std::size_t n_tags =
            ((r0 >> 36) % 10 < 3) ? (1 + ((r0 >> 40) % 2)) : 0;
        if (n_tags > 0) {
          auto tags = dst.init<"tags">(n_tags);
          for (std::size_t t = 0; t < n_tags; ++t) {
            auto kv = tags[static_cast<std::uint32_t>(t)];
            kv.set<"key">(kTagKeys[(i + t) % 6]);
            kv.set<"val">(kTagVals[(r1 + t) % 8]);
          }
        }
      }

      auto rds = dl.init<"readings">(n_rd);
      std::uint64_t rd_us = base_us;
      for (std::size_t i = 0; i < n_rd; ++i) {
        const std::uint64_t r = splitmix64(rng);
        rd_us += 1000ULL + (r & 0x1FFULL);
        auto dst = rds[static_cast<std::uint32_t>(i)];
        dst.set<"tick_us">(rd_us);
        dst.set<"sensor_idx">(static_cast<std::uint32_t>(i % 16));
        dst.set<"load_grams">(static_cast<std::uint32_t>(500 + (r % 45000)));
        dst.set<"speed_mmps">(800.0f +
                              static_cast<float>((r >> 16) % 1200) * 0.5f);
        dst.set<"temp_c">(18.0f + static_cast<float>((r >> 32) % 240) * 0.1f);
      }
    }
  }

  return mb.to_flat_array();
#else
  (void)spec;
  (void)word_hint;
  (void)seed;
  return nullptr;
#endif
}

kj::Array<capnp::word> rfl_build_direct_unpacked_flat(std::size_t count,
                                                      std::size_t word_hint,
                                                      std::uint64_t seed) {
#ifdef WB_CAPNP_HAS_BUILDER
  std::uint64_t rng = seed ^ count;
  rfl::capnproto::MessageBuilder<FlatReadingsBatch> mb(word_hint);
  auto root = mb.init_root();
  root.set<"batch_id">(42000ULL + count);
  root.set<"facility_code">(std::string_view("HUB-DE-04"));
  auto rds = root.init<"readings">(count);
  std::uint64_t t = 1733000000000000ULL;
  for (std::size_t i = 0; i < count; ++i) {
    const std::uint64_t r = splitmix64(rng);
    t += 500ULL + (r & 0xFFULL);
    auto dst = rds[static_cast<std::uint32_t>(i)];
    dst.set<"tick_us">(t);
    dst.set<"sensor_idx">(static_cast<std::uint32_t>(i % 32));
    dst.set<"load_grams">(static_cast<std::uint32_t>(250 + (r % 60000)));
    dst.set<"speed_mmps">(600.0f + static_cast<float>((r >> 16) % 1600) * 0.5f);
    dst.set<"temp_c">(16.0f + static_cast<float>((r >> 32) % 280) * 0.1f);
  }
  return mb.to_flat_array();
#else
  (void)count;
  (void)word_hint;
  (void)seed;
  return nullptr;
#endif
}

RflSchemaStats rfl_init_schemas() {
  RflSchemaStats stats;
  const auto t0 = std::chrono::steady_clock::now();
  const auto& s1 = get_logistics_schema();
  const auto t1 = std::chrono::steady_clock::now();
  (void)get_flat_schema();
  const auto t2 = std::chrono::steady_clock::now();

  stats.logistics_schema_ms =
      std::chrono::duration<double, std::milli>(t1 - t0).count();
  stats.flat_schema_ms =
      std::chrono::duration<double, std::milli>(t2 - t1).count();
  stats.logistics_schema_str = s1.str();
  return stats;
}

std::vector<char> rfl_write_packed(const LogisticsBatch& batch) {
  return rfl::capnproto::write(batch, get_logistics_schema());
}

kj::Array<capnp::word> rfl_write_unpacked(const LogisticsBatch& batch,
                                          std::size_t word_hint) {
#ifdef WB_CAPNP_HAS_UNPACKED
  return call_write_unpacked(batch, get_logistics_schema(), word_hint);
#else
  (void)batch;
  (void)word_hint;
  return nullptr;
#endif
}

LogisticsBatch rfl_read_packed(const std::vector<char>& bytes) {
  auto res = rfl::capnproto::read<LogisticsBatch>(bytes, get_logistics_schema());
  if (!res) {
    throw std::runtime_error("rfl::capnproto::read<LogisticsBatch> failed: " +
                             res.error().what());
  }
  return std::move(*res);
}

LogisticsBatch rfl_read_unpacked(kj::ArrayPtr<const capnp::word> words) {
#ifdef WB_CAPNP_HAS_UNPACKED
  auto res = rfl::capnproto::read_unpacked<LogisticsBatch>(
      words, get_logistics_schema());
  if (!res) {
    throw std::runtime_error(
        "rfl::capnproto::read_unpacked<LogisticsBatch> failed: " +
        res.error().what());
  }
  return std::move(*res);
#else
  (void)words;
  throw std::runtime_error("rfl::capnproto::read_unpacked not available");
#endif
}

BatchDigest rfl_read_packed_traverse(const std::vector<char>& bytes) {
#ifdef WB_CAPNP_HAS_VIEW
  auto view = rfl::capnproto::view_packed<LogisticsBatch>(bytes);
  return traverse_logistics_view(view.root());
#else
  (void)bytes;
  throw std::runtime_error("rfl::capnproto::view_packed not available");
#endif
}

BatchDigest rfl_read_unpacked_zerocopy(kj::ArrayPtr<const capnp::word> words) {
#ifdef WB_CAPNP_HAS_VIEW
  auto view = rfl::capnproto::view_unpacked<LogisticsBatch>(words);
  return traverse_logistics_view(view.root());
#else
  (void)words;
  throw std::runtime_error("rfl::capnproto::view_unpacked not available");
#endif
}

std::vector<char> rfl_write_packed_flat(const FlatReadingsBatch& batch) {
  return rfl::capnproto::write(batch, get_flat_schema());
}

kj::Array<capnp::word> rfl_write_unpacked_flat(const FlatReadingsBatch& batch,
                                               std::size_t word_hint) {
#ifdef WB_CAPNP_HAS_UNPACKED
  return call_write_unpacked(batch, get_flat_schema(), word_hint);
#else
  (void)batch;
  (void)word_hint;
  return nullptr;
#endif
}

FlatReadingsBatch rfl_read_packed_flat(const std::vector<char>& bytes) {
  auto res =
      rfl::capnproto::read<FlatReadingsBatch>(bytes, get_flat_schema());
  if (!res) {
    throw std::runtime_error(
        "rfl::capnproto::read<FlatReadingsBatch> failed: " +
        res.error().what());
  }
  return std::move(*res);
}

FlatReadingsBatch rfl_read_unpacked_flat(kj::ArrayPtr<const capnp::word> words) {
#ifdef WB_CAPNP_HAS_UNPACKED
  auto res = rfl::capnproto::read_unpacked<FlatReadingsBatch>(
      words, get_flat_schema());
  if (!res) {
    throw std::runtime_error(
        "rfl::capnproto::read_unpacked<FlatReadingsBatch> failed: " +
        res.error().what());
  }
  return std::move(*res);
#else
  (void)words;
  throw std::runtime_error("rfl::capnproto::read_unpacked not available");
#endif
}

BatchDigest rfl_read_unpacked_zerocopy_flat(
    kj::ArrayPtr<const capnp::word> words) {
#ifdef WB_CAPNP_HAS_VIEW
  auto view = rfl::capnproto::view_unpacked<FlatReadingsBatch>(words);
  auto root = view.root();
  BatchDigest d;
  d.mix_u64(root.get<"batch_id">());
  d.mix_str(root.get<"facility_code">());
  auto rds = root.get<"readings">();
  d.mix_u64(rds.size());
  d.reading_count = rds.size();
  for (auto rd : rds) {
    d.mix_u64(rd.get<"tick_us">());
    d.mix_u32(rd.get<"sensor_idx">());
    d.mix_u32(rd.get<"load_grams">());
    d.mix_f32(rd.get<"speed_mmps">());
    d.mix_f32(rd.get<"temp_c">());
  }
  return d;
#else
  (void)words;
  throw std::runtime_error("rfl::capnproto::view_unpacked not available");
#endif
}

}  // namespace wb_capnp
