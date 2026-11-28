#include "bench_common.hpp"

#include <stdexcept>

namespace wb {

std::string roundtrip_small_suite() {
    TelemetryEnvelope env{
        .meta = ServiceMeta{"ingestor", "2.4.1", Severity::Warn},
        .endpoint = Endpoint{"telemetry.internal", 8443, true},
        .retry = RetryPolicy{5, 125},
        .action = Action{HttpAction{"POST", "/v1/metrics", {{"x-env", "prod"}, {"x-zone", "us-west"}}}},
        .samples = {
            MetricSample{1700000000000LL, 42.5, "ms"},
            MetricSample{1700000001000LL, 19.25, std::nullopt},
        },
        .trace_id = "abc-123-xyz",
        .tags = {},
    };
    env.tags["region"] = "us-west-2";
    env.tags["shard"] = "07";

    const auto encoded = rfl::json::write(env);
    const auto decoded = rfl::json::read<TelemetryEnvelope>(encoded);
    if (!decoded) {
        throw std::runtime_error("small_suite decode failed: " + decoded.error().what());
    }
    return rfl::json::write(*decoded);
}

}  // namespace wb
