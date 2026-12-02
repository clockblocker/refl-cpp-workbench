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

**Full 54-commit queue (`290bdb24b7d6` → `35ab9cfb1eff`, polished & test-extracted to `7bfe63c5` with identical `libreflectcpp.a` codegen) vs. `main`** (single sequential end-to-end run, Linux Clang 23.1.6 & GCC 13.4.0 Release, `ccache` off — [captured run results in refl-cpp-workbench#34](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7289377218)):

- **Real OSS builds** *(Clang 23.1.6 Release, clean cold builds & `N=3` interleaved surgical TUs; 0 regressions across all 6 consumers)*:
  - **`sqlgen`** (96/96 PASS):
    - Full build **-24.9%** (`63.2 → 47.5 s`), peak RSS **-9.1%**
    - Total `.o` **-20.7%** (`330.1 → 261.8 MiB`), `sqlgen-sqlite-tests` binary **-14.5%**
  - **`cuda-quantum`** (`Target` @ `90e4aa08b`, CTest PASS):
    - Full build **-12.3%** (`12.4 → 10.8 s`), peak RSS **-20.6%**
    - YAML `.o` **-23.3%** (`TargetConfigSchema.cpp` **-23.6%** wall / **-28.5%** `.o`), `libCUDAQTargetCatalog.a` **-16.5%**
  - **`slang-server`** (561/561 PASS):
    - Full build **-4.5%** (`306.8 → 292.9 s`), peak RSS **-12.6%** (`2262 → 1978 MiB`)
    - Total `.o` **-2.5%**, `slang-server` binary **-4.2%** (`Config.cpp` `.o` **-47.1%**, `SlangServer.cpp` **-8.8%** wall)
  - **`wolf`** (10/10 PASS), **`fanuc-libs`** (30/30 PASS), **`moqx`** (`218/220`\*):
    - `wolf`: full build **-1.5%**, peak RSS **-3.5%**, `wolftests` **-4.9%** (`unix_socket_server.cpp` `.o` **-22.8%**)
    - `fanuc-libs`: full build at parity (`+0.7%`), peak RSS **-17.5%**, `rmi` binary **-5.1%** (`serialization.cpp` **-25.9%** wall / **-24.9%** RSS)
    - `moqx`: full build & RSS at parity (`+0.1%` / `0.0%`), `Loader.cpp` **-6.0%** wall / **-7.6%** RSS
  - **`libreflectcpp.a`:** **-14.0% to -17.6%** (`1.57 → 1.30 MB` JSON builds) across all JSON/YAML/TOML consumers
- **Synthetic wide-struct compile stress** ([`compile_stress_wide.cpp`](https://github.com/clockblocker/refl-cpp-workbench/blob/main/benchmarks/src/compile_stress_wide.cpp), 32–128 fields, `N=3` interleaved):
  - **Clang 23.1.6 Release** (`±3.3%` noise floor): wall **-43.9%** (`11.86 → 6.66 s`), peak RSS **-46.4%**, `.o` **-74.9%** (`4.44 → 1.12 MB`), linked binary **-77.6%**
  - **GCC 13.4.0 Release** (`±1.8%` noise floor): wall **-74.5%** (`40.92 → 10.43 s`), peak RSS **-79.8%** (`3,353 → 678 MiB`), `.o` **-33.8%**
- **Thin headers (`clang++ -E`):** **-13.8k to -19.0k** fewer preprocessed lines (**-18.6% to -23.2%**) on `Result.hpp`, `comparisons.hpp`, `AnyOf.hpp`, `OneOf.hpp`, and `Size.hpp`
- **JSON & scale runtime** *(`N=3` interleaved medians)*:
  - **GCC 13.4.0 JSON:** `Record2` **+23.8%** MB/s (`Record2<true>` **+18.7%**), `Record16` **+14.9%**, `citm_read` **+9.7%**, `BM_licenses` **-7.7%** latency
  - **Clang 23.1.6 JSON:** `BM_canada_reflect_cpp` **-4.5%** latency; `Record2`/`Record16`/write benchmarks at parity (within `±3.3%` noise floor)
  - **Algorithmic scale (Clang 23 `-O3`):** `json::write(rfl::Generic)` depth-100 **66.9x** (`read` **6.0x**), FlexBuffers/CBOR/UBJSON 256-key lookup **10.4x–22.5x**, `strings::replace_all`/`split` **21.7x–22.5x**, `TaggedUnion::operator==` (64 alts) **16.9x** (`read` **2.5x**), `TupleReader` (64f) **8.0x**, `json::to_schema` (128f) **6.3x**, `bson::write` (10k nested) **1.6x**
- **Cap'n Proto & ordered-map runtime** *(quiet-host `taskset -c 0`, Clang 23.1.6 & GCC 13.4.0 `-O3` — [refl-cpp-workbench#44](https://github.com/clockblocker/refl-cpp-workbench/issues/44))*:
  - **Cap'n Proto packed writes** (`N=3`, 6 large workloads): **1.40x–1.84x** faster (Clang) / **1.35x–1.82x** (GCC) via positional `DynamicStruct` writes, hoisted map handles, and length-aware `Text`; `write_unpacked` reaches **1.59x–2.13x** (Clang) / **1.53x–2.01x** (GCC) vs. packed baseline
  - **Cap'n Proto typed `List<T>` numeric fast path** (`N=5` micro / `N=3` end-to-end): bulk 100k scalar reads **19.0x–34.5x** faster (`int32_t` **34.5x**, `double` **23.8x** Clang); `SensorStream` end-to-end reads **1.30x–1.31x** faster
  - **Ordered `MapReader` `emplace_hint(end())`** (`N=5` JSON): sorted 10k `std::map` reads **3.41x** faster (Clang) / **2.29x** (GCC); `ServiceManifest` Cap'n Proto reads **1.14x** (Clang) / **1.11x** (GCC)
- **Transparent metadata wrapper peeling** *(on top of the queue, `N=3` interleaved — [refl-cpp-workbench#45](https://github.com/clockblocker/refl-cpp-workbench/issues/45))*:
  - **`openmoq/moqx`** (`184` wrapper sites): `Loader.cpp` `.o` **-23.2%**, wall **-12.7%**, RSS **-11.0%**; full project build **-6.8%**
  - **`hudson-trading/slang-server`** (`29` sites, PCH-free): `Config.cpp` `.o` **-20.7%**, `.text` **-17.5%**, wall **-16.5%**, wrapper symbols **-53.1%**
  - **64-field wrapped config stress:** `.text` **-51.1%** (Clang 23) / **-52.4%** (GCC 13), wall **-22.3% to -36.2%** (Release/Debug), Debug `.o` **-10.5 MB**

*\*`moqx` has 2 intentional test diffs from upstream bugfixes: negative-to-unsigned YAML rejection and `TaggedUnion` `oneOf` / flattened `anyOf` JSON Schema.*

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
- **Strict-warning clean:** zero warnings under `-Wall -Wextra -Werror -Wsign-conversion -Wextra-semi`, plus MSVC `/std:c++20` (`STL4038`), `C4996`, and MSVC 14.52 (`C3539`) fixes.
