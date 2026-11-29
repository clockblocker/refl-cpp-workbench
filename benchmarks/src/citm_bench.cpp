#include "bench_common.hpp"

#include <chrono>
#include <cstdint>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <map>
#include <optional>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace wb {
namespace {

struct CitmArea {
    std::int64_t areaId = 0;
    std::vector<std::int64_t> blockIds;
};

struct CitmSeatCategory {
    std::vector<CitmArea> areas;
    std::int64_t seatCategoryId = 0;
};

struct CitmPrice {
    std::int64_t amount = 0;
    std::int64_t audienceSubCategoryId = 0;
    std::int64_t seatCategoryId = 0;
};

struct CitmEvent {
    std::optional<std::string> description;
    std::int64_t id = 0;
    std::optional<std::string> logo;
    std::string name;
    std::vector<std::int64_t> subTopicIds;
    std::optional<std::string> subjectCode;
    std::optional<std::string> subtitle;
    std::vector<std::int64_t> topicIds;
};

struct CitmPerformance {
    std::int64_t eventId = 0;
    std::int64_t id = 0;
    std::optional<std::string> logo;
    std::optional<std::string> name;
    std::vector<CitmPrice> prices;
    std::vector<CitmSeatCategory> seatCategories;
    std::optional<std::string> seatMapImage;
    std::int64_t start = 0;
    std::string venueCode;
};

struct CitmCatalog {
    std::map<std::string, std::string> areaNames;
    std::map<std::string, std::string> audienceSubCategoryNames;
    std::map<std::string, std::string> blockNames;
    std::map<std::string, CitmEvent> events;
    std::vector<CitmPerformance> performances;
    std::map<std::string, std::string> seatCategoryNames;
    std::map<std::string, std::string> subTopicNames;
    std::map<std::string, std::string> subjectNames;
    std::map<std::string, std::string> topicNames;
    std::map<std::string, std::vector<std::int64_t>> topicSubTopics;
    std::map<std::string, std::string> venueNames;
};

std::string fnv1a_64_hex_citm(const std::string& s) {
    std::uint64_t h = 14695981039346656037ULL;
    for (unsigned char c : s) {
        h ^= static_cast<std::uint64_t>(c);
        h *= 1099511628211ULL;
    }
    std::ostringstream oss;
    oss << std::hex << std::setfill('0') << std::setw(16) << h;
    return oss.str();
}

std::string read_file_all(const std::string& path) {
    std::ifstream ifs(path, std::ios::binary);
    if (!ifs) {
        throw std::runtime_error("failed to open citm_catalog.json at: " + path);
    }
    std::ostringstream oss;
    oss << ifs.rdbuf();
    return oss.str();
}

}  // namespace

CitmBenchResult run_citm_catalog_bench(const std::string& path, bool run_timing) {
    CitmBenchResult out{};
    if (path.empty()) {
        return out;
    }

    const std::string raw = read_file_all(path);
    const auto parsed = rfl::json::read<CitmCatalog>(raw);
    if (!parsed) {
        throw std::runtime_error("citm_catalog decode failed: " + parsed.error().what());
    }
    if (parsed->events.empty() || parsed->performances.empty()) {
        throw std::runtime_error("citm_catalog parsed empty events or performances");
    }

    const std::string serialized = rfl::json::write(*parsed);
    const auto reparsed = rfl::json::read<CitmCatalog>(serialized);
    if (!reparsed) {
        throw std::runtime_error("citm_catalog re-parse failed: " + reparsed.error().what());
    }
    if (reparsed->events.size() != parsed->events.size() ||
        reparsed->performances.size() != parsed->performances.size()) {
        throw std::runtime_error("citm_catalog roundtrip size mismatch");
    }

    out.ran = true;
    out.golden_fnv1a = fnv1a_64_hex_citm(serialized);

    if (!run_timing) {
        return out;
    }

    // Adaptive benchmark: >= 5 iters and >= 250ms (capped at 50 iters)
    std::size_t sink = 0;
    constexpr int kMinIters = 5;
    constexpr int kMaxIters = 50;
    constexpr double kTargetMs = 250.0;

    int read_iters = 0;
    const auto r_start = std::chrono::steady_clock::now();
    double r_elapsed_ms = 0.0;
    while (read_iters < kMinIters || (read_iters < kMaxIters && r_elapsed_ms < kTargetMs)) {
        const auto obj = rfl::json::read<CitmCatalog>(raw);
        if (!obj) {
            throw std::runtime_error("citm_catalog bench decode failed");
        }
        sink += obj->performances.size();
        ++read_iters;
        r_elapsed_ms =
            std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - r_start)
                .count();
    }

    int write_iters = 0;
    const auto w_start = std::chrono::steady_clock::now();
    double w_elapsed_ms = 0.0;
    while (write_iters < kMinIters || (write_iters < kMaxIters && w_elapsed_ms < kTargetMs)) {
        const auto s = rfl::json::write(*parsed);
        sink += s.size();
        ++write_iters;
        w_elapsed_ms =
            std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - w_start)
                .count();
    }

    if (sink == 0) {
        std::cerr << "unreachable\n";
    }

    const double raw_mb = static_cast<double>(raw.size()) / 1e6;
    const double ser_mb = static_cast<double>(serialized.size()) / 1e6;
    out.read_ms = r_elapsed_ms / static_cast<double>(read_iters);
    out.write_ms = w_elapsed_ms / static_cast<double>(write_iters);
    out.read_mb_s = (out.read_ms > 0.0) ? (raw_mb / (out.read_ms / 1000.0)) : 0.0;
    out.write_mb_s = (out.write_ms > 0.0) ? (ser_mb / (out.write_ms / 1000.0)) : 0.0;
    return out;
}

}  // namespace wb
