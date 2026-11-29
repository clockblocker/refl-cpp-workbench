#pragma once

#include <cstdint>
#include <optional>
#include <string>
#include <vector>

// Strictly YAML-only: never include <rfl/json.hpp> (REFLECTCPP_JSON=OFF).
#include <rfl.hpp>
#include <rfl/yaml.hpp>

namespace cudaq_canary {

// Custom non-aggregate class exercised via rfl::Reflector<TargetVersion>.
class TargetVersion {
 public:
  TargetVersion() = default;
  TargetVersion(int major, int minor, int patch)
      : major_(major), minor_(minor), patch_(patch) {}

  int major() const noexcept { return major_; }
  int minor() const noexcept { return minor_; }
  int patch() const noexcept { return patch_; }

  bool operator==(const TargetVersion& other) const noexcept = default;

 private:
  int major_ = 0;
  int minor_ = 0;
  int patch_ = 0;
};

struct SimulatorBackend {
  std::string sim_backend_name;
  rfl::DefaultVal<int> max_qubits = 32;
  rfl::DefaultVal<bool> fp64_precision = true;

  bool operator==(const SimulatorBackend& other) const noexcept {
    return sim_backend_name == other.sim_backend_name &&
           max_qubits.value() == other.max_qubits.value() &&
           fp64_precision.value() == other.fp64_precision.value();
  }
};

struct HardwareBackend {
  rfl::Rename<"qpu-endpoint", std::string> endpoint;
  rfl::DefaultVal<int> shot_limit = 4096;
  TargetVersion api_version;

  bool operator==(const HardwareBackend& other) const noexcept {
    return endpoint.value() == other.endpoint.value() &&
           shot_limit.value() == other.shot_limit.value() &&
           api_version == other.api_version;
  }
};

struct EmulationBackend {
  std::string noise_model;
  rfl::DefaultVal<double> gate_error_rate = 0.001;

  bool operator==(const EmulationBackend& other) const noexcept {
    return noise_model == other.noise_model &&
           gate_error_rate.value() == other.gate_error_rate.value();
  }
};

// TaggedUnion with explicit "kind" discriminator across three backend structs.
using BackendConfig =
    rfl::TaggedUnion<"kind", SimulatorBackend, HardwareBackend, EmulationBackend>;

// Untagged Variant covering YAML scalar alternatives.
using OptionValue = rfl::Variant<bool, int, double, std::string>;

// Primary config parsed with rfl::SnakeCaseToKebabCase + rfl::NoExtraFields.
struct TargetConfig {
  std::string target_name;
  rfl::Rename<"target-arch", std::string> architecture;
  rfl::DefaultVal<int> max_shot_count = 1000;
  rfl::DefaultVal<bool> allow_conditional_feedback = false;
  TargetVersion min_runtime_version;
  BackendConfig backend;
  std::vector<OptionValue> extra_flags;
  std::optional<std::string> platform_qpu;
};

// Manifest parsed with rfl::CamelCaseToSnakeCase + rfl::NoExtraFields.
struct CamelTargetManifest {
  std::string TargetName;
  int MaxQubitCount;
  rfl::DefaultVal<std::string> DefaultSimulationMode = std::string("statevector");
  rfl::Rename<"custom_alias", std::string> AliasedField;
  OptionValue PrimaryOption;
};

// Probe struct for rfl::named_tuple_t, rfl::to_view, and get_type_name_str_view.
struct StaticReflectionProbe {
  std::string kernel_name;
  int qubit_count;
  bool use_adjoint;
};

}  // namespace cudaq_canary

namespace rfl {
template <>
struct Reflector<cudaq_canary::TargetVersion> {
  struct ReflType {
    int major_num;
    int minor_num;
    int patch_num;
  };

  static cudaq_canary::TargetVersion to(const ReflType& v) noexcept {
    return cudaq_canary::TargetVersion(v.major_num, v.minor_num, v.patch_num);
  }

  static ReflType from(const cudaq_canary::TargetVersion& v) noexcept {
    return ReflType{v.major(), v.minor(), v.patch()};
  }
};
}  // namespace rfl
