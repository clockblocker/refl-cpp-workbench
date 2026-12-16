#ifndef RFL_BENCH_JSON_CONFORMANCE_HARNESS_HPP_
#define RFL_BENCH_JSON_CONFORMANCE_HARNESS_HPP_

#include <bit>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <fstream>
#include <functional>
#include <iomanip>
#include <iostream>
#include <optional>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <sstream>
#include <string>
#include <string_view>
#include <type_traits>
#include <vector>

namespace rfl_conformance {

// ---------------------------------------------------------------------------
// Exact yyjson 0.12.0 (_flag == 0) reference oracle helpers (fixes H1).
// NEVER pass YYJSON_READ_ALLOW_BOM to force fallback; invoke the internal
// yyjson DOM paths directly with _flag == 0.
// ---------------------------------------------------------------------------

template <class T, class... Ps>
rfl::Result<rfl::internal::wrap_in_rfl_array_t<T>> read_oracle_yyjson_flag0(
    const std::string_view _json) {
#if __has_include(<rfl/json/Flags.hpp>)
  return rfl::json::internal::read_dom_fallback<T, Ps...>(_json, 0);
#else
  return rfl::json::internal::read_yyjson_fallback<T, Ps...>(_json, 0);
#endif
}

template <class... Ps, class T>
std::string write_oracle_yyjson_flag0(const T& _obj) {
  using U = std::remove_cvref_t<T>;
  return rfl::json::internal::write_dom_str_fallback<U, Ps...>(_obj, 0);
}

// ---------------------------------------------------------------------------
// Formatting / JSON-escaping utilities
// ---------------------------------------------------------------------------

inline std::string json_escape(const std::string_view _s) {
  std::string out;
  out.reserve(_s.size() + 8);
  for (const unsigned char c : _s) {
    switch (c) {
      case '"':
        out += "\\\"";
        break;
      case '\\':
        out += "\\\\";
        break;
      case '\b':
        out += "\\b";
        break;
      case '\f':
        out += "\\f";
        break;
      case '\n':
        out += "\\n";
        break;
      case '\r':
        out += "\\r";
        break;
      case '\t':
        out += "\\t";
        break;
      default:
        if (c < 0x20 || c >= 0x7f) {
          char buf[8];
          std::snprintf(buf, sizeof(buf), "\\u%04x", static_cast<unsigned>(c));
          out += buf;
        } else {
          out.push_back(static_cast<char>(c));
        }
        break;
    }
  }
  return out;
}

inline std::string preview_bytes(const std::string_view _s,
                                 const std::size_t _max_len = 96) {
  const std::size_t n = _s.size() < _max_len ? _s.size() : _max_len;
  std::string out = json_escape(_s.substr(0, n));
  if (_s.size() > _max_len) {
    out += "...(" + std::to_string(_s.size()) + "B)";
  }
  return out;
}

inline std::string hex_u64(const std::uint64_t _v) {
  char buf[24];
  std::snprintf(buf, sizeof(buf), "0x%016llx",
                static_cast<unsigned long long>(_v));
  return std::string(buf);
}

inline std::string hex_u32(const std::uint32_t _v) {
  char buf[16];
  std::snprintf(buf, sizeof(buf), "0x%08x", static_cast<unsigned>(_v));
  return std::string(buf);
}

// ---------------------------------------------------------------------------
// Bit-exact recursive rfl::Generic equality (distinguishes -0.0 vs +0.0,
// int64 vs double, bool vs int, embedded NUL keys, and exact key ordering).
// ---------------------------------------------------------------------------

inline bool generic_equal_exact(const rfl::Generic& _a, const rfl::Generic& _b,
                                std::string& _diff,
                                const std::string& _path = "$") {
  const auto& va = _a.get();
  const auto& vb = _b.get();
  if (va.valueless_by_exception() || vb.valueless_by_exception()) {
    if (va.valueless_by_exception() && vb.valueless_by_exception()) {
      return true;
    }
    _diff = _path + ": valueless_by_exception mismatch";
    return false;
  }
  if (va.index() != vb.index()) {
    _diff = _path + ": variant index mismatch (" + std::to_string(va.index()) +
            " vs " + std::to_string(vb.index()) + ")";
    return false;
  }
  switch (va.index()) {
    case 0: {  // bool
      const bool ba = std::get<0>(va);
      const bool bb = std::get<0>(vb);
      if (ba != bb) {
        _diff = _path + ": bool mismatch (" + (ba ? "true" : "false") + " vs " +
                (bb ? "true" : "false") + ")";
        return false;
      }
      return true;
    }
    case 1: {  // int64_t
      const auto ia = std::get<1>(va);
      const auto ib = std::get<1>(vb);
      if (ia != ib) {
        _diff = _path + ": int64 mismatch (" + std::to_string(ia) + " vs " +
                std::to_string(ib) + ")";
        return false;
      }
      return true;
    }
    case 2: {  // double (bit-exact IEEE-754)
      const double da = std::get<2>(va);
      const double db = std::get<2>(vb);
      const auto ba = std::bit_cast<std::uint64_t>(da);
      const auto bb = std::bit_cast<std::uint64_t>(db);
      if (ba != bb) {
        _diff = _path + ": double bits mismatch (" + hex_u64(ba) + " vs " +
                hex_u64(bb) + ")";
        return false;
      }
      return true;
    }
    case 3: {  // std::string
      const auto& sa = std::get<3>(va);
      const auto& sb = std::get<3>(vb);
      if (sa != sb) {
        _diff = _path + ": string mismatch (\"" + preview_bytes(sa, 48) +
                "\" vs \"" + preview_bytes(sb, 48) + "\")";
        return false;
      }
      return true;
    }
    case 4: {  // Generic::Object
      const auto& oa = std::get<4>(va);
      const auto& ob = std::get<4>(vb);
      if (oa.size() != ob.size()) {
        _diff = _path + ": object size mismatch (" + std::to_string(oa.size()) +
                " vs " + std::to_string(ob.size()) + ")";
        return false;
      }
      auto ita = oa.begin();
      auto itb = ob.begin();
      std::size_t idx = 0;
      for (; ita != oa.end(); ++ita, ++itb, ++idx) {
        if (ita->first != itb->first) {
          _diff = _path + "[" + std::to_string(idx) + "]: key mismatch (\"" +
                  preview_bytes(ita->first, 32) + "\" vs \"" +
                  preview_bytes(itb->first, 32) + "\")";
          return false;
        }
        if (!generic_equal_exact(
                ita->second, itb->second, _diff,
                _path + "." + preview_bytes(ita->first, 24))) {
          return false;
        }
      }
      return true;
    }
    case 5: {  // Generic::Array
      const auto& aa = std::get<5>(va);
      const auto& ab = std::get<5>(vb);
      if (aa.size() != ab.size()) {
        _diff = _path + ": array size mismatch (" + std::to_string(aa.size()) +
                " vs " + std::to_string(ab.size()) + ")";
        return false;
      }
      for (std::size_t i = 0; i < aa.size(); ++i) {
        if (!generic_equal_exact(aa[i], ab[i], _diff,
                                 _path + "[" + std::to_string(i) + "]")) {
          return false;
        }
      }
      return true;
    }
    case 6:  // nullopt_t
      return true;
    default:
      _diff = _path + ": unexpected variant index " + std::to_string(va.index());
      return false;
  }
}

// ---------------------------------------------------------------------------
// Non-aborting test context & runner
// ---------------------------------------------------------------------------

struct TestContext {
  std::uint64_t checks_passed = 0;
  std::uint64_t checks_failed = 0;
  bool skipped = false;
  std::string skip_reason;
  std::vector<std::string> failures;
  std::vector<std::string> notes;
  static constexpr std::size_t kMaxStoredFailures = 12;

  void pass() { ++checks_passed; }

  void fail(const std::string& _msg) {
    ++checks_failed;
    if (failures.size() < kMaxStoredFailures) {
      failures.push_back(_msg);
    }
  }

  void check(const bool _cond, const char* _expr, const char* _file,
             const int _line, const std::string& _detail = {}) {
    if (_cond) {
      ++checks_passed;
    } else {
      std::string msg = std::string(_file) + ":" + std::to_string(_line) +
                        ": check failed: " + _expr;
      if (!_detail.empty()) {
        msg += " | " + _detail;
      }
      fail(msg);
    }
  }

  void skip(const std::string& _reason) {
    skipped = true;
    skip_reason = _reason;
  }

  void note(const std::string& _msg) { notes.push_back(_msg); }

  bool ok() const noexcept { return checks_failed == 0; }
};

#define CONF_CHECK(ctx, cond, detail) \
  (ctx).check(static_cast<bool>(cond), #cond, __FILE__, __LINE__, (detail))

#define CONF_CHECK_SIMPLE(ctx, cond) \
  (ctx).check(static_cast<bool>(cond), #cond, __FILE__, __LINE__)

struct TestCase {
  std::string id;
  std::string category;
  std::string name;
  std::function<void(TestContext&)> fn;
};

struct TestResultRecord {
  std::string id;
  std::string category;
  std::string name;
  std::string status;  // "pass", "fail", "skip"
  std::uint64_t checks_passed = 0;
  std::uint64_t checks_failed = 0;
  double elapsed_ms = 0.0;
  std::string skip_reason;
  std::vector<std::string> failures;
  std::vector<std::string> notes;
};

struct CliOptions {
  std::string json_out;
  std::string filter;
  std::string fixtures_dir;
  std::string cache_dir;
  bool list_only = false;
  bool verbose = false;
};

inline CliOptions parse_cli(const int argc, char** argv) {
  CliOptions opts;
  for (int i = 1; i < argc; ++i) {
    const std::string_view arg(argv[i]);
    if (arg == "--json-out" && i + 1 < argc) {
      opts.json_out = argv[++i];
    } else if (arg == "--filter" && i + 1 < argc) {
      opts.filter = argv[++i];
    } else if (arg == "--fixtures-dir" && i + 1 < argc) {
      opts.fixtures_dir = argv[++i];
    } else if (arg == "--cache-dir" && i + 1 < argc) {
      opts.cache_dir = argv[++i];
    } else if (arg == "--list") {
      opts.list_only = true;
    } else if (arg == "--verbose" || arg == "-v") {
      opts.verbose = true;
    }
  }
  return opts;
}

inline int run_suite(const std::string& _suite_name,
                     const std::vector<TestCase>& _cases,
                     const CliOptions& _opts) {
  if (_opts.list_only) {
    for (const auto& tc : _cases) {
      std::cout << tc.id << "\t" << tc.category << "\t" << tc.name << "\n";
    }
    return 0;
  }

  std::vector<TestResultRecord> records;
  records.reserve(_cases.size());

  const auto suite_t0 = std::chrono::steady_clock::now();
  std::size_t passed_tests = 0;
  std::size_t failed_tests = 0;
  std::size_t skipped_tests = 0;
  std::uint64_t total_checks_passed = 0;
  std::uint64_t total_checks_failed = 0;

  for (const auto& tc : _cases) {
    if (!_opts.filter.empty()) {
      if (tc.id.find(_opts.filter) == std::string::npos &&
          tc.name.find(_opts.filter) == std::string::npos &&
          tc.category.find(_opts.filter) == std::string::npos) {
        continue;
      }
    }

    TestContext ctx;
    const auto t0 = std::chrono::steady_clock::now();
    try {
      tc.fn(ctx);
    } catch (const std::exception& e) {
      ctx.fail(std::string("uncaught std::exception: ") + e.what());
    } catch (...) {
      ctx.fail("uncaught unknown exception");
    }
    const auto t1 = std::chrono::steady_clock::now();
    const double ms =
        std::chrono::duration<double, std::milli>(t1 - t0).count();

    TestResultRecord rec;
    rec.id = tc.id;
    rec.category = tc.category;
    rec.name = tc.name;
    rec.checks_passed = ctx.checks_passed;
    rec.checks_failed = ctx.checks_failed;
    rec.elapsed_ms = ms;
    rec.skip_reason = ctx.skip_reason;
    rec.failures = std::move(ctx.failures);
    rec.notes = std::move(ctx.notes);

    if (ctx.checks_failed > 0) {
      rec.status = "fail";
      ++failed_tests;
    } else if (ctx.skipped) {
      rec.status = "skip";
      ++skipped_tests;
    } else {
      rec.status = "pass";
      ++passed_tests;
    }
    total_checks_passed += rec.checks_passed;
    total_checks_failed += rec.checks_failed;

    const char* tag =
        rec.status == "pass" ? "PASS" : (rec.status == "skip" ? "SKIP" : "FAIL");
    std::cout << "[" << tag << "] " << rec.id << " (" << rec.name << ") "
              << std::fixed << std::setprecision(2) << rec.elapsed_ms
              << " ms | checks=" << rec.checks_passed << "/"
              << (rec.checks_passed + rec.checks_failed);
    if (rec.status == "skip" && !rec.skip_reason.empty()) {
      std::cout << " | " << rec.skip_reason;
    }
    std::cout << "\n";
    if (rec.status == "fail") {
      for (const auto& f : rec.failures) {
        std::cout << "    FAIL: " << f << "\n";
      }
    }
    if (_opts.verbose || rec.status == "fail") {
      for (const auto& n : rec.notes) {
        std::cout << "    NOTE: " << n << "\n";
      }
    }

    records.push_back(std::move(rec));
  }

  const auto suite_t1 = std::chrono::steady_clock::now();
  const double suite_ms =
      std::chrono::duration<double, std::milli>(suite_t1 - suite_t0).count();

  std::cout << "=== " << _suite_name << " summary: " << passed_tests
            << " passed, " << failed_tests << " failed, " << skipped_tests
            << " skipped (" << total_checks_passed << "/"
            << (total_checks_passed + total_checks_failed) << " checks) in "
            << std::fixed << std::setprecision(2) << suite_ms << " ms ===\n";

  if (!_opts.json_out.empty()) {
    std::ofstream ofs(_opts.json_out, std::ios::binary);
    if (ofs) {
      ofs << "{\n";
      ofs << "  \"suite\": \"" << json_escape(_suite_name) << "\",\n";
      ofs << "  \"passed_tests\": " << passed_tests << ",\n";
      ofs << "  \"failed_tests\": " << failed_tests << ",\n";
      ofs << "  \"skipped_tests\": " << skipped_tests << ",\n";
      ofs << "  \"checks_passed\": " << total_checks_passed << ",\n";
      ofs << "  \"checks_failed\": " << total_checks_failed << ",\n";
      ofs << "  \"elapsed_ms\": " << std::fixed << std::setprecision(3)
          << suite_ms << ",\n";
      ofs << "  \"tests\": [\n";
      for (std::size_t i = 0; i < records.size(); ++i) {
        const auto& r = records[i];
        ofs << "    {\n";
        ofs << "      \"id\": \"" << json_escape(r.id) << "\",\n";
        ofs << "      \"category\": \"" << json_escape(r.category) << "\",\n";
        ofs << "      \"name\": \"" << json_escape(r.name) << "\",\n";
        ofs << "      \"status\": \"" << r.status << "\",\n";
        ofs << "      \"checks_passed\": " << r.checks_passed << ",\n";
        ofs << "      \"checks_failed\": " << r.checks_failed << ",\n";
        ofs << "      \"elapsed_ms\": " << std::fixed << std::setprecision(3)
            << r.elapsed_ms << ",\n";
        ofs << "      \"skip_reason\": \"" << json_escape(r.skip_reason)
            << "\",\n";
        ofs << "      \"failures\": [";
        for (std::size_t j = 0; j < r.failures.size(); ++j) {
          if (j > 0) ofs << ", ";
          ofs << "\"" << json_escape(r.failures[j]) << "\"";
        }
        ofs << "],\n";
        ofs << "      \"notes\": [";
        for (std::size_t j = 0; j < r.notes.size(); ++j) {
          if (j > 0) ofs << ", ";
          ofs << "\"" << json_escape(r.notes[j]) << "\"";
        }
        ofs << "]\n";
        ofs << "    }" << (i + 1 < records.size() ? "," : "") << "\n";
      }
      ofs << "  ]\n";
      ofs << "}\n";
    }
  }

  return failed_tests == 0 ? 0 : 1;
}

}  // namespace rfl_conformance

#endif  // RFL_BENCH_JSON_CONFORMANCE_HARNESS_HPP_
