#include "native_codec.hpp"

#include <capnp/message.h>
#include <capnp/serialize-packed.h>
#include <capnp/serialize.h>
#include <kj/io.h>

#include <cstring>
#include <stdexcept>
#include <string>
#include <string_view>

#include "logistics_batch.capnp.h"

namespace wb_capnp {
namespace {

inline kj::StringPtr to_kj(const std::string& s) noexcept {
  return kj::StringPtr(s.data(), s.size());
}

inline kj::StringPtr to_kj(std::string_view s) noexcept {
  return kj::StringPtr(s.data(), s.size());
}

inline std::string_view to_sv(capnp::Text::Reader t) noexcept {
  return std::string_view(t.cStr(), t.size());
}

inline std::string to_str(capnp::Text::Reader t) {
  return std::string(t.cStr(), t.size());
}

inline capnp::ReaderOptions high_limit_opts() noexcept {
  capnp::ReaderOptions opts;
  opts.traversalLimitInWords = 1ULL << 30;
  return opts;
}

void build_logistics_message(const LogisticsBatch& src,
                             capnp::MessageBuilder& mb) {
  auto root = mb.initRoot<wire::LogisticsBatch>();

  // Header
  {
    auto hdr = root.initHeader();
    hdr.setFacilityId(to_kj(src.header.facility_id));
    hdr.setRegion(to_kj(src.header.region));
    hdr.setFirmwareRev(to_kj(src.header.firmware_rev));
    hdr.setShiftStartUs(src.header.shift_start_us);
    hdr.setShiftEndUs(src.header.shift_end_us);
    auto labels = hdr.initLabels(static_cast<unsigned int>(src.header.labels.size()));
    unsigned int idx = 0;
    for (const auto& [k, v] : src.header.labels) {
      auto kv = labels[idx++];
      kv.setKey(to_kj(k));
      kv.setVal(to_kj(v));
    }
  }

  // Catalog
  {
    auto cat = root.initCatalog(static_cast<unsigned int>(src.catalog.size()));
    for (unsigned int i = 0; i < src.catalog.size(); ++i) {
      const auto& c = src.catalog[i];
      auto dst = cat[i];
      dst.setId(c.id);
      dst.setCode(to_kj(c.code));
      dst.setAisle(to_kj(c.aisle));
      dst.setZoneKind(static_cast<wire::ZoneKind>(c.zone_kind));
    }
  }

  // Lanes
  {
    auto lanes = root.initLanes(static_cast<unsigned int>(src.lanes.size()));
    for (unsigned int l = 0; l < src.lanes.size(); ++l) {
      const auto& sl = src.lanes[l];
      auto dl = lanes[l];
      dl.setLaneId(sl.lane_id);
      dl.setLaneName(to_kj(sl.lane_name));
      dl.setActive(sl.active);

      auto recs = dl.initRecords(static_cast<unsigned int>(sl.records.size()));
      for (unsigned int i = 0; i < sl.records.size(); ++i) {
        const auto& ev = sl.records[i];
        auto dst = recs[i];
        dst.setRecordId(ev.record_id);
        dst.setParentId(ev.parent_id);
        dst.setEnterUs(ev.enter_us);
        dst.setDwellUs(ev.dwell_us);
        dst.setCatalogIdx(ev.catalog_idx);
        dst.setChuteId(ev.chute_id);
        dst.setTier(ev.tier);
        dst.setState(static_cast<wire::ParcelState>(ev.state));
        dst.setWeightKg(ev.weight_kg);
        dst.setPriority(ev.priority);

        auto bc = dst.getBarcode();
        if (ev.barcode.has_value()) {
          bc.setSome(to_kj(*ev.barcode));
        } else {
          bc.setNone();
        }

        auto note = dst.getNote();
        std::visit(
            [&](const auto& n) {
              using T = std::decay_t<decltype(n)>;
              if constexpr (std::is_same_v<T, TransferNote>) {
                auto t = note.initTransfer();
                t.setFromChute(n.from_chute);
                t.setToChute(n.to_chute);
                t.setDistanceMm(n.distance_mm);
              } else if constexpr (std::is_same_v<T, AuditNote>) {
                auto a = note.initAudit();
                a.setInspectorId(n.inspector_id);
                a.setScore(n.score);
                a.setPassed(n.passed);
              } else {
                auto h = note.initHold();
                h.setReasonCode(n.reason_code);
                h.setRetryAfterUs(n.retry_after_us);
                h.setEscalated(n.escalated);
              }
            },
            ev.note);

        if (!ev.tags.empty()) {
          auto tags = dst.initTags(static_cast<unsigned int>(ev.tags.size()));
          for (unsigned int t = 0; t < ev.tags.size(); ++t) {
            auto kv = tags[t];
            kv.setKey(to_kj(ev.tags[t].key));
            kv.setVal(to_kj(ev.tags[t].val));
          }
        }
      }

      auto rds = dl.initReadings(static_cast<unsigned int>(sl.readings.size()));
      for (unsigned int i = 0; i < sl.readings.size(); ++i) {
        const auto& rd = sl.readings[i];
        auto dst = rds[i];
        dst.setTickUs(rd.tick_us);
        dst.setSensorIdx(rd.sensor_idx);
        dst.setLoadGrams(rd.load_grams);
        dst.setSpeedMmps(rd.speed_mmps);
        dst.setTempC(rd.temp_c);
      }
    }
  }
}

LogisticsBatch materialize_logistics(wire::LogisticsBatch::Reader root) {
  LogisticsBatch out;

  {
    auto hdr = root.getHeader();
    out.header.facility_id = to_str(hdr.getFacilityId());
    out.header.region = to_str(hdr.getRegion());
    out.header.firmware_rev = to_str(hdr.getFirmwareRev());
    out.header.shift_start_us = hdr.getShiftStartUs();
    out.header.shift_end_us = hdr.getShiftEndUs();
    for (auto kv : hdr.getLabels()) {
      out.header.labels.emplace(to_str(kv.getKey()), to_str(kv.getVal()));
    }
  }

  {
    auto cat = root.getCatalog();
    out.catalog.reserve(cat.size());
    for (auto c : cat) {
      out.catalog.push_back(CatalogEntry{
          .id = c.getId(),
          .code = to_str(c.getCode()),
          .aisle = to_str(c.getAisle()),
          .zone_kind = static_cast<ZoneKind>(c.getZoneKind()),
      });
    }
  }

  {
    auto lanes = root.getLanes();
    out.lanes.reserve(lanes.size());
    for (auto sl : lanes) {
      LaneBatch dl;
      dl.lane_id = sl.getLaneId();
      dl.lane_name = to_str(sl.getLaneName());
      dl.active = sl.getActive();

      auto recs = sl.getRecords();
      dl.records.reserve(recs.size());
      for (auto ev : recs) {
        ParcelEvent dst;
        dst.record_id = ev.getRecordId();
        dst.parent_id = ev.getParentId();
        dst.enter_us = ev.getEnterUs();
        dst.dwell_us = ev.getDwellUs();
        dst.catalog_idx = ev.getCatalogIdx();
        dst.chute_id = ev.getChuteId();
        dst.tier = ev.getTier();
        dst.state = static_cast<ParcelState>(ev.getState());
        dst.weight_kg = ev.getWeightKg();
        dst.priority = ev.getPriority();

        auto bc = ev.getBarcode();
        if (bc.isSome()) {
          dst.barcode = to_str(bc.getSome());
        }

        auto note = ev.getNote();
        switch (note.which()) {
          case wire::ParcelEvent::Note::TRANSFER: {
            auto t = note.getTransfer();
            dst.note = TransferNote{
                .from_chute = t.getFromChute(),
                .to_chute = t.getToChute(),
                .distance_mm = t.getDistanceMm(),
            };
            break;
          }
          case wire::ParcelEvent::Note::AUDIT: {
            auto a = note.getAudit();
            dst.note = AuditNote{
                .inspector_id = a.getInspectorId(),
                .score = a.getScore(),
                .passed = a.getPassed(),
            };
            break;
          }
          case wire::ParcelEvent::Note::HOLD: {
            auto h = note.getHold();
            dst.note = HoldNote{
                .reason_code = h.getReasonCode(),
                .retry_after_us = h.getRetryAfterUs(),
                .escalated = h.getEscalated(),
            };
            break;
          }
        }

        auto tags = ev.getTags();
        if (tags.size() > 0) {
          dst.tags.reserve(tags.size());
          for (auto kv : tags) {
            dst.tags.push_back(KeyVal{
                .key = to_str(kv.getKey()),
                .val = to_str(kv.getVal()),
            });
          }
        }
        dl.records.push_back(std::move(dst));
      }

      auto rds = sl.getReadings();
      dl.readings.reserve(rds.size());
      for (auto rd : rds) {
        dl.readings.push_back(BeltReading{
            .tick_us = rd.getTickUs(),
            .sensor_idx = rd.getSensorIdx(),
            .load_grams = rd.getLoadGrams(),
            .speed_mmps = rd.getSpeedMmps(),
            .temp_c = rd.getTempC(),
        });
      }

      out.lanes.push_back(std::move(dl));
    }
  }

  return out;
}

BatchDigest traverse_logistics(wire::LogisticsBatch::Reader root) noexcept {
  BatchDigest d;
  auto hdr = root.getHeader();
  d.mix_str(to_sv(hdr.getFacilityId()));
  d.mix_str(to_sv(hdr.getRegion()));
  d.mix_str(to_sv(hdr.getFirmwareRev()));
  d.mix_u64(hdr.getShiftStartUs());
  d.mix_u64(hdr.getShiftEndUs());
  auto labels = hdr.getLabels();
  d.mix_u64(labels.size());
  for (auto kv : labels) {
    d.mix_str(to_sv(kv.getKey()));
    d.mix_str(to_sv(kv.getVal()));
  }

  auto cat = root.getCatalog();
  d.mix_u64(cat.size());
  for (auto c : cat) {
    d.mix_u32(c.getId());
    d.mix_str(to_sv(c.getCode()));
    d.mix_str(to_sv(c.getAisle()));
    d.mix_u32(static_cast<std::uint32_t>(c.getZoneKind()));
  }

  auto lanes = root.getLanes();
  d.mix_u64(lanes.size());
  for (auto lane : lanes) {
    d.mix_u32(lane.getLaneId());
    d.mix_str(to_sv(lane.getLaneName()));
    d.mix_bool(lane.getActive());

    auto recs = lane.getRecords();
    d.mix_u64(recs.size());
    d.record_count += recs.size();
    for (auto ev : recs) {
      d.mix_u64(ev.getRecordId());
      d.mix_u64(ev.getParentId());
      d.mix_u64(ev.getEnterUs());
      const auto dwell = ev.getDwellUs();
      d.mix_u64(dwell);
      d.total_dwell_us += dwell;
      d.mix_u32(ev.getCatalogIdx());
      d.mix_u32(ev.getChuteId());
      d.mix_u32(ev.getTier());
      d.mix_u32(static_cast<std::uint32_t>(ev.getState()));
      d.mix_f64(ev.getWeightKg());
      d.mix_bool(ev.getPriority());

      auto bc = ev.getBarcode();
      if (bc.isSome()) {
        d.mix_bool(true);
        d.mix_str(to_sv(bc.getSome()));
      } else {
        d.mix_bool(false);
      }

      auto note = ev.getNote();
      switch (note.which()) {
        case wire::ParcelEvent::Note::TRANSFER: {
          d.mix_u64(0);
          auto t = note.getTransfer();
          d.mix_u32(t.getFromChute());
          d.mix_u32(t.getToChute());
          d.mix_u32(t.getDistanceMm());
          break;
        }
        case wire::ParcelEvent::Note::AUDIT: {
          d.mix_u64(1);
          auto a = note.getAudit();
          d.mix_u32(a.getInspectorId());
          d.mix_f64(a.getScore());
          d.mix_bool(a.getPassed());
          break;
        }
        case wire::ParcelEvent::Note::HOLD: {
          d.mix_u64(2);
          auto h = note.getHold();
          d.mix_u32(h.getReasonCode());
          d.mix_u64(h.getRetryAfterUs());
          d.mix_bool(h.getEscalated());
          break;
        }
      }

      auto tags = ev.getTags();
      d.mix_u64(tags.size());
      for (auto kv : tags) {
        d.mix_str(to_sv(kv.getKey()));
        d.mix_str(to_sv(kv.getVal()));
      }
    }

    auto rds = lane.getReadings();
    d.mix_u64(rds.size());
    d.reading_count += rds.size();
    for (auto rd : rds) {
      d.mix_u64(rd.getTickUs());
      d.mix_u32(rd.getSensorIdx());
      d.mix_u32(rd.getLoadGrams());
      d.mix_f32(rd.getSpeedMmps());
      d.mix_f32(rd.getTempC());
    }
  }

  return d;
}

void build_flat_message(const FlatReadingsBatch& src,
                        capnp::MessageBuilder& mb) {
  auto root = mb.initRoot<wire::FlatReadingsBatch>();
  root.setBatchId(src.batch_id);
  root.setFacilityCode(to_kj(src.facility_code));
  auto rds = root.initReadings(static_cast<unsigned int>(src.readings.size()));
  for (unsigned int i = 0; i < src.readings.size(); ++i) {
    const auto& rd = src.readings[i];
    auto dst = rds[i];
    dst.setTickUs(rd.tick_us);
    dst.setSensorIdx(rd.sensor_idx);
    dst.setLoadGrams(rd.load_grams);
    dst.setSpeedMmps(rd.speed_mmps);
    dst.setTempC(rd.temp_c);
  }
}

}  // namespace

std::vector<char> native_write_packed(const LogisticsBatch& batch) {
  capnp::MallocMessageBuilder mb;
  build_logistics_message(batch, mb);
  kj::VectorOutputStream out;
  capnp::writePackedMessage(out, mb);
  auto arr = out.getArray();
  const auto* p = reinterpret_cast<const char*>(arr.begin());
  return std::vector<char>(p, p + arr.size());
}

kj::Array<kj::byte> native_write_packed_prealloc(const LogisticsBatch& batch,
                                                 std::size_t word_hint) {
  capnp::MallocMessageBuilder mb(static_cast<unsigned int>(word_hint));
  build_logistics_message(batch, mb);
  kj::VectorOutputStream out(word_hint * 4);
  capnp::writePackedMessage(out, mb);
  auto arr = out.getArray();
  auto copy = kj::heapArray<kj::byte>(arr.size());
  std::memcpy(copy.begin(), arr.begin(), arr.size());
  return copy;
}

kj::Array<capnp::word> native_write_unpacked(const LogisticsBatch& batch,
                                             std::size_t word_hint) {
  capnp::MallocMessageBuilder mb(static_cast<unsigned int>(word_hint));
  build_logistics_message(batch, mb);
  return capnp::messageToFlatArray(mb);
}

LogisticsBatch native_read_packed_materialize(const std::vector<char>& bytes) {
  kj::ArrayPtr<const kj::byte> ptr(
      reinterpret_cast<const kj::byte*>(bytes.data()), bytes.size());
  kj::ArrayInputStream in(ptr);
  capnp::PackedMessageReader reader(in, high_limit_opts());
  return materialize_logistics(reader.getRoot<wire::LogisticsBatch>());
}

BatchDigest native_read_packed_traverse(const std::vector<char>& bytes) {
  kj::ArrayPtr<const kj::byte> ptr(
      reinterpret_cast<const kj::byte*>(bytes.data()), bytes.size());
  kj::ArrayInputStream in(ptr);
  capnp::PackedMessageReader reader(in, high_limit_opts());
  return traverse_logistics(reader.getRoot<wire::LogisticsBatch>());
}

BatchDigest native_read_unpacked_zerocopy(
    kj::ArrayPtr<const capnp::word> words) {
  capnp::FlatArrayMessageReader reader(words, high_limit_opts());
  return traverse_logistics(reader.getRoot<wire::LogisticsBatch>());
}

std::vector<char> native_write_packed_flat(const FlatReadingsBatch& batch) {
  capnp::MallocMessageBuilder mb;
  build_flat_message(batch, mb);
  kj::VectorOutputStream out;
  capnp::writePackedMessage(out, mb);
  auto arr = out.getArray();
  const auto* p = reinterpret_cast<const char*>(arr.begin());
  return std::vector<char>(p, p + arr.size());
}

kj::Array<capnp::word> native_write_unpacked_flat(
    const FlatReadingsBatch& batch, std::size_t word_hint) {
  capnp::MallocMessageBuilder mb(static_cast<unsigned int>(word_hint));
  build_flat_message(batch, mb);
  return capnp::messageToFlatArray(mb);
}

FlatReadingsBatch native_read_packed_materialize_flat(
    const std::vector<char>& bytes) {
  kj::ArrayPtr<const kj::byte> ptr(
      reinterpret_cast<const kj::byte*>(bytes.data()), bytes.size());
  kj::ArrayInputStream in(ptr);
  capnp::PackedMessageReader reader(in, high_limit_opts());
  auto root = reader.getRoot<wire::FlatReadingsBatch>();
  FlatReadingsBatch out;
  out.batch_id = root.getBatchId();
  out.facility_code = to_str(root.getFacilityCode());
  auto rds = root.getReadings();
  out.readings.reserve(rds.size());
  for (auto rd : rds) {
    out.readings.push_back(BeltReading{
        .tick_us = rd.getTickUs(),
        .sensor_idx = rd.getSensorIdx(),
        .load_grams = rd.getLoadGrams(),
        .speed_mmps = rd.getSpeedMmps(),
        .temp_c = rd.getTempC(),
    });
  }
  return out;
}

BatchDigest native_read_unpacked_zerocopy_flat(
    kj::ArrayPtr<const capnp::word> words) {
  capnp::FlatArrayMessageReader reader(words, high_limit_opts());
  auto root = reader.getRoot<wire::FlatReadingsBatch>();
  BatchDigest d;
  d.mix_u64(root.getBatchId());
  d.mix_str(to_sv(root.getFacilityCode()));
  auto rds = root.getReadings();
  d.mix_u64(rds.size());
  d.reading_count = rds.size();
  for (auto rd : rds) {
    d.mix_u64(rd.getTickUs());
    d.mix_u32(rd.getSensorIdx());
    d.mix_u32(rd.getLoadGrams());
    d.mix_f32(rd.getSpeedMmps());
    d.mix_f32(rd.getTempC());
  }
  return d;
}

kj::Array<capnp::word> native_build_direct_unpacked(const ScaleSpec& spec,
                                                    std::size_t word_hint,
                                                    std::uint64_t seed) {
  std::uint64_t rng = seed ^ (spec.total_records * 0x100000001b3ULL);
  const std::uint64_t base_us = 1733000000000000ULL;

  capnp::MallocMessageBuilder mb(static_cast<unsigned int>(word_hint));
  auto root = mb.initRoot<wire::LogisticsBatch>();

  // Header
  {
    auto hdr = root.initHeader();
    hdr.setFacilityId(to_kj(std::string_view("HUB-DE-04")));
    hdr.setRegion(to_kj(std::string_view("eu-central-2")));
    hdr.setFirmwareRev(to_kj(std::string_view("4.18.2-rc1")));
    hdr.setShiftStartUs(base_us);
    hdr.setShiftEndUs(base_us + 28800ULL * 1000000ULL);
    auto labels = hdr.initLabels(6);
    labels[0].setKey(to_kj(std::string_view("building")));
    labels[0].setVal(to_kj(std::string_view("north-annex")));
    labels[1].setKey(to_kj(std::string_view("conveyor_gen")));
    labels[1].setVal(to_kj(std::string_view("mk4")));
    labels[2].setKey(to_kj(std::string_view("operator_group")));
    labels[2].setVal(to_kj(std::string_view("shift-b")));
    labels[3].setKey(to_kj(std::string_view("run_profile")));
    labels[3].setVal(to_kj(std::string_view(spec.name)));
    labels[4].setKey(to_kj(std::string_view("sorter_mode")));
    labels[4].setVal(to_kj(std::string_view("high-throughput")));
    labels[5].setKey(to_kj(std::string_view("weather_zone")));
    labels[5].setVal(to_kj(std::string_view("temperate")));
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
    auto cat = root.initCatalog(static_cast<unsigned int>(spec.catalog_size));
    for (std::size_t i = 0; i < spec.catalog_size; ++i) {
      auto dst = cat[static_cast<unsigned int>(i)];
      dst.setId(static_cast<std::uint32_t>(i));
      dst.setCode(to_kj(fmt_sku_code(str_buf, i)));
      dst.setAisle(to_kj(kAisles[i % 8]));
      dst.setZoneKind(static_cast<wire::ZoneKind>(i % 4));
    }
  }

  // Lanes
  {
    auto lanes = root.initLanes(static_cast<unsigned int>(spec.lanes));
    const std::size_t base_rec_per_lane = spec.total_records / spec.lanes;
    const std::size_t rem_rec = spec.total_records % spec.lanes;
    const std::size_t base_rd_per_lane = spec.total_readings / spec.lanes;
    const std::size_t rem_rd = spec.total_readings % spec.lanes;

    std::uint64_t next_record_id = 1;
    for (std::size_t l = 0; l < spec.lanes; ++l) {
      const std::size_t n_rec = base_rec_per_lane + (l < rem_rec ? 1 : 0);
      const std::size_t n_rd = base_rd_per_lane + (l < rem_rd ? 1 : 0);
      const std::uint32_t lane_id = static_cast<std::uint32_t>(l + 1);

      auto dl = lanes[static_cast<unsigned int>(l)];
      dl.setLaneId(lane_id);
      dl.setLaneName(to_kj(fmt_lane_name(str_buf, lane_id)));
      dl.setActive((l != spec.lanes - 1) || (spec.lanes <= 4));

      auto recs = dl.initRecords(static_cast<unsigned int>(n_rec));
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

        auto dst = recs[static_cast<unsigned int>(i)];
        dst.setRecordId(rec_id);
        dst.setParentId(parent_id);
        dst.setEnterUs(cursor_us);
        dst.setDwellUs(dwell);
        dst.setCatalogIdx(static_cast<std::uint32_t>(r1 % spec.catalog_size));
        dst.setChuteId(chute_id);
        dst.setTier(tier);
        dst.setState(static_cast<wire::ParcelState>((r1 >> 24) % 4));
        dst.setWeightKg(0.25 + static_cast<double>((r1 >> 32) % 2500) * 0.01);
        dst.setPriority(((r1 >> 48) & 0x7ULL) == 0);

        auto bc = dst.getBarcode();
        if ((r0 & 0x3ULL) == 0) {
          bc.setSome(to_kj(fmt_barcode(str_buf, lane_id, rec_id)));
        } else {
          bc.setNone();
        }

        auto note = dst.getNote();
        switch ((r0 >> 28) % 3) {
          case 0: {
            auto t = note.initTransfer();
            t.setFromChute(chute_id);
            t.setToChute((chute_id + 7U) % 64U);
            t.setDistanceMm(static_cast<std::uint32_t>(1200 + (r0 % 8500)));
            break;
          }
          case 1: {
            auto a = note.initAudit();
            a.setInspectorId(static_cast<std::uint32_t>(100 + (r0 % 40)));
            a.setScore(0.5 + static_cast<double>(r1 % 500) * 0.001);
            a.setPassed((r0 & 0x10ULL) != 0);
            break;
          }
          default: {
            auto h = note.initHold();
            h.setReasonCode(static_cast<std::uint32_t>(400 + (r0 % 25)));
            h.setRetryAfterUs(cursor_us + 60000000ULL);
            h.setEscalated((r0 & 0x20ULL) != 0);
            break;
          }
        }

        const std::size_t n_tags =
            ((r0 >> 36) % 10 < 3) ? (1 + ((r0 >> 40) % 2)) : 0;
        if (n_tags > 0) {
          auto tags = dst.initTags(static_cast<unsigned int>(n_tags));
          for (std::size_t t = 0; t < n_tags; ++t) {
            auto kv = tags[static_cast<unsigned int>(t)];
            kv.setKey(to_kj(kTagKeys[(i + t) % 6]));
            kv.setVal(to_kj(kTagVals[(r1 + t) % 8]));
          }
        }
      }

      auto rds = dl.initReadings(static_cast<unsigned int>(n_rd));
      std::uint64_t rd_us = base_us;
      for (std::size_t i = 0; i < n_rd; ++i) {
        const std::uint64_t r = splitmix64(rng);
        rd_us += 1000ULL + (r & 0x1FFULL);
        auto dst = rds[static_cast<unsigned int>(i)];
        dst.setTickUs(rd_us);
        dst.setSensorIdx(static_cast<std::uint32_t>(i % 16));
        dst.setLoadGrams(static_cast<std::uint32_t>(500 + (r % 45000)));
        dst.setSpeedMmps(800.0f + static_cast<float>((r >> 16) % 1200) * 0.5f);
        dst.setTempC(18.0f + static_cast<float>((r >> 32) % 240) * 0.1f);
      }
    }
  }

  return capnp::messageToFlatArray(mb);
}

kj::Array<capnp::word> native_build_direct_unpacked_flat(std::size_t count,
                                                         std::size_t word_hint,
                                                         std::uint64_t seed) {
  std::uint64_t rng = seed ^ count;
  capnp::MallocMessageBuilder mb(static_cast<unsigned int>(word_hint));
  auto root = mb.initRoot<wire::FlatReadingsBatch>();
  root.setBatchId(42000ULL + count);
  root.setFacilityCode(to_kj(std::string_view("HUB-DE-04")));
  auto rds = root.initReadings(static_cast<unsigned int>(count));
  std::uint64_t t = 1733000000000000ULL;
  for (std::size_t i = 0; i < count; ++i) {
    const std::uint64_t r = splitmix64(rng);
    t += 500ULL + (r & 0xFFULL);
    auto dst = rds[static_cast<unsigned int>(i)];
    dst.setTickUs(t);
    dst.setSensorIdx(static_cast<std::uint32_t>(i % 32));
    dst.setLoadGrams(static_cast<std::uint32_t>(250 + (r % 60000)));
    dst.setSpeedMmps(600.0f + static_cast<float>((r >> 16) % 1600) * 0.5f);
    dst.setTempC(16.0f + static_cast<float>((r >> 32) % 280) * 0.1f);
  }
  return capnp::messageToFlatArray(mb);
}

}  // namespace wb_capnp
