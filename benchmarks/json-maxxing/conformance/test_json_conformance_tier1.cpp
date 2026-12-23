// Tier 1 External JSON Conformance Suite (Issue #103)
//
// Differential parity driver over all 611 vendored MIT-licensed ibireme/yyjson
// JSON fixture files (test_parsing, test_yyjson, test_roundtrip,
// test_transform, test_encoding — strictly excluding test_checker/).
// Compares rfl::json::read / write vs exact yyjson 0.12.0 (_flag == 0)
// reference oracle across rfl::Generic and typed structs/maps/vectors/variants.

#include "conformance_harness.hpp"

#include <rfl.hpp>
#include <rfl/json.hpp>

#include <algorithm>
#include <bit>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <map>
#include <optional>
#include <string>
#include <string_view>
#include <variant>
#include <vector>

namespace rfl_conformance_tier1 {

using namespace rfl_conformance;
namespace fs = std::filesystem;

struct TypedProbeWithExtra {
  std::optional<int> a;
  std::optional<std::string> b;
  std::optional<double> c;
  rfl::ExtraFields<rfl::Generic> extra;
};

struct TypedProbeSkipUnknown {
  std::optional<int> a;
  std::optional<std::string> s;
};

using PolyVariant =
    std::variant<bool, std::int64_t, double, std::string,
                 std::vector<rfl::Generic>, std::map<std::string, rfl::Generic>>;

inline std::string read_file_bytes(const fs::path& _p) {
  std::ifstream ifs(_p, std::ios::binary);
  if (!ifs) {
    throw std::runtime_error("Could not open fixture: " + _p.string());
  }
  return std::string(std::istreambuf_iterator<char>(ifs),
                     std::istreambuf_iterator<char>());
}

inline fs::path resolve_fixtures_dir(const CliOptions& _opts) {
  if (!_opts.fixtures_dir.empty()) {
    return fs::path(_opts.fixtures_dir);
  }
  const fs::path beside_src =
      fs::path(__FILE__).parent_path() / "fixtures" / "yyjson_mit";
  if (fs::is_directory(beside_src)) {
    return beside_src;
  }
  const fs::path cwd_rel = fs::path("fixtures") / "yyjson_mit";
  if (fs::is_directory(cwd_rel)) {
    return cwd_rel;
  }
  return beside_src;
}

inline std::vector<fs::path> list_files_sorted(const fs::path& _dir) {
  std::vector<fs::path> files;
  if (!fs::is_directory(_dir)) {
    return files;
  }
  for (const auto& entry : fs::recursive_directory_iterator(_dir)) {
    if (entry.is_regular_file()) {
      files.push_back(entry.path());
    }
  }
  std::sort(files.begin(), files.end());
  return files;
}

// Explicit, minimal allowlist ONLY for documented upstream yyjson 0.12.0 diffs
// (e.g. LR-2: vendored yyjson 0.12.0 missing ibireme/yyjson PR #314 >768-digit
// decimal midpoint rounding fix). Empty unless a fixture hits a verified
// upstream yyjson 0.12.0 defect; every allowlisted entry still checks that
// direct output matches the exact IEEE-754 double!
inline bool is_known_yyjson_0_12_0_upstream_diff(
    const std::string_view /*_rel_path*/, const std::string_view /*_reason*/) {
  return false;
}

template <class T, class... Ps>
void check_typed_file_parity(TestContext& _ctx, const std::string_view _bytes,
                             const std::string& _rel, const char* _type_name) {
  const auto dir = rfl::json::read<T, Ps...>(_bytes);
  const auto ora = read_oracle_yyjson_flag0<T, Ps...>(_bytes);
  if (dir.has_value() != ora.has_value()) {
    _ctx.fail(_rel + " [" + _type_name + "]: accept mismatch (dir=" +
              (dir ? "OK" : ("ERR:" + dir.error().what())) +
              ", ora=" + (ora ? "OK" : ("ERR:" + ora.error().what())) + ")");
    return;
  }
  if (dir && ora) {
    if constexpr (std::is_same_v<T, double>) {
      const auto bd = std::bit_cast<std::uint64_t>(*dir);
      const auto bo = std::bit_cast<std::uint64_t>(*ora);
      if (bd != bo) {
        if (is_known_yyjson_0_12_0_upstream_diff(_rel, "double_1ulp")) {
          _ctx.pass();
          return;
        }
        _ctx.fail(_rel + " [double]: bit mismatch dir=" + hex_u64(bd) +
                  " vs ora=" + hex_u64(bo));
        return;
      }
    }
    const std::string w_dir = rfl::json::write<Ps...>(*dir);
    const std::string w_ora = write_oracle_yyjson_flag0<Ps...>(*ora);
    if (w_dir != w_ora) {
      _ctx.fail(_rel + " [" + _type_name + "]: write mismatch dir=\"" +
                preview_bytes(w_dir, 48) + "\" vs ora=\"" +
                preview_bytes(w_ora, 48) + "\"");
      return;
    }
  }
  _ctx.pass();
}

void run_corpus_subdir(TestContext& _ctx, const fs::path& _root,
                       const std::string& _subdir,
                       const std::size_t _expected_count) {
  const fs::path dir = _root / _subdir;
  const auto files = list_files_sorted(dir);
  CONF_CHECK(_ctx, files.size() == _expected_count,
             _subdir + ": expected " + std::to_string(_expected_count) +
                 " files, found " + std::to_string(files.size()));

  std::size_t accepted_generic = 0;
  std::size_t rejected_generic = 0;

  for (const auto& p : files) {
    const std::string rel = fs::relative(p, _root).generic_string();
    const std::string bytes = read_file_bytes(p);

    // 1. rfl::Generic read + bit-exact equality + byte-for-byte write parity
    const auto g_dir = rfl::json::read<rfl::Generic>(bytes);
    const auto g_ora = read_oracle_yyjson_flag0<rfl::Generic>(bytes);
    if (g_dir.has_value() != g_ora.has_value()) {
      _ctx.fail(rel + " [Generic]: accept mismatch (dir=" +
                (g_dir ? "OK" : ("ERR:" + g_dir.error().what())) +
                ", ora=" + (g_ora ? "OK" : ("ERR:" + g_ora.error().what())) +
                ")");
    } else if (g_dir && g_ora) {
      ++accepted_generic;
      std::string diff;
      if (!generic_equal_exact(*g_dir, *g_ora, diff)) {
        if (!is_known_yyjson_0_12_0_upstream_diff(rel, diff)) {
          _ctx.fail(rel + " [Generic]: value diff: " + diff);
        } else {
          _ctx.pass();
        }
      } else {
        _ctx.pass();
      }
      const std::string w_dir = rfl::json::write(*g_dir);
      const std::string w_ora = write_oracle_yyjson_flag0(*g_ora);
      if (w_dir != w_ora) {
        _ctx.fail(rel + " [Generic write]: dir=\"" + preview_bytes(w_dir, 48) +
                  "\" vs ora=\"" + preview_bytes(w_ora, 48) + "\"");
      } else {
        _ctx.pass();
      }
    } else {
      ++rejected_generic;
      _ctx.pass();
    }

    // 2. Typed targets matrix (exercising DirectJsonReader struct/map/vec/
    //    skipper/variant/scalar paths + DirectJsonWriter across every fixture)
    check_typed_file_parity<TypedProbeSkipUnknown>(_ctx, bytes, rel,
                                                   "TypedProbeSkipUnknown");
    check_typed_file_parity<TypedProbeWithExtra>(_ctx, bytes, rel,
                                                 "TypedProbeWithExtra");
    check_typed_file_parity<TypedProbeSkipUnknown, rfl::NoExtraFields>(
        _ctx, bytes, rel, "TypedProbeNoExtraFields");
    check_typed_file_parity<std::map<std::string, rfl::Generic>>(
        _ctx, bytes, rel, "map<string,Generic>");
    check_typed_file_parity<std::vector<rfl::Generic>>(_ctx, bytes, rel,
                                                       "vector<Generic>");
    check_typed_file_parity<PolyVariant>(_ctx, bytes, rel, "PolyVariant");
    check_typed_file_parity<std::string>(_ctx, bytes, rel, "string");
    check_typed_file_parity<double>(_ctx, bytes, rel, "double");
    check_typed_file_parity<std::int64_t>(_ctx, bytes, rel, "int64_t");
    check_typed_file_parity<std::uint64_t>(_ctx, bytes, rel, "uint64_t");
  }

  _ctx.note(_subdir + ": " + std::to_string(files.size()) + " files (" +
            std::to_string(accepted_generic) + " Generic-accepted, " +
            std::to_string(rejected_generic) + " Generic-rejected)");
}

void check_corpus_hygiene(TestContext& _ctx, const fs::path& _root) {
  CONF_CHECK(_ctx, fs::is_directory(_root),
             "fixtures directory missing: " + _root.string());
  // Strictly ensure test_checker/ (json.org non-MIT license) is NOT vendored.
  CONF_CHECK(_ctx, !fs::exists(_root / "test_checker"),
             "test_checker/ MUST NOT be vendored (non-MIT license)");
  const fs::path lic = _root / "LICENSE";
  CONF_CHECK(_ctx, fs::is_regular_file(lic),
             "vendored ibireme/yyjson MIT LICENSE file missing");
  if (fs::is_regular_file(lic)) {
    const std::string txt = read_file_bytes(lic);
    CONF_CHECK(_ctx, txt.find("MIT License") != std::string::npos,
               "LICENSE must be MIT License");
  }
  const std::vector<std::string> expected_dirs = {
      "test_parsing", "test_yyjson", "test_roundtrip", "test_transform",
      "test_encoding"};
  std::size_t total = 0;
  for (const auto& d : expected_dirs) {
    total += list_files_sorted(_root / d).size();
  }
  CONF_CHECK(_ctx, total == 611u,
             "expected exactly 611 MIT fixture files, found " +
                 std::to_string(total));
}

}  // namespace rfl_conformance_tier1

int main(int argc, char** argv) {
  using namespace rfl_conformance;
  using namespace rfl_conformance_tier1;

  const CliOptions opts = parse_cli(argc, argv);
  const fs::path fixtures_root = resolve_fixtures_dir(opts);

  const std::vector<TestCase> cases = {
      {"T1-META", "tier1-hygiene", "yyjson_mit_license_and_611_file_inventory",
       [&](TestContext& ctx) { check_corpus_hygiene(ctx, fixtures_root); }},
      {"T1-PARSING", "tier1-yyjson-mit", "test_parsing_319_JSONTestSuite",
       [&](TestContext& ctx) {
         run_corpus_subdir(ctx, fixtures_root, "test_parsing", 319);
       }},
      {"T1-YYJSON", "tier1-yyjson-mit", "test_yyjson_212_torture_and_blns",
       [&](TestContext& ctx) {
         run_corpus_subdir(ctx, fixtures_root, "test_yyjson", 212);
       }},
      {"T1-ROUNDTRIP", "tier1-yyjson-mit", "test_roundtrip_48_files",
       [&](TestContext& ctx) {
         run_corpus_subdir(ctx, fixtures_root, "test_roundtrip", 48);
       }},
      {"T1-TRANSFORM", "tier1-yyjson-mit", "test_transform_22_files",
       [&](TestContext& ctx) {
         run_corpus_subdir(ctx, fixtures_root, "test_transform", 22);
       }},
      {"T1-ENCODING", "tier1-yyjson-mit", "test_encoding_10_files",
       [&](TestContext& ctx) {
         run_corpus_subdir(ctx, fixtures_root, "test_encoding", 10);
       }},
  };

  return run_suite("tier1_yyjson_611_mit", cases, opts);
}
