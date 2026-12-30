#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <iomanip>
#include <iostream>
#include <random>
#include <rfl/ExtraFields.hpp>
#include <rfl/Generic.hpp>
#include <rfl/Object.hpp>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

// Paired before/after microbenchmark for rfl::Object<int> lookup patterns at
// N = 8, 32, 128, 1000:
//   - ordered (unique keys in insertion order — exposes O(N) -> O(N^2) cost)
//   - ordered_range_for (O(N) range-for traversal mitigation)
//   - ordered_hash_index (caller-side unordered_map<string_view, const int*>
//                         build + N lookups mitigation)
//   - reverse, shuffled, hot_front, hot_mid, hot_back, misses
//   - duplicates [semantics-changing: rotating alternating-match vs deterministic
//                 first-match]
//
// Every lookup passes its key through an opaque compiler barrier with memory
// clobber so -O3 cannot hoist, CSE, or dead-code-eliminate repeated const
// lookups (especially hot_*, misses, and duplicates).
namespace {

template <class T>
inline void do_not_optimize(const T& val) {
  asm volatile("" : : "r,m"(val) : "memory");
}

inline std::string_view opaque_key(std::string_view sv) {
  const char* p = sv.data();
  std::size_t len = sv.size();
  asm volatile("" : "+r"(p), "+r"(len) : : "memory");
  return std::string_view(p, len);
}

struct BenchResult {
  std::string workload;
  std::size_t n;
  double median_ns_per_lookup;
  double median_ns_per_pass;
  std::uint64_t checksum;
};

template <class Fn>
BenchResult run_bench(const std::string& name, std::size_t n,
                      std::size_t ops_per_pass, Fn&& fn) {
  // Warmup and capture per-pass checksum
  const std::uint64_t chk = fn();
  do_not_optimize(chk);

  // Calibrate passes so each sample takes ~10-20ms
  std::size_t passes = 1;
  for (;;) {
    const auto t0 = std::chrono::steady_clock::now();
    std::uint64_t s = 0;
    for (std::size_t p = 0; p < passes; ++p) {
      s += fn();
    }
    const auto dt = std::chrono::duration<double, std::nano>(
                        std::chrono::steady_clock::now() - t0)
                        .count();
    do_not_optimize(s);
    if (dt >= 10e6 || passes >= 200000) {
      break;
    }
    passes *= 2;
  }

  constexpr int kSamples = 5;
  std::vector<double> ns_per_pass;
  ns_per_pass.reserve(kSamples);
  for (int s = 0; s < kSamples; ++s) {
    const auto t0 = std::chrono::steady_clock::now();
    std::uint64_t acc = 0;
    for (std::size_t p = 0; p < passes; ++p) {
      acc += fn();
    }
    const auto dt = std::chrono::duration<double, std::nano>(
                        std::chrono::steady_clock::now() - t0)
                        .count();
    do_not_optimize(acc);
    ns_per_pass.push_back(dt / static_cast<double>(passes));
  }
  std::sort(ns_per_pass.begin(), ns_per_pass.end());
  const double med_pass = ns_per_pass[kSamples / 2];
  return BenchResult{name, n, med_pass / static_cast<double>(ops_per_pass),
                     med_pass, chk};
}

std::string make_key(const char* prefix, std::size_t i) {
  char buf[64];
  std::snprintf(buf, sizeof(buf), "%s_field_%04zu", prefix, i);
  return std::string(buf);
}

}  // namespace

int main() {
  std::cout << "sizeof_Object_int=" << sizeof(rfl::Object<int>)
            << " sizeof_ExtraFields_int=" << sizeof(rfl::ExtraFields<int>)
            << " sizeof_Generic=" << sizeof(rfl::Generic) << "\n";
  std::cout << "workload,N,ns_per_lookup,ns_per_pass,checksum\n";

  const std::vector<std::size_t> sizes = {8, 32, 128, 1000};
  for (const std::size_t n : sizes) {
    rfl::Object<int> obj;
    std::vector<std::string> keys;
    std::vector<std::string> miss_keys;
    keys.reserve(n);
    miss_keys.reserve(n);
    for (std::size_t i = 0; i < n; ++i) {
      keys.push_back(make_key("prop", i));
      miss_keys.push_back(make_key("miss", i));
      obj.insert(std::make_pair(keys.back(), static_cast<int>(i + 1)));
    }

    std::vector<std::string_view> ordered_sv(keys.begin(), keys.end());
    std::vector<std::string_view> reverse_sv(keys.rbegin(), keys.rend());
    std::vector<std::string_view> shuffled_sv = ordered_sv;
    std::mt19937_64 rng(0xC0FFEE1234ULL ^ n);
    std::shuffle(shuffled_sv.begin(), shuffled_sv.end(), rng);
    std::vector<std::string_view> miss_sv(miss_keys.begin(), miss_keys.end());

    // Duplicates object: N entries where keys 0..(N/2-1) each appear twice.
    // Querying each duplicate key twice per pass makes BEFORE rotate across
    // both entries (i+1 then 10000+i) while AFTER returns first match (i+1)
    // deterministically — labeled as semantics-changing.
    rfl::Object<int> dup_obj;
    const std::size_t half = n / 2;
    for (std::size_t i = 0; i < half; ++i) {
      dup_obj.insert(std::make_pair(keys[i], static_cast<int>(i + 1)));
    }
    for (std::size_t i = 0; i < half; ++i) {
      dup_obj.insert(std::make_pair(keys[i], static_cast<int>(10000 + i)));
    }
    std::vector<std::string_view> dup_sv(keys.begin(), keys.begin() + half);

    const auto& cobj = std::as_const(obj);
    const auto& cdup = std::as_const(dup_obj);

    const std::vector<BenchResult> results = {
        run_bench("ordered", n, n,
                  [&]() {
                    std::uint64_t sum = 0;
                    for (const auto k : ordered_sv) {
                      sum += static_cast<std::uint64_t>(cobj.at(opaque_key(k)));
                    }
                    do_not_optimize(sum);
                    return sum;
                  }),
        run_bench("ordered_range_for", n, n,
                  [&]() {
                    std::uint64_t sum = 0;
                    for (const auto& [k, v] : cobj) {
                      sum += static_cast<std::uint64_t>(v) + k.size();
                    }
                    do_not_optimize(sum);
                    return sum;
                  }),
        run_bench("ordered_hash_index", n, n,
                  [&]() {
                    std::unordered_map<std::string_view, const int*> idx;
                    idx.reserve(cobj.size());
                    for (const auto& [k, v] : cobj) {
                      idx.try_emplace(k, &v);
                    }
                    std::uint64_t sum = 0;
                    for (const auto k : ordered_sv) {
                      auto it = idx.find(opaque_key(k));
                      sum += static_cast<std::uint64_t>(*it->second);
                    }
                    do_not_optimize(sum);
                    return sum;
                  }),
        run_bench("reverse", n, n,
                  [&]() {
                    std::uint64_t sum = 0;
                    for (const auto k : reverse_sv) {
                      sum += static_cast<std::uint64_t>(cobj.at(opaque_key(k)));
                    }
                    do_not_optimize(sum);
                    return sum;
                  }),
        run_bench("shuffled", n, n,
                  [&]() {
                    std::uint64_t sum = 0;
                    for (const auto k : shuffled_sv) {
                      sum += static_cast<std::uint64_t>(cobj.at(opaque_key(k)));
                    }
                    do_not_optimize(sum);
                    return sum;
                  }),
        run_bench("hot_front", n, n,
                  [&]() {
                    std::uint64_t sum = 0;
                    const auto k = ordered_sv.front();
                    for (std::size_t i = 0; i < n; ++i) {
                      sum += static_cast<std::uint64_t>(cobj.at(opaque_key(k)));
                    }
                    do_not_optimize(sum);
                    return sum;
                  }),
        run_bench("hot_mid", n, n,
                  [&]() {
                    std::uint64_t sum = 0;
                    const auto k = ordered_sv[n / 2];
                    for (std::size_t i = 0; i < n; ++i) {
                      sum += static_cast<std::uint64_t>(cobj.at(opaque_key(k)));
                    }
                    do_not_optimize(sum);
                    return sum;
                  }),
        run_bench("hot_back", n, n,
                  [&]() {
                    std::uint64_t sum = 0;
                    const auto k = ordered_sv.back();
                    for (std::size_t i = 0; i < n; ++i) {
                      sum += static_cast<std::uint64_t>(cobj.at(opaque_key(k)));
                    }
                    do_not_optimize(sum);
                    return sum;
                  }),
        run_bench("misses_contains_aa_control", n, n,
                  [&]() {
                    std::uint64_t sum = 0;
                    for (const auto k : miss_sv) {
                      sum += cobj.contains(opaque_key(k)) ? 1U : 0U;
                    }
                    do_not_optimize(sum);
                    return sum;
                  }),
        run_bench("misses_at_get", n, n,
                  [&]() {
                    std::uint64_t sum = 0;
                    for (const auto k : miss_sv) {
                      sum += cobj.get(opaque_key(k)).has_value() ? 1U : 0U;
                    }
                    do_not_optimize(sum);
                    return sum;
                  }),
        run_bench("duplicates_semantics_changing", n, n,
                  [&]() {
                    std::uint64_t sum = 0;
                    for (const auto k : dup_sv) {
                      sum += static_cast<std::uint64_t>(cdup.at(opaque_key(k)));
                      sum += static_cast<std::uint64_t>(cdup.at(opaque_key(k)));
                    }
                    do_not_optimize(sum);
                    return sum;
                  }),
    };

    for (const auto& r : results) {
      std::cout << r.workload << "," << r.n << "," << std::fixed
                << std::setprecision(2) << r.median_ns_per_lookup << ","
                << r.median_ns_per_pass << "," << r.checksum << "\n";
    }
  }
  return 0;
}
