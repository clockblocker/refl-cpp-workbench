#include "bench_common.hpp"

#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>

namespace {

std::string fnv1a_64_hex(const std::string& s) {
    std::uint64_t h = 14695981039346656037ULL;
    for (unsigned char c : s) {
        h ^= static_cast<std::uint64_t>(c);
        h *= 1099511628211ULL;
    }
    std::ostringstream oss;
    oss << std::hex << std::setfill('0') << std::setw(16) << h;
    return oss.str();
}

std::string resolve_citm_path(int argc, char** argv) {
    for (int i = 1; i + 1 < argc; ++i) {
        if (std::string(argv[i]) == "--citm") {
            return std::string(argv[i + 1]);
        }
    }
    if (const char* env_p = std::getenv("WB_CITM_CATALOG_PATH")) {
        return std::string(env_p);
    }
    return {};
}

wb::TelemetryEnvelope make_fixture() {
    wb::TelemetryEnvelope env{
        .meta = wb::ServiceMeta{"bench-svc", "1.0.0", wb::Severity::Info},
        .endpoint = wb::Endpoint{"127.0.0.1", 9090, false},
        .retry = wb::RetryPolicy{4, 100},
        .action = wb::Action{wb::QueueAction{"events.v2", 3}},
        .samples = {},
        .trace_id = "trace-99999",
        .tags = {},
    };
    env.samples.reserve(32);
    for (int i = 0; i < 32; ++i) {
        env.samples.push_back(wb::MetricSample{
            1700000000000LL + i * 1000LL,
            static_cast<double>(i) * 3.14159,
            (i % 2 == 0) ? std::optional<std::string>("us") : std::nullopt,
        });
    }
    env.tags["cluster"] = "alpha";
    env.tags["rack"] = "r12";
    return env;
}

void verify_all(const std::string& citm_path) {
    const auto small_json = wb::roundtrip_small_suite();
    if (small_json.find("\"service_name\":\"ingestor\"") == std::string::npos) {
        throw std::runtime_error("missing flattened field in small_suite: " + small_json);
    }
    if (small_json.find("\"ts_ns\":1700000000000") == std::string::npos) {
        throw std::runtime_error("missing renamed field in small_suite: " + small_json);
    }

    // Validator rejection check (port out of [1, 65535])
    const auto bad = rfl::json::read<wb::Endpoint>(R"({"host":"x","port":0,"tls":false})");
    if (bad.has_value()) {
        throw std::runtime_error("validator failed to reject port=0");
    }

    // Reflection view / field count check
    auto fix = make_fixture();
    const auto view = rfl::to_view(fix);
    std::size_t field_count = 0;
    view.apply([&](const auto&) { ++field_count; });
    if (field_count == 0) {
        throw std::runtime_error("to_view returned 0 fields");
    }

    const auto large_sum = wb::roundtrip_large_suite();
    if (large_sum == 0) {
        throw std::runtime_error("large_suite returned 0");
    }

    const auto wide_sum = wb::roundtrip_wide_suite();
    if (wide_sum == 0) {
        throw std::runtime_error("wide_suite returned 0");
    }

    if (!citm_path.empty()) {
        const auto citm_verify = wb::run_citm_catalog_bench(citm_path, false);
        if (!citm_verify.ran || citm_verify.golden_fnv1a.empty()) {
            throw std::runtime_error("citm_catalog verify failed");
        }
    }
}

void run_benchmarks(const std::string& citm_path) {
    const auto small_json = wb::roundtrip_small_suite();
    const auto fix = make_fixture();
    const auto encoded = rfl::json::write(fix);
    const auto schema = rfl::json::to_schema<wb::TelemetryEnvelope>();

    constexpr int kIters = 10000;
    std::size_t sink = 0;

    const auto t0 = std::chrono::steady_clock::now();
    for (int i = 0; i < kIters; ++i) {
        const auto s = rfl::json::write(fix);
        sink += s.size();
    }
    const auto t1 = std::chrono::steady_clock::now();
    for (int i = 0; i < kIters; ++i) {
        const auto parsed = rfl::json::read<wb::TelemetryEnvelope>(encoded);
        if (!parsed) throw std::runtime_error("bench decode failed");
        sink += parsed->samples.size();
    }
    const auto t2 = std::chrono::steady_clock::now();

    const double write_us =
        std::chrono::duration<double, std::micro>(t1 - t0).count() / kIters;
    const double read_us =
        std::chrono::duration<double, std::micro>(t2 - t1).count() / kIters;

    // Prevent dead-code elimination
    if (sink == 0) std::cerr << "unreachable\n";

    wb::CitmBenchResult citm{};
    if (!citm_path.empty()) {
        citm = wb::run_citm_catalog_bench(citm_path, true);
    }

    std::cout << "WB_JSON:{\"metrics\":{"
              << "\"json_write_us\":" << std::fixed << std::setprecision(4) << write_us << ","
              << "\"json_read_us\":" << read_us;
    if (citm.ran) {
        std::cout << ",\"citm_read_ms\":" << citm.read_ms
                  << ",\"citm_read_mb_s\":" << citm.read_mb_s
                  << ",\"citm_write_ms\":" << citm.write_ms
                  << ",\"citm_write_mb_s\":" << citm.write_mb_s;
    }
    std::cout << "},\"golden\":{"
              << "\"small_roundtrip_fnv1a\":\"" << fnv1a_64_hex(small_json) << "\","
              << "\"fixture_json_fnv1a\":\"" << fnv1a_64_hex(encoded) << "\","
              << "\"schema_fnv1a\":\"" << fnv1a_64_hex(schema) << "\"";
    if (citm.ran) {
        std::cout << ",\"citm_catalog_fnv1a\":\"" << citm.golden_fnv1a << "\"";
    }
    std::cout << "}}\n";
}

}  // namespace

int main(int argc, char** argv) {
    try {
        bool do_bench = false;
        for (int i = 1; i < argc; ++i) {
            if (std::string(argv[i]) == "--bench") do_bench = true;
        }
        const auto citm_path = resolve_citm_path(argc, argv);
        verify_all(citm_path);
        if (do_bench) {
            run_benchmarks(citm_path);
        }
        return 0;
    } catch (const std::exception& ex) {
        std::cerr << "FATAL: " << ex.what() << "\n";
        return 1;
    }
}
