#include "suite_api.h"

#include <dlfcn.h>
#ifdef __GLIBC__
#include <malloc.h>
#endif

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <string>
#include <unordered_map>
#include <vector>

namespace {

struct Variant {
  std::string label;
  std::string path;
  void* handle = nullptr;
  int (*init)(const SuitePaths*) = nullptr;
  const char* (*last_error)(void) = nullptr;
  int (*count)(void) = nullptr;
  SuiteCaseInfo (*info)(int) = nullptr;
  uint64_t (*run)(int, int) = nullptr;
};

double quantile_sorted(const std::vector<double>& sorted, double p) {
  const std::size_t n = sorted.size();
  if (n == 0) return 0.0;
  if (n == 1) return sorted[0];
  const double pos = p * static_cast<double>(n - 1);
  const std::size_t lo = static_cast<std::size_t>(std::floor(pos));
  const std::size_t hi = static_cast<std::size_t>(std::ceil(pos));
  const double frac = pos - static_cast<double>(lo);
  return sorted[lo] * (1.0 - frac) + sorted[hi] * frac;
}

double median(std::vector<double> v) {
  std::sort(v.begin(), v.end());
  return quantile_sorted(v, 0.5);
}

double iqr_pct(std::vector<double> v) {
  std::sort(v.begin(), v.end());
  const double q1 = quantile_sorted(v, 0.25);
  const double q3 = quantile_sorted(v, 0.75);
  const double m = quantile_sorted(v, 0.50);
  return (m > 0.0) ? ((q3 - q1) / m) * 100.0 : 0.0;
}

std::string json_escape(const std::string& s) {
  std::string out;
  out.reserve(s.size() + 8);
  for (unsigned char c : s) {
    switch (c) {
      case '"': out += "\\\""; break;
      case '\\': out += "\\\\"; break;
      case '\n': out += "\\n"; break;
      case '\r': out += "\\r"; break;
      case '\t': out += "\\t"; break;
      default:
        if (c < 0x20) {
          char buf[8];
          std::snprintf(buf, sizeof(buf), "\\u%04x", c);
          out += buf;
        } else {
          out.push_back(static_cast<char>(c));
        }
    }
  }
  return out;
}

}  // namespace

int main(int argc, char** argv) {
#ifdef __GLIBC__
  // Prevent glibc dynamic mmap threshold oscillation (>128 KiB payloads like
  // citm_write 480 KiB / record16_write 2.29 MiB switching between brk and
  // mmap/munmap+page-faults across interleaved variants).
  mallopt(M_MMAP_THRESHOLD, 16 * 1024 * 1024);
  mallopt(M_TRIM_THRESHOLD, -1);
#endif
  bool quiet_table = false;
  bool allow_subset = false;
  bool allow_golden_diff = false;
  std::vector<const char*> pos_args;
  for (int i = 1; i < argc; ++i) {
    if (std::strcmp(argv[i], "--quiet-table") == 0) {
      quiet_table = true;
    } else if (std::strcmp(argv[i], "--allow-subset") == 0) {
      allow_subset = true;
    } else if (std::strcmp(argv[i], "--allow-golden-diff") == 0) {
      allow_golden_diff = true;
    } else if (std::strcmp(argv[i], "--cross-lib") == 0) {
      allow_subset = true;
      allow_golden_diff = true;
    } else {
      pos_args.push_back(argv[i]);
    }
  }
  if (pos_args.size() < 7) {
    std::cerr << "Usage: driver [--quiet-table] [--allow-subset] [--allow-golden-diff] "
                 "[--cross-lib] <citm_json> <canada_json> <licenses_json> "
                 "<data_dir> <rounds> <out_json> <label:so>...\n";
    return 1;
  }

  SuitePaths paths{
      .citm_json = pos_args[0],
      .canada_json = pos_args[1],
      .licenses_json = pos_args[2],
      .data_dir = pos_args[3],
  };
  const int rounds = std::atoi(pos_args[4]);
  const char* out_json = pos_args[5];
  if (rounds < 1) {
    std::cerr << "rounds must be >= 1\n";
    return 1;
  }

  std::vector<Variant> vars;
  for (std::size_t i = 6; i < pos_args.size(); ++i) {
    std::string arg = pos_args[i];
    const auto colon = arg.find(':');
    if (colon == std::string::npos || colon == 0 || colon + 1 >= arg.size()) {
      std::cerr << "invalid variant arg (expected label:/path/to.so): " << arg << "\n";
      return 2;
    }
    Variant v;
    v.label = arg.substr(0, colon);
    v.path = arg.substr(colon + 1);
    v.handle = dlopen(v.path.c_str(), RTLD_LOCAL | RTLD_NOW);
    if (!v.handle) {
      std::cerr << "dlopen failed for " << v.label << " (" << v.path << "): " << dlerror() << "\n";
      return 3;
    }
    v.init = reinterpret_cast<decltype(v.init)>(dlsym(v.handle, "suite_init"));
    v.last_error = reinterpret_cast<decltype(v.last_error)>(dlsym(v.handle, "suite_last_error"));
    v.count = reinterpret_cast<decltype(v.count)>(dlsym(v.handle, "suite_count"));
    v.info = reinterpret_cast<decltype(v.info)>(dlsym(v.handle, "suite_info"));
    v.run = reinterpret_cast<decltype(v.run)>(dlsym(v.handle, "suite_run"));
    if (!v.init || !v.last_error || !v.count || !v.info || !v.run) {
      std::cerr << "dlsym failed for " << v.label << "\n";
      return 4;
    }
    const int rc = v.init(&paths);
    if (rc != 0) {
      std::cerr << "suite_init failed for " << v.label << " rc=" << rc
                << " err=" << v.last_error() << "\n";
      return 5;
    }
    vars.push_back(v);
  }

  const int nvars = static_cast<int>(vars.size());
  std::vector<std::vector<int>> case_idx;  // [matched_case][variant] -> variant-local index

  if (!allow_subset) {
    const int n0 = vars[0].count();
    for (int k = 1; k < nvars; ++k) {
      if (vars[k].count() != n0) {
        std::cerr << "FATAL: case count mismatch: " << vars[0].label << "=" << n0
                  << " vs " << vars[k].label << "=" << vars[k].count() << "\n";
        return 6;
      }
    }
    case_idx.resize(static_cast<std::size_t>(n0), std::vector<int>(static_cast<std::size_t>(nvars)));
    for (int c = 0; c < n0; ++c) {
      for (int k = 0; k < nvars; ++k) {
        case_idx[c][k] = c;
      }
    }
  } else {
    std::vector<std::unordered_map<std::string, int>> name_maps(static_cast<std::size_t>(nvars));
    for (int k = 1; k < nvars; ++k) {
      const int cnt = vars[k].count();
      for (int i = 0; i < cnt; ++i) {
        const auto inf = vars[k].info(i);
        name_maps[k].emplace(inf.name, i);
      }
    }
    const int n0 = vars[0].count();
    for (int i = 0; i < n0; ++i) {
      const auto inf = vars[0].info(i);
      std::vector<int> row(static_cast<std::size_t>(nvars), -1);
      row[0] = i;
      bool present_in_all = true;
      for (int k = 1; k < nvars; ++k) {
        auto it = name_maps[k].find(inf.name);
        if (it == name_maps[k].end()) {
          present_in_all = false;
          break;
        }
        row[k] = it->second;
      }
      if (present_in_all) {
        case_idx.push_back(std::move(row));
      }
    }
    if (case_idx.empty()) {
      std::cerr << "FATAL: no common workloads found across variants in --allow-subset mode\n";
      return 6;
    }
  }

  const int ncases = static_cast<int>(case_idx.size());

  // 1. Self-verification & golden parity check across ALL variants
  int mismatches = 0;
  int golden_exact_matches = 0;
  int golden_diffs = 0;
  std::vector<bool> case_golden_match(static_cast<std::size_t>(ncases), true);
  for (int c = 0; c < ncases; ++c) {
    const auto ref = vars[0].info(case_idx[c][0]);
    if (!ref.ok) {
      std::cerr << "SELF-VERIFY FAILED on " << ref.name << " in " << vars[0].label << "\n";
      ++mismatches;
    }
    bool all_match = true;
    for (int k = 1; k < nvars; ++k) {
      const auto cur = vars[k].info(case_idx[c][k]);
      if (std::strcmp(ref.name, cur.name) != 0) {
        std::cerr << "CASE NAME MISMATCH at idx " << c << ": "
                  << vars[0].label << "=" << ref.name << " vs "
                  << vars[k].label << "=" << cur.name << "\n";
        ++mismatches;
        all_match = false;
        continue;
      }
      if (!cur.ok) {
        std::cerr << "SELF-VERIFY FAILED on " << cur.name << " in " << vars[k].label << "\n";
        ++mismatches;
        all_match = false;
        continue;
      }
      if (std::strcmp(ref.golden_hex, cur.golden_hex) != 0) {
        all_match = false;
        if (!allow_golden_diff) {
          std::cerr << "GOLDEN MISMATCH on " << ref.name << ": "
                    << vars[0].label << "=" << ref.golden_hex << " vs "
                    << vars[k].label << "=" << cur.golden_hex << "\n";
          ++mismatches;
        }
      }
    }
    case_golden_match[c] = all_match;
    if (all_match) {
      ++golden_exact_matches;
    } else {
      ++golden_diffs;
    }
  }
  if (mismatches > 0) {
    std::cerr << "FATAL: " << mismatches
              << (allow_golden_diff ? " verification failures across variants!\n"
                                    : " golden hash mismatches across variants!\n");
    return 7;
  }
  if (!allow_subset && !allow_golden_diff) {
    std::cout << "GOLDEN PARITY: " << ncases << "/" << ncases
              << " workloads IDENTICAL across all " << nvars << " variants.\n\n";
  } else {
    std::cout << "CROSS-LIB VERIFY: " << ncases << " common workloads matched across " << nvars
              << " variants (all ok=1; exact golden match: " << golden_exact_matches << "/"
              << ncases << ", cross-lib format diffs: " << golden_diffs << ").\n";
    std::cout << "  Loaded counts:";
    for (int k = 0; k < nvars; ++k) {
      std::cout << " " << vars[k].label << "=" << vars[k].count();
    }
    std::cout << "\n\n";
  }

  // 2. Auto-calibrate iterations per case targeting ~3 ms bursts on the fastest variant
  volatile uint64_t sink = 0;
  std::vector<int> iters_per_case(ncases, 1);
  for (int c = 0; c < ncases; ++c) {
    for (int k = 0; k < nvars; ++k) {
      sink += vars[k].run(case_idx[c][k], 1);
    }
    int it = 1;
    while (it < 100000) {
      double min_ms = 1e18;
      for (int k = 0; k < nvars; ++k) {
        const auto t0 = std::chrono::steady_clock::now();
        sink += vars[k].run(case_idx[c][k], it);
        const double ms = std::chrono::duration<double, std::milli>(
                              std::chrono::steady_clock::now() - t0)
                              .count();
        if (ms < min_ms) min_ms = ms;
      }
      if (min_ms >= 3.0) break;
      if (min_ms < 0.25) {
        it = std::min(it * 8, 100000);
      } else {
        const int next = static_cast<int>(std::ceil(it * (3.5 / min_ms)));
        it = std::max(it + 1, std::min(next, 100000));
      }
    }
    iters_per_case[c] = it;
  }

  // 3. Tightly micro-interleaved rounds with cyclic rotation (round + s) % N
  std::vector<std::vector<std::vector<double>>> times_us(
      ncases, std::vector<std::vector<double>>(nvars, std::vector<double>(rounds, 0.0)));

  for (int c = 0; c < ncases; ++c) {
    const int it = iters_per_case[c];
    const int warm = std::max(1, it / 4);
    for (int k = 0; k < nvars; ++k) {
      sink += vars[k].run(case_idx[c][k], warm);
    }
    for (int r = 0; r < rounds; ++r) {
      for (int s = 0; s < nvars; ++s) {
        const int k = (r + s) % nvars;
        const auto t0 = std::chrono::steady_clock::now();
        sink += vars[k].run(case_idx[c][k], it);
        const auto t1 = std::chrono::steady_clock::now();
        const double us = std::chrono::duration<double, std::micro>(t1 - t0).count() /
                          static_cast<double>(it);
        times_us[c][k][r] = us;
      }
    }
  }

  // 4. Write JSON output + Markdown summary table to stdout
  std::ofstream jf(out_json);
  if (!jf) {
    std::cerr << "cannot open output json: " << out_json << "\n";
    return 8;
  }
  const bool all_golden_equal = (golden_diffs == 0);
  jf << "{\n  \"rounds\": " << rounds
     << ",\n  \"golden_parity\": " << (all_golden_equal ? "true" : "false")
     << ",\n  \"all_ok\": true"
     << ",\n  \"golden_exact_matches\": " << golden_exact_matches
     << ",\n  \"golden_diffs\": " << golden_diffs
     << ",\n  \"allow_subset\": " << (allow_subset ? "true" : "false")
     << ",\n  \"allow_golden_diff\": " << (allow_golden_diff ? "true" : "false")
     << ",\n  \"variants\": [";
  for (int k = 0; k < nvars; ++k) {
    if (k) jf << ", ";
    jf << "\"" << json_escape(vars[k].label) << "\"";
  }
  jf << "],\n  \"cases\": [\n";

  // Markdown stdout summary (unless suppressed by --quiet-table)
  if (!quiet_table) {
    std::cout << "| Workload | Consumer | Dir | " << vars[0].label << " (us) | "
              << vars[0].label << " (MB/s) |";
    for (int k = 1; k < nvars; ++k) {
      std::cout << " " << vars[k].label << " (us) | "
                << vars[k].label << " (MB/s) | "
                << vars[k].label << " vs " << vars[0].label << " | IQR% |";
    }
    std::cout << "\n|---|---|---|---:|---:|";
    for (int k = 1; k < nvars; ++k) {
      std::cout << "---:|---:|---:|---:|";
    }
    std::cout << "\n";
  }

  for (int c = 0; c < ncases; ++c) {
    const auto inf = vars[0].info(case_idx[c][0]);
    const double med0 = median(times_us[c][0]);
    const double mb0 = (inf.bytes_per_iter > 0.0 && med0 > 0.0) ? (inf.bytes_per_iter / med0) : 0.0;

    if (!quiet_table) {
      std::cout << "| " << inf.name << " | " << inf.consumer << " | " << inf.direction
                << " | " << std::fixed << std::setprecision(2) << med0
                << " | " << std::setprecision(1) << mb0 << " |";
    }

    jf << "    {\"name\": \"" << json_escape(inf.name)
       << "\", \"category\": \"" << json_escape(inf.category)
       << "\", \"consumer\": \"" << json_escape(inf.consumer)
       << "\", \"direction\": \"" << json_escape(inf.direction)
       << "\", \"bytes_per_iter\": " << std::fixed << std::setprecision(1) << inf.bytes_per_iter
       << ", \"iters\": " << iters_per_case[c]
       << ", \"golden\": \"" << json_escape(inf.golden_hex) << "\""
       << ", \"golden_match\": " << (case_golden_match[c] ? "true" : "false")
       << ", \"variants\": {";

    for (int k = 0; k < nvars; ++k) {
      const auto cur_inf = vars[k].info(case_idx[c][k]);
      const double med_us = median(times_us[c][k]);
      const double med_mb_s =
          (cur_inf.bytes_per_iter > 0.0 && med_us > 0.0) ? (cur_inf.bytes_per_iter / med_us) : 0.0;
      const double iqr_us = iqr_pct(times_us[c][k]);

      std::vector<double> ratios_v0(rounds);
      for (int r = 0; r < rounds; ++r) {
        ratios_v0[r] = times_us[c][0][r] / times_us[c][k][r];
      }
      const double sp_v0 = median(ratios_v0);
      const double iqr_v0 = iqr_pct(ratios_v0);

      double sp_v1 = 1.0;
      double iqr_v1 = 0.0;
      if (nvars >= 2) {
        std::vector<double> ratios_v1(rounds);
        for (int r = 0; r < rounds; ++r) {
          ratios_v1[r] = times_us[c][1][r] / times_us[c][k][r];
        }
        sp_v1 = median(ratios_v1);
        iqr_v1 = iqr_pct(ratios_v1);
      }

      double sp_v2 = 1.0;
      double iqr_v2 = 0.0;
      if (nvars >= 3) {
        std::vector<double> ratios_v2(rounds);
        for (int r = 0; r < rounds; ++r) {
          ratios_v2[r] = times_us[c][2][r] / times_us[c][k][r];
        }
        sp_v2 = median(ratios_v2);
        iqr_v2 = iqr_pct(ratios_v2);
      }

      if (!quiet_table && k > 0) {
        std::cout << " " << std::fixed << std::setprecision(2) << med_us
                  << " | " << std::setprecision(1) << med_mb_s
                  << " | " << std::setprecision(2) << sp_v0 << "x"
                  << " | " << std::setprecision(1) << iqr_v0 << "% |";
      }

      if (k) jf << ", ";
      jf << "\"" << json_escape(vars[k].label) << "\": {"
         << "\"med_us\": " << std::setprecision(4) << med_us
         << ", \"iqr_us_pct\": " << std::setprecision(2) << iqr_us
         << ", \"med_mb_s\": " << std::setprecision(2) << med_mb_s
         << ", \"bytes_per_iter\": " << std::setprecision(1) << cur_inf.bytes_per_iter
         << ", \"golden\": \"" << json_escape(cur_inf.golden_hex) << "\""
         << ", \"ok\": " << (cur_inf.ok ? "true" : "false")
         << ", \"speedup_vs_v0\": " << std::setprecision(4) << sp_v0
         << ", \"iqr_ratio_v0_pct\": " << std::setprecision(2) << iqr_v0;
      if (nvars >= 2) {
        jf << ", \"speedup_vs_v1\": " << std::setprecision(4) << sp_v1
           << ", \"iqr_ratio_v1_pct\": " << std::setprecision(2) << iqr_v1;
      }
      if (nvars >= 3) {
        jf << ", \"speedup_vs_v2\": " << std::setprecision(4) << sp_v2
           << ", \"iqr_ratio_v2_pct\": " << std::setprecision(2) << iqr_v2;
      }
      jf << "}";
    }
    jf << "}}" << (c + 1 < ncases ? "," : "") << "\n";
    if (!quiet_table) {
      std::cout << "\n";
    }
  }

  jf << "  ]\n}\n";
  jf.close();

  if (sink == 123456789012345ULL) {
    std::cerr << "sink\n";
  }
  return 0;
}
