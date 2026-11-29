#pragma once

#include <string>
#include <string_view>

#include "canary_types.hpp"

namespace cudaq_canary {

rfl::Result<TargetConfig> parse_kebab_target_config(std::string_view yaml_str);
std::string serialize_kebab_target_config(const TargetConfig& cfg);

rfl::Result<CamelTargetManifest> parse_camel_manifest(std::string_view yaml_str);
std::string serialize_camel_manifest(const CamelTargetManifest& manifest);

bool verify_static_reflection_tu1(std::string* err_out);
std::string_view target_config_type_name_tu1();

}  // namespace cudaq_canary
