#include "plugin_boundary.hpp"

#include <cmath>
#include <string>
#include <string_view>

#include "canary_types.hpp"

namespace cudaq_canary {

namespace {

struct DsoHiddenStruct {
  std::string plugin_tag;
  rfl::DefaultVal<int> revision = 7;
};

int fail(std::string* err_out, const std::string& msg) {
  if (err_out) *err_out = msg;
  return 1;
}

}  // namespace

CUDAQ_CANARY_EXPORT int run_shared_boundary_checks(std::string* err_out) {
  // 1. Hidden-visibility DSO YAML read with SnakeCaseToKebabCase + NoExtraFields
  //    + DefaultVal + Rename + TaggedUnion + Variant + Reflector
  const std::string hw_yaml = R"(
target-name: nvidia-qpu-dso
target-arch: sm_90
min-runtime-version:
  major-num: 0
  minor-num: 9
  patch-num: 2
backend:
  kind: HardwareBackend
  qpu-endpoint: https://qpu.example.internal/v1
  api-version:
    major-num: 2
    minor-num: 1
    patch-num: 0
extra-flags:
  - true
  - 64
  - 0.25
  - fast-math
)";

  const auto parsed =
      rfl::yaml::read<TargetConfig, rfl::SnakeCaseToKebabCase,
                      rfl::NoExtraFields>(hw_yaml);
  if (!parsed) {
    return fail(err_out, "DSO kebab parse failed: " + parsed.error().what());
  }

  const auto& cfg = parsed.value();
  if (cfg.target_name != "nvidia-qpu-dso" || cfg.architecture.value() != "sm_90" ||
      cfg.max_shot_count.value() != 1000 ||
      cfg.allow_conditional_feedback.value() != false ||
      cfg.min_runtime_version != TargetVersion(0, 9, 2)) {
    return fail(err_out, "DSO parsed TargetConfig field values mismatch");
  }

  const auto* hw = rfl::get_if<HardwareBackend>(&cfg.backend.variant());
  if (!hw || hw->endpoint.value() != "https://qpu.example.internal/v1" ||
      hw->shot_limit.value() != 4096 ||
      hw->api_version != TargetVersion(2, 1, 0)) {
    return fail(err_out, "DSO TaggedUnion HardwareBackend mismatch");
  }

  if (cfg.extra_flags.size() != 4) {
    return fail(err_out, "DSO Variant extra_flags size mismatch");
  }

  // Round-trip write -> read inside DSO
  const std::string emitted =
      rfl::yaml::write<rfl::SnakeCaseToKebabCase>(cfg);
  const auto rt =
      rfl::yaml::read<TargetConfig, rfl::SnakeCaseToKebabCase,
                      rfl::NoExtraFields>(emitted);
  if (!rt) {
    return fail(err_out, "DSO round-trip parse failed: " + rt.error().what());
  }
  if (rt.value().target_name != cfg.target_name ||
      rt.value().min_runtime_version != cfg.min_runtime_version) {
    return fail(err_out, "DSO round-trip value mismatch");
  }

  // 2. Verify NoExtraFields rejection inside DSO
  const std::string bad_extra_yaml = hw_yaml + "\nunexpected-key: boom\n";
  const auto bad_res =
      rfl::yaml::read<TargetConfig, rfl::SnakeCaseToKebabCase,
                      rfl::NoExtraFields>(bad_extra_yaml);
  if (bad_res) {
    return fail(err_out, "DSO NoExtraFields failed to reject unexpected-key");
  }

  // 3. CamelCaseToSnakeCase + NoExtraFields inside DSO
  const std::string camel_yaml = R"(
target_name: dso_camel_target
max_qubit_count: 28
custom_alias: tensornet
primary_option: 3.5
)";
  const auto camel_res =
      rfl::yaml::read<CamelTargetManifest, rfl::CamelCaseToSnakeCase,
                      rfl::NoExtraFields>(camel_yaml);
  if (!camel_res) {
    return fail(err_out,
                "DSO camel parse failed: " + camel_res.error().what());
  }
  if (camel_res.value().TargetName != "dso_camel_target" ||
      camel_res.value().MaxQubitCount != 28 ||
      camel_res.value().DefaultSimulationMode.value() != "statevector" ||
      camel_res.value().AliasedField.value() != "tensornet") {
    return fail(err_out, "DSO CamelTargetManifest values mismatch");
  }

  // 4. Anonymous-namespace hidden struct YAML + get_type_name_str_view + to_view
  const auto hidden_res =
      rfl::yaml::read<DsoHiddenStruct, rfl::SnakeCaseToKebabCase,
                      rfl::NoExtraFields>(
          std::string_view("plugin-tag: hidden-dso\n"));
  if (!hidden_res || hidden_res.value().plugin_tag != "hidden-dso" ||
      hidden_res.value().revision.value() != 7) {
    return fail(err_out, "DSO hidden struct parse failed");
  }

  constexpr auto hidden_type_name =
      rfl::internal::cpp20::get_type_name_str_view<DsoHiddenStruct>();
  static_assert(hidden_type_name.find("DsoHiddenStruct") !=
                std::string_view::npos);
  static constexpr auto hidden_lit =
      rfl::internal::get_type_name<DsoHiddenStruct>();
  static_assert(hidden_lit.string_view() == hidden_type_name);
  if (hidden_type_name.find("DsoHiddenStruct") == std::string_view::npos) {
    return fail(err_out, "DSO get_type_name_str_view mismatch");
  }

  auto mut_hidden = hidden_res.value();
  auto view = rfl::to_view(mut_hidden);
  int fields_seen = 0;
  view.apply([&](const auto&) { ++fields_seen; });
  if (fields_seen != 2) {
    return fail(err_out, "DSO to_view field count mismatch");
  }

  return 0;
}

}  // namespace cudaq_canary
