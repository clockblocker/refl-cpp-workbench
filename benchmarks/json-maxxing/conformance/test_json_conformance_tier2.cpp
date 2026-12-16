// Tier 2 Extended / Nightly JSON Conformance & IEEE-754 Oracle Driver (Issue #103)
//
// Supports:
//   1. nigeltao/parse-number-fxx-test-data (5.9M+ exact f16/f32/f64 rows)
//   2. ibireme/yyjson/test/data/num/*.txt (23 numeric torture files)
//   3. nlohmann/json_test_data all_unicode.json & all_unicode_ascii.json
//      (all 1,112,064 Unicode scalar values + raw <-> \uXXXX bijection)
//   4. yyjson test_special_real (~410k boundary doubles across all 2,047
//      exponents, generated deterministically offline)

#include "conformance_harness.hpp"

#include <rfl.hpp>
#include <rfl/json.hpp>

#include <algorithm>
#include <array>
#include <bit>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <limits>
#include <sstream>
#include <string>
#include <string_view>
#include <vector>

namespace rfl_conformance_tier2 {

using namespace rfl_conformance;
namespace fs = std::filesystem;

struct Tier2Options {
  std::uint64_t max_fxx_rows = 0;  // 0 = unlimited (all 5.9M+ rows)
  std::uint64_t write_sample_stride = 16;
};

inline Tier2Options parse_tier2_opts(const int argc, char** argv) {
  Tier2Options o;
  for (int i = 1; i < argc; ++i) {
    const std::string_view a(argv[i]);
    if (a == "--max-fxx-rows" && i + 1 < argc) {
      o.max_fxx_rows = std::strtoull(argv[++i], nullptr, 10);
    } else if (a == "--write-sample-stride" && i + 1 < argc) {
      o.write_sample_stride = std::strtoull(argv[++i], nullptr, 10);
      if (o.write_sample_stride == 0) o.write_sample_stride = 1;
    }
  }
  return o;
}

// Strict RFC 8259 JSON number grammar check:
//   number = [ minus ] int [ frac ] [ exp ]
//   int    = zero / ( digit1-9 *DIGIT )
//   frac   = decimal-point 1*DIGIT
//   exp    = e [ minus / plus ] 1*DIGIT
inline bool is_valid_rfc8259_number(const std::string_view _s) noexcept {
  std::size_t i = 0;
  const std::size_t n = _s.size();
  if (n == 0) return false;
  if (_s[i] == '-') {
    ++i;
    if (i >= n) return false;
  }
  if (_s[i] == '0') {
    ++i;
  } else if (_s[i] >= '1' && _s[i] <= '9') {
    ++i;
    while (i < n && _s[i] >= '0' && _s[i] <= '9') ++i;
  } else {
    return false;
  }
  if (i < n && _s[i] == '.') {
    ++i;
    if (i >= n || _s[i] < '0' || _s[i] > '9') return false;
    while (i < n && _s[i] >= '0' && _s[i] <= '9') ++i;
  }
  if (i < n && (_s[i] == 'e' || _s[i] == 'E')) {
    ++i;
    if (i < n && (_s[i] == '+' || _s[i] == '-')) ++i;
    if (i >= n || _s[i] < '0' || _s[i] > '9') return false;
    while (i < n && _s[i] >= '0' && _s[i] <= '9') ++i;
  }
  return i == n;
}

inline bool parse_hex_u64(const std::string_view _sv, std::uint64_t& _out) {
  if (_sv.empty() || _sv.size() > 16) return false;
  std::uint64_t v = 0;
  for (const char c : _sv) {
    v <<= 4;
    if (c >= '0' && c <= '9') {
      v |= static_cast<std::uint64_t>(c - '0');
    } else if (c >= 'a' && c <= 'f') {
      v |= static_cast<std::uint64_t>(10 + (c - 'a'));
    } else if (c >= 'A' && c <= 'F') {
      v |= static_cast<std::uint64_t>(10 + (c - 'A'));
    } else {
      return false;
    }
  }
  _out = v;
  return true;
}

inline std::string read_file_bytes(const fs::path& _p) {
  std::ifstream ifs(_p, std::ios::binary);
  if (!ifs) throw std::runtime_error("Cannot open " + _p.string());
  return std::string(std::istreambuf_iterator<char>(ifs),
                     std::istreambuf_iterator<char>());
}

// ---------------------------------------------------------------------------
// 1. nigeltao/parse-number-fxx-test-data (5.9M+ rows)
// ---------------------------------------------------------------------------

void test_fxx_parse_number_data(TestContext& _ctx, const fs::path& _cache_dir,
                                const Tier2Options& _t2opts) {
  const fs::path data_dir = _cache_dir / "parse-number-fxx-test-data" / "data";
  if (!fs::is_directory(data_dir)) {
    _ctx.skip("fxx dataset not cached at " + data_dir.string() +
              " (run run_tier2_extended.py to fetch)");
    return;
  }

  std::vector<fs::path> files;
  for (const auto& e : fs::directory_iterator(data_dir)) {
    if (e.is_regular_file() && e.path().extension() == ".txt") {
      files.push_back(e.path());
    }
  }
  std::sort(files.begin(), files.end());
  if (files.empty()) {
    _ctx.skip("no .txt files found in " + data_dir.string());
    return;
  }

  std::uint64_t rows_total = 0;
  std::uint64_t rows_tested = 0;
  std::uint64_t rows_skipped_non_rfc = 0;
  std::uint64_t lr2_yyjson_diffs = 0;

  for (const auto& f : files) {
    std::ifstream ifs(f);
    std::string line;
    while (std::getline(ifs, line)) {
      if (line.empty() || line[0] == '#') continue;
      ++rows_total;
      if (_t2opts.max_fxx_rows > 0 && rows_tested >= _t2opts.max_fxx_rows) {
        break;
      }

      // Format: <f16_hex> <f32_hex> <f64_hex> <decimal_str>
      std::string_view sv(line);
      const auto p1 = sv.find(' ');
      if (p1 == std::string_view::npos) continue;
      const auto p2 = sv.find(' ', p1 + 1);
      if (p2 == std::string_view::npos) continue;
      const auto p3 = sv.find(' ', p2 + 1);
      if (p3 == std::string_view::npos) continue;
      const std::string_view f64_hex = sv.substr(p2 + 1, p3 - (p2 + 1));
      std::string_view tok = sv.substr(p3 + 1);
      while (!tok.empty() && (tok.back() == '\r' || tok.back() == ' ')) {
        tok.remove_suffix(1);
      }

      if (!is_valid_rfc8259_number(tok)) {
        ++rows_skipped_non_rfc;
        continue;
      }
      std::uint64_t gold_bits = 0;
      if (!parse_hex_u64(f64_hex, gold_bits)) continue;
      const double gold_d = std::bit_cast<double>(gold_bits);
      const bool gold_finite = std::isfinite(gold_d);

      // Bare "-0" (no '.' and no 'e'/'E'): yyjson(0) yields +0.0 (B2 parity!)
      const bool is_bare_neg_zero =
          (tok == "-0");
      const std::uint64_t expected_json_bits =
          is_bare_neg_zero ? 0ULL : gold_bits;

      const auto d_dir = rfl::json::read<double>(tok);
      ++rows_tested;

      if (!gold_finite) {
        // RFC 8259 + yyjson(0) must reject overflow to ±inf
        if (d_dir.has_value()) {
          _ctx.fail(f.filename().string() + ": overflow token accepted: " +
                    std::string(tok));
        } else {
          _ctx.pass();
        }
        continue;
      }

      if (!d_dir.has_value()) {
        _ctx.fail(f.filename().string() + ": finite token rejected: " +
                  std::string(tok) + " err=" + d_dir.error().what());
        continue;
      }

      const std::uint64_t got_bits = std::bit_cast<std::uint64_t>(*d_dir);
      if (got_bits != expected_json_bits) {
        _ctx.fail(f.filename().string() + ": bit mismatch on " +
                  preview_bytes(tok, 48) + " got=" + hex_u64(got_bits) +
                  " gold=" + hex_u64(expected_json_bits));
        continue;
      }

      // Cross-check oracle + write parity periodically (and on all >768-char tokens)
      if (tok.size() > 700 || (rows_tested % _t2opts.write_sample_stride) == 0) {
        const auto d_ora = read_oracle_yyjson_flag0<double>(tok);
        if (!d_ora.has_value()) {
          _ctx.fail(f.filename().string() + ": oracle rejected valid token " +
                    preview_bytes(tok, 48));
        } else {
          const auto ora_bits = std::bit_cast<std::uint64_t>(*d_ora);
          if (ora_bits != got_bits) {
            // Documented LR-2: yyjson 0.12.0 missing PR #314 on >768-digit decimals
            if (tok.size() >= 768 &&
                (ora_bits + 1ULL == got_bits || got_bits + 1ULL == ora_bits)) {
              ++lr2_yyjson_diffs;
            } else {
              _ctx.fail(f.filename().string() + ": oracle diff on " +
                        preview_bytes(tok, 48) + " dir=" + hex_u64(got_bits) +
                        " ora=" + hex_u64(ora_bits));
            }
          }
        }
        const std::string w_dir = rfl::json::write(*d_dir);
        const std::string w_ora = write_oracle_yyjson_flag0(*d_dir);
        if (w_dir != w_ora) {
          _ctx.fail(f.filename().string() + ": write mismatch for " +
                    hex_u64(got_bits) + " dir=" + w_dir + " ora=" + w_ora);
        }
      }
      _ctx.pass();
    }
    if (_t2opts.max_fxx_rows > 0 && rows_tested >= _t2opts.max_fxx_rows) {
      break;
    }
  }

  _ctx.note("fxx files=" + std::to_string(files.size()) +
            " rows_tested=" + std::to_string(rows_tested) +
            " rows_skipped_non_rfc=" + std::to_string(rows_skipped_non_rfc) +
            " lr2_yyjson_1ulp_diffs=" + std::to_string(lr2_yyjson_diffs));
}

// ---------------------------------------------------------------------------
// 2. ibireme/yyjson/test/data/num/*.txt
// ---------------------------------------------------------------------------

void test_yyjson_num_txt(TestContext& _ctx, const fs::path& _cache_dir) {
  const fs::path num_dir = _cache_dir / "yyjson-num" / "test" / "data" / "num";
  if (!fs::is_directory(num_dir)) {
    _ctx.skip("yyjson num/*.txt dataset not cached at " + num_dir.string() +
              " (run run_tier2_extended.py to fetch)");
    return;
  }

  std::vector<fs::path> files;
  for (const auto& e : fs::directory_iterator(num_dir)) {
    if (e.is_regular_file() && e.path().extension() == ".txt") {
      files.push_back(e.path());
    }
  }
  std::sort(files.begin(), files.end());
  if (files.empty()) {
    _ctx.skip("no .txt files found in " + num_dir.string());
    return;
  }

  std::uint64_t tokens_tested = 0;
  std::uint64_t lr2_diffs = 0;
  for (const auto& f : files) {
    const std::string fname = f.filename().string();
    const bool is_int_file =
        fname.find("int") != std::string::npos ||
        fname.find("uint") != std::string::npos;
    std::ifstream ifs(f);
    std::string line;
    while (std::getline(ifs, line)) {
      if (line.empty() || line[0] == '#') continue;
      // Extract whitespace-separated tokens; test every valid RFC 8259 number
      std::istringstream iss(line);
      std::string tok;
      while (iss >> tok) {
        if (!is_valid_rfc8259_number(tok)) continue;
        ++tokens_tested;
        const auto d_dir = rfl::json::read<double>(tok);
        const auto d_ora = read_oracle_yyjson_flag0<double>(tok);
        if (d_dir.has_value() != d_ora.has_value()) {
          _ctx.fail(fname + ": accept mismatch on " + preview_bytes(tok, 48));
          continue;
        }
        if (d_dir && d_ora) {
          const auto bd = std::bit_cast<std::uint64_t>(*d_dir);
          const auto bo = std::bit_cast<std::uint64_t>(*d_ora);
          if (bd != bo) {
            if (tok.size() >= 768 &&
                (bd + 1ULL == bo || bo + 1ULL == bd)) {
              ++lr2_diffs;
            } else {
              _ctx.fail(fname + ": double bit mismatch on " +
                        preview_bytes(tok, 48) + " dir=" + hex_u64(bd) +
                        " ora=" + hex_u64(bo));
              continue;
            }
          }
          const std::string wd = rfl::json::write(*d_dir);
          const std::string wo = write_oracle_yyjson_flag0(*d_dir);
          if (wd != wo) {
            _ctx.fail(fname + ": write mismatch on " + preview_bytes(tok, 48));
            continue;
          }
        }
        if (is_int_file) {
          const auto i_dir = rfl::json::read<std::int64_t>(tok);
          const auto i_ora = read_oracle_yyjson_flag0<std::int64_t>(tok);
          if (i_dir.has_value() != i_ora.has_value() ||
              (i_dir && i_ora && *i_dir != *i_ora)) {
            _ctx.fail(fname + ": int64 mismatch on " + tok);
            continue;
          }
          const auto u_dir = rfl::json::read<std::uint64_t>(tok);
          const auto u_ora = read_oracle_yyjson_flag0<std::uint64_t>(tok);
          if (u_dir.has_value() != u_ora.has_value() ||
              (u_dir && u_ora && *u_dir != *u_ora)) {
            _ctx.fail(fname + ": uint64 mismatch on " + tok);
            continue;
          }
        }
        _ctx.pass();
      }
    }
  }
  _ctx.note("yyjson_num files=" + std::to_string(files.size()) +
            " tokens_tested=" + std::to_string(tokens_tested) +
            " lr2_diffs=" + std::to_string(lr2_diffs));
}

// ---------------------------------------------------------------------------
// 3. nlohmann all_unicode.json & all_unicode_ascii.json (all 1,112,064 scalars)
// ---------------------------------------------------------------------------

void test_nlohmann_all_unicode(TestContext& _ctx, const fs::path& _cache_dir) {
  const fs::path udir = _cache_dir / "nlohmann-unicode";
  const fs::path raw_path = udir / "all_unicode.json";
  const fs::path asc_path = udir / "all_unicode_ascii.json";
  if (!fs::is_regular_file(raw_path) || !fs::is_regular_file(asc_path)) {
    _ctx.skip("nlohmann all_unicode{,_ascii}.json not cached at " +
              udir.string() + " (run run_tier2_extended.py to fetch)");
    return;
  }

  const std::string raw_bytes = read_file_bytes(raw_path);
  const std::string asc_bytes = read_file_bytes(asc_path);

  const auto raw_dir = rfl::json::read<rfl::Generic>(raw_bytes);
  const auto raw_ora = read_oracle_yyjson_flag0<rfl::Generic>(raw_bytes);
  CONF_CHECK(_ctx, raw_dir.has_value() && raw_ora.has_value(),
             "all_unicode.json must parse cleanly in direct and oracle");

  const auto asc_dir = rfl::json::read<rfl::Generic>(asc_bytes);
  const auto asc_ora = read_oracle_yyjson_flag0<rfl::Generic>(asc_bytes);
  CONF_CHECK(_ctx, asc_dir.has_value() && asc_ora.has_value(),
             "all_unicode_ascii.json must parse cleanly in direct and oracle");

  if (raw_dir && raw_ora && asc_dir && asc_ora) {
    std::string diff;
    CONF_CHECK(_ctx, generic_equal_exact(*raw_dir, *raw_ora, diff),
               "all_unicode.json direct vs oracle diff: " + diff);
    CONF_CHECK(_ctx, generic_equal_exact(*asc_dir, *asc_ora, diff),
               "all_unicode_ascii.json direct vs oracle diff: " + diff);
    // Raw UTF-8 <-> \uXXXX / surrogate-pair exact bijection across all 1,112,064 codepoints!
    CONF_CHECK(_ctx, generic_equal_exact(*raw_dir, *asc_dir, diff),
               "all_unicode raw <-> ascii bijection diff: " + diff);

    const std::string w_dir = rfl::json::write(*raw_dir);
    const std::string w_ora = write_oracle_yyjson_flag0(*raw_ora);
    CONF_CHECK(_ctx, w_dir == w_ora,
               "all_unicode byte-for-byte write parity mismatch");
    _ctx.note("all_unicode verified: raw=" + std::to_string(raw_bytes.size()) +
              "B ascii=" + std::to_string(asc_bytes.size()) +
              "B written=" + std::to_string(w_dir.size()) + "B");
  }
}

// ---------------------------------------------------------------------------
// 4. yyjson test_special_real (~410k boundary doubles across all 2,047 exponents)
// ---------------------------------------------------------------------------

void test_yyjson_special_real_410k(TestContext& _ctx) {
  // Deterministic xorshift64* generator for mantissa torture patterns
  std::uint64_t rng = 0x9E3779B97F4A7C15ULL;
  auto next_u64 = [&]() -> std::uint64_t {
    rng ^= rng >> 12;
    rng ^= rng << 25;
    rng ^= rng >> 27;
    return rng * 2685821657736338717ULL;
  };

  constexpr std::uint64_t kMantMask = (1ULL << 52) - 1ULL;
  constexpr std::array<std::uint64_t, 20> kFixedMantissas = {
      0ULL,
      1ULL,
      2ULL,
      3ULL,
      7ULL,
      0xFFULL,
      0xFFFFULL,
      0xFFFFFFFFULL,
      kMantMask,
      kMantMask - 1ULL,
      kMantMask - 2ULL,
      1ULL << 51,
      (1ULL << 51) - 1ULL,
      (1ULL << 51) + 1ULL,
      0x5555555555555ULL & kMantMask,
      0xAAAAAAAAAAAAAULL & kMantMask,
      0x123456789ABCDULL & kMantMask,
      0xFEDCBA9876543ULL & kMantMask,
      (1ULL << 26),
      (1ULL << 26) - 1ULL,
  };

  // 2047 exponents (0..2046) * 2 signs * (20 fixed + 80 pseudo-random) = 409,400 doubles
  std::uint64_t tested = 0;
  for (std::uint64_t exp = 0; exp <= 2046; ++exp) {
    for (std::uint64_t sign = 0; sign <= 1; ++sign) {
      const std::uint64_t hi = (sign << 63) | (exp << 52);
      for (std::size_t k = 0; k < 100; ++k) {
        const std::uint64_t mant =
            k < kFixedMantissas.size() ? kFixedMantissas[k]
                                       : (next_u64() & kMantMask);
        const std::uint64_t bits = hi | mant;
        const double v = std::bit_cast<double>(bits);
        ++tested;

        const std::string w_dir = rfl::json::write(v);
        const std::string w_ora = write_oracle_yyjson_flag0(v);
        if (w_dir != w_ora) {
          _ctx.fail("special_real write mismatch bits=" + hex_u64(bits) +
                    " dir=" + w_dir + " ora=" + w_ora);
          return;
        }
        const auto rt = rfl::json::read<double>(w_dir);
        if (!rt.has_value()) {
          _ctx.fail("special_real round-trip read failed for " + w_dir);
          return;
        }
        const auto rt_bits = std::bit_cast<std::uint64_t>(*rt);
        if (rt_bits != bits) {
          _ctx.fail("special_real round-trip bit mismatch w=" + w_dir +
                    " got=" + hex_u64(rt_bits) + " exp=" + hex_u64(bits));
          return;
        }
      }
    }
  }
  _ctx.checks_passed += tested;
  _ctx.note("verified " + std::to_string(tested) +
            " boundary doubles (write parity vs yyjson(0) + bit-exact round-trip)");
}

}  // namespace rfl_conformance_tier2

int main(int argc, char** argv) {
  using namespace rfl_conformance;
  using namespace rfl_conformance_tier2;

  const CliOptions opts = parse_cli(argc, argv);
  const Tier2Options t2opts = parse_tier2_opts(argc, argv);
  const fs::path cache_dir =
      opts.cache_dir.empty() ? fs::path(".work/conformance-cache")
                             : fs::path(opts.cache_dir);

  const std::vector<TestCase> cases = {
      {"T2-SPECIAL-REAL", "tier2-ieee754",
       "yyjson_test_special_real_409400_doubles",
       test_yyjson_special_real_410k},
      {"T2-FXX", "tier2-ieee754", "nigeltao_parse_number_fxx_test_data",
       [&](TestContext& ctx) {
         test_fxx_parse_number_data(ctx, cache_dir, t2opts);
       }},
      {"T2-YYJSON-NUM", "tier2-ieee754", "ibireme_yyjson_test_data_num_txt",
       [&](TestContext& ctx) { test_yyjson_num_txt(ctx, cache_dir); }},
      {"T2-ALL-UNICODE", "tier2-unicode",
       "nlohmann_all_unicode_and_ascii_bijection",
       [&](TestContext& ctx) { test_nlohmann_all_unicode(ctx, cache_dir); }},
  };

  return run_suite("tier2_extended_conformance", cases, opts);
}
