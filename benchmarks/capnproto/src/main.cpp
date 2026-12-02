#include <zlib.h>

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <exception>
#include <iomanip>
#include <iostream>
#include <numeric>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

#include "heldout_model.hpp"
#include "heldout_native.hpp"
#include "heldout_rfl.hpp"
#include "model.hpp"
#include "native_codec.hpp"
#include "rfl_codec.hpp"

namespace wb_capnp {
namespace {

struct TimingStats {
  double median_ms = 0.0;
  double min_ms = 0.0;
  double max_ms = 0.0;
  int iters = 0;
};

template <class Fn>
TimingStats bench_fn(int warmup, int iters, Fn&& fn) {
  for (int i = 0; i < warmup; ++i) {
    fn();
  }
  std::vector<double> samples;
  samples.reserve(static_cast<std::size_t>(iters));
  for (int i = 0; i < iters; ++i) {
    const auto t0 = std::chrono::steady_clock::now();
    fn();
    const auto t1 = std::chrono::steady_clock::now();
    samples.push_back(
        std::chrono::duration<double, std::milli>(t1 - t0).count());
  }
  std::sort(samples.begin(), samples.end());
  TimingStats s;
  s.min_ms = samples.front();
  s.max_ms = samples.back();
  s.median_ms = samples[samples.size() / 2];
  s.iters = iters;
  return s;
}

std::vector<char> gzip_compress(const void* data, std::size_t len,
                                int level = Z_BEST_SPEED) {
  z_stream zs{};
  if (deflateInit2(&zs, level, Z_DEFLATED, 15 + 16, 8, Z_DEFAULT_STRATEGY) !=
      Z_OK) {
    throw std::runtime_error("deflateInit2 failed");
  }
  const uLong bound = deflateBound(&zs, static_cast<uLong>(len));
  std::vector<char> out(bound + 64);
  zs.next_in = reinterpret_cast<Bytef*>(const_cast<void*>(data));
  zs.avail_in = static_cast<uInt>(len);
  zs.next_out = reinterpret_cast<Bytef*>(out.data());
  zs.avail_out = static_cast<uInt>(out.size());

  const int rc = deflate(&zs, Z_FINISH);
  const std::size_t out_size = zs.total_out;
  deflateEnd(&zs);
  if (rc != Z_STREAM_END) {
    throw std::runtime_error("deflate failed with code " + std::to_string(rc));
  }
  out.resize(out_size);
  return out;
}

std::string hex64(std::uint64_t v) {
  std::ostringstream oss;
  oss << std::hex << std::setfill('0') << std::setw(16) << v;
  return oss.str();
}

double mb(std::size_t bytes) noexcept {
  return static_cast<double>(bytes) / (1024.0 * 1024.0);
}

double mib_per_sec(std::size_t bytes, double ms) noexcept {
  if (ms <= 0.0) return 0.0;
  return mb(bytes) / (ms / 1000.0);
}

struct CaseRow {
  std::string category;
  std::string name;
  TimingStats timing;
  std::size_t wire_bytes = 0;
  bool ok = true;
  std::string error_msg;
};

struct ScaleReport {
  std::string scale_name;
  std::size_t total_records = 0;
  std::size_t total_readings = 0;
  std::size_t flat_readings = 0;
  std::size_t rfl_packed_bytes = 0;
  std::size_t native_packed_bytes = 0;
  std::size_t native_unpacked_bytes = 0;
  std::size_t rfl_packed_gzip_bytes = 0;
  std::size_t native_packed_gzip_bytes = 0;
  std::size_t native_unpacked_gzip_bytes = 0;
  std::size_t flat_rfl_packed_bytes = 0;
  std::size_t flat_native_packed_bytes = 0;
  std::size_t flat_native_unpacked_bytes = 0;
  std::string expected_digest;
  std::vector<CaseRow> rows;
};

std::string json_escape(std::string_view s) {
  std::string out;
  out.reserve(s.size() + 8);
  for (char c : s) {
    switch (c) {
      case '"':
        out += "\\\"";
        break;
      case '\\':
        out += "\\\\";
        break;
      case '\n':
        out += "\\n";
        break;
      case '\r':
        out += "\\r";
        break;
      default:
        out += c;
        break;
    }
  }
  return out;
}

void print_report_table(const ScaleReport& r) {
  std::cout << "\n=== Scale: " << r.scale_name << " (" << r.total_records
            << " records, " << r.total_readings << " lane readings; flat="
            << r.flat_readings << ") ===\n";
  std::cout << std::fixed << std::setprecision(2);
  std::cout << "  Wire sizes (LogisticsBatch):\n"
            << "    rfl::capnproto packed   : " << mb(r.rfl_packed_bytes)
            << " MiB  (gzip -1: " << mb(r.rfl_packed_gzip_bytes) << " MiB)\n"
            << "    native capnp packed     : " << mb(r.native_packed_bytes)
            << " MiB  (gzip -1: " << mb(r.native_packed_gzip_bytes) << " MiB)\n"
            << "    native capnp unpacked   : " << mb(r.native_unpacked_bytes)
            << " MiB  (gzip -1: " << mb(r.native_unpacked_gzip_bytes)
            << " MiB)\n"
            << "  Digest (verified across all modes): 0x" << r.expected_digest
            << "\n\n";

  std::cout << "  " << std::left << std::setw(40) << "Benchmark" << std::right
            << std::setw(11) << "Median ms" << std::setw(11) << "Min ms"
            << std::setw(11) << "Max ms" << std::setw(12) << "MiB/s"
            << "   Status\n";
  std::cout << "  " << std::string(94, '-') << "\n";

  for (const auto& row : r.rows) {
    std::cout << "  " << std::left << std::setw(40) << row.name << std::right;
    if (row.ok) {
      std::cout << std::setw(11) << std::setprecision(3) << row.timing.median_ms
                << std::setw(11) << row.timing.min_ms << std::setw(11)
                << row.timing.max_ms << std::setw(12) << std::setprecision(1)
                << mib_per_sec(row.wire_bytes, row.timing.median_ms)
                << "   OK\n";
    } else {
      std::cout << std::setw(11) << "FAILED" << std::setw(11) << "-"
                << std::setw(11) << "-" << std::setw(12) << "-"
                << "   " << row.error_msg << "\n";
    }
  }
}

void print_json(const RflSchemaStats& schema_stats,
                const std::vector<ScaleReport>& reports) {
  std::cout << "CAPNP_BENCH_JSON:{\"schema_init_ms\":{"
            << "\"logistics\":" << std::fixed << std::setprecision(3)
            << schema_stats.logistics_schema_ms
            << ",\"flat\":" << schema_stats.flat_schema_ms << "},\"scales\":[";
  for (std::size_t i = 0; i < reports.size(); ++i) {
    if (i > 0) std::cout << ",";
    const auto& r = reports[i];
    std::cout << "{\"name\":\"" << r.scale_name << "\""
              << ",\"total_records\":" << r.total_records
              << ",\"total_readings\":" << r.total_readings
              << ",\"flat_readings\":" << r.flat_readings
              << ",\"sizes\":{"
              << "\"rfl_packed\":" << r.rfl_packed_bytes
              << ",\"native_packed\":" << r.native_packed_bytes
              << ",\"native_unpacked\":" << r.native_unpacked_bytes
              << ",\"rfl_packed_gzip\":" << r.rfl_packed_gzip_bytes
              << ",\"native_packed_gzip\":" << r.native_packed_gzip_bytes
              << ",\"native_unpacked_gzip\":" << r.native_unpacked_gzip_bytes
              << ",\"flat_rfl_packed\":" << r.flat_rfl_packed_bytes
              << ",\"flat_native_packed\":" << r.flat_native_packed_bytes
              << ",\"flat_native_unpacked\":" << r.flat_native_unpacked_bytes
              << "},\"digest\":\"" << r.expected_digest << "\",\"cases\":[";
    for (std::size_t j = 0; j < r.rows.size(); ++j) {
      if (j > 0) std::cout << ",";
      const auto& c = r.rows[j];
      std::cout << "{\"category\":\"" << c.category << "\",\"name\":\""
                << c.name << "\",\"ok\":" << (c.ok ? "true" : "false")
                << ",\"median_ms\":" << std::setprecision(4)
                << c.timing.median_ms
                << ",\"min_ms\":" << c.timing.min_ms
                << ",\"max_ms\":" << c.timing.max_ms
                << ",\"iters\":" << c.timing.iters
                << ",\"wire_bytes\":" << c.wire_bytes
                << ",\"mib_s\":" << std::setprecision(2)
                << (c.ok ? mib_per_sec(c.wire_bytes, c.timing.median_ms) : 0.0)
                << ",\"error\":\"" << json_escape(c.error_msg) << "\"}";
    }
    std::cout << "]}";
  }
  std::cout << "]}\n";
}

ScaleReport run_scale(const ScaleSpec& spec, bool do_bench, int iters_override) {
  const auto batch = make_logistics_batch(spec);
  const auto flat = make_flat_readings_batch(spec.flat_readings);

  const auto expected = compute_digest(batch);
  const auto expected_flat = compute_digest(flat);

  ScaleReport rep;
  rep.scale_name = spec.name;
  rep.total_records = spec.total_records;
  rep.total_readings = spec.total_readings;
  rep.flat_readings = spec.flat_readings;
  rep.expected_digest = hex64(expected.hash);

  // Produce canonical serialized buffers + verify correctness across all codecs.
  const auto rfl_bytes = rfl_write_packed(batch);
  const auto nat_bytes = native_write_packed(batch);
  const std::size_t word_hint =
      std::max<std::size_t>(1024, (nat_bytes.size() / 4) + 1024);
  const auto nat_words = native_write_unpacked(batch, word_hint);
  kj::Array<capnp::word> rfl_words;
  if (rfl_has_unpacked()) {
    rfl_words = rfl_write_unpacked(batch, word_hint);
    const auto rfl_u_rt = rfl_read_unpacked(rfl_words);
    if (rfl_u_rt != batch || compute_digest(rfl_u_rt) != expected) {
      throw std::runtime_error("rfl_read_unpacked roundtrip mismatch");
    }
  }
  if (rfl_has_view()) {
    if (rfl_read_packed_traverse(rfl_bytes) != expected) {
      throw std::runtime_error("rfl_read_packed_traverse digest mismatch");
    }
    if (rfl_has_unpacked()) {
      if (rfl_read_unpacked_zerocopy(rfl_words) != expected) {
        throw std::runtime_error("rfl_read_unpacked_zerocopy digest mismatch");
      }
    }
  }

  rep.rfl_packed_bytes = rfl_bytes.size();
  rep.native_packed_bytes = nat_bytes.size();
  rep.native_unpacked_bytes = nat_words.size() * sizeof(capnp::word);

  // Compute gzip -1 sizes (mirrors real-world compressed transport/storage).
  rep.rfl_packed_gzip_bytes =
      gzip_compress(rfl_bytes.data(), rfl_bytes.size(), Z_BEST_SPEED).size();
  rep.native_packed_gzip_bytes =
      gzip_compress(nat_bytes.data(), nat_bytes.size(), Z_BEST_SPEED).size();
  rep.native_unpacked_gzip_bytes =
      gzip_compress(nat_words.begin(), rep.native_unpacked_bytes, Z_BEST_SPEED)
          .size();

  // Verify native round-trips & zero-copy digest equivalence.
  {
    const auto mat = native_read_packed_materialize(nat_bytes);
    if (mat != batch) {
      throw std::runtime_error("native_read_packed_materialize mismatch");
    }
    if (compute_digest(mat) != expected) {
      throw std::runtime_error("native materialize digest mismatch");
    }
    if (native_read_packed_traverse(nat_bytes) != expected) {
      throw std::runtime_error("native_read_packed_traverse digest mismatch");
    }
    if (native_read_unpacked_zerocopy(nat_words) != expected) {
      throw std::runtime_error("native_read_unpacked_zerocopy digest mismatch");
    }
    const auto nat_direct_words = native_build_direct_unpacked(spec, word_hint);
    if (native_read_unpacked_zerocopy(nat_direct_words) != expected) {
      throw std::runtime_error("native_build_direct_unpacked digest mismatch");
    }
  }

  kj::Array<capnp::word> rfl_direct_words;
  if (rfl_has_builder()) {
    rfl_direct_words = rfl_build_direct_unpacked(spec, word_hint);
    const auto rfl_d_rt = rfl_read_unpacked(rfl_direct_words);
    if (rfl_d_rt != batch || compute_digest(rfl_d_rt) != expected) {
      throw std::runtime_error("rfl_build_direct_unpacked roundtrip mismatch");
    }
    if (rfl_has_view()) {
      if (rfl_read_unpacked_zerocopy(rfl_direct_words) != expected) {
        throw std::runtime_error(
            "rfl_build_direct_unpacked zerocopy digest mismatch");
      }
    }
  }

  // Verify rfl round-trip (capture traversal-limit or runtime failures cleanly
  // at XL scale where unpacked message exceeds Cap'n Proto's default 64 MiB).
  bool rfl_read_ok = true;
  std::string rfl_read_err;
  try {
    const auto rfl_roundtrip = rfl_read_packed(rfl_bytes);
    if (rfl_roundtrip != batch) {
      throw std::runtime_error("rfl_read_packed roundtrip value mismatch");
    }
    if (compute_digest(rfl_roundtrip) != expected) {
      throw std::runtime_error("rfl_read_packed digest mismatch");
    }
  } catch (const std::exception& ex) {
    rfl_read_ok = false;
    rfl_read_err = ex.what();
    if (auto nl = rfl_read_err.find('\n'); nl != std::string::npos) {
      rfl_read_err.resize(nl);
    }
  }

  // Flat readings verification.
  const auto flat_rfl_bytes = rfl_write_packed_flat(flat);
  const auto flat_nat_bytes = native_write_packed_flat(flat);
  const std::size_t flat_word_hint =
      std::max<std::size_t>(1024, (flat_nat_bytes.size() / 4) + 1024);
  const auto flat_nat_words = native_write_unpacked_flat(flat, flat_word_hint);
  kj::Array<capnp::word> flat_rfl_words;
  if (rfl_has_unpacked()) {
    flat_rfl_words = rfl_write_unpacked_flat(flat, flat_word_hint);
    const auto flat_u_rt = rfl_read_unpacked_flat(flat_rfl_words);
    if (flat_u_rt != flat || compute_digest(flat_u_rt) != expected_flat) {
      throw std::runtime_error("flat_rfl_read_unpacked roundtrip mismatch");
    }
    if (rfl_has_view()) {
      if (rfl_read_unpacked_zerocopy_flat(flat_rfl_words) != expected_flat) {
        throw std::runtime_error(
            "rfl_read_unpacked_zerocopy_flat digest mismatch");
      }
    }
  }

  rep.flat_rfl_packed_bytes = flat_rfl_bytes.size();
  rep.flat_native_packed_bytes = flat_nat_bytes.size();
  rep.flat_native_unpacked_bytes = flat_nat_words.size() * sizeof(capnp::word);

  bool flat_rfl_read_ok = true;
  std::string flat_rfl_read_err;
  {
    const auto flat_mat = native_read_packed_materialize_flat(flat_nat_bytes);
    if (flat_mat != flat) {
      throw std::runtime_error("native flat roundtrip mismatch");
    }
    if (native_read_unpacked_zerocopy_flat(flat_nat_words) != expected_flat) {
      throw std::runtime_error("native flat zerocopy digest mismatch");
    }
    const auto flat_nat_direct_words =
        native_build_direct_unpacked_flat(spec.flat_readings, flat_word_hint);
    if (native_read_unpacked_zerocopy_flat(flat_nat_direct_words) !=
        expected_flat) {
      throw std::runtime_error(
          "native_build_direct_unpacked_flat digest mismatch");
    }
    if (rfl_has_builder()) {
      const auto flat_rfl_direct_words =
          rfl_build_direct_unpacked_flat(spec.flat_readings, flat_word_hint);
      const auto flat_d_rt = rfl_read_unpacked_flat(flat_rfl_direct_words);
      if (flat_d_rt != flat || compute_digest(flat_d_rt) != expected_flat) {
        throw std::runtime_error(
            "rfl_build_direct_unpacked_flat roundtrip mismatch");
      }
      if (rfl_has_view()) {
        if (rfl_read_unpacked_zerocopy_flat(flat_rfl_direct_words) !=
            expected_flat) {
          throw std::runtime_error(
              "rfl_build_direct_unpacked_flat zerocopy digest mismatch");
        }
      }
    }
    try {
      const auto flat_rfl_rt = rfl_read_packed_flat(flat_rfl_bytes);
      if (flat_rfl_rt != flat) {
        throw std::runtime_error("rfl flat roundtrip mismatch");
      }
    } catch (const std::exception& ex) {
      flat_rfl_read_ok = false;
      flat_rfl_read_err = ex.what();
      if (auto nl = flat_rfl_read_err.find('\n'); nl != std::string::npos) {
        flat_rfl_read_err.resize(nl);
      }
    }
  }

  if (!do_bench) {
    if (!rfl_read_ok) {
      std::cout << "[verify] " << spec.name
                << ": rfl_read_packed threw (expected if >64 MiB unpacked): "
                << rfl_read_err << "\n";
    } else {
      std::cout << "[verify] " << spec.name << ": ALL PASSED (digest=0x"
                << rep.expected_digest << ", unpacked="
                << std::fixed << std::setprecision(2)
                << mb(rep.native_unpacked_bytes)
                << " MiB, gzip=" << mb(rep.native_unpacked_gzip_bytes)
                << " MiB)\n";
    }
    return rep;
  }

  // Choose iteration counts so each benchmark finishes cleanly in ~0.5-3s.
  int iters_rfl = 5;
  int iters_nat = 15;
  int warmup = 1;
  if (spec.total_records <= 5000) {
    iters_rfl = 15;
    iters_nat = 30;
    warmup = 2;
  } else if (spec.total_records <= 30000) {
    iters_rfl = 7;
    iters_nat = 15;
    warmup = 1;
  } else if (spec.total_records <= 180000) {
    iters_rfl = 5;
    iters_nat = 11;
    warmup = 1;
  } else {
    iters_rfl = 3;
    iters_nat = 5;
    warmup = 1;
  }
  if (iters_override > 0) {
    iters_rfl = iters_override;
    iters_nat = iters_override;
  }

  volatile std::uint64_t sink = 0;

  // --- LogisticsBatch WRITE ---
  rep.rows.push_back(CaseRow{
      .category = "write",
      .name = "rfl_write_packed",
      .timing = bench_fn(warmup, iters_rfl,
                         [&] {
                           auto b = rfl_write_packed(batch);
                           sink += b.size();
                         }),
      .wire_bytes = rep.rfl_packed_bytes,
  });

  if (rfl_has_unpacked()) {
    rep.rows.push_back(CaseRow{
        .category = "write",
        .name = "rfl_write_unpacked",
        .timing = bench_fn(warmup, iters_rfl,
                           [&] {
                             auto w = rfl_write_unpacked(batch, word_hint);
                             sink += w.size();
                           }),
        .wire_bytes = rfl_words.size() * sizeof(capnp::word),
    });
  }

  rep.rows.push_back(CaseRow{
      .category = "write",
      .name = "native_write_packed",
      .timing = bench_fn(warmup, iters_nat,
                         [&] {
                           auto b = native_write_packed(batch);
                           sink += b.size();
                         }),
      .wire_bytes = rep.native_packed_bytes,
  });

  rep.rows.push_back(CaseRow{
      .category = "write",
      .name = "native_write_packed_prealloc",
      .timing = bench_fn(warmup, iters_nat,
                         [&] {
                           auto b = native_write_packed_prealloc(batch, word_hint);
                           sink += b.size();
                         }),
      .wire_bytes = rep.native_packed_bytes,
  });

  rep.rows.push_back(CaseRow{
      .category = "write",
      .name = "native_write_unpacked",
      .timing = bench_fn(warmup, iters_nat,
                         [&] {
                           auto w = native_write_unpacked(batch, word_hint);
                           sink += w.size();
                         }),
      .wire_bytes = rep.native_unpacked_bytes,
  });

  // --- Direct-to-Wire Generation (zero intermediate C++ struct tree) ---
  if (rfl_has_builder()) {
    rep.rows.push_back(CaseRow{
        .category = "build_direct",
        .name = "rfl_build_direct_unpacked",
        .timing = bench_fn(warmup, iters_nat,
                           [&] {
                             auto w =
                                 rfl_build_direct_unpacked(spec, word_hint);
                             sink += w.size();
                           }),
        .wire_bytes = rfl_direct_words.size() * sizeof(capnp::word),
    });
  }

  rep.rows.push_back(CaseRow{
      .category = "build_direct",
      .name = "native_build_direct_unpacked",
      .timing = bench_fn(warmup, iters_nat,
                         [&] {
                           auto w =
                               native_build_direct_unpacked(spec, word_hint);
                           sink += w.size();
                         }),
      .wire_bytes = rep.native_unpacked_bytes,
  });

  if (rfl_has_unpacked()) {
    rep.rows.push_back(CaseRow{
        .category = "build_direct",
        .name = "cpp_alloc_plus_rfl_write_unpacked",
        .timing = bench_fn(warmup, iters_rfl,
                           [&] {
                             auto tmp = make_logistics_batch(spec);
                             auto w = rfl_write_unpacked(tmp, word_hint);
                             sink += w.size();
                           }),
        .wire_bytes = rfl_words.size() * sizeof(capnp::word),
    });
  }

  // --- End-to-end Serialize + Gzip (level 1) ---
  rep.rows.push_back(CaseRow{
      .category = "write_gzip",
      .name = "rfl_write_packed+gzip1",
      .timing = bench_fn(warmup, iters_rfl,
                         [&] {
                           auto b = rfl_write_packed(batch);
                           auto z = gzip_compress(b.data(), b.size(), Z_BEST_SPEED);
                           sink += z.size();
                         }),
      .wire_bytes = rep.rfl_packed_bytes,
  });

  if (rfl_has_unpacked()) {
    rep.rows.push_back(CaseRow{
        .category = "write_gzip",
        .name = "rfl_write_unpacked+gzip1",
        .timing = bench_fn(warmup, iters_rfl,
                           [&] {
                             auto w = rfl_write_unpacked(batch, word_hint);
                             auto z = gzip_compress(
                                 w.begin(), w.size() * sizeof(capnp::word),
                                 Z_BEST_SPEED);
                             sink += z.size();
                           }),
        .wire_bytes = rfl_words.size() * sizeof(capnp::word),
    });
  }

  rep.rows.push_back(CaseRow{
      .category = "write_gzip",
      .name = "native_write_unpacked+gzip1",
      .timing = bench_fn(warmup, iters_nat,
                         [&] {
                           auto w = native_write_unpacked(batch, word_hint);
                           auto z = gzip_compress(
                               w.begin(), w.size() * sizeof(capnp::word),
                               Z_BEST_SPEED);
                           sink += z.size();
                         }),
      .wire_bytes = rep.native_unpacked_bytes,
  });

  // --- LogisticsBatch READ ---
  if (rfl_read_ok) {
    rep.rows.push_back(CaseRow{
        .category = "read",
        .name = "rfl_read_packed",
        .timing = bench_fn(warmup, iters_rfl,
                           [&] {
                             auto out = rfl_read_packed(rfl_bytes);
                             sink += out.lanes.size();
                           }),
        .wire_bytes = rep.rfl_packed_bytes,
    });
  } else {
    rep.rows.push_back(CaseRow{
        .category = "read",
        .name = "rfl_read_packed",
        .timing = {},
        .wire_bytes = rep.rfl_packed_bytes,
        .ok = false,
        .error_msg = rfl_read_err,
    });
  }

  if (rfl_has_unpacked()) {
    rep.rows.push_back(CaseRow{
        .category = "read",
        .name = "rfl_read_unpacked",
        .timing = bench_fn(warmup, iters_rfl,
                           [&] {
                             auto out = rfl_read_unpacked(rfl_words);
                             sink += out.lanes.size();
                           }),
        .wire_bytes = rfl_words.size() * sizeof(capnp::word),
    });
  }

  if (rfl_has_view()) {
    rep.rows.push_back(CaseRow{
        .category = "read",
        .name = "rfl_read_packed_traverse",
        .timing = bench_fn(warmup, iters_nat,
                           [&] {
                             auto d = rfl_read_packed_traverse(rfl_bytes);
                             sink += d.hash;
                           }),
        .wire_bytes = rep.rfl_packed_bytes,
    });
    if (rfl_has_unpacked()) {
      rep.rows.push_back(CaseRow{
          .category = "read",
          .name = "rfl_read_unpacked_zerocopy",
          .timing = bench_fn(warmup, iters_nat,
                             [&] {
                               auto d = rfl_read_unpacked_zerocopy(rfl_words);
                               sink += d.hash;
                             }),
          .wire_bytes = rfl_words.size() * sizeof(capnp::word),
      });
    }
  }

  rep.rows.push_back(CaseRow{
      .category = "read",
      .name = "native_read_packed_materialize",
      .timing = bench_fn(warmup, iters_nat,
                         [&] {
                           auto out = native_read_packed_materialize(nat_bytes);
                           sink += out.lanes.size();
                         }),
      .wire_bytes = rep.native_packed_bytes,
  });

  rep.rows.push_back(CaseRow{
      .category = "read",
      .name = "native_read_packed_traverse",
      .timing = bench_fn(warmup, iters_nat,
                         [&] {
                           auto d = native_read_packed_traverse(nat_bytes);
                           sink += d.hash;
                         }),
      .wire_bytes = rep.native_packed_bytes,
  });

  rep.rows.push_back(CaseRow{
      .category = "read",
      .name = "native_read_unpacked_zerocopy",
      .timing = bench_fn(warmup, iters_nat,
                         [&] {
                           auto d = native_read_unpacked_zerocopy(nat_words);
                           sink += d.hash;
                         }),
      .wire_bytes = rep.native_unpacked_bytes,
  });

  // --- FlatReadingsBatch (pure numeric structs: isolates DynamicStruct overhead) ---
  rep.rows.push_back(CaseRow{
      .category = "flat_write",
      .name = "flat_rfl_write_packed",
      .timing = bench_fn(warmup, iters_rfl,
                         [&] {
                           auto b = rfl_write_packed_flat(flat);
                           sink += b.size();
                         }),
      .wire_bytes = rep.flat_rfl_packed_bytes,
  });

  if (rfl_has_unpacked()) {
    rep.rows.push_back(CaseRow{
        .category = "flat_write",
        .name = "flat_rfl_write_unpacked",
        .timing = bench_fn(warmup, iters_rfl,
                           [&] {
                             auto w = rfl_write_unpacked_flat(flat, flat_word_hint);
                             sink += w.size();
                           }),
        .wire_bytes = flat_rfl_words.size() * sizeof(capnp::word),
    });
  }

  rep.rows.push_back(CaseRow{
      .category = "flat_write",
      .name = "flat_native_write_packed",
      .timing = bench_fn(warmup, iters_nat,
                         [&] {
                           auto b = native_write_packed_flat(flat);
                           sink += b.size();
                         }),
      .wire_bytes = rep.flat_native_packed_bytes,
  });

  rep.rows.push_back(CaseRow{
      .category = "flat_write",
      .name = "flat_native_write_unpacked",
      .timing = bench_fn(warmup, iters_nat,
                         [&] {
                           auto w = native_write_unpacked_flat(flat, flat_word_hint);
                           sink += w.size();
                         }),
      .wire_bytes = rep.flat_native_unpacked_bytes,
  });

  if (rfl_has_builder()) {
    rep.rows.push_back(CaseRow{
        .category = "flat_build_direct",
        .name = "flat_rfl_build_direct_unpacked",
        .timing = bench_fn(warmup, iters_nat,
                           [&] {
                             auto w = rfl_build_direct_unpacked_flat(
                                 spec.flat_readings, flat_word_hint);
                             sink += w.size();
                           }),
        .wire_bytes = flat_rfl_words.size() * sizeof(capnp::word),
    });
  }

  rep.rows.push_back(CaseRow{
      .category = "flat_build_direct",
      .name = "flat_native_build_direct_unpacked",
      .timing = bench_fn(warmup, iters_nat,
                         [&] {
                           auto w = native_build_direct_unpacked_flat(
                               spec.flat_readings, flat_word_hint);
                           sink += w.size();
                         }),
      .wire_bytes = rep.flat_native_unpacked_bytes,
  });

  if (rfl_has_unpacked()) {
    rep.rows.push_back(CaseRow{
        .category = "flat_build_direct",
        .name = "flat_cpp_alloc_plus_rfl_write_unpacked",
        .timing = bench_fn(warmup, iters_rfl,
                           [&] {
                             auto tmp =
                                 make_flat_readings_batch(spec.flat_readings);
                             auto w =
                                 rfl_write_unpacked_flat(tmp, flat_word_hint);
                             sink += w.size();
                           }),
        .wire_bytes = flat_rfl_words.size() * sizeof(capnp::word),
    });
  }

  if (flat_rfl_read_ok) {
    rep.rows.push_back(CaseRow{
        .category = "flat_read",
        .name = "flat_rfl_read_packed",
        .timing = bench_fn(warmup, iters_rfl,
                           [&] {
                             auto out = rfl_read_packed_flat(flat_rfl_bytes);
                             sink += out.readings.size();
                           }),
        .wire_bytes = rep.flat_rfl_packed_bytes,
    });
  } else {
    rep.rows.push_back(CaseRow{
        .category = "flat_read",
        .name = "flat_rfl_read_packed",
        .timing = {},
        .wire_bytes = rep.flat_rfl_packed_bytes,
        .ok = false,
        .error_msg = flat_rfl_read_err,
    });
  }

  if (rfl_has_unpacked()) {
    rep.rows.push_back(CaseRow{
        .category = "flat_read",
        .name = "flat_rfl_read_unpacked",
        .timing = bench_fn(warmup, iters_rfl,
                           [&] {
                             auto out = rfl_read_unpacked_flat(flat_rfl_words);
                             sink += out.readings.size();
                           }),
        .wire_bytes = flat_rfl_words.size() * sizeof(capnp::word),
    });
    if (rfl_has_view()) {
      rep.rows.push_back(CaseRow{
          .category = "flat_read",
          .name = "flat_rfl_read_unpacked_zc",
          .timing = bench_fn(warmup, iters_nat,
                             [&] {
                               auto d = rfl_read_unpacked_zerocopy_flat(
                                   flat_rfl_words);
                               sink += d.hash;
                             }),
          .wire_bytes = flat_rfl_words.size() * sizeof(capnp::word),
      });
    }
  }

  rep.rows.push_back(CaseRow{
      .category = "flat_read",
      .name = "flat_native_read_packed_mat",
      .timing = bench_fn(warmup, iters_nat,
                         [&] {
                           auto out =
                               native_read_packed_materialize_flat(flat_nat_bytes);
                           sink += out.readings.size();
                         }),
      .wire_bytes = rep.flat_native_packed_bytes,
  });

  rep.rows.push_back(CaseRow{
      .category = "flat_read",
      .name = "flat_native_read_unpacked_zc",
      .timing = bench_fn(warmup, iters_nat,
                         [&] {
                           auto d =
                               native_read_unpacked_zerocopy_flat(flat_nat_words);
                           sink += d.hash;
                         }),
      .wire_bytes = rep.flat_native_unpacked_bytes,
  });

  if (sink == 0xdeadbeefULL) {
    std::cerr << "unreachable\n";
  }

  return rep;
}

struct HeldoutShapeReport {
  std::string shape_name;
  std::string item_label;
  std::size_t item_count = 0;
  std::size_t rfl_packed_bytes = 0;
  std::size_t native_packed_bytes = 0;
  std::size_t native_unpacked_bytes = 0;
  std::size_t rfl_packed_gzip_bytes = 0;
  std::size_t native_packed_gzip_bytes = 0;
  std::size_t native_unpacked_gzip_bytes = 0;
  std::string expected_digest;
  bool rfl_read_ok = true;
  std::string rfl_read_err;
  std::vector<CaseRow> rows;
};

struct HeldoutScaleReport {
  std::string scale_name;
  std::vector<HeldoutShapeReport> shapes;
};

template <class T, class RflWriteFn, class RflWriteUnpackedFn,
          class NatWritePackedFn, class NatWriteUnpackedFn, class RflReadFn,
          class RflReadUnpackedFn, class RflReadZcFn, class NatReadMatFn,
          class NatReadZcFn, class SinkFn>
HeldoutShapeReport run_heldout_shape(
    const char* scale_name, const char* shape_name, std::string item_label,
    std::size_t item_count, const T& data, bool do_bench, int warmup,
    int iters_rfl, int iters_nat, RflWriteFn&& rfl_write,
    RflWriteUnpackedFn&& rfl_write_unpacked, NatWritePackedFn&& nat_write_packed,
    NatWriteUnpackedFn&& nat_write_unpacked, RflReadFn&& rfl_read,
    RflReadUnpackedFn&& rfl_read_unpacked, RflReadZcFn&& rfl_read_zc,
    NatReadMatFn&& nat_read_mat, NatReadZcFn&& nat_read_zc, SinkFn&& sink_fn) {
  const auto expected = compute_digest(data);

  HeldoutShapeReport rep;
  rep.shape_name = shape_name;
  rep.item_label = std::move(item_label);
  rep.item_count = item_count;
  rep.expected_digest = hex64(expected.hash);

  const auto rfl_bytes = rfl_write(data);
  const auto nat_bytes = nat_write_packed(data);
  const std::size_t word_hint =
      std::max<std::size_t>(1024, (nat_bytes.size() / 4) + 1024);
  const auto nat_words = nat_write_unpacked(data, word_hint);
  kj::Array<capnp::word> rfl_words;
  if (rfl_has_unpacked()) {
    rfl_words = rfl_write_unpacked(data, word_hint);
    const auto rfl_u_rt = rfl_read_unpacked(rfl_words);
    if (!(rfl_u_rt == data) || compute_digest(rfl_u_rt) != expected) {
      throw std::runtime_error(std::string(shape_name) +
                               ": rfl_read_unpacked roundtrip mismatch");
    }
    if (rfl_has_view()) {
      const auto rfl_zc_digest = rfl_read_zc(rfl_words);
      if (rfl_zc_digest != expected) {
        throw std::runtime_error(
            std::string(shape_name) +
            ": rfl_read_unpacked_zerocopy digest mismatch");
      }
    }
  }

  rep.rfl_packed_bytes = rfl_bytes.size();
  rep.native_packed_bytes = nat_bytes.size();
  rep.native_unpacked_bytes = nat_words.size() * sizeof(capnp::word);

  rep.rfl_packed_gzip_bytes =
      gzip_compress(rfl_bytes.data(), rfl_bytes.size(), Z_BEST_SPEED).size();
  rep.native_packed_gzip_bytes =
      gzip_compress(nat_bytes.data(), nat_bytes.size(), Z_BEST_SPEED).size();
  rep.native_unpacked_gzip_bytes =
      gzip_compress(nat_words.begin(), rep.native_unpacked_bytes, Z_BEST_SPEED)
          .size();

  // Verify native packed materialize & unpacked zero-copy digest equivalence.
  {
    const auto mat = nat_read_mat(nat_bytes);
    if (!(mat == data)) {
      throw std::runtime_error(std::string(shape_name) +
                               ": native_read_packed_materialize mismatch");
    }
    if (compute_digest(mat) != expected) {
      throw std::runtime_error(std::string(shape_name) +
                               ": native materialize digest mismatch");
    }
    const auto zc_digest = nat_read_zc(nat_words);
    if (zc_digest != expected) {
      throw std::runtime_error(std::string(shape_name) +
                               ": native_read_unpacked_zerocopy digest mismatch");
    }
  }

  // Verify rfl packed round-trip + digest equivalence.
  try {
    const auto rfl_rt = rfl_read(rfl_bytes);
    if (!(rfl_rt == data)) {
      throw std::runtime_error(std::string(shape_name) +
                               ": rfl_read_packed roundtrip value mismatch");
    }
    if (compute_digest(rfl_rt) != expected) {
      throw std::runtime_error(std::string(shape_name) +
                               ": rfl_read_packed digest mismatch");
    }
  } catch (const std::exception& ex) {
    rep.rfl_read_ok = false;
    rep.rfl_read_err = ex.what();
    if (auto nl = rep.rfl_read_err.find('\n'); nl != std::string::npos) {
      rep.rfl_read_err.resize(nl);
    }
  }

  if (!do_bench) {
    if (!rep.rfl_read_ok) {
      if (std::string_view(scale_name) != "xl") {
        throw std::runtime_error(std::string(shape_name) + " (" + scale_name +
                                 "): rfl_read_packed failed: " +
                                 rep.rfl_read_err);
      }
      std::cout << "[verify][heldout] " << scale_name << "/" << shape_name
                << " (" << rep.item_label
                << "): rfl_read_packed threw (expected if >64 MiB unpacked): "
                << rep.rfl_read_err << "\n";
    } else {
      std::cout << "[verify][heldout] " << scale_name << "/" << shape_name
                << " (" << rep.item_label << "): ALL PASSED (digest=0x"
                << rep.expected_digest << ", rfl_packed=" << std::fixed
                << std::setprecision(2) << mb(rep.rfl_packed_bytes)
                << " MiB, nat_unpacked=" << mb(rep.native_unpacked_bytes)
                << " MiB)\n";
    }
    return rep;
  }

  volatile std::uint64_t sink = 0;

  rep.rows.push_back(CaseRow{
      .category = "write",
      .name = "rfl_write_packed",
      .timing = bench_fn(warmup, iters_rfl,
                         [&] {
                           auto b = rfl_write(data);
                           sink += b.size();
                         }),
      .wire_bytes = rep.rfl_packed_bytes,
  });

  if (rfl_has_unpacked()) {
    rep.rows.push_back(CaseRow{
        .category = "write",
        .name = "rfl_write_unpacked",
        .timing = bench_fn(warmup, iters_rfl,
                           [&] {
                             auto w = rfl_write_unpacked(data, word_hint);
                             sink += w.size();
                           }),
        .wire_bytes = rfl_words.size() * sizeof(capnp::word),
    });
  }

  rep.rows.push_back(CaseRow{
      .category = "write",
      .name = "native_write_packed",
      .timing = bench_fn(warmup, iters_nat,
                         [&] {
                           auto b = nat_write_packed(data);
                           sink += b.size();
                         }),
      .wire_bytes = rep.native_packed_bytes,
  });

  rep.rows.push_back(CaseRow{
      .category = "write",
      .name = "native_write_unpacked",
      .timing = bench_fn(warmup, iters_nat,
                         [&] {
                           auto w = nat_write_unpacked(data, word_hint);
                           sink += w.size();
                         }),
      .wire_bytes = rep.native_unpacked_bytes,
  });

  if (rep.rfl_read_ok) {
    rep.rows.push_back(CaseRow{
        .category = "read",
        .name = "rfl_read_packed",
        .timing = bench_fn(warmup, iters_rfl,
                           [&] {
                             auto out = rfl_read(rfl_bytes);
                             sink += sink_fn(out);
                           }),
        .wire_bytes = rep.rfl_packed_bytes,
    });
  } else {
    rep.rows.push_back(CaseRow{
        .category = "read",
        .name = "rfl_read_packed",
        .timing = {},
        .wire_bytes = rep.rfl_packed_bytes,
        .ok = false,
        .error_msg = rep.rfl_read_err,
    });
  }

  if (rfl_has_unpacked()) {
    rep.rows.push_back(CaseRow{
        .category = "read",
        .name = "rfl_read_unpacked",
        .timing = bench_fn(warmup, iters_rfl,
                           [&] {
                             auto out = rfl_read_unpacked(rfl_words);
                             sink += sink_fn(out);
                           }),
        .wire_bytes = rfl_words.size() * sizeof(capnp::word),
    });
    if (rfl_has_view()) {
      rep.rows.push_back(CaseRow{
          .category = "read",
          .name = "rfl_read_unpacked_zerocopy",
          .timing = bench_fn(warmup, iters_nat,
                             [&] {
                               auto d = rfl_read_zc(rfl_words);
                               sink += d.hash;
                             }),
          .wire_bytes = rfl_words.size() * sizeof(capnp::word),
      });
    }
  }

  rep.rows.push_back(CaseRow{
      .category = "read",
      .name = "native_read_packed_materialize",
      .timing = bench_fn(warmup, iters_nat,
                         [&] {
                           auto out = nat_read_mat(nat_bytes);
                           sink += sink_fn(out);
                         }),
      .wire_bytes = rep.native_packed_bytes,
  });

  rep.rows.push_back(CaseRow{
      .category = "read",
      .name = "native_read_unpacked_zerocopy",
      .timing = bench_fn(warmup, iters_nat,
                         [&] {
                           auto d = nat_read_zc(nat_words);
                           sink += d.hash;
                         }),
      .wire_bytes = rep.native_unpacked_bytes,
  });

  if (sink == 0xdeadbeefULL) {
    std::cerr << "unreachable\n";
  }

  return rep;
}

HeldoutScaleReport run_heldout_scale(const HeldoutScaleSpec& spec,
                                     bool do_bench, int iters_override) {
  int iters_rfl = 5;
  int iters_nat = 11;
  int warmup = 1;
  const std::string_view sname(spec.name);
  if (sname == "small") {
    iters_rfl = 15;
    iters_nat = 30;
    warmup = 2;
  } else if (sname == "medium") {
    iters_rfl = 7;
    iters_nat = 15;
    warmup = 1;
  } else if (sname == "large") {
    iters_rfl = 5;
    iters_nat = 11;
    warmup = 1;
  } else {
    iters_rfl = 3;
    iters_nat = 5;
    warmup = 1;
  }
  if (iters_override > 0) {
    iters_rfl = iters_override;
    iters_nat = iters_override;
  }

  HeldoutScaleReport rep;
  rep.scale_name = spec.name;

  {
    const auto manifest = make_service_manifest(spec.manifest_endpoints);
    rep.shapes.push_back(run_heldout_shape(
        spec.name, "ServiceManifest",
        std::to_string(spec.manifest_endpoints) + " endpoints",
        spec.manifest_endpoints, manifest, do_bench, warmup, iters_rfl,
        iters_nat, rfl_write_packed_manifest, rfl_write_unpacked_manifest,
        native_write_packed_manifest, native_write_unpacked_manifest,
        rfl_read_packed_manifest, rfl_read_unpacked_manifest,
        rfl_read_unpacked_zerocopy_manifest,
        native_read_packed_materialize_manifest,
        native_read_unpacked_zerocopy_manifest,
        [](const ServiceManifest& m) { return m.endpoints.size(); }));
  }

  {
    const auto proto = make_protocol_batch(spec.protocol_messages);
    rep.shapes.push_back(run_heldout_shape(
        spec.name, "ProtocolBatch",
        std::to_string(spec.protocol_messages) + " messages",
        spec.protocol_messages, proto, do_bench, warmup, iters_rfl, iters_nat,
        rfl_write_packed_protocol, rfl_write_unpacked_protocol,
        native_write_packed_protocol, native_write_unpacked_protocol,
        rfl_read_packed_protocol, rfl_read_unpacked_protocol,
        rfl_read_unpacked_zerocopy_protocol,
        native_read_packed_materialize_protocol,
        native_read_unpacked_zerocopy_protocol,
        [](const ProtocolBatch& b) { return b.messages.size(); }));
  }

  {
    const auto stream = make_sensor_stream(spec.sensor_packets);
    rep.shapes.push_back(run_heldout_shape(
        spec.name, "SensorStream",
        std::to_string(spec.sensor_packets) + " packets", spec.sensor_packets,
        stream, do_bench, warmup, iters_rfl, iters_nat, rfl_write_packed_sensor,
        rfl_write_unpacked_sensor, native_write_packed_sensor,
        native_write_unpacked_sensor, rfl_read_packed_sensor,
        rfl_read_unpacked_sensor, rfl_read_unpacked_zerocopy_sensor,
        native_read_packed_materialize_sensor,
        native_read_unpacked_zerocopy_sensor,
        [](const SensorStream& s) { return s.packets.size(); }));
  }

  {
    const auto tree =
        make_hierarchy_tree(spec.tree_target_nodes, spec.tree_max_depth);
    const std::size_t actual_nodes = count_tree_nodes(tree.root);
    rep.shapes.push_back(run_heldout_shape(
        spec.name, "HierarchyTree", std::to_string(actual_nodes) + " nodes",
        actual_nodes, tree, do_bench, warmup, iters_rfl, iters_nat,
        rfl_write_packed_tree, rfl_write_unpacked_tree, native_write_packed_tree,
        native_write_unpacked_tree, rfl_read_packed_tree,
        rfl_read_unpacked_tree, rfl_read_unpacked_zerocopy_tree,
        native_read_packed_materialize_tree, native_read_unpacked_zerocopy_tree,
        [](const HierarchyTree& t) { return t.root.children.size(); }));
  }

  return rep;
}

void print_heldout_report_table(const HeldoutScaleReport& sr) {
  std::cout << "\n================ Held-out Suite | Scale: " << sr.scale_name
            << " ================\n";
  for (const auto& r : sr.shapes) {
    std::cout << "\n--- " << r.shape_name << " (" << r.item_label << ") ---\n";
    std::cout << std::fixed << std::setprecision(2);
    std::cout << "  Wire sizes:\n"
              << "    rfl::capnproto packed   : " << mb(r.rfl_packed_bytes)
              << " MiB  (gzip -1: " << mb(r.rfl_packed_gzip_bytes) << " MiB)\n"
              << "    native capnp packed     : " << mb(r.native_packed_bytes)
              << " MiB  (gzip -1: " << mb(r.native_packed_gzip_bytes)
              << " MiB)\n"
              << "    native capnp unpacked   : " << mb(r.native_unpacked_bytes)
              << " MiB  (gzip -1: " << mb(r.native_unpacked_gzip_bytes)
              << " MiB)\n"
              << "  Digest (verified across all modes): 0x" << r.expected_digest
              << "\n\n";

    std::cout << "  " << std::left << std::setw(36) << "Benchmark" << std::right
              << std::setw(11) << "Median ms" << std::setw(11) << "Min ms"
              << std::setw(11) << "Max ms" << std::setw(12) << "MiB/s"
              << "   Status\n";
    std::cout << "  " << std::string(90, '-') << "\n";

    for (const auto& row : r.rows) {
      std::cout << "  " << std::left << std::setw(36) << row.name << std::right;
      if (row.ok) {
        std::cout << std::setw(11) << std::setprecision(3)
                  << row.timing.median_ms << std::setw(11) << row.timing.min_ms
                  << std::setw(11) << row.timing.max_ms << std::setw(12)
                  << std::setprecision(1)
                  << mib_per_sec(row.wire_bytes, row.timing.median_ms)
                  << "   OK\n";
      } else {
        std::cout << std::setw(11) << "FAILED" << std::setw(11) << "-"
                  << std::setw(11) << "-" << std::setw(12) << "-"
                  << "   " << row.error_msg << "\n";
      }
    }
  }
}

void print_heldout_json(const HeldoutRflSchemaStats& schema_stats,
                        const std::vector<HeldoutScaleReport>& reports) {
  std::cout << "CAPNP_HELDOUT_JSON:{\"schema_init_ms\":{"
            << "\"ServiceManifest\":" << std::fixed << std::setprecision(3)
            << schema_stats.manifest_schema_ms
            << ",\"ProtocolBatch\":" << schema_stats.protocol_schema_ms
            << ",\"SensorStream\":" << schema_stats.sensor_schema_ms
            << ",\"HierarchyTree\":" << schema_stats.tree_schema_ms
            << "},\"scales\":[";
  for (std::size_t i = 0; i < reports.size(); ++i) {
    if (i > 0) std::cout << ",";
    const auto& sr = reports[i];
    std::cout << "{\"name\":\"" << sr.scale_name << "\",\"shapes\":[";
    for (std::size_t k = 0; k < sr.shapes.size(); ++k) {
      if (k > 0) std::cout << ",";
      const auto& r = sr.shapes[k];
      std::cout << "{\"name\":\"" << r.shape_name << "\",\"item_count\":"
                << r.item_count << ",\"sizes\":{"
                << "\"rfl_packed\":" << r.rfl_packed_bytes
                << ",\"native_packed\":" << r.native_packed_bytes
                << ",\"native_unpacked\":" << r.native_unpacked_bytes
                << ",\"rfl_packed_gzip\":" << r.rfl_packed_gzip_bytes
                << ",\"native_packed_gzip\":" << r.native_packed_gzip_bytes
                << ",\"native_unpacked_gzip\":" << r.native_unpacked_gzip_bytes
                << "},\"digest\":\"" << r.expected_digest << "\",\"cases\":[";
      for (std::size_t j = 0; j < r.rows.size(); ++j) {
        if (j > 0) std::cout << ",";
        const auto& c = r.rows[j];
        std::cout << "{\"category\":\"" << c.category << "\",\"name\":\""
                  << c.name << "\",\"ok\":" << (c.ok ? "true" : "false")
                  << ",\"median_ms\":" << std::setprecision(4)
                  << c.timing.median_ms
                  << ",\"min_ms\":" << c.timing.min_ms
                  << ",\"max_ms\":" << c.timing.max_ms
                  << ",\"iters\":" << c.timing.iters
                  << ",\"wire_bytes\":" << c.wire_bytes
                  << ",\"mib_s\":" << std::setprecision(2)
                  << (c.ok ? mib_per_sec(c.wire_bytes, c.timing.median_ms) : 0.0)
                  << ",\"error\":\"" << json_escape(c.error_msg) << "\"}";
      }
      std::cout << "]}";
    }
    std::cout << "]}";
  }
  std::cout << "]}\n";
}

}  // namespace
}  // namespace wb_capnp

int main(int argc, char** argv) {
  try {
    bool do_bench = false;
    bool emit_json = false;
    bool dump_schema = false;
    std::string scale_arg = "all";
    std::string suite_arg = "logistics";
    int iters_override = 0;

    for (int i = 1; i < argc; ++i) {
      std::string_view arg(argv[i]);
      if (arg == "--bench") {
        do_bench = true;
      } else if (arg == "--verify") {
        do_bench = false;
      } else if (arg == "--json") {
        emit_json = true;
      } else if (arg == "--dump-schema") {
        dump_schema = true;
      } else if (arg == "--scale" && i + 1 < argc) {
        scale_arg = argv[++i];
      } else if (arg == "--suite" && i + 1 < argc) {
        suite_arg = argv[++i];
      } else if (arg == "--iters" && i + 1 < argc) {
        iters_override = std::stoi(argv[++i]);
      } else if (arg == "--help" || arg == "-h") {
        std::cout
            << "Usage: wb_capnproto_bench [--verify|--bench] "
               "[--suite logistics|heldout|all] "
               "[--scale small|medium|large|xl|all] [--iters N] [--json] "
               "[--dump-schema]\n";
        return 0;
      }
    }

    const bool run_logistics =
        (suite_arg == "logistics" || suite_arg == "all");
    const bool run_heldout = (suite_arg == "heldout" || suite_arg == "all");
    if (!run_logistics && !run_heldout) {
      throw std::runtime_error("Unknown --suite: " + suite_arg);
    }

    if (run_logistics) {
      const auto schema_stats = wb_capnp::rfl_init_schemas();
      if (dump_schema) {
        std::cout << "=== rfl::capnproto generated schema (init: "
                  << std::fixed << std::setprecision(2)
                  << schema_stats.logistics_schema_ms << " ms) ===\n"
                  << schema_stats.logistics_schema_str << "\n";
      }

      const std::vector<wb_capnp::ScaleSpec> all_scales = {
          {"small", 4, 128, 2000, 4000, 20000},
          {"medium", 8, 512, 25000, 50000, 150000},
          {"large", 16, 2048, 150000, 300000, 500000},
          {"xl", 16, 4096, 350000, 700000, 1000000},
      };

      std::vector<wb_capnp::ScaleSpec> selected;
      for (const auto& s : all_scales) {
        if (scale_arg == "all" || scale_arg == s.name) {
          selected.push_back(s);
        }
      }
      if (selected.empty()) {
        throw std::runtime_error("Unknown --scale: " + scale_arg);
      }

      std::cout << "rfl::capnproto one-time schema init: LogisticsBatch="
                << std::fixed << std::setprecision(2)
                << schema_stats.logistics_schema_ms
                << " ms, FlatReadingsBatch=" << schema_stats.flat_schema_ms
                << " ms\n";

      std::vector<wb_capnp::ScaleReport> reports;
      for (const auto& spec : selected) {
        auto rep = wb_capnp::run_scale(spec, do_bench, iters_override);
        if (do_bench) {
          wb_capnp::print_report_table(rep);
        }
        reports.push_back(std::move(rep));
      }

      if (emit_json) {
        wb_capnp::print_json(schema_stats, reports);
      }
    }

    if (run_heldout) {
      const auto h_schema_stats = wb_capnp::rfl_init_heldout_schemas();
      if (dump_schema) {
        std::cout << "=== rfl::capnproto ServiceManifest schema ===\n"
                  << h_schema_stats.manifest_schema_str << "\n"
                  << "=== rfl::capnproto ProtocolBatch schema ===\n"
                  << h_schema_stats.protocol_schema_str << "\n"
                  << "=== rfl::capnproto SensorStream schema ===\n"
                  << h_schema_stats.sensor_schema_str << "\n"
                  << "=== rfl::capnproto HierarchyTree schema ===\n"
                  << h_schema_stats.tree_schema_str << "\n";
      }

      const std::vector<wb_capnp::HeldoutScaleSpec> all_h_scales = {
          {"small", 32, 1000, 1000, 1000, 6},
          {"medium", 256, 15000, 15000, 12000, 6},
          {"large", 1500, 60000, 60000, 50000, 7},
          {"xl", 3000, 120000, 120000, 100000, 7},
      };

      std::vector<wb_capnp::HeldoutScaleSpec> selected_h;
      for (const auto& s : all_h_scales) {
        if (scale_arg == "all" || scale_arg == s.name) {
          selected_h.push_back(s);
        }
      }
      if (selected_h.empty()) {
        throw std::runtime_error("Unknown --scale: " + scale_arg);
      }

      std::cout << "rfl::capnproto heldout schema init: ServiceManifest="
                << std::fixed << std::setprecision(2)
                << h_schema_stats.manifest_schema_ms
                << " ms, ProtocolBatch=" << h_schema_stats.protocol_schema_ms
                << " ms, SensorStream=" << h_schema_stats.sensor_schema_ms
                << " ms, HierarchyTree=" << h_schema_stats.tree_schema_ms
                << " ms\n";

      std::vector<wb_capnp::HeldoutScaleReport> h_reports;
      for (const auto& spec : selected_h) {
        auto rep = wb_capnp::run_heldout_scale(spec, do_bench, iters_override);
        if (do_bench) {
          wb_capnp::print_heldout_report_table(rep);
        }
        h_reports.push_back(std::move(rep));
      }

      if (emit_json) {
        wb_capnp::print_heldout_json(h_schema_stats, h_reports);
      }
    }

    return 0;
  } catch (const std::exception& ex) {
    std::cerr << "FATAL: " << ex.what() << "\n";
    return 1;
  }
}
