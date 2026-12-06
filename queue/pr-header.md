# Upstream PR Queue (`upstream-queue`)

Single-branch queue of **self-contained, reviewable PRs** for [`munich-data-engineering/reflect-cpp`](https://github.com/munich-data-engineering/reflect-cpp), drip-fed **1–2 PRs at a time** onto `upstream/main` in easiest-first, dependency-safe order. The queue shrinks as PRs merge upstream and grows as standalone fixes are added.

Speculative proposals stay on [`discuss/ssot`](https://github.com/clockblocker/reflect-cpp/tree/discuss/ssot) (stacked on `upstream-queue`); standalone bugfixes found there drop into this queue. Landable CMake onboarding PRs live here; dev-only `vcpkg` submodule removal stays parked on `discuss/ssot`.

> **Draft PR — do not merge wholesale.** Cherry-pick commits bottom-up onto `upstream/main`.
>
> **Production-focused diff:** The 65 standalone queue test files (~14.5k LoC across 12 formats) live in [`refl-cpp-workbench/queue-tests/`](https://github.com/clockblocker/refl-cpp-workbench/tree/main/queue-tests) so `upstream-queue` stays focused on production library code (plus minimal upstream-CI-compatibility edits to existing tests). When an upstream maintainer asks for tests on any PR, pull the corresponding file(s) from `queue-tests/`.
>
> **Code-generated — do not edit this PR description or its generated comments via GitHub UI or `gh`.** Edit [`queue/`](https://github.com/clockblocker/refl-cpp-workbench/tree/main/queue) in [`refl-cpp-workbench`](https://github.com/clockblocker/refl-cpp-workbench) and run `refl-wb queue sync` (or `python3 wb.py queue sync`).
>
> <!-- jump-links -->

---

## Highlights

### Compile-time, binary size & runtime

Pinned comparison of the full 62-commit queue (`290bdb24b7d6` → `3d33e7218cca`: 61 queued + 1 merged) vs. `main` — **0 regressions** across all verified platforms:

| Platform | Toolchains & Environment | Verified Scope & Receipts |
| :--- | :--- | :--- |
| **Linux x86_64** | Linux Clang 23.1.6 & GCC 13.4.0 Release (`ccache=off`, quiet host) | 6 OSS consumers + `reflect-cpp-self`, compile stress, JSON / scale / Cap'n Proto runtime ([refl-cpp-workbench#34](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7349710165), [#44](https://github.com/clockblocker/refl-cpp-workbench/issues/44), [#45](https://github.com/clockblocker/refl-cpp-workbench/issues/45)) |
| **macOS arm64** | Apple M1 (8c / 16 GiB), macOS 27.2.1, Apple Clang 17.0.0 & GCC 16.2 (`2026-12-06`, `c36b498d`) | 5 consumers (incl. `reflect-cpp-self`) + synthetic suite, cold clean + surgical TUs ([rollup #34](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7459218357), [#46](https://github.com/clockblocker/refl-cpp-workbench/issues/46)–[#50](https://github.com/clockblocker/refl-cpp-workbench/issues/50)) |
| **Windows x64** | Windows VS 2022 MSVC 19.44 & `clang-cl` 19.1.5 (MSBuild & Ninja) | Standalone + `queue-tests/` across 9 formats, CMake subprojects, 4 OSS consumers |

#### Real OSS consumer builds — Linux x86_64 (`Clang 23.1.6 Release`, [refl-cpp-workbench#34](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7349710165))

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

*End-to-end impact of those reductions across each full repository build (including all non-`reflect-cpp` TUs):*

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

<!-- tracked-bench:macos-arm64:start -->
#### Real OSS & synthetic builds — macOS arm64 verification (`290bdb24b7d6` → `c36b498dd8c7`, 2026-12-06)

Measured on **Apple M1 (8 cores, 16 GiB RAM), macOS 27.2.1 (26B131) arm64** with `Apple clang version 17.0.0 (clang-1700.0.13.5)`, CMake `4.4.4`, Ninja `1.13.2`, `Release` (`ccache=off`) — [rollup receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7459218357).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-macos-arm64-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-macos-arm64-light.svg">
  <img alt="Tracked A/B benchmark summary (macOS arm64: main 290bdb24 vs upstream-queue c36b498d)" src="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-macos-arm64-dark.svg" width="728">
</picture>

**1. Targeted `reflect-cpp`-heavy TUs (non-interleaved vs reused baseline; `control_noop.cpp` noise floor ±2.62% wall, 0.00% `.o`):**

| Consumer | Targeted TU / Lib | Wall A → B (Δ) | Peak RSS Δ | `.o` / Archive Δ | Receipt |
| :--- | :--- | :--- | ---: | :--- | :--- |
| `synthetic` | `compile_stress_large.cpp` | 8.63 → 3.30 s (**-61.8%**) | **-39.5%** | **-41.6%** (799 → 467 KiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/46#issuecomment-7459215489) |
| `synthetic` | `compile_stress_wide.cpp` | 8.01 → 2.35 s (**-70.7%**) | **-63.1%** | **-96.9%** (3.77 → 0.12 MiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/46#issuecomment-7459215489) |
| `synthetic` | `citm_bench.cpp` | 3.01 → 1.21 s (**-59.6%**) | **-34.9%** | **-76.2%** (251 → 60 KiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/46#issuecomment-7459215489) |
| `sqlgen` | `test_operations.cpp` | 3.44 → 2.66 s (**-22.6%**) | **-18.9%** | **-17.3%** (6.37 → 5.26 MiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/48#issuecomment-7459216641) |
| `fanuc-libs` | `serialization.cpp` | 3.30 → 1.81 s (**-45.1%**) | **-43.5%** | **-31.4%** (360 → 247 KiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/49#issuecomment-7459217293) |
| `slang-server` | `Config.cpp` | 2.81 → 2.12 s (**-24.4%**) | **-15.1%** | **-69.8%** (1.28 → 0.39 MiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/50#issuecomment-7459217853) |
| `slang-server` | `SlangServer.cpp` | 23.96 → 21.49 s (**-10.3%**) | **-15.8%** | **-15.8%** (3.09 → 2.60 MiB) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/50#issuecomment-7459217853) |
| `libreflectcpp` | *(shared across consumers)* | — | — | **-19.6% to -21.1%** (1.16 → 0.91 MiB) | [rollup](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7459218357) |

**2. Whole-project end-to-end impact (cold clean builds, `ccache=off`):**

| Consumer | Build A → B (Δ) | Peak RSS A → B (Δ) | Total `.o` A → B (Δ) | Key Binary Δ | Tests | Receipt |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `synthetic` | 12.6 → 6.4 s (**-49.5%**) | 1,006 → 403 MiB (**-60.0%**) | 6.37 → 1.76 MiB (**-72.4%**) | `wb_compile_stress_wide` **-97.5%** | PASS (1/1) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/46#issuecomment-7459215489) |
| `reflect-cpp-self` | 162.9 → 68.5 s (**-58.0%**) | 810 → 315 MiB (**-61.1%**) | 584.6 → 25.3 MiB (**-95.7%**) | `reflect-cpp-json-tests` **-17.3%** | PASS (608/608) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/47#issuecomment-7459216064) |
| `sqlgen` | 78.0 → 69.2 s (**-11.2%**) | 610 → 502 MiB (**-17.6%**) | 340.1 → 278.6 MiB (**-18.1%**) | `sqlgen-sqlite-tests` **-14.4%** | PASS (96/96) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/48#issuecomment-7459216641) |
| `fanuc-libs` | 29.2 → 23.4 s (**-19.6%**) | 1,204 → 1,199 MiB (-0.3%) | 7.19 → 6.55 MiB (**-8.9%**) | `rmi` **-10.9%** | PASS (30/30) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/49#issuecomment-7459217293) |
| `slang-server` | 298.0 → 276.5 s (**-7.2%**) | 2,211 → 1,880 MiB (**-15.0%**) | 46.0 → 42.2 MiB (**-8.2%**) | `slang-server` **-5.3%** | PASS (561/561) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/50#issuecomment-7459217853) |

*Baseline `A` reused for all consumers from `20261206T052041Z-clangpp-Release` (`baseline` side, 2026-12-06); `20261206T142827Z-clangpp-Release` (`baseline` side, 2026-12-06) (wall-clock timing deltas are non-interleaved; `.o`/binary sizes, peak RSS, and test checks are exact).*
<!-- tracked-bench:macos-arm64:end -->

#### Compile stress & header bloat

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

**End-to-end & format runtime (`-O3`, `N=3`–`N=5`):**

| Workload | Clang 23 | GCC 13 | Receipt |
| :--- | :--- | :--- | :--- |
| JSON (`Record2` / `Record16` / `citm_read`) | `citm_read` **+2.4%**, `BM_canada` **-7.0%** lat. | **+26.3%** / **+22.8%** / **+9.5%** | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7349710165) |
| Cap'n Proto packed writes (6 workloads) | **1.40x–1.84x** | **1.35x–1.82x** | [refl-cpp-workbench#44](https://github.com/clockblocker/refl-cpp-workbench/issues/44) |
| Cap'n Proto `write_unpacked` (vs. packed) | **1.59x–2.13x** | **1.53x–2.01x** | [refl-cpp-workbench#44](https://github.com/clockblocker/refl-cpp-workbench/issues/44) |
| Cap'n Proto typed `List<T>` (`100k` / `SensorStream`) | **19.0x–34.5x** / **1.30x–1.31x** | **1.30x–1.31x** e2e | [refl-cpp-workbench#44](https://github.com/clockblocker/refl-cpp-workbench/issues/44) |
| Ordered `MapReader` (10k JSON / Cap'n Proto) | **3.41x** / **1.14x** | **2.29x** / **1.11x** | [refl-cpp-workbench#44](https://github.com/clockblocker/refl-cpp-workbench/issues/44) |

**Algorithmic scale (`Clang 23 -O3`, [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7349710165)):**

| Operation | Scale | Speedup |
| :--- | :--- | ---: |
| `json::write` / `read` (`rfl::Generic`) | depth 100 | **66.9x** / **6.0x** |
| `strings::replace_all` / `split` | large input | **21.7x–22.5x** |
| FlexBuffers / CBOR / UBJSON lookup | 256 keys | **10.4x–22.5x** |
| `TaggedUnion::operator==` / `read` | 64 alternatives | **16.9x** / **2.5x** |
| `TupleReader` / `json::to_schema` / `bson::write` | 64f / 128f / 10k nested | **8.0x** / **6.3x** / **1.6x** |

### New features & ergonomics

- **Raw JSON passthrough (`rfl::json::Raw`):** read/emit raw JSON subtrees without `rfl::Generic` trees or double-escaping.
- **CLI help generation (`rfl::cli::usage`):** generate `--help` text directly from any `rfl::cli::read` struct.
- **Enum wire-name control:** opt-in casing processors (`rfl::TransformEnumNames`), per-enum overrides (`rfl::EnumNames<E>`), and zero-allocation `std::string_view` in `rfl::string_to_enum`.
- **Public reflection primitives:** thin headers for `rfl::type_name<T>` and `rfl::StringLiteral` (with `+` and `Literal::name_view()`), avoiding `rfl::internal::`.
- **First-class JSON flags:** version-guarded `rfl::json::read_*` / `write_*` constants replacing `YYJSON_*` macros.
- **Cleaner JSON Schema:** `oneOf` for `rfl::TaggedUnion`, flattened `anyOf` for optional variants, plus `rfl::IntegerBounds` and `rfl::VariantsAsOneOf`.
- **Cap'n Proto `ReaderOptions` & unpacked I/O:** configurable traversal/nesting limits across all `rfl::capnproto::read` overloads (with `kj::Exception` → `rfl::Error` safety) plus zero-pack `write_unpacked` / `read_unpacked`.

### CMake & packaging

- **Drop-in subprojects:** CMake 3.20 floor, target-scoped C++20/23/26 and `SYSTEM` includes, and isolated warnings, linters, install, and CPack under `FetchContent`/`add_subdirectory`.
- **Clean symbol boundaries:** hides bundled `yyjson` in static builds (`0` leaked `yyjson_*` in consumer DSOs), supports external `yyjson`, exports `reflectcpp::headers`, and ships `THIRD_PARTY_NOTICES.md`.
- **Strict-warning & Windows clean:** zero warnings under `-Wall -Wextra -Werror -Wsign-conversion -Wextra-semi`, plus MSVC `/std:c++20` (`STL4038`), `C4996`, `C3546`, `C4714`, and MSVC 14.52 (`C3539`) fixes verified across VS 2022 MSBuild, Ninja MSVC, Ninja `clang-cl`, 9 formats, and 4 Windows OSS consumers.
