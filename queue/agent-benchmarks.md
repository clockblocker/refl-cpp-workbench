#### Platform Verification Matrix

Pinned A/B comparisons vs. `main` (`290bdb24b7d6`) — **0 regressions** across all verified platforms:

| Platform | Toolchains & Environment | Verified Scope & Receipts |
| :--- | :--- | :--- |
| **macOS arm64** | Apple M1 (8c / 16 GiB), macOS 27.2.1, Apple Clang 17.0.0 & GCC 16.2 (`2026-12-08`, `dc8fa1e0`, 99 PRs) | 5 consumers (incl. `reflect-cpp-self`) + synthetic suite + `queue-tests/` (`317/317` Clang 17, `271/271` GCC 16.2 `-Werror`) ([rollup #34](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7506680308), [#46](https://github.com/clockblocker/refl-cpp-workbench/issues/46)–[#50](https://github.com/clockblocker/refl-cpp-workbench/issues/50)) |
| **Linux x86_64** | Linux Clang 23.1.6 & GCC 13.4.0 Release (`2026-12-08`, `b1e5d46d`, 99 PRs) | 8 consumers (incl. `reflect-cpp-self`, `moqx`, `wolf`), compile stress, JSON / scale / Cap'n Proto runtime ([rollup #34](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7500184016), [#44](https://github.com/clockblocker/refl-cpp-workbench/issues/44)–[#50](https://github.com/clockblocker/refl-cpp-workbench/issues/50), [#62](https://github.com/clockblocker/refl-cpp-workbench/issues/62)–[#65](https://github.com/clockblocker/refl-cpp-workbench/issues/65)) |
| **Windows x64** | Windows VS 2022 MSVC 19.44 & `clang-cl` 19.1.5 (MSBuild & Ninja; `3d33e721` + MSVC fixes folded into `#266`/`#268`) | Standalone + `queue-tests/` across 9 formats, CMake subprojects, 4 OSS consumers |

<!-- tracked-bench:macos-arm64:start -->
#### Real OSS & synthetic builds — macOS arm64 verification (`aaa991b54d21` → `a9b6dc20a4ff`, 2026-12-08)

Measured on **Apple M1 (8 cores, 16 GiB RAM), macOS 27.2.1 (26B131) arm64** with `Apple clang version 17.0.0 (clang-1700.0.13.5)`, CMake `4.4.4`, Ninja `1.13.2`, `Release` (`ccache=off`) — [rollup receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7529548184).

**1. Targeted `reflect-cpp`-heavy TUs (`N=3` interleaved; `control_noop.cpp` noise floor ±7.01% wall, 0.00% `.o`):**

| Consumer | Targeted TU / Lib | Wall A → B (Δ) | Peak RSS Δ | `.o` / Archive Δ | Receipt |
| :--- | :--- | :--- | ---: | :--- | :--- |
| `synthetic` | `compile_stress_large.cpp` | 9.52 → 4.19 s (**-56.0%**) | **-36.3%** | **-56.2%** (799 → 350 KiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/46#issuecomment-7529537073) |
| `synthetic` | `compile_stress_wide.cpp` | 7.94 → 5.21 s (**-34.4%**) | **-25.3%** | **-33.8%** (3.77 → 2.50 MiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/46#issuecomment-7529537073) |
| `synthetic` | `citm_bench.cpp` | 2.98 → 2.50 s (**-16.2%**) | **-12.1%** | **-12.6%** (251 → 219 KiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/46#issuecomment-7529537073) |
| `sqlgen` | `test_operations.cpp` | 3.43 → 3.32 s (**-3.2%**) | **-3.7%** | **-2.0%** (6.37 → 6.24 MiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/48#issuecomment-7529542231) |
| `slang-server` | `Config.cpp` | 2.87 → 2.64 s (**-7.8%**) | **-6.6%** | -0.4% (1.28 → 1.28 MiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/50#issuecomment-7529544228) |
| `slang-server` | `SlangServer.cpp` | 24.04 → 22.03 s (**-8.3%**) | **-11.6%** | **-2.2%** (3.09 → 3.02 MiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/50#issuecomment-7529544228) |
| `fanuc-libs` | `serialization.cpp` | 3.37 → 2.68 s (**-20.5%**) | **-22.4%** | -0.1% (360 → 360 KiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/49#issuecomment-7529546198) |
| `libreflectcpp` | *(shared across consumers)* | — | — | **-43.2% to -44.9%** (1.16 → 0.64 MiB) | [rollup](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7529548184) |

**2. Whole-project end-to-end impact (cold clean builds, `ccache=off`):**

| Consumer | Build A → B (Δ) | Peak RSS A → B (Δ) | Total `.o` A → B (Δ) | Key Binary Δ | Tests | Receipt |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `synthetic` | 14.4 → 8.6 s (**-40.2%**) | 1,060 → 771 MiB (**-27.2%**) | 6.37 → 4.09 MiB (**-35.8%**) | `wb_compile_stress_wide` **-50.2%** | PASS (1/1) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/46#issuecomment-7529537073) |
| `reflect-cpp-self` | 180.6 → 127.0 s (**-29.7%**) | 782 → 519 MiB (**-33.7%**) | 593.4 → 501.2 MiB (**-15.5%**) | `reflect-cpp-json-tests` **-13.1%** | PASS (618/618) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/47#issuecomment-7529538718) |
| `consumer-runtime` | 20.3 → 17.8 s (**-12.5%**) | 1,250 → 1,146 MiB (**-8.3%**) | 4.72 → 4.24 MiB (**-10.2%**) | `wb_consumer_runtime` **-7.5%** | PASS (1/1) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/66#issuecomment-7529540583) |
| `sqlgen` | 95.7 → 90.8 s (**-5.1%**) | 614 → 597 MiB (**-2.9%**) | 340.1 → 337.6 MiB (-0.7%) | `sqlgen-sqlite-tests` **-4.7%** | PASS (96/96) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/48#issuecomment-7529542231) |
| `slang-server` | 295.7 → 312.1 s (+5.5%) | 2,222 → 1,967 MiB (**-11.5%**) | 46.0 → 45.1 MiB (-2.0%) | `slang-server` **-2.3%** | PASS (561/561) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/50#issuecomment-7529544228) |
| `fanuc-libs` | 26.6 → 24.3 s (**-8.5%**) | 1,206 → 1,201 MiB (-0.4%) | 7.19 → 6.64 MiB (**-7.7%**) | `rmi` **-18.9%** | PASS (30/30) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/49#issuecomment-7529546198) |

**3. Real consumer runtime (`N=3` medians):**

| Metric | Kind | Median A → B (Δ) | Main (`N=3`) | Candidate (`N=3`) |
| :--- | :--- | :--- | :--- | :--- |
| `slang_config_schema` | slang-server · JSON schema · µs | 31.9 → 8.3 µs (**-73.8%**) | ±2.4% (31.7–32.5) | ±1.5% (8.2–8.4) |
| `slang_config_read` | slang-server · JSON read · µs | 8.56 → 7.05 µs (**-17.7%**) | ±0.1% (8.56–8.57) | ±8.1% (7.04–7.61) |
| `fanuc_gpio_yaml` | fanuc_libs · YAML read · µs | 527.6 → 520.1 µs (-1.4%) | ±32.0% (521.0–689.7) | ±0.7% (519.3–522.8) |
| `fanuc_rmi_read` | fanuc_libs · JSON read · µs | 1.28 → 1.27 µs (-0.7%) | ±0.2% (1.28–1.28) | ±1.6% (1.25–1.27) |
| `fanuc_rmi_write` | fanuc_libs · JSON write · µs | 2.16 → 2.18 µs (+0.6%) | ±1.0% (2.16–2.18) | ±1.1% (2.18–2.20) |
| `slang_lsp_read` | slang-server · JSON read · µs | 75.8 → 76.5 µs (+0.9%) | ±0.2% (75.7–75.8) | ±2.0% (76.0–77.6) |
| `slang_lsp_write` | slang-server · JSON write · µs | 76.2 → 78.3 µs (+2.7%) | ±1.4% (75.6–76.6) | ±16.6% (78.2–91.2) |

**4. JSON runtime (`N=3` medians):**

| Metric | Kind | Median A → B (Δ) | Main (`N=3`) | Candidate (`N=3`) |
| :--- | :--- | :--- | :--- | :--- |
| `citm_write` | throughput · MB/s | 738 → 731 MB/s (-1.1%) | ±1.2% (731–740) | ±4.9% (698–734) |
| `json_write` | latency · µs | 3.00 → 2.95 µs (-1.5%) | ±10.1% (2.94–3.24) | ±1.8% (2.94–3.00) |
| `citm_read` | throughput · MB/s | 2114 → 2103 MB/s (-0.5%) | ±1.8% (2084–2122) | ±1.0% (2092–2113) |
| `json_read` | latency · µs | 2.09 → 2.22 µs (+6.3%) | ±1.0% (2.07–2.09) | ±1.8% (2.20–2.24) |

*Skipped on macOS arm64:* `reflect-cpp-bench-json` (reflect-cpp-bench-json requires newer RapidJSON via vcpkg (Homebrew rapidjson 1.1.0 is incompatible and vcpkg is not installed)), `moqx` (moqx prebuilt moxygen tarball is Linux-only (unavailable on macOS arm64)).
<!-- tracked-bench:macos-arm64:end -->

#### Real OSS consumer builds — Linux x86_64 (`Clang 23.1.6 Release`, pre-prune `3d33e721` snapshot, [refl-cpp-workbench#34](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7349710165))

*Measured on the 62-commit `3d33e721` queue snapshot (prior to parking `#249`/`#255`/`#259` and adding `#261`/`#263`–`#268`).*

**1. Targeted `reflect-cpp`-heavy TUs (`N=3` interleaved; control TUs within `±1.35%` wall, `0.00%` `.o`):**

| Project | Targeted TU / Lib | Wall A → B (Δ) | Peak RSS Δ | `.o` / Archive Δ |
| :--- | :--- | :--- | ---: | :--- |
| `openmoq/moqx` | `Loader.cpp` *(184 rfl wrappers; 1 of 203 TUs)* | 19.39 → 14.79 s (**-23.7%**) | **-18.3%** | **-21.0%** (6,337 → 5,004 KiB; syms **-12.8%**) |
| `slang-server` | `Config.cpp` *(29 rfl wrappers)* | 3.43 → 2.63 s (**-23.3%**) | **-14.5%** | **-58.0%** (1,876 → 788 KiB; syms **-10.8%**) |
| `slang-server` | `SlangServer.cpp` | 32.53 → 29.54 s (**-9.2%**) | **-13.0%** | +4.6% (4,086 → 4,275 KiB) |
| `cuda-quantum` | `TargetConfigSchema.cpp` *(YAML)* | 8.16 → 6.17 s (**-24.3%**) | **-20.4%** | **-29.1%** (1,680 → 1,190 KiB; syms **-17.6%**) |
| `wolf` | `unix_socket_server.cpp` | 13.53 → 12.71 s (**-6.1%**) | **-3.1%** | **-23.5%** (2,233 → 1,708 KiB; syms **-11.0%**) |
| `fanuc-libs` | `serialization.cpp` | 4.99 → 3.65 s (**-26.9%**) | **-24.1%** | -0.9% (311 → 308 KiB) |
| `libreflectcpp.a` | *(all JSON/YAML/TOML consumers)* | — | — | **-14.0% to -17.5%** (1.57 → 1.30 MB JSON) |

**2. Whole-project end-to-end impact (cold clean builds, `ccache=off`):**

| Project | Build Wall A → B (Δ) | Peak RSS A → B (Δ) | Total `.o` A → B (Δ) | Key Binary / Archive Δ | Tests |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `sqlgen` | 58.6 → 44.8 s (**-23.6%**) | 416 → 382 MiB (**-8.0%**) | 330.1 → 262.1 MiB (**-20.6%**) | `sqlgen-sqlite-tests` **-14.4%**; `libsqlgen.a` **-5.1%** | 96/96 PASS |
| `cuda-quantum` (`Target`) | 12.2 → 10.5 s (**-14.2%**) | 588 → 468 MiB (**-20.4%**) | 4.11 → 3.64 MiB (**-11.4%**; YAML **-23.8%**) | `libCUDAQTargetCatalog.a` **-16.8%** | PASS |
| `slang-server` | 300.3 → 293.1 s (**-2.4%**) | 2,262 → 1,971 MiB (**-12.8%**) | 70.3 → 68.3 MiB (**-2.8%**) | `slang-server` **-4.8%**; `server_unittests` **-3.4%** | 561/561 PASS |
| `openmoq/moqx` *(203 TUs)* | 234.3 → 235.6 s (+0.6%) | 1,324 → 1,324 MiB (0.0%) | 83.6 → 82.0 MiB (-1.9%) | `moqx` **-2.5%**; `moqx_config_test` **-8.0%** | 218/220\* |
| `wolf` | 95.2 → 91.0 s (**-4.3%**) | 1,452 → 1,401 MiB (**-3.5%**) | 48.1 → 47.1 MiB (**-2.2%**) | `wolftests` **-5.1%**; `wolf_runner` **-2.9%** | 10/10 PASS |
| `fanuc-libs` | 16.8 → 16.8 s (+0.3%) | 542 → 451 MiB (**-16.8%**) | 11.0 → 10.9 MiB (-1.1%) | `rmi` **-5.1%**; `gpio_config` +17.8% | 30/30 PASS |
| `reflect-cpp-self` | 93.4 → 89.6 s (**-4.0%**) | 467 → 365 MiB (**-21.8%**) | 509.4 → 476.0 MiB (**-6.6%**) | `reflect-cpp-json-tests` **-7.8%**; `libreflectcpp.a` **-15.9%** | 608/609† |

*\*`moqx` (`218/220`) reflects 2 intentional upstream bugfix diffs: negative-to-unsigned YAML rejection and `TaggedUnion` `oneOf` / flattened `anyOf` JSON Schema. †`reflect-cpp-self` skips 1 locale test on both `A` and `B` and adds 1 regression test.*

#### Compile stress & header bloat (`3d33e721`, Linux x86_64)

`N=3` interleaved single-TU compiles (`control_noop.cpp` drift `-0.97%` Clang / `+0.48%` GCC):

| Benchmark | Compiler / Mode | Wall A → B (Δ) | Peak RSS A → B (Δ) | `.o` / Code Size A → B (Δ) |
| :--- | :--- | :--- | :--- | :--- |
| [`compile_stress_wide.cpp`](https://github.com/clockblocker/refl-cpp-workbench/blob/main/benchmarks/src/compile_stress_wide.cpp) (32–128f) | Clang 23.1.6 Release | 11.75 → 6.65 s (**-43.4%**) | 1,123 → 621 MiB (**-44.8%**) | 4.44 → 1.12 MB (**-74.8%** `.o`, **-77.6%** bin) |
| [`compile_stress_wide.cpp`](https://github.com/clockblocker/refl-cpp-workbench/blob/main/benchmarks/src/compile_stress_wide.cpp) (32–128f) | GCC 13.4.0 Release | 39.93 → 10.25 s (**-74.3%**) | 3,353 → 684 MiB (**-79.6%**) | 1.42 → 0.93 MB (**-34.1%** `.o`) |
| 64-field wrapped config ([refl-cpp-workbench#45](https://github.com/clockblocker/refl-cpp-workbench/issues/45)) | Clang 23.1.6 `-O2` | 82.93 → 64.04 s (**-22.8%**) | 592 → 518 MiB (**-12.5%**) | 2.36 → 1.32 MB (**-44.0%** `.o`, **-51.1%** `.text`) |
| 64-field wrapped config ([refl-cpp-workbench#45](https://github.com/clockblocker/refl-cpp-workbench/issues/45)) | Clang 23.1.6 `-O0 -g` | 32.94 → 21.02 s (**-36.2%**) | 888 → 790 MiB (**-11.0%**) | 112.6 → 102.0 MB (**-9.3%** `.o`, -10.5 MB) |
| 64-field wrapped config ([refl-cpp-workbench#45](https://github.com/clockblocker/refl-cpp-workbench/issues/45)) | GCC 13.4.0 `-O2` | 16.39 → 12.74 s (**-22.3%**) | 688 → 562 MiB (**-18.3%**) | 1.93 → 1.15 MB (**-40.2%** `.o`, **-52.4%** `.text`) |

- **Thin headers (`clang++ -E`):** **-13.8k to -19.0k** fewer preprocessed lines (**-18.6% to -23.1%**) across `Result.hpp`, `comparisons.hpp`, `AnyOf.hpp`, `OneOf.hpp`, and `Size.hpp`.

#### Runtime & algorithmic speedups

*Note on JSON struct runtime: on the lean 65-PR queue (`d0f7d3d0`, macOS arm64 above), JSON struct throughput/latency is at parity (`±1.7%`, 0 regressions); the compiled hybrid JSON VM (`citm_write +62.4%`, `json_write -26.4%`, `citm_read +10.2%`, `json_read -3.3%`) is parked as standalone RFC [`clockblocker/reflect-cpp#269`](https://github.com/clockblocker/reflect-cpp/pull/269).*

**Format & container runtime (`-O3`, `N=3`–`N=5`, Linux x86_64):**

| Workload | Clang 23 | GCC 13 | Receipt |
| :--- | :--- | :--- | :--- |
| Cap'n Proto packed writes (6 workloads) | **1.40x–1.84x** | **1.35x–1.82x** | [refl-cpp-workbench#44](https://github.com/clockblocker/refl-cpp-workbench/issues/44) |
| Cap'n Proto `write_unpacked` (vs. packed) | **1.59x–2.13x** | **1.53x–2.01x** | [refl-cpp-workbench#44](https://github.com/clockblocker/refl-cpp-workbench/issues/44) |
| Cap'n Proto typed `List<T>` (`100k` / `SensorStream`) | **19.0x–34.5x** / **1.30x–1.31x** | **1.30x–1.31x** e2e | [refl-cpp-workbench#44](https://github.com/clockblocker/refl-cpp-workbench/issues/44) |
| Ordered `MapReader` (10k JSON / Cap'n Proto) | **3.41x** / **1.14x** | **2.29x** / **1.11x** | [refl-cpp-workbench#44](https://github.com/clockblocker/refl-cpp-workbench/issues/44) |
| JSON (`Record2` / `Record16` / `citm_read`, *pre-prune `3d33e721`*) | `citm_read` **+2.4%**, `BM_canada` **-7.0%** lat. | **+26.3%** / **+22.8%** / **+9.5%** | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7349710165) |

**Algorithmic scale (`Clang 23 -O3`, [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7349710165)):**

| Operation | Scale | Speedup |
| :--- | :--- | ---: |
| `json::write` / `read` (`rfl::Generic`) | depth 100 | **66.9x** / **6.0x** |
| `strings::replace_all` / `split` | large input | **21.7x–22.5x** |
| FlexBuffers / CBOR / UBJSON lookup | 256 keys | **10.4x–22.5x** |
| `TaggedUnion::operator==` / `read` | 64 alternatives | **16.9x** / **2.5x** |
| `TupleReader` / `json::to_schema` / `bson::write` | 64f / 128f / 10k nested | **8.0x** / **6.3x** / **1.6x** |

<!-- tracked-bench:linux-x86_64:start -->
#### Real OSS & synthetic builds — Linux x86_64 verification (`aaa991b54d21` → `c73e8a580b55`, 2026-12-09)

Measured on **AMD Ryzen 5 5600X 6-Core Processor (12 cores, 22 GiB RAM), Ubuntu 22.04.1 LTS (kernel 6.18.33.2-microsoft-standard-WSL2) x86_64** with `clang version 23.1.6 (https://github.com/llvm/llvm-project 5b10d2d74929eae78912771222c9855af97496f4)`, CMake `4.5.0`, Ninja `1.10.1`, `Release` (`ccache=off`) — [rollup receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7549557170).

**1. Targeted `reflect-cpp`-heavy TUs (`N=3` interleaved; `control_noop.cpp` noise floor ±3.39% wall, 0.00% `.o`):**

| Consumer | Targeted TU / Lib | Wall A → B (Δ) | Peak RSS Δ | `.o` / Archive Δ | Receipt |
| :--- | :--- | :--- | ---: | :--- | :--- |
| `synthetic` | `compile_stress_large.cpp` | 11.72 → 5.35 s (**-54.3%**) | **-18.4%** | **-57.2%** (1.21 → 0.52 MiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/46#issuecomment-7549544751) |
| `synthetic` | `compile_stress_wide.cpp` | 11.41 → 6.93 s (**-39.2%**) | **-34.2%** | **-82.0%** (4.23 → 0.76 MiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/46#issuecomment-7549544751) |
| `synthetic` | `citm_bench.cpp` | 3.74 → 3.05 s (**-18.5%**) | **-7.0%** | **-23.4%** (310 → 237 KiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/46#issuecomment-7549544751) |
| `sqlgen` | `test_operations.cpp` | 4.06 → 3.92 s (**-3.4%**) | **-4.6%** | **-3.5%** (6.31 → 6.08 MiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/48#issuecomment-7549550077) |
| `slang-server` | `Config.cpp` | 3.48 → 3.25 s (**-6.8%**) | **-6.5%** | -1.5% (1.83 → 1.80 MiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/50#issuecomment-7549551539) |
| `slang-server` | `SlangServer.cpp` | 32.38 → 29.89 s (**-7.7%**) | **-9.7%** | **-4.7%** (3.99 → 3.80 MiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/50#issuecomment-7549551539) |
| `fanuc-libs` | `serialization.cpp` | 4.87 → 3.89 s (**-20.1%**) | **-21.1%** | -0.5% (311 → 309 KiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/49#issuecomment-7549552841) |
| `moqx` | `Loader.cpp` | 19.62 → 17.88 s (**-8.9%**) | **-8.1%** | -1.4% (6.19 → 6.10 MiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/64#issuecomment-7549554251) |
| `wolf` | `unix_socket_server.cpp` | 13.91 → 12.99 s (**-6.6%**) | **-4.0%** | **-15.5%** (2.18 → 1.84 MiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/65#issuecomment-7549555686) |
| `libreflectcpp` | *(shared across consumers)* | — | — | **-44.9% to -49.0%** (1.50 → 0.76 MiB) | [rollup](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7549557170) |

**2. Whole-project end-to-end impact (cold clean builds, `ccache=off`):**

| Consumer | Build A → B (Δ) | Peak RSS A → B (Δ) | Total `.o` A → B (Δ) | Key Binary Δ | Tests | Receipt |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `synthetic` | 14.5 → 8.7 s (**-40.0%**) | 1,122 → 739 MiB (**-34.1%**) | 8.06 → 2.98 MiB (**-63.1%**) | `wb_compile_stress_wide` **-83.3%** | PASS (1/1) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/46#issuecomment-7549544751) |
| `reflect-cpp-self` | 92.3 → 73.3 s (**-20.5%**) | 467 → 353 MiB (**-24.4%**) | 517.9 → 425.0 MiB (**-17.9%**) | `reflect-cpp-json-tests` **-20.7%** | PASS (618/619) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/47#issuecomment-7549546063) |
| `reflect-cpp-bench-json` | 9.5 → 6.0 s (**-36.5%**) | 466 → 403 MiB (**-13.4%**) | 3.19 → 2.34 MiB (**-26.7%**) | `reflect_cpp_bench_json` **-18.5%** | PASS (1/1) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/63#issuecomment-7549547446) |
| `consumer-runtime` | 23.3 → 20.3 s (**-12.7%**) | 1,194 → 1,074 MiB (**-10.0%**) | 12.9 → 11.7 MiB (**-9.0%**) | `wb_consumer_runtime` **-9.0%** | PASS (1/1) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/66#issuecomment-7549548816) |
| `sqlgen` | 56.7 → 56.1 s (-1.0%) | 416 → 407 MiB (**-2.1%**) | 330.1 → 327.9 MiB (-0.7%) | `sqlgen-sqlite-tests` -0.9% | PASS (96/96) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/48#issuecomment-7549550077) |
| `slang-server` | 301.3 → 289.4 s (**-3.9%**) | 2,262 → 2,042 MiB (**-9.7%**) | 70.3 → 68.6 MiB (**-2.4%**) | `slang-server` **-3.5%** | PASS (561/561) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/50#issuecomment-7549551539) |
| `fanuc-libs` | 16.4 → 15.7 s (**-4.3%**) | 542 → 454 MiB (**-16.3%**) | 11.0 → 10.0 MiB (**-9.1%**) | `rmi` **-29.0%** | PASS (30/30) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/49#issuecomment-7549552841) |
| `moqx` | 226.9 → 229.6 s (+1.2%) | 1,324 → 1,324 MiB (0.0%) | 83.6 → 82.8 MiB (-0.9%) | `moqx` -1.6% | TEST_FAIL (218/220) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/64#issuecomment-7549554251) |
| `wolf` | 93.1 → 89.3 s (**-4.0%**) | 1,453 → 1,402 MiB (**-3.5%**) | 48.1 → 46.8 MiB (**-2.8%**) | `wolftests` **-6.5%** | PASS (10/10) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/65#issuecomment-7549555686) |

**3. Real consumer runtime (`N=3` medians):**

| Metric | Kind | Median A → B (Δ) | Main (`N=3`) | Candidate (`N=3`) |
| :--- | :--- | :--- | :--- | :--- |
| `slang_config_schema` | slang-server · JSON schema · µs | 42.6 → 11.1 µs (**-74.0%**) | ±5.4% (40.7–43.0) | ±0.6% (11.0–11.1) |
| `moqx_json_schema` | moqx · JSON schema · µs | 436 → 133 µs (**-69.5%**) | ±1.4% (436–442) | ±1.2% (133–134) |
| `slang_lsp_read` | slang-server · JSON read · µs | 111.8 → 81.5 µs (**-27.1%**) | ±1.9% (111.6–113.7) | ±0.6% (81.5–82.0) |
| `slang_config_read` | slang-server · JSON read · µs | 10.56 → 9.08 µs (**-14.0%**) | ±3.9% (10.54–10.95) | ±2.4% (8.89–9.11) |
| `fanuc_gpio_yaml` | fanuc_libs · YAML read · µs | 88.0 → 85.6 µs (-2.7%) | ±1.3% (87.8–89.0) | ±0.4% (85.5–85.9) |
| `moqx_yaml_read` | moqx · YAML read · µs | 402 → 392 µs (-2.4%) | ±3.1% (398–411) | ±2.6% (390–401) |
| `slang_lsp_write` | slang-server · JSON write · µs | 69.8 → 68.8 µs (-1.4%) | ±3.6% (67.4–69.9) | ±6.4% (67.1–71.5) |
| `fanuc_rmi_write` | fanuc_libs · JSON write · µs | 1.56 → 1.56 µs (-0.4%) | ±4.0% (1.51–1.57) | ±1.7% (1.54–1.57) |
| `wolf_toml_read` | wolf · TOML read · µs | 257 → 257 µs (-0.4%) | ±2.3% (256–262) | ±2.3% (251–257) |
| `fanuc_rmi_read` | fanuc_libs · JSON read · µs | 1.46 → 1.50 µs (+2.5%) | ±3.7% (1.46–1.51) | ±3.7% (1.45–1.51) |
| `wolf_toml_write` | wolf · TOML write · µs | 76.3 → 82.8 µs (+8.6%) | ±5.9% (73.5–78.0) | ±1.3% (82.8–83.9) |

**4. JSON runtime (`N=3` medians):**

| Metric | Kind | Median A → B (Δ) | Main (`N=3`) | Candidate (`N=3`) |
| :--- | :--- | :--- | :--- | :--- |
| `citm_write` | throughput · MB/s | 1035 → 1051 MB/s (+1.6%) | ±4.1% (1009–1052) | ±3.5% (1016–1052) |
| `json_write` | latency · µs | 2.40 → 2.39 µs (-0.4%) | ±1.4% (2.37–2.40) | ±0.5% (2.38–2.40) |
| `citm_read` | throughput · MB/s | 1884 → 2001 MB/s (+6.2%) | ±1.4% (1860–1887) | ±1.4% (1972–2001) |
| `json_read` | latency · µs | 2.46 → 2.40 µs (-2.5%) | ±17.2% (2.38–2.81) | ±13.4% (2.39–2.71) |
| `BM_canada` | official · latency · ms | 2.75 → 2.58 ms (**-6.3%**) | ±0.6% (2.75–2.76) | ±1.3% (2.56–2.60) |
| `BM_licenses` | official · latency · µs | 86.3 → 83.8 µs (-2.9%) | ±1.9% (85.6–87.3) | ±1.0% (83.4–84.2) |
| `BM_person_read` | official · latency · ns | 397 → 388 ns (-2.4%) | ±1.9% (393–401) | ±0.2% (387–388) |
| `Record2 (strict)` | official · throughput · MB/s | 1077 → 1080 MB/s (+0.3%) | ±1.0% (1067–1078) | ±1.4% (1066–1081) |
| `Record2 (flex)` | official · throughput · MB/s | 1093 → 1087 MB/s (-0.5%) | ±0.4% (1093–1097) | ±0.2% (1086–1088) |
| `Record16 (strict)` | official · throughput · MB/s | 492 → 496 MB/s (+0.7%) | ±0.5% (492–494) | ±4.4% (475–497) |
| `Record16 (flex)` | official · throughput · MB/s | 498 → 501 MB/s (+0.6%) | ±0.5% (496–498) | ±1.5% (501–508) |
<!-- tracked-bench:linux-x86_64:end -->
