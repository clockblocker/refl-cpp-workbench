**Problem:** Whole-enum casing processors (`4df5fa4a`) cannot express non-identifier wire strings (`"c++20"`, `"nvq++"`, `"*"`), C++ keyword clashes, or out-of-range enumerators, forcing manual `rfl::Reflector` switch tables.

```cpp
enum class OptLevel { no_opt, cxx_standard };

template <>
struct rfl::EnumNames<OptLevel> {
  static constexpr auto transform = rfl::EnumNameTransform::snake_to_kebab;
  static constexpr std::array<rfl::EnumOverride<OptLevel>, 1> overrides = {{
      {OptLevel::cxx_standard, "c++20"},
  }};
};
// no_opt -> "no-opt", cxx_standard -> "c++20" across JSON, YAML, XML, CLI, and JSON Schema
auto names = rfl::get_enum_wire_names<OptLevel>();
```

- Supports static `overrides` (array or span) and per-enum transforms (built-in or callable), with overrides winning over call-site processors (`4df5fa4a`); zero overhead when unused, and throwing transforms return `rfl::Error`.
- **Open design question:** Should the trait live at `rfl::EnumNames<E>` (like `rfl::Reflector<T>`) or `rfl::config::enum_names<E>` (like `rfl::config::enum_range<E>`)?

**OSS consumers**

| Consumer | Location | Pain point solved |
| :--- | :--- | :--- |
| `NVIDIA/cuda-quantum` | [`QuakeReferenceSemanticsProfileYaml.h#L16-L32`](https://github.com/NVIDIA/cuda-quantum/blob/81ef20d9d4a1e0912a6dbc68637ece017e8fd324/cudaq/lib/Target/Yaml/v2/QuakeReferenceSemanticsProfileYaml.h#L16-L32) | Hand-writes `rfl::Reflector` tables for non-identifier wire names like `"c++20"` and `"nvq++"`. |
| `openmoq/moqx` | [`Action.h#L24-L102`](https://github.com/openmoq/moqx/blob/60bab7f13925acbaf578670223e660d71e891547/src/auth/Action.h#L24-L102) | Maintains manual enum-to-string switch tables for custom domain verbs and `"*"`. |
