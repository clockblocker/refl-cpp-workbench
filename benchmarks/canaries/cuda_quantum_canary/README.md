# Standalone `cuda-quantum` Canary

Lightweight standalone canary capturing [`NVIDIA/cuda-quantum`](https://github.com/NVIDIA/cuda-quantum)'s unique `reflect-cpp` edge-case combination without requiring the full LLVM/MLIR Docker monolith build:

- **Build flags**: `-DREFLECTCPP_YAML=ON -DREFLECTCPP_JSON=OFF -DREFLECTCPP_USE_BUNDLED_DEPENDENCIES=ON -DREFLECTCPP_USE_VCPKG=OFF`
- **Visibility & linkage**: `-fvisibility=hidden -fvisibility-inlines-hidden` with `-fPIC` static `reflectcpp`, exercising both multi-TU static linkage (`cudaq_canary_catalog` + `cudaq_canary_main`) and a hidden-visibility shared DSO boundary (`libcudaq_canary_plugin.so`).
- **C++20 feature coverage**:
  - `rfl::yaml::read` / `rfl::yaml::write` with `rfl::SnakeCaseToKebabCase`
  - `rfl::yaml::read` / `rfl::yaml::write` with `rfl::CamelCaseToSnakeCase`
  - `rfl::NoExtraFields` (positive + top-level/nested/reflector unknown-key rejection)
  - `rfl::DefaultVal` (omitted default population + explicit override)
  - `rfl::Rename`
  - `rfl::TaggedUnion` (3 alternatives + invalid discriminator rejection)
  - `rfl::Variant` (`bool`, `int`, `double`, `std::string`)
  - Custom `rfl::Reflector<T>` specialization
  - `rfl::named_tuple_t`, `rfl::to_view`, and `rfl::internal::get_type_name_str_view`

## Quick Start

```bash
cmake -S benchmarks/canaries/cuda_quantum_canary -B /tmp/build-cudaq-canary \
  -G Ninja \
  -DCMAKE_CXX_COMPILER=clang++ \
  -DCMAKE_BUILD_TYPE=RelWithDebInfo \
  -DWORKBENCH_REFLECTCPP_DIR=/path/to/reflect-cpp

cmake --build /tmp/build-cudaq-canary -j1
ctest --test-dir /tmp/build-cudaq-canary --output-on-failure
```

If `yaml-cpp` is installed on the host or via vcpkg, pass `-DCMAKE_PREFIX_PATH=/path/to/yaml-cpp/prefix`. Otherwise `CMakeLists.txt` automatically fetches `yaml-cpp` `0.8.0` via `FetchContent` (or honors `-DCUDAQ_CANARY_YAML_CPP_SOURCE_DIR=/path/to/yaml-cpp`).

To explicitly probe the upstream `v0.26.1` (`433795b44`) `rfl::internal::get_type_name_str_view<T>()` dangling-temporary regression:

```bash
cmake --build /tmp/build-cudaq-canary --target cudaq_canary_probe_type_name_str_view -j1
```
