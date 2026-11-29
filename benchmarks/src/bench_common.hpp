#pragma once

#include <cstdint>
#include <map>
#include <optional>
#include <string>
#include <variant>
#include <vector>

#include <rfl.hpp>
#include <rfl/json.hpp>

namespace wb {

enum class Severity {
    Trace,
    Debug,
    Info,
    Warn,
    Error,
};

struct Endpoint {
    std::string host;
    rfl::Validator<int, rfl::Minimum<1>, rfl::Maximum<65535>> port;
    bool tls = true;
};

struct MetricSample {
    rfl::Rename<"ts_ns", std::int64_t> timestamp_ns;
    double value;
    std::optional<std::string> unit;
};

struct RetryPolicy {
    int max_attempts = 3;
    int backoff_ms = 50;
};

struct HttpAction {
    std::string method;
    std::string url;
    std::map<std::string, std::string> headers;
};

struct QueueAction {
    std::string topic;
    int partition = 0;
};

using Action = rfl::TaggedUnion<"kind", HttpAction, QueueAction>;

struct ServiceMeta {
    std::string service_name;
    std::string version;
    Severity log_level = Severity::Info;
};

struct TelemetryEnvelope {
    rfl::Flatten<ServiceMeta> meta;
    Endpoint endpoint;
    RetryPolicy retry;
    Action action;
    std::vector<MetricSample> samples;
    std::optional<std::string> trace_id;
    rfl::ExtraFields<std::string> tags;
};

struct CitmBenchResult {
    bool ran = false;
    double read_ms = 0.0;
    double read_mb_s = 0.0;
    double write_ms = 0.0;
    double write_mb_s = 0.0;
    std::string golden_fnv1a;
};

// Entry points implemented in separate compile-stress / benchmark TUs
std::string roundtrip_small_suite();
std::size_t roundtrip_large_suite();
std::size_t roundtrip_wide_suite();
CitmBenchResult run_citm_catalog_bench(const std::string& path, bool run_timing);

}  // namespace wb
