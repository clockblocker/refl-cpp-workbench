# Upstream PR Queue (`upstream-queue`)

Single-branch queue of **self-contained, reviewable PRs** for [`munich-data-engineering/reflect-cpp`](https://github.com/munich-data-engineering/reflect-cpp), drip-fed **1–2 PRs at a time** onto `upstream/main` in easiest-first, dependency-safe order. The queue shrinks as PRs merge upstream and grows as standalone fixes are added.

Speculative proposals stay on [`discuss/ssot`](https://github.com/clockblocker/reflect-cpp/tree/discuss/ssot) (stacked on `upstream-queue`); standalone bugfixes found there drop into this queue. Landable CMake onboarding PRs live here; dev-only `vcpkg` submodule removal stays parked on `discuss/ssot`.

<!-- tracked-bench:macos-arm64:start -->
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-macos-arm64-dark.svg?v=d0f7d3d0-2bf46cd4">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-macos-arm64-light.svg?v=d0f7d3d0-2bf46cd4">
  <img alt="Tracked A/B benchmark summary (macOS arm64: main 290bdb24 vs upstream-queue d0f7d3d0)" src="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-macos-arm64-dark.svg?v=d0f7d3d0-2bf46cd4" width="728">
</picture>

*Apple M1 (8 cores, 16 GiB RAM), macOS 27.2.1 (26B131) arm64 · `AppleClang 17.0.0`, `Release` (`ccache=off`) · `290bdb24` → `d0f7d3d0` (2026-12-06) — [rollup receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7459562992) · detailed cross-platform tables collapsed in the **For Agents** comment below.*
<!-- tracked-bench:macos-arm64:end -->

> **Draft PR — do not merge wholesale.** Cherry-pick commits bottom-up onto `upstream/main`.
>
> **Production-focused diff:** The 64 standalone queue test files (~14.3k LoC across 12 formats) live in [`refl-cpp-workbench/queue-tests/`](https://github.com/clockblocker/refl-cpp-workbench/tree/main/queue-tests) so `upstream-queue` stays focused on production library code (plus minimal upstream-CI-compatibility edits to existing tests). When an upstream maintainer asks for tests on any PR, pull the corresponding file(s) from `queue-tests/`.
>
> **Code-generated — do not edit this PR description or its generated comments via GitHub UI or `gh`.** Edit [`queue/`](https://github.com/clockblocker/refl-cpp-workbench/tree/main/queue) in [`refl-cpp-workbench`](https://github.com/clockblocker/refl-cpp-workbench) and run `refl-wb queue sync` (or `python3 wb.py queue sync`).
>
> <!-- jump-links -->

---

## Highlights

### Performance & cross-platform verification

- **Compile time & binary size (macOS arm64 `d0f7d3d0`, Linux x86_64 Clang 23 / GCC 13, Windows MSVC / `clang-cl`):** Real OSS consumer single-TU compiles drop **-15.6% to -37.1%** wall time, **-15.2% to -33.8%** peak RSS, and **-14.5% to -67.1%** `.o` size; `libreflectcpp.a` shrinks **-38.5%** (`1.16 → 0.71 MiB`), and thin headers trim **-13.8k to -19.0k** preprocessed lines (**-18.6% to -23.1%**).
- **Runtime & algorithmic scale (0 regressions):** JSON struct runtime is at parity on the lean 65-PR queue (`±1.7%` noise floor; the optional hybrid JSON VM with `+62%` write / `+10%` read speedups is parked as standalone RFC [`clockblocker/reflect-cpp#269`](https://github.com/clockblocker/reflect-cpp/pull/269)). Algorithmic and format fixes deliver **66.9x / 6.0x** on deep `rfl::Generic`, **21.7x–22.5x** on `strings::replace_all`/`split`, **10.4x–22.5x** on FlexBuffers/CBOR/UBJSON lookup, **16.9x** on `TaggedUnion::operator==`, **3.41x** on ordered `MapReader`, and **1.40x–1.84x** packed / **1.59x–2.13x** unpacked / **19.0x–34.5x** typed `List<T>` on Cap'n Proto.
- **Full tables & receipts:** Per-consumer cold-build, surgical-TU, compile-stress, runtime, and Linux/Windows matrices are collapsed in the **For Agents** comment below and tracked in [`refl-cpp-workbench#34`](https://github.com/clockblocker/refl-cpp-workbench/issues/34) ([`#44`](https://github.com/clockblocker/refl-cpp-workbench/issues/44)–[`#50`](https://github.com/clockblocker/refl-cpp-workbench/issues/50)).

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
- **Strict-warning & Windows clean:** zero warnings under `-Wall -Wextra -Werror -Wsign-conversion -Wextra-semi`, plus MSVC `/std:c++20` (`STL4038`), `C4996`, `C4714`, and MSVC 14.52 (`C3539`) fixes verified across VS 2022 MSBuild, Ninja MSVC, Ninja `clang-cl`, 9 formats, and 4 Windows OSS consumers.
