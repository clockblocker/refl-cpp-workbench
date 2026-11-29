#include "catalog_parser.hpp"

#include <string>
#include <string_view>
#include <tuple>
#include <type_traits>
#include <vector>

namespace cudaq_canary {

namespace {
struct Tu1LocalHiddenType {
  int local_id;
};
}  // namespace

rfl::Result<TargetConfig> parse_kebab_target_config(std::string_view yaml_str) {
  return rfl::yaml::read<TargetConfig, rfl::SnakeCaseToKebabCase,
                         rfl::NoExtraFields>(yaml_str);
}

std::string serialize_kebab_target_config(const TargetConfig& cfg) {
  return rfl::yaml::write<rfl::SnakeCaseToKebabCase>(cfg);
}

rfl::Result<CamelTargetManifest> parse_camel_manifest(std::string_view yaml_str) {
  return rfl::yaml::read<CamelTargetManifest, rfl::CamelCaseToSnakeCase,
                         rfl::NoExtraFields>(yaml_str);
}

std::string serialize_camel_manifest(const CamelTargetManifest& manifest) {
  return rfl::yaml::write<rfl::CamelCaseToSnakeCase>(manifest);
}

std::string_view target_config_type_name_tu1() {
  return rfl::internal::cpp20::get_type_name_str_view<TargetConfig>();
}

bool verify_static_reflection_tu1(std::string* err_out) {
  // 1. rfl::named_tuple_t compile-time and runtime verification
  using ProbeNT = rfl::named_tuple_t<StaticReflectionProbe>;
  static_assert(ProbeNT::size() == 3,
                "StaticReflectionProbe must reflect 3 fields");

  StaticReflectionProbe probe{"ghz_state", 8, true};
  const auto nt = rfl::to_named_tuple(probe);
  static_assert(std::is_same_v<std::remove_cvref_t<decltype(nt)>, ProbeNT>);

  if (nt.get<"kernel_name">() != "ghz_state" || nt.get<"qubit_count">() != 8 ||
      nt.get<"use_adjoint">() != true) {
    if (err_out) *err_out = "TU1 named_tuple values mismatch";
    return false;
  }

  const auto reconstructed = rfl::from_named_tuple<StaticReflectionProbe>(nt);
  if (reconstructed.kernel_name != "ghz_state" ||
      reconstructed.qubit_count != 8 || !reconstructed.use_adjoint) {
    if (err_out) *err_out = "TU1 from_named_tuple round-trip mismatch";
    return false;
  }

  // 2. rfl::to_view read + mutate verification
  auto view = rfl::to_view(probe);
  std::vector<std::string> visited_names;
  view.apply([&](const auto& field) {
    visited_names.emplace_back(field.name());
    if constexpr (std::is_same_v<std::remove_cvref_t<decltype(*field.value())>,
                                 int>) {
      *field.value() = 16;
    }
  });

  if (visited_names.size() != 3 || visited_names[0] != "kernel_name" ||
      visited_names[1] != "qubit_count" || visited_names[2] != "use_adjoint") {
    if (err_out) *err_out = "TU1 to_view field names mismatch";
    return false;
  }
  if (probe.qubit_count != 16) {
    if (err_out) *err_out = "TU1 to_view mutation did not update struct";
    return false;
  }

  // 3. rfl::internal::cpp20::get_type_name_str_view + get_type_name verification
  //    (named + hidden TU1 struct; direct rfl::internal::get_type_name_str_view
  //     is probed separately in probe_get_type_name_str_view.cpp due to v0.26.1 bug)
  constexpr auto cfg_name =
      rfl::internal::cpp20::get_type_name_str_view<TargetConfig>();
  static_assert(cfg_name.find("TargetConfig") != std::string_view::npos);
  static constexpr auto cfg_lit = rfl::internal::get_type_name<TargetConfig>();
  static_assert(cfg_lit.string_view() == cfg_name);

  constexpr auto local_name =
      rfl::internal::cpp20::get_type_name_str_view<Tu1LocalHiddenType>();
  static_assert(local_name.find("Tu1LocalHiddenType") != std::string_view::npos);

  if (cfg_name.find("TargetConfig") == std::string_view::npos ||
      local_name.find("Tu1LocalHiddenType") == std::string_view::npos) {
    if (err_out) *err_out = "TU1 get_type_name_str_view runtime check failed";
    return false;
  }

  return true;
}

}  // namespace cudaq_canary
