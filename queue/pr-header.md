# Upstream PR Queue (`upstream-queue`)

Single-branch queue of **self-contained, reviewable PRs** for [`munich-data-engineering/reflect-cpp`](https://github.com/munich-data-engineering/reflect-cpp), drip-fed **1–2 PRs at a time** onto `upstream/main` in easiest-first, dependency-safe order. The queue shrinks as PRs merge upstream and grows as standalone fixes are added.

Speculative proposals stay on [`discuss/ssot`](https://github.com/clockblocker/reflect-cpp/tree/discuss/ssot) (stacked on `upstream-queue`); standalone bugfixes found there drop into this queue. Landable CMake onboarding PRs live here; dev-only `vcpkg` submodule removal stays parked on `discuss/ssot`.

<!-- tracked-bench:macos-arm64:start -->
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-macos-arm64-dark.svg?v=2a0ec2e7-35e38fa4">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-macos-arm64-light.svg?v=2a0ec2e7-35e38fa4">
  <img alt="Tracked A/B benchmark summary (macOS arm64: main 290bdb24 vs upstream-queue 2a0ec2e7)" src="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-macos-arm64-dark.svg?v=2a0ec2e7-35e38fa4" width="728">
</picture>

*Apple M1 (8 cores, 16 GiB RAM), macOS 27.2.1 (26B131) arm64 · `AppleClang 17.0.0`, `Release` (`ccache=off`) · `290bdb24` → `2a0ec2e7` (2026-12-07) — [rollup receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7493672166) · detailed cross-platform tables collapsed in the **For Agents** comment below.*
<!-- tracked-bench:macos-arm64:end -->

> **Draft PR — do not merge wholesale.** Cherry-pick commits bottom-up onto `upstream/main`.
>
> **Production-focused diff:** The 93 standalone queue test files (~20.8k LoC across 12 formats) live in [`refl-cpp-workbench/queue-tests/`](https://github.com/clockblocker/refl-cpp-workbench/tree/main/queue-tests) so `upstream-queue` stays focused on production library code (plus minimal upstream-CI-compatibility edits to existing tests). When an upstream maintainer asks for tests on any PR, pull the corresponding file(s) from `queue-tests/`.
>
> **Code-generated — do not edit this PR description or its generated comments via GitHub UI or `gh`.** Edit [`queue/`](https://github.com/clockblocker/refl-cpp-workbench/tree/main/queue) in [`refl-cpp-workbench`](https://github.com/clockblocker/refl-cpp-workbench) and run `refl-wb queue sync` (or `python3 wb.py queue sync`).
>
> <!-- jump-links -->

---

## Highlights

### Performance & cross-platform verification

- **Compile time & binary size (`b1e5d46d` Linux x86_64 Clang 23, `2a0ec2e7` macOS arm64, Windows MSVC/`clang-cl`):** OSS single-TU compiles drop **-10.1% to -41.0%** wall (`fanuc-libs` `-41.0%`, `moqx` `-33.5%`, `sqlgen` `-27.7%`, `slang-server` `-26.1%`/`-20.0%`, `wolf` `-10.1%`), **-8.4% to -37.2%** RSS, and **-19.1% to -54.3%** `.o`; `compile_stress_wide` drops **-70.7%** wall / **-69.2%** RSS / **-80.9%** `.o`; `reflect-cpp-self` drops **-59.3%** build (**-91.1%** `.o`), and `libreflectcpp.a` shrinks **-32.5% to -34.0%**.
- **Runtime & algorithmic scale (0 regressions):** End-to-end JSON improves **+5.11%** `citm_read`, **-4.54%** `BM_canada`, **+2.1%–+3.5%** `BM_parser_inlining`, and **-1.78%** `BM_person_read` (hybrid JSON VM parked as RFC [`#269`](https://github.com/clockblocker/reflect-cpp/pull/269)). Algorithmic sweeps deliver **525.8x** XML (`N=1024`), **66.9x** deep `Generic`, **24.3x** `Wide128` lookup, **20.4x** Cap'n Proto schema cache, **19–34.5x** typed `List<T>`, **22x** `strings::replace_all`/`split`, **12.2x** `EnumNames`, **7.4x** `Hex`/`Oct`, **6.8x** `env`, **5.2x** `NamedTuple` mutators, **2.9–4.4x** `ParserGeneric::read`, and **2.8x** `std::expected`.
- **Full tables & receipts:** Collapsed in **For Agents** below; tracked in [`refl-cpp-workbench#34`](https://github.com/clockblocker/refl-cpp-workbench/issues/34) ([`#44`](https://github.com/clockblocker/refl-cpp-workbench/issues/44)–[`#50`](https://github.com/clockblocker/refl-cpp-workbench/issues/50), [`#62`](https://github.com/clockblocker/refl-cpp-workbench/issues/62)–[`#65`](https://github.com/clockblocker/refl-cpp-workbench/issues/65)).

<!-- tracked-bench:linux-x86_64:start -->
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-linux-x86_64-dark.svg?v=b1e5d46d-9257756c">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-linux-x86_64-light.svg?v=b1e5d46d-9257756c">
  <img alt="Tracked A/B benchmark summary (Linux x86_64: main 290bdb24 vs upstream-queue b1e5d46d)" src="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-linux-x86_64-dark.svg?v=b1e5d46d-9257756c" width="728">
</picture>

*AMD Ryzen 5 5600X 6-Core Processor (12 cores, 22 GiB RAM), Ubuntu 22.04.1 LTS (kernel 6.18.33.2-microsoft-standard-WSL2) x86_64 · `Clang 23.1.6`, `Release` (`ccache=off`) · `290bdb24` → `b1e5d46d` (2026-12-08) — [rollup receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7500184016) · detailed cross-platform tables collapsed in the **For Agents** comment below.*
<!-- tracked-bench:linux-x86_64:end -->

### New features & ergonomics

- **Raw JSON passthrough (`rfl::json::Raw`):** read/emit raw JSON subtrees without `rfl::Generic` trees or double-escaping.
- **CLI help generation (`rfl::cli::usage`):** generate `--help` text directly from any `rfl::cli::read` struct.
- **Enum wire-name control:** opt-in casing processors (`rfl::TransformEnumNames`), per-enum overrides (`rfl::EnumNames<E>`), and zero-allocation `std::string_view` in `rfl::string_to_enum`.
- **Public reflection primitives:** thin headers for `rfl::type_name<T>` and `rfl::StringLiteral` (with `+` and `Literal::name_view()`), avoiding `rfl::internal::`.
- **First-class JSON flags:** version-guarded `rfl::json::read_*` / `write_*` constants replacing `YYJSON_*` macros.
- **Cleaner JSON Schema:** `oneOf` for `rfl::TaggedUnion`, flattened `anyOf` for optional variants, plus `rfl::IntegerBounds` and `rfl::VariantsAsOneOf`.
- **Cap'n Proto `ReaderOptions` & unpacked I/O:** configurable traversal/nesting limits across all `rfl::capnproto::read` overloads (with `kj::Exception` → `rfl::Error` safety) plus zero-pack `write_unpacked` / `read_unpacked`.

### CMake & packaging

- **Drop-in subprojects:** CMake 3.20 floor, target-scoped C++20/23/26 and `SYSTEM` includes, isolated warnings/linters/install/CPack under `FetchContent`/`add_subdirectory`.
- **Clean symbol boundaries:** hides bundled `yyjson` in static builds (`0` leaked `yyjson_*`), supports external `yyjson`, exports `reflectcpp::headers`, ships `THIRD_PARTY_NOTICES.md`.
- **Strict-warning & Windows clean:** 0 warnings under `-Wall -Wextra -Werror -Wsign-conversion -Wextra-semi`, plus MSVC `STL4038`/`C4996`/`C4714`/`C3539` fixes across MSVC, `clang-cl`, 9 formats, and 4 Windows consumers.
