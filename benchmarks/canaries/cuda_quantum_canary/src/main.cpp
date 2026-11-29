#include <cmath>
#include <iostream>
#include <string>
#include <string_view>

#include "canary_types.hpp"
#include "catalog_parser.hpp"
#include "plugin_boundary.hpp"

namespace {

int fail(const std::string& msg) {
  std::cerr << "[FAIL] " << msg << "\n";
  return 1;
}

bool approx_eq(double a, double b, double eps = 1e-9) {
  return std::fabs(a - b) <= eps;
}

}  // namespace

int main() {
  using namespace cudaq_canary;

  // -------------------------------------------------------------------------
  // Test 1: SnakeCaseToKebabCase + NoExtraFields + DefaultVal (omitted) +
  //         Rename + TaggedUnion (SimulatorBackend) + Variant + Reflector
  // -------------------------------------------------------------------------
  {
    const std::string sim_yaml = R"(
target-name: nvidia-mgpu
target-arch: x86_64
min-runtime-version:
  major-num: 0
  minor-num: 8
  patch-num: 1
backend:
  kind: SimulatorBackend
  sim-backend-name: custatevec-fp64
extra-flags:
  - true
  - 128
  - 1.5
  - multi-gpu
)";

    const auto res = parse_kebab_target_config(sim_yaml);
    if (!res) {
      return fail("Test 1 (SimulatorBackend kebab parse) failed: " +
                  res.error().what());
    }
    const auto& cfg = res.value();
    if (cfg.target_name != "nvidia-mgpu") return fail("Test 1 target_name");
    if (cfg.architecture.value() != "x86_64") return fail("Test 1 Rename target-arch");
    if (cfg.max_shot_count.value() != 1000) return fail("Test 1 DefaultVal max_shot_count");
    if (cfg.allow_conditional_feedback.value() != false)
      return fail("Test 1 DefaultVal allow_conditional_feedback");
    if (cfg.min_runtime_version != TargetVersion(0, 8, 1))
      return fail("Test 1 Reflector min_runtime_version");
    if (cfg.platform_qpu.has_value()) return fail("Test 1 optional platform_qpu");

    const auto* sim = rfl::get_if<SimulatorBackend>(&cfg.backend.variant());
    if (!sim) return fail("Test 1 TaggedUnion did not select SimulatorBackend");
    if (sim->sim_backend_name != "custatevec-fp64")
      return fail("Test 1 sim_backend_name");
    if (sim->max_qubits.value() != 32) return fail("Test 1 nested DefaultVal max_qubits");
    if (sim->fp64_precision.value() != true)
      return fail("Test 1 nested DefaultVal fp64_precision");

    if (cfg.extra_flags.size() != 4) return fail("Test 1 Variant vector size");
    const auto* f0 = rfl::get_if<bool>(&cfg.extra_flags[0]);
    const auto* f1 = rfl::get_if<int>(&cfg.extra_flags[1]);
    const auto* f2 = rfl::get_if<double>(&cfg.extra_flags[2]);
    const auto* f3 = rfl::get_if<std::string>(&cfg.extra_flags[3]);
    if (!f0 || *f0 != true) return fail("Test 1 Variant[0] bool");
    if (!f1 || *f1 != 128) return fail("Test 1 Variant[1] int");
    if (!f2 || !approx_eq(*f2, 1.5)) return fail("Test 1 Variant[2] double");
    if (!f3 || *f3 != "multi-gpu") return fail("Test 1 Variant[3] string");

    // Round-trip across TU1 (serialize) -> TU2 (direct rfl::yaml::read)
    const std::string emitted = serialize_kebab_target_config(cfg);
    const auto rt =
        rfl::yaml::read<TargetConfig, rfl::SnakeCaseToKebabCase,
                        rfl::NoExtraFields>(emitted);
    if (!rt) {
      return fail("Test 1 round-trip parse failed: " + rt.error().what() +
                  "\nYAML:\n" + emitted);
    }
    if (rt.value().target_name != cfg.target_name ||
        rt.value().architecture.value() != cfg.architecture.value() ||
        rt.value().max_shot_count.value() != cfg.max_shot_count.value() ||
        rt.value().min_runtime_version != cfg.min_runtime_version ||
        !(rt.value().backend == cfg.backend)) {
      return fail("Test 1 round-trip value mismatch");
    }
  }

  // -------------------------------------------------------------------------
  // Test 2: Overridden DefaultVal + TaggedUnion (EmulationBackend & HardwareBackend)
  // -------------------------------------------------------------------------
  {
    const std::string emu_yaml = R"(
target-name: density-matrix-emu
target-arch: aarch64
max-shot-count: 8192
allow-conditional-feedback: true
min-runtime-version:
  major-num: 1
  minor-num: 0
  patch-num: 3
backend:
  kind: EmulationBackend
  noise-model: depolarizing
  gate-error-rate: 0.0025
extra-flags:
  - density-matrix
platform-qpu: remote-emu
)";
    const auto res = parse_kebab_target_config(emu_yaml);
    if (!res) {
      return fail("Test 2 (EmulationBackend) failed: " + res.error().what());
    }
    const auto& cfg = res.value();
    if (cfg.max_shot_count.value() != 8192 ||
        cfg.allow_conditional_feedback.value() != true ||
        !cfg.platform_qpu.has_value() || *cfg.platform_qpu != "remote-emu") {
      return fail("Test 2 overridden defaults / optional mismatch");
    }
    const auto* emu = rfl::get_if<EmulationBackend>(&cfg.backend.variant());
    if (!emu || emu->noise_model != "depolarizing" ||
        !approx_eq(emu->gate_error_rate.value(), 0.0025)) {
      return fail("Test 2 EmulationBackend fields mismatch");
    }

    const std::string emitted = serialize_kebab_target_config(cfg);
    const auto rt = parse_kebab_target_config(emitted);
    if (!rt || !(rt.value().backend == cfg.backend)) {
      return fail("Test 2 round-trip mismatch");
    }
  }

  // -------------------------------------------------------------------------
  // Test 3: NoExtraFields negative paths & invalid TaggedUnion discriminator
  // -------------------------------------------------------------------------
  {
    const std::string extra_top_yaml = R"(
target-name: bad-top
target-arch: x86_64
min-runtime-version:
  major-num: 0
  minor-num: 8
  patch-num: 0
backend:
  kind: SimulatorBackend
  sim-backend-name: statevec
extra-flags: []
rogue-extra-field: should-fail
)";
    if (parse_kebab_target_config(extra_top_yaml)) {
      return fail("Test 3a: NoExtraFields failed to reject top-level unknown key");
    }

    const std::string extra_nested_yaml = R"(
target-name: bad-nested
target-arch: x86_64
min-runtime-version:
  major-num: 0
  minor-num: 8
  patch-num: 0
backend:
  kind: SimulatorBackend
  sim-backend-name: statevec
  rogue-backend-field: 42
extra-flags: []
)";
    if (parse_kebab_target_config(extra_nested_yaml)) {
      return fail("Test 3b: NoExtraFields failed to reject nested TaggedUnion extra key");
    }

    const std::string extra_reflector_yaml = R"(
target-name: bad-reflector
target-arch: x86_64
min-runtime-version:
  major-num: 0
  minor-num: 8
  patch-num: 0
  rogue-version-key: 99
backend:
  kind: SimulatorBackend
  sim-backend-name: statevec
extra-flags: []
)";
    if (parse_kebab_target_config(extra_reflector_yaml)) {
      return fail("Test 3c: NoExtraFields failed to reject extra key in Reflector ReflType");
    }

    const std::string bad_tag_yaml = R"(
target-name: bad-tag
target-arch: x86_64
min-runtime-version:
  major-num: 0
  minor-num: 8
  patch-num: 0
backend:
  kind: NonExistentBackend
  sim-backend-name: statevec
extra-flags: []
)";
    if (parse_kebab_target_config(bad_tag_yaml)) {
      return fail("Test 3d: TaggedUnion failed to reject invalid discriminator");
    }
  }

  // -------------------------------------------------------------------------
  // Test 4: CamelCaseToSnakeCase + NoExtraFields + DefaultVal + Rename + Variant
  // -------------------------------------------------------------------------
  {
    const std::string camel_yaml = R"(
target_name: nvidia_tensornet
max_qubit_count: 64
custom_alias: cutensornet-v2
primary_option: 42
)";
    const auto res = parse_camel_manifest(camel_yaml);
    if (!res) {
      return fail("Test 4 (CamelCaseToSnakeCase) failed: " + res.error().what());
    }
    const auto& m = res.value();
    if (m.TargetName != "nvidia_tensornet" || m.MaxQubitCount != 64 ||
        m.DefaultSimulationMode.value() != "statevector" ||
        m.AliasedField.value() != "cutensornet-v2") {
      return fail("Test 4 CamelTargetManifest fields mismatch");
    }
    const auto* opt_int = rfl::get_if<int>(&m.PrimaryOption);
    if (!opt_int || *opt_int != 42) {
      return fail("Test 4 Variant primary_option int mismatch");
    }

    // Round-trip
    const std::string emitted = serialize_camel_manifest(m);
    const auto rt =
        rfl::yaml::read<CamelTargetManifest, rfl::CamelCaseToSnakeCase,
                        rfl::NoExtraFields>(emitted);
    if (!rt || rt.value().TargetName != m.TargetName ||
        rt.value().MaxQubitCount != m.MaxQubitCount ||
        rt.value().DefaultSimulationMode.value() !=
            m.DefaultSimulationMode.value() ||
        rt.value().AliasedField.value() != m.AliasedField.value()) {
      return fail("Test 4 CamelCaseToSnakeCase round-trip mismatch");
    }

    // Negative: unknown key must be rejected under CamelCaseToSnakeCase + NoExtraFields
    const std::string camel_extra_yaml = camel_yaml + "\nunknown_snake_key: 1\n";
    if (parse_camel_manifest(camel_extra_yaml)) {
      return fail("Test 4b: CamelCaseToSnakeCase + NoExtraFields failed to reject extra key");
    }
  }

  // -------------------------------------------------------------------------
  // Test 5: Multi-TU static reflection (named_tuple_t, to_view, get_type_name_str_view)
  // -------------------------------------------------------------------------
  {
    std::string tu1_err;
    if (!verify_static_reflection_tu1(&tu1_err)) {
      return fail("Test 5a (TU1 static reflection) failed: " + tu1_err);
    }

    // Cross-TU consistency of get_type_name_str_view under -fvisibility=hidden
    constexpr auto tu2_name =
        rfl::internal::cpp20::get_type_name_str_view<TargetConfig>();
    const auto tu1_name = target_config_type_name_tu1();
    if (tu1_name != tu2_name) {
      return fail("Test 5b: cross-TU get_type_name_str_view mismatch: '" +
                  std::string(tu1_name) + "' vs '" + std::string(tu2_name) + "'");
    }

    // TU2 named_tuple_t & to_view
    using ConfigNT = rfl::named_tuple_t<TargetConfig>;
    static_assert(ConfigNT::size() == 8, "TargetConfig must reflect 8 fields");

    StaticReflectionProbe p{"qft_4", 4, false};
    auto view = rfl::to_view(p);
    std::size_t count = 0;
    view.apply([&](const auto&) { ++count; });
    if (count != 3) {
      return fail("Test 5c: TU2 to_view field count mismatch");
    }
  }

  // -------------------------------------------------------------------------
  // Test 6: Shared DSO boundary under -fvisibility=hidden
  // -------------------------------------------------------------------------
  {
    std::string dso_err;
    if (run_shared_boundary_checks(&dso_err) != 0) {
      return fail("Test 6 (shared DSO hidden visibility) failed: " + dso_err);
    }
  }

  std::cout << "[PASS] cuda-quantum standalone canary: all 6 test groups passed "
               "(YAML-only, JSON=OFF, -fvisibility=hidden, multi-TU + DSO)\n";
  return 0;
}
