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

**Core queue vs. `upstream/main`** (Linux Clang 23.1.6 & GCC 13.4.0, `ccache` off — [refl-cpp-workbench#34](https://github.com/clockblocker/refl-cpp-workbench/issues/34)):

- **Real OSS builds:**
  - `slang-server` full Release build **-8.8%** (`361 → 329 s`)
  - `fanuc-libs` peak RSS **-8.0%**
  - Reflection-heavy `.o` size **-15% to -46%** across `slang-server`, `moqx`, `fanuc-libs`, and `wolf`
- **Synthetic wide-struct stress** ([`compile_stress_wide.cpp`](https://github.com/clockblocker/refl-cpp-workbench/blob/main/benchmarks/src/compile_stress_wide.cpp), 32–128 fields):
  - `.o` size **-75%** (Clang 23 Release, `4.44 → 1.11 MB`), **-31%** (GCC 13)
  - Wall time **-17%**, peak RSS **-12%**
- **Thin headers:** ~40,000 fewer preprocessed lines/TU without a format parser
- **JSON read throughput:**
  - `Record2` **+10% to +23%** MB/s (Clang 23 / GCC 13), `Record16` **+14%** (GCC 13)
  - Write and large-document benchmarks at parity

**16 algorithmic-complexity PRs stacked on top** (Clang 23.1.6 Release, `ccache` off, **0** regressions across all 6 OSS consumers — [refl-cpp-workbench#33](https://github.com/clockblocker/refl-cpp-workbench/issues/33)):

- **Real OSS builds** *(incremental over the core + CMake queue)*:
  - **`sqlgen`** (96/96 PASS):
    - Build **-22.1%** (`68.2 → 53.1 s`), peak RSS **-9.9%**
    - `.o` **-20.4%** (`328.7 → 261.7 MiB`), test binary **-14.2%**
  - **`cuda-quantum`** (`Target`, CTest PASS):
    - Build **-12.6%**, peak RSS **-18.5%**
    - YAML `.o` **-9.5%**
  - **`slang-server`** (561/561 PASS):
    - Build **-3.1%**, peak RSS **-8.3%**
    - `.o` **-2.9%**, binary **-2.4%**
  - **`wolf`** (10/10), **`fanuc-libs`** (30/30), **`moqx`**:
    - Build **-1.1% to -2.0%** across all three
    - `fanuc-libs` peak RSS **-10.5%**, `rmi` binary **-8.9%**
  - **`libreflectcpp.a`:** **-19.6% to -20.6%** (`1.63 → 1.29 MiB`) across all 6 consumers
- **Runtime & scale wins:**
  - Deep writes: `rfl::to_generic` **28.8x**, BSON depth-24 **15.8x**
  - Lookups: FlexBuffers/CBOR/UBJSON 256-key **9.4x–21.8x**, `Literal::from_string` **2.4x**
  - Tuples & variants: `TupleReader` **8.2x**, `TaggedUnion::operator==` **7.3x**, `TaggedUnion` read **3.3x**
  - Schema & JSON: `json::to_schema` (128f) **5.5x**, `BM_canada_reflect_cpp` **-5.5%**

### New features & ergonomics

- **Raw JSON passthrough (`rfl::json::Raw`):** read/emit raw JSON subtrees without `rfl::Generic` trees or double-escaping.
- **CLI help generation (`rfl::cli::usage`):** generate `--help` text directly from any `rfl::cli::read` struct.
- **Enum wire-name control:** opt-in casing processors (`rfl::TransformEnumNames`), per-enum overrides (`rfl::EnumNames<E>`), and zero-allocation `std::string_view` in `rfl::string_to_enum`.
- **Public reflection primitives:** thin headers for `rfl::type_name<T>` and `rfl::StringLiteral` (with `+` and `Literal::name_view()`), avoiding `rfl::internal::`.
- **First-class JSON flags:** version-guarded `rfl::json::read_*` / `write_*` constants replacing `YYJSON_*` macros.
- **Cleaner JSON Schema:** `oneOf` for `rfl::TaggedUnion`, flattened `anyOf` for optional variants, plus `rfl::IntegerBounds` and `rfl::VariantsAsOneOf`.

### CMake & packaging

- **Drop-in subprojects:** CMake 3.20 floor, target-scoped C++20/23/26 and `SYSTEM` includes, and isolated warnings, linters, install, and CPack under `FetchContent`/`add_subdirectory`.
- **Clean symbol boundaries:** hides bundled `yyjson` in static builds (`0` leaked `yyjson_*` in consumer DSOs), supports external `yyjson`, exports `reflectcpp::headers`, and ships `THIRD_PARTY_NOTICES.md`.
- **Strict-warning clean:** zero warnings under `-Wall -Wextra -Werror -Wsign-conversion -Wextra-semi`, plus MSVC `/std:c++20` (`STL4038`) and `C4996` fixes.
