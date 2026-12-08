#include "bench_common.hpp"

#include "state/serialised_config.hpp"

#include <rfl/json.hpp>
#include <rfl/toml.hpp>

#include <stdexcept>
#include <string>

namespace wb_consumer {

void run_wolf(bool do_bench, BenchOutput& out) {
    // Exact production flow from wolf/src/moonlight-server/state/configTOML.cpp:27-29 & 250:
    // prepends `uuid = "..."` to default config.v7.toml and parses with rfl::DefaultIfMissing.
    const std::string toml_text =
        std::string("uuid = \"0000-1111-2222-3333\"\n") + read_file_all(WB_WOLF_CONFIG_V7_TOML);

    const auto parsed = rfl::toml::read<wolf::config::WolfConfig, rfl::DefaultIfMissing>(toml_text);
    if (!parsed) {
        throw std::runtime_error("wolf config.v7.toml read failed: " + parsed.error().what());
    }
    if (parsed->profiles.empty() || parsed->gstreamer.video.h264_encoders.empty()) {
        throw std::runtime_error("wolf config.v7.toml parsed empty profiles/encoders");
    }

    const std::string written_toml = rfl::toml::write(*parsed);
    const auto reparsed =
        rfl::toml::read<wolf::config::WolfConfig, rfl::DefaultIfMissing>(written_toml);
    if (!reparsed || reparsed->profiles.size() != parsed->profiles.size()) {
        throw std::runtime_error("wolf TOML round-trip mismatch");
    }

    out.golden.emplace_back("wolf_toml_fnv1a", fnv1a_64_hex(rfl::json::write(*parsed)));

    if (!do_bench) {
        return;
    }

    const double toml_read_us = measure_us([&]() -> std::size_t {
        const auto r =
            rfl::toml::read<wolf::config::WolfConfig, rfl::DefaultIfMissing>(toml_text);
        if (!r) {
            throw std::runtime_error("wolf TOML read bench failed");
        }
        return r->profiles.size() + r->gstreamer.video.h264_encoders.size();
    });

    const double toml_write_us = measure_us([&]() -> std::size_t {
        const auto s = rfl::toml::write(*parsed);
        return s.size();
    });

    out.metrics.emplace_back("wolf_toml_read_us", toml_read_us);
    out.metrics.emplace_back("wolf_toml_write_us", toml_write_us);
}

}  // namespace wb_consumer
