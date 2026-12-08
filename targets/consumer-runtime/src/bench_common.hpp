#pragma once

#include <chrono>
#include <cstdint>
#include <fstream>
#include <iomanip>
#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace wb_consumer {

struct BenchOutput {
    std::vector<std::pair<std::string, double>> metrics;
    std::vector<std::pair<std::string, std::string>> golden;
};

inline std::string fnv1a_64_hex(const std::string& s) {
    std::uint64_t h = 14695981039346656037ULL;
    for (unsigned char c : s) {
        h ^= static_cast<std::uint64_t>(c);
        h *= 1099511628211ULL;
    }
    std::ostringstream oss;
    oss << std::hex << std::setfill('0') << std::setw(16) << h;
    return oss.str();
}

inline std::string read_file_all(const std::string& path) {
    std::ifstream ifs(path, std::ios::binary);
    if (!ifs) {
        throw std::runtime_error("failed to open consumer data file: " + path);
    }
    std::ostringstream oss;
    oss << ifs.rdbuf();
    return oss.str();
}

// Adaptive microbenchmark: warmup + >= min_iters and >= target_ms (capped at max_iters).
// Returns microseconds per iteration.
template <typename Fn>
double measure_us(Fn&& fn, int min_iters = 20, int max_iters = 100000, double target_ms = 400.0) {
    volatile std::size_t sink = 0;
    // Warmup
    for (int i = 0; i < 5; ++i) {
        sink += fn();
    }
    int iters = 0;
    const auto t0 = std::chrono::steady_clock::now();
    double elapsed_ms = 0.0;
    while (iters < min_iters || (iters < max_iters && elapsed_ms < target_ms)) {
        sink += fn();
        ++iters;
        if ((iters & 7) == 0 || iters < 32) {
            elapsed_ms = std::chrono::duration<double, std::milli>(
                             std::chrono::steady_clock::now() - t0)
                             .count();
        }
    }
    elapsed_ms =
        std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count();
    if (sink == 0 && iters < 0) {
        throw std::runtime_error("unreachable");
    }
    return (elapsed_ms * 1000.0) / static_cast<double>(iters);
}

#ifdef WB_HAS_MOQX
void run_moqx(bool do_bench, BenchOutput& out);
#endif
#ifdef WB_HAS_SLANG
void run_slang(bool do_bench, BenchOutput& out);
#endif
#ifdef WB_HAS_FANUC
void run_fanuc(bool do_bench, BenchOutput& out);
#endif
#ifdef WB_HAS_WOLF
void run_wolf(bool do_bench, BenchOutput& out);
#endif

}  // namespace wb_consumer
