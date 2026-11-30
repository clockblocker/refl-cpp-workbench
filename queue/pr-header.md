# Upstream PR Queue (`upstream-queue`)

Single-branch queue of **self-contained, reviewable PRs** for [`munich-data-engineering/reflect-cpp`](https://github.com/munich-data-engineering/reflect-cpp), drip-fed **1–2 PRs at a time** onto `upstream/main` in easiest-first, dependency-safe order. The queue shrinks as PRs merge upstream and grows as standalone fixes are added.

Speculative proposals stay on [`discuss/ssot`](https://github.com/clockblocker/reflect-cpp/tree/discuss/ssot) (stacked on `upstream-queue`); standalone bugfixes found there drop into this queue. Landable CMake onboarding PRs live here; dev-only `vcpkg` submodule removal stays parked on `discuss/ssot`.

> **Draft PR — do not merge wholesale.** Cherry-pick commits bottom-up onto `upstream/main`.
>
> **Code-generated — do not edit this PR description or its generated comments via GitHub UI or `gh`.** Edit [`queue/`](https://github.com/clockblocker/refl-cpp-workbench/tree/main/queue) in [`refl-cpp-workbench`](https://github.com/clockblocker/refl-cpp-workbench) and run `refl-wb queue sync` (or `python3 wb.py queue sync`).
>
> <!-- jump-links -->

---

## Highlights

### Compile-time, binary size & runtime

- **Core queue vs. `upstream/main`** (Linux Clang 23.1.6 & GCC 13.4.0, `ccache` off — methodology & raw tables in [refl-cpp-workbench#34](https://github.com/clockblocker/refl-cpp-workbench/issues/34)):
  - **Real OSS builds:** `slang-server` full Release build **-8.8%** (`361 → 329 s`), `fanuc-libs` peak RSS **-8.0%**, reflection-heavy `.o` size **-15% to -46%** across `slang-server`, `moqx`, `fanuc-libs`, and `wolf`.
  - **Synthetic wide-struct stress** ([`compile_stress_wide.cpp`](https://github.com/clockblocker/refl-cpp-workbench/blob/main/benchmarks/src/compile_stress_wide.cpp), 32–128 fields): **-75%** `.o` size (Clang 23 Release, `4.44 → 1.11 MB`) / **-31%** (GCC 13), **-17%** wall time, **-12%** peak RSS.
  - **Thin headers:** ~40,000 fewer preprocessed lines per TU when no format parser is included.
  - **JSON read throughput:** `Record2` **+10% to +23%** MB/s (Clang 23 / GCC 13), `Record16` **+14%** MB/s (GCC 13); write and large-document benchmarks at parity.
- **16 algorithmic-complexity PRs stacked on top** (sequential quiet-host A/B on Linux Clang 23.1.6 Release, `ccache` off, **0** test regressions across all 6 real OSS consumers — full methodology, attribution, and 25-axis benchmarks in [refl-cpp-workbench#33](https://github.com/clockblocker/refl-cpp-workbench/issues/33)):
  - **Real OSS builds (incremental over the core + CMake queue):**
    - `sqlgen` (96/96 PASS): build **-22.1%** (`68.2 → 53.1 s`), `.o` **-20.4%** (`328.7 → 261.7 MiB`), RSS **-9.9%**, test binary **-14.2%** (`test_select_from_with_timestamps.cpp` **-27.1%** wall / **-17.0%** `.o`).
    - `cuda-quantum` (`Target`, CTest PASS): build **-12.6%**, peak RSS **-18.5%**, YAML `.o` **-9.5%**, `TargetConfigSchema.cpp` **-21.8%** wall / **-18.6%** RSS / **-12.5%** symbols.
    - `slang-server` (561/561 PASS): build **-3.1%**, peak RSS **-8.3%**, `.o` **-2.9%**, binary **-2.4%** (`SlangServer.cpp` **-6.3%** wall / **-8.3%** RSS).
    - `wolf` (10/10 PASS), `fanuc-libs` (30/30 PASS), and `moqx` (parity): build **-1.1% to -2.0%**, `fanuc-libs` RSS **-10.5%** / `rmi` binary **-8.9%** (`serialization.cpp` **-17.8%** wall), `moqx` `Loader.cpp` **-7.0%** wall / **-5.0%** RSS, `libreflectcpp.a` **-19.6% to -20.6%** smaller (`1.63 → 1.29 MiB`) across every consumer.
  - **Runtime & scale wins:** `rfl::to_generic` deep write **28.8x**, FlexBuffers/CBOR/UBJSON 256-key lookups **9.4x–21.8x**, BSON depth-24 write **15.8x**, `TupleReader` **8.2x**, `TaggedUnion::operator==` **7.3x**, `json::to_schema` (128f) **5.5x**, `TaggedUnion` read **3.3x**, `Literal::from_string` **2.4x**, `BM_canada_reflect_cpp` **-5.5%**.

### New features & ergonomics

- **Raw JSON passthrough (`rfl::json::Raw`):** read and emit arbitrary JSON subtrees verbatim without building `rfl::Generic` trees or double-escaping strings.
- **CLI help generation (`rfl::cli::usage`):** generate `--help` and usage text directly from any `rfl::cli::read` struct.
- **Enum wire-name control:** opt-in casing processors (`rfl::TransformEnumNames`), per-enum overrides (`rfl::EnumNames<E>`), and zero-allocation `std::string_view` parsing in `rfl::string_to_enum`.
- **Public reflection primitives:** thin public headers for `rfl::type_name<T>` and `rfl::StringLiteral` (with `+` and `Literal::name_view()`), removing the need to reach into `rfl::internal::`.
- **First-class JSON flags:** version-guarded `rfl::json::read_*` / `write_*` constants replacing raw `YYJSON_*` macros.
- **Cleaner JSON Schema:** `oneOf` for `rfl::TaggedUnion`, flattened `anyOf` for optional variants, plus opt-in `rfl::IntegerBounds` and `rfl::VariantsAsOneOf` processors.

### CMake & packaging

- **Drop-in subproject support:** lowers the floor to CMake 3.20, scopes C++20/23/26 and `SYSTEM` includes to the target, and isolates warnings, linters, install rules, and CPack when consumed via `FetchContent` or `add_subdirectory`.
- **Clean symbol boundaries:** hides bundled `yyjson` in static builds (`0` leaked `yyjson_*` symbols in consumer DSOs), supports external `yyjson`, exports `reflectcpp::headers`, and ships `THIRD_PARTY_NOTICES.md`.
- **Strict-warning clean:** zero warnings under `-Wall -Wextra -Werror -Wsign-conversion -Wextra-semi`, plus MSVC `/std:c++20` (`STL4038`) and `C4996` fixes.
