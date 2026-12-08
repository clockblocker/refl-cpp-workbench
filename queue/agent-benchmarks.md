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
#### Real OSS & synthetic builds — Linux x86_64 verification (`aaa991b54d21` → `7270d0046db4`, 2026-12-09)

Measured on **AMD Ryzen 5 5600X 6-Core Processor (12 cores, 22 GiB RAM), Ubuntu 22.04.1 LTS (kernel 6.18.33.2-microsoft-standard-WSL2) x86_64** with `clang version 23.1.6 (https://github.com/llvm/llvm-project 5b10d2d74929eae78912771222c9855af97496f4)`, CMake `4.5.0`, Ninja `1.10.1`, `Release` (`ccache=off`) — [rollup receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7521236679).

**1. Targeted `reflect-cpp`-heavy TUs (`N=5` interleaved; `control_noop.cpp` noise floor ±1.82% wall, 0.00% `.o`):**

| Consumer | Targeted TU / Lib | Wall A → B (Δ) | Peak RSS Δ | `.o` / Archive Δ | Receipt |
| :--- | :--- | :--- | ---: | :--- | :--- |
| `synthetic` | `compile_stress_large.cpp` | 11.71 → 11.14 s (**-4.9%**) | **-7.9%** | 0.0% (1.21 → 1.21 MiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/46#issuecomment-7521221431) |
| `synthetic` | `compile_stress_wide.cpp` | 11.41 → 8.37 s (**-26.7%**) | **-33.4%** | **-76.3%** (4.23 → 1.01 MiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/46#issuecomment-7521221431) |
| `synthetic` | `citm_bench.cpp` | 3.73 → 3.53 s (**-5.3%**) | **-4.6%** | +0.5% (310 → 311 KiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/46#issuecomment-7521221431) |
| `sqlgen` | `test_operations.cpp` | 4.65 → 4.64 s (-0.1%) | **-4.1%** | **-2.5%** (6.31 → 6.15 MiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/48#issuecomment-7521228467) |
| `slang-server` | `Config.cpp` | 3.52 → 3.37 s (**-4.2%**) | **-5.3%** | +0.2% (1.83 → 1.84 MiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/50#issuecomment-7521229945) |
| `slang-server` | `SlangServer.cpp` | 32.92 → 31.10 s (**-5.5%**) | **-9.6%** | -0.5% (3.99 → 3.97 MiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/50#issuecomment-7521229945) |
| `fanuc-libs` | `serialization.cpp` | 4.99 → 4.06 s (**-18.6%**) | **-20.2%** | 0.0% (311 → 311 KiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/49#issuecomment-7521231624) |
| `moqx` | `Loader.cpp` | 20.69 → 19.68 s (**-4.9%**) | **-7.0%** | +0.3% (6.19 → 6.21 MiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/64#issuecomment-7521233468) |
| `wolf` | `unix_socket_server.cpp` | 13.80 → 12.94 s (**-6.2%**) | **-3.5%** | **-15.2%** (2.18 → 1.85 MiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/65#issuecomment-7521235080) |
| `libreflectcpp` | *(shared across consumers)* | — | — | +1.2% to +2.8% (1.58 → 1.60 MiB) | [rollup](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7521236679) |

**2. Whole-project end-to-end impact (cold clean builds, `ccache=off`):**

| Consumer | Build A → B (Δ) | Peak RSS A → B (Δ) | Total `.o` A → B (Δ) | Key Binary Δ | Tests | Receipt |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `synthetic` | 14.3 → 13.8 s (**-3.2%**) | 1,123 → 746 MiB (**-33.5%**) | 8.06 → 4.77 MiB (**-40.8%**) | `wb_compile_stress_wide` **-79.8%** | PASS (1/1) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/46#issuecomment-7521221431) |
| `reflect-cpp-self` | 95.2 → 93.2 s (**-2.0%**) | 467 → 402 MiB (**-13.8%**) | 517.9 → 507.3 MiB (**-2.0%**) | `reflect-cpp-json-tests` **-2.1%** | PASS (618/619) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/47#issuecomment-7521223097) |
| `reflect-cpp-bench-json` | 9.3 → 8.9 s (**-4.2%**) | 466 → 410 MiB (**-12.1%**) | 3.19 → 3.20 MiB (+0.5%) | `reflect_cpp_bench_json` +0.6% | PASS (1/1) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/63#issuecomment-7521224773) |
| `consumer-runtime` | 23.0 → 22.0 s (**-4.4%**) | 1,194 → 1,075 MiB (**-9.9%**) | 12.9 → 12.8 MiB (-0.6%) | `wb_consumer_runtime` +0.8% | PASS (1/1) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/66#issuecomment-7521226794) |
| `sqlgen` | 70.7 → 64.3 s (**-9.1%**) | 416 → 414 MiB (-0.5%) | 330.1 → 329.8 MiB (-0.1%) | `sqlgen-sqlite-tests` -0.2% | PASS (96/96) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/48#issuecomment-7521228467) |
| `slang-server` | 317.2 → 316.5 s (-0.2%) | 2,262 → 2,046 MiB (**-9.6%**) | 70.3 → 69.9 MiB (-0.5%) | `slang-server` +0.1% | PASS (561/561) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/50#issuecomment-7521229945) |
| `fanuc-libs` | 16.4 → 16.4 s (0.0%) | 542 → 460 MiB (**-15.1%**) | 11.0 → 11.1 MiB (+0.3%) | `rmi` +0.5% | PASS (30/30) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/49#issuecomment-7521231624) |
| `moqx` | 236.4 → 250.2 s (+5.8%) | 1,324 → 1,324 MiB (0.0%) | 83.6 → 83.6 MiB (+0.1%) | `moqx` +0.4% | TEST_FAIL (218/220) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/64#issuecomment-7521233468) |
| `wolf` | 99.1 → 95.9 s (**-3.3%**) | 1,453 → 1,410 MiB (**-3.0%**) | 48.1 → 47.8 MiB (-0.6%) | `wolftests` -1.2% | PASS (10/10) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/65#issuecomment-7521235080) |

**3. Real consumer runtime (`N=5` medians):**

| Metric | Kind | Median A → B (Δ) | Main (`N=5`) | Candidate (`N=5`) |
| :--- | :--- | :--- | :--- | :--- |
| `slang_config_schema` | slang-server · JSON schema · µs | 40.6 → 31.8 µs (**-21.6%**) | ±1.8% (40.3–41.0) | ±6.2% (31.4–33.4) |
| `moqx_json_schema` | moqx · JSON schema · µs | 424 → 337 µs (**-20.5%**) | ±2.5% (423–433) | ±2.0% (336–342) |
| `slang_config_read` | slang-server · JSON read · µs | 10.65 → 8.78 µs (**-17.6%**) | ±1.4% (10.53–10.68) | ±2.8% (8.68–8.93) |
| `fanuc_gpio_yaml` | fanuc_libs · YAML read · µs | 86.1 → 84.5 µs (-1.9%) | ±2.4% (85.3–87.3) | ±2.4% (83.9–85.9) |
| `fanuc_rmi_read` | fanuc_libs · JSON read · µs | 1.48 → 1.47 µs (-1.1%) | ±1.3% (1.47–1.49) | ±1.1% (1.46–1.48) |
| `moqx_yaml_read` | moqx · YAML read · µs | 393 → 391 µs (-0.7%) | ±0.2% (393–394) | ±1.0% (389–393) |
| `slang_lsp_read` | slang-server · JSON read · µs | 111.0 → 110.6 µs (-0.4%) | ±4.3% (108.7–113.5) | ±8.1% (108.4–117.3) |
| `slang_lsp_write` | slang-server · JSON write · µs | 68.5 → 68.9 µs (+0.6%) | ±1.8% (67.9–69.1) | ±2.4% (67.4–69.1) |
| `fanuc_rmi_write` | fanuc_libs · JSON write · µs | 1.55 → 1.56 µs (+0.8%) | ±3.7% (1.51–1.57) | ±3.1% (1.54–1.59) |
| `wolf_toml_read` | wolf · TOML read · µs | 254 → 262 µs (+2.9%) | ±1.6% (252–256) | ±1.6% (262–266) |
| `wolf_toml_write` | wolf · TOML write · µs | 75.6 → 80.8 µs (+6.9%) | ±22.9% (63.3–80.6) | ±14.0% (76.6–87.9) |

**4. JSON runtime (`N=5` medians):**

| Metric | Kind | Median A → B (Δ) | Main (`N=5`) | Candidate (`N=5`) |
| :--- | :--- | :--- | :--- | :--- |
| `citm_write` | throughput · MB/s | 1041 → 1040 MB/s (0.0%) | ±1.0% (1039–1049) | ±1.4% (1031–1045) |
| `json_write` | latency · µs | 2.37 → 2.38 µs (+0.5%) | ±3.3% (2.34–2.42) | ±3.3% (2.35–2.43) |
| `citm_read` | throughput · MB/s | 1873 → 1992 MB/s (+6.4%) | ±0.6% (1869–1879) | ±11.6% (1774–2006) |
| `json_read` | latency · µs | 2.41 → 2.41 µs (0.0%) | ±2.5% (2.41–2.47) | ±2.1% (2.37–2.43) |
| `BM_canada` | official · latency · ms | 2.75 → 2.78 ms (+0.9%) | ±2.4% (2.72–2.78) | ±0.5% (2.78–2.79) |
| `BM_licenses` | official · latency · µs | 85.6 → 84.3 µs (-1.6%) | ±1.9% (84.9–86.6) | ±2.5% (84.0–86.1) |
| `BM_person_read` | official · latency · ns | 398 → 401 ns (+0.9%) | ±1.8% (392–399) | ±1.2% (398–403) |
| `Record2 (strict)` | official · throughput · MB/s | 1079 → 1070 MB/s (-0.8%) | ±2.4% (1057–1083) | ±0.5% (1067–1073) |
| `Record2 (flex)` | official · throughput · MB/s | 1100 → 1084 MB/s (-1.4%) | ±4.4% (1052–1100) | ±1.2% (1079–1093) |
| `Record16 (strict)` | official · throughput · MB/s | 500 → 500 MB/s (-0.1%) | ±2.4% (491–503) | ±3.3% (489–506) |
| `Record16 (flex)` | official · throughput · MB/s | 503 → 495 MB/s (-1.4%) | ±2.4% (494–506) | ±3.6% (488–505) |
<!-- tracked-bench:linux-x86_64:end -->
