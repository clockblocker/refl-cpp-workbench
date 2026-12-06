# Upstream PR Queue (`upstream-queue`)

Single-branch queue of **self-contained, reviewable PRs** for [`munich-data-engineering/reflect-cpp`](https://github.com/munich-data-engineering/reflect-cpp), drip-fed **1–2 PRs at a time** onto `upstream/main` in easiest-first, dependency-safe order. The queue shrinks as PRs merge upstream and grows as standalone fixes are added.

Speculative proposals stay on [`discuss/ssot`](https://github.com/clockblocker/reflect-cpp/tree/discuss/ssot) (stacked on `upstream-queue`); standalone bugfixes found there drop into this queue. Landable CMake onboarding PRs live here; dev-only `vcpkg` submodule removal stays parked on `discuss/ssot`.

> **Draft PR — do not merge wholesale.** Cherry-pick commits bottom-up onto `upstream/main`.
>
> **Production-focused diff:** The 61 standalone queue test files (~12.2k LoC across 12 formats) live in [`refl-cpp-workbench/queue-tests/`](https://github.com/clockblocker/refl-cpp-workbench/tree/main/queue-tests) so `upstream-queue` stays focused on production library code (plus minimal upstream-CI-compatibility edits to existing tests). When an upstream maintainer asks for tests on any PR, pull the corresponding file(s) from `queue-tests/`.
>
> **Code-generated — do not edit this PR description or its generated comments via GitHub UI or `gh`.** Edit [`queue/`](https://github.com/clockblocker/refl-cpp-workbench/tree/main/queue) in [`refl-cpp-workbench`](https://github.com/clockblocker/refl-cpp-workbench) and run `refl-wb queue sync` (or `python3 wb.py queue sync`).
>
> <!-- jump-links -->

---

## Highlights

### Compile-time, binary size & runtime

**Full 62-commit queue (`290bdb24b7d6` → `3d33e7218cca`) vs. `main`** (single sequential quiet-host end-to-end run, Linux Clang 23.1.6 & GCC 13.4.0 Release, `ccache` off; Windows VS 2022 MSVC 19.44 & `clang-cl` 19.1.5 verified — [captured run results in refl-cpp-workbench#34](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7349710165)):

- **Real OSS builds** *(Clang 23.1.6 Release, clean cold builds & `N=3` interleaved surgical TUs; 0 regressions across all 6 consumers)*:
  - **`sqlgen`** (96/96 PASS):
    - Full build **-23.6%** (`58.6 → 44.8 s`), peak RSS **-8.0%**
    - Total `.o` **-20.6%** (`330.1 → 262.1 MiB`), `sqlgen-sqlite-tests` binary **-14.4%**
  - **`cuda-quantum`** (`Target` @ `90e4aa08b`, CTest PASS):
    - Full build **-14.2%** (`12.2 → 10.5 s`), peak RSS **-20.4%**
    - YAML `.o` **-23.8%** (`TargetConfigSchema.cpp` **-24.3%** wall / **-29.1%** `.o`), `libCUDAQTargetCatalog.a` **-16.8%**
  - **`slang-server`** (561/561 PASS):
    - Full build **-2.4%** (`300.3 → 293.1 s`), peak RSS **-12.8%** (`2,262 → 1,971 MiB`)
    - Total `.o` **-2.8%**, `slang-server` binary **-4.8%** (`Config.cpp` **-23.3%** wall / **-58.0%** `.o`, `SlangServer.cpp` **-9.2%** wall / **-13.0%** RSS)
  - **`openmoq/moqx`** (`218/220`\*):
    - Total `.o` **-1.9%** (`83.6 → 82.0 MiB`), `moqx` binary **-2.5%**, `moqx_config_test` **-8.0%**
    - `Loader.cpp` (184 metadata wrappers): **-23.7%** wall (`19.39 → 14.79 s`), **-18.3%** RSS, **-21.0%** `.o`, **-12.8%** symbols
  - **`wolf`** (10/10 PASS) & **`fanuc-libs`** (30/30 PASS):
    - `wolf`: full build **-4.3%** (`95.2 → 91.0 s`), peak RSS **-3.5%**, `wolftests` **-5.1%** (`unix_socket_server.cpp` `.o` **-23.5%**)
    - `fanuc-libs`: full build at parity (`+0.3%`), peak RSS **-16.8%**, `rmi` binary **-5.1%** (`serialization.cpp` **-26.9%** wall / **-24.1%** RSS)
  - **`reflect-cpp` own suite & `libreflectcpp.a`:**
    - `reflect-cpp-self` (608/609 PASS): full build **-4.0%**, peak RSS **-21.8%**, total `.o` **-6.6%**, `reflect-cpp-json-tests` **-7.8%**
    - `libreflectcpp.a`: **-14.0% to -17.5%** (`1.57 → 1.30 MB` JSON builds) across all JSON/YAML/TOML consumers
- **Synthetic wide-struct compile stress** ([`compile_stress_wide.cpp`](https://github.com/clockblocker/refl-cpp-workbench/blob/main/benchmarks/src/compile_stress_wide.cpp), 32–128 fields, `N=3` interleaved):
  - **Clang 23.1.6 Release** (`-0.97%` control drift): wall **-43.4%** (`11.75 → 6.65 s`), peak RSS **-44.8%**, `.o` **-74.8%** (`4.44 → 1.12 MB`), linked binary **-77.6%**
  - **GCC 13.4.0 Release** (`+0.48%` control drift): wall **-74.3%** (`39.93 → 10.25 s`), peak RSS **-79.6%** (`3,353 → 684 MiB`), `.o` **-34.1%**
  - **64-field wrapped config stress** ([refl-cpp-workbench#45](https://github.com/clockblocker/refl-cpp-workbench/issues/45)): `.text` **-51.1%** (Clang 23) / **-52.4%** (GCC 13), wall **-22.3% to -36.2%** (Release/Debug), Debug `.o` **-10.5 MB**
- **Thin headers (`clang++ -E`):** **-13.8k to -19.0k** fewer preprocessed lines (**-18.6% to -23.1%**) on `Result.hpp`, `comparisons.hpp`, `AnyOf.hpp`, `OneOf.hpp`, and `Size.hpp`
- **JSON & scale runtime** *(`N=3` interleaved medians)*:
  - **GCC 13.4.0 JSON:** `Record2` **+26.3%** MB/s (`Record2<true>` **+19.9%**), `Record16` **+22.8%**, `citm_read` **+9.5%**, `BM_licenses` **-8.4%** latency
  - **Clang 23.1.6 JSON:** `BM_canada_reflect_cpp` **-7.0%** latency (`2.75 → 2.56 ms`), `citm_read` **+2.4%**; `Record2`/`Record16`/write benchmarks at parity
  - **Algorithmic scale (Clang 23 `-O3`):** `json::write(rfl::Generic)` depth-100 **66.9x** (`read` **6.0x**), FlexBuffers/CBOR/UBJSON 256-key lookup **10.4x–22.5x**, `strings::replace_all`/`split` **21.7x–22.5x**, `TaggedUnion::operator==` (64 alts) **16.9x** (`read` **2.5x**), `TupleReader` (64f) **8.0x**, `json::to_schema` (128f) **6.3x**, `bson::write` (10k nested) **1.6x**
- **Cap'n Proto & ordered-map runtime** *(quiet-host `taskset -c 0`, Clang 23.1.6 & GCC 13.4.0 `-O3` — [refl-cpp-workbench#44](https://github.com/clockblocker/refl-cpp-workbench/issues/44))*:
  - **Cap'n Proto packed writes** (`N=3`, 6 large workloads): **1.40x–1.84x** faster (Clang) / **1.35x–1.82x** (GCC) via positional `DynamicStruct` writes, hoisted map handles, and length-aware `Text`; `write_unpacked` reaches **1.59x–2.13x** (Clang) / **1.53x–2.01x** (GCC) vs. packed baseline
  - **Cap'n Proto typed `List<T>` numeric fast path** (`N=5` micro / `N=3` end-to-end): bulk 100k scalar reads **19.0x–34.5x** faster (`int32_t` **34.5x**, `double` **23.8x** Clang); `SensorStream` end-to-end reads **1.30x–1.31x** faster
  - **Ordered `MapReader` `emplace_hint(end())`** (`N=5` JSON): sorted 10k `std::map` reads **3.41x** faster (Clang) / **2.29x** (GCC); `ServiceManifest` Cap'n Proto reads **1.14x** (Clang) / **1.11x** (GCC)

*\*`moqx` has 2 intentional test diffs from upstream bugfixes: negative-to-unsigned YAML rejection and `TaggedUnion` `oneOf` / flattened `anyOf` JSON Schema.*

<!-- tracked-bench:macos-arm64:start -->
#### macOS arm64 verification (`290bdb24b7d6` → `3d33e7218cca`, 2026-12-06)

Measured on **Apple M1 (8 cores, 16 GiB RAM), macOS 27.2.1 (26B131) arm64** with `Apple clang version 17.0.0 (clang-1700.0.13.5)`, CMake `4.4.4`, Ninja `1.13.2`, `Release`, cold clean builds (`ccache=off`) — [rollup receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7452525321):

| Consumer | Build A → B (Δ) | Peak RSS A → B (Δ) | Total `.o` Δ | Key Binary Δ | Tests | Receipt |
| :--- | :--- | :--- | ---: | :--- | :--- | :--- |
| `synthetic` | 12.6 → 10.5 s (-16.7%) | 1006 → 665 MiB (-33.9%) | -54.6% | `wb_compile_stress_wide` -82.8% | PASS (1/1) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/46#issuecomment-7452522570) |
| `reflect-cpp-self` | 162.9 → 164.7 s (+1.1%) | 810 → 675 MiB (-16.7%) | -4.5% | `reflect-cpp-json-tests` -4.8% | PASS (608/608) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/47#issuecomment-7452523143) |
| `sqlgen` | 91.7 → 73.9 s (-19.4%) | 612 → 520 MiB (-15.0%) | -16.4% | `sqlgen-sqlite-tests` -16.2% | PASS (96/96) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/48#issuecomment-7452523688) |
| `fanuc-libs` | 29.2 → 25.5 s (-12.4%) | 1204 → 1205 MiB (+0.1%) | -5.0% | `rmi` -6.6% | PASS (30/30) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/49#issuecomment-7452524215) |
| `slang-server` | 298.0 → 295.0 s (-1.0%) | 2211 → 1876 MiB (-15.1%) | -6.7% | `slang-server` -5.3% | PASS (561/561) | [receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/50#issuecomment-7452524817) |
<!-- tracked-bench:macos-arm64:end -->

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
