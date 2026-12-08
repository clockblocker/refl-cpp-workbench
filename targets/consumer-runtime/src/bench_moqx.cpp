#include "bench_common.hpp"

#include "config/loader/ParsedConfig.h"

#include <rfl/json.hpp>
#include <rfl/yaml.hpp>

#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

// Exact ParsedListeners reflection implementation from openmoq/moqx src/config/Loader.cpp
// (reproduced here without folly::readFile so ParsedConfig.h links standalone).
namespace openmoq::moqx::config {

ParsedListeners::ParsedListeners(ReflectionType listeners) {
    listeners.visit([this](auto& alt) {
        using Alt = std::decay_t<decltype(alt)>;
        if constexpr (std::is_same_v<Alt, std::vector<ParsedDeprecatedListenerListEntry>>) {
            for (std::size_t i = 0; i < alt.size(); ++i) {
                if (alt[i].name.value().empty()) {
                    throw std::invalid_argument("listeners: name must not be empty");
                }
                push_back({{std::move(alt[i].listener.get())}, std::move(alt[i].name.value())});
            }
            listForm_ = true;
        } else {
            for (auto& [key, listener] : alt) {
                if (key.empty()) {
                    throw std::invalid_argument("listeners: a listener name must not be empty");
                }
                push_back({{std::move(listener)}, key});
            }
        }
    });
}

ParsedListeners::ReflectionType ParsedListeners::reflection() const {
    rfl::Object<ParsedListenerEntry> entries;
    for (const auto& listener : *this) {
        entries.insert(listener.name.value(), static_cast<const ParsedListenerEntry&>(listener));
    }
    return entries;
}

}  // namespace openmoq::moqx::config

namespace wb_consumer {

void run_moqx(bool do_bench, BenchOutput& out) {
    using openmoq::moqx::config::ParsedConfig;
    const std::string yaml_text = read_file_all(WB_MOQX_EXAMPLE_YAML);

    // Exact production parse call from moqx/src/config/Loader.cpp:67
    const auto parsed = rfl::yaml::read<ParsedConfig, rfl::NoExtraFields>(yaml_text);
    if (!parsed) {
        throw std::runtime_error("moqx config.example.yaml read failed: " + parsed.error().what());
    }
    if (parsed->listeners.value().empty() || parsed->services.value().empty()) {
        throw std::runtime_error("moqx config.example.yaml parsed empty listeners/services");
    }

    // Canonical JSON dump of parsed config for wire-equivalence golden hash
    const std::string canonical = rfl::json::write(*parsed);
    out.golden.emplace_back("moqx_yaml_fnv1a", fnv1a_64_hex(canonical));

    // Exact production JSON Schema call from moqx/src/config/Loader.cpp:78
    const std::string schema = rfl::json::to_schema<
        rfl::Description<"Configuration schema for the moqx relay.", ParsedConfig>>(
        rfl::json::pretty);
    if (schema.find("listeners") == std::string::npos ||
        schema.find("services") == std::string::npos) {
        throw std::runtime_error("moqx generateSchema missing expected keys");
    }
    out.golden.emplace_back("schema_moqx_fnv1a", fnv1a_64_hex(schema));

    if (!do_bench) {
        return;
    }

    const double yaml_read_us = measure_us([&]() -> std::size_t {
        const auto res = rfl::yaml::read<ParsedConfig, rfl::NoExtraFields>(yaml_text);
        if (!res) {
            throw std::runtime_error("moqx bench read failed");
        }
        return res->services.value().size();
    });

    const double schema_us = measure_us([&]() -> std::size_t {
        const auto s = rfl::json::to_schema<
            rfl::Description<"Configuration schema for the moqx relay.", ParsedConfig>>(
            rfl::json::pretty);
        return s.size();
    });

    out.metrics.emplace_back("moqx_yaml_read_us", yaml_read_us);
    out.metrics.emplace_back("moqx_json_schema_us", schema_us);
}

}  // namespace wb_consumer
