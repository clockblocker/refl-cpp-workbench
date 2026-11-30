**Problem:** `reflect-cpp` has casing processors for struct fields, not enum values—forcing codebases with `snake_case`/`PascalCase` C++ enums and `kebab-case` or lowercase wire names to maintain manual `rfl::Reflector` switch tables.

```cpp
enum class CostModel { t_count, two_qubit_gate_count, gate_count };
struct Config { CostModel cost_model; };

const auto json = rfl::json::write<rfl::EnumSnakeCaseToKebabCase>(
    Config{.cost_model = CostModel::two_qubit_gate_count});
// {"cost_model":"two-qubit-gate-count"}

const auto cfg = rfl::json::read<Config, rfl::EnumSnakeCaseToKebabCase>(json).value();
```

- Provides six built-in casing aliases (`snake_case` to kebab/camel/Pascal, `camelCase` to snake, lower, upper) across read, write, bitmasks, `enum_to_string`, `string_to_enum`, and JSON Schema.
- Caches tables per enum/transform, allocates nothing for untransformed enums, and compiles transforms out-of-line (builds on `d9ae7120`).

**OSS consumers**

| Consumer | Location | Pain point solved |
| :--- | :--- | :--- |
| `NVIDIA/cuda-quantum` | [`TargetConfigYamlAdapters.h#L27-L75`](https://github.com/NVIDIA/cuda-quantum/blob/81ef20d9d4a1e0912a6dbc68637ece017e8fd324/cudaq/lib/Target/Yaml/TargetConfigYamlAdapters.h#L27-L75) | Maintains 4 manual `rfl::Reflector` switch tables for `snake_case` to `kebab-case` YAML enums. |
| `openmoq/moqx` | [`ParsedConfig.h#L291`](https://github.com/openmoq/moqx/blob/60bab7f13925acbaf578670223e660d71e891547/src/config/loader/ParsedConfig.h#L291) | Duplicates `QuicStack` as an `rfl::Literal` plus switch mapper for `snake_case` wire names. |
| `munich-data-engineering/sqlgen` | [`sqlite/to_sql.cpp#L338-L340`](https://github.com/munich-data-engineering/sqlgen/blob/265b0a174b661c5905b874f97b064aecb4cded70/src/sqlgen/sqlite/to_sql.cpp#L338-L340) | Manually uppercases `rfl::enum_to_string` across SQL backends. |
| `games-on-whales/wolf` | [`api/openapi.cpp#L92`](https://github.com/games-on-whales/wolf/blob/ac2461f68feda41fdc7a7c8e812b9ab4b80520b7/src/moonlight-server/api/openapi.cpp#L92) | Manually lowercases HTTP method enum strings after `rfl::enum_to_string`. |
