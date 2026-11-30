# Upstream PR Queue (`upstream-queue`)

Single-branch queue of **self-contained, reviewable PRs** for [`munich-data-engineering/reflect-cpp`](https://github.com/munich-data-engineering/reflect-cpp), drip-fed **1–2 PRs at a time** onto `upstream/main` in easiest-first, dependency-safe order. The queue shrinks as PRs merge upstream and grows as standalone fixes are added.

Speculative proposals stay on [`discuss/ssot`](https://github.com/clockblocker/reflect-cpp/tree/discuss/ssot) (stacked on `upstream-queue`); standalone bugfixes found there drop into this queue. Landable CMake onboarding PRs live here; dev-only `vcpkg` submodule removal stays parked on `discuss/ssot`.

> **Draft PR — do not merge wholesale.** Cherry-pick commits bottom-up onto `upstream/main`.
>
> **Code-generated — do not edit this PR description or its generated comments via GitHub UI or `gh`.** Edit [`queue/`](https://github.com/clockblocker/refl-cpp-workbench/tree/main/queue) in [`refl-cpp-workbench`](https://github.com/clockblocker/refl-cpp-workbench) and run `python3 wb.py queue sync --target all --git-dir .work/reflect-cpp/mirror.git`.
>
> <!-- jump-links -->

---

## Highlights

### Compile-time, binary size & runtime

All measurements vs. `upstream/main` on Linux (Clang 23.1.6 & GCC 13.4.0, `ccache` off) — full methodology, commands, and raw tables in [refl-cpp-workbench#34](https://github.com/clockblocker/refl-cpp-workbench/issues/34):

- **Real OSS builds:**
  - Full Release build time: `slang-server` **-8.8%** (`361 → 329 s`)
  - Peak RSS: `fanuc-libs` **-8.0%**
  - Reflection-heavy `.o` size: **-15% to -46%** across `slang-server`, `moqx`, `fanuc-libs`, and `wolf`
- **Synthetic wide-struct stress** ([`compile_stress_wide.cpp`](https://github.com/clockblocker/refl-cpp-workbench/blob/main/benchmarks/src/compile_stress_wide.cpp), 32–128 fields):
  - Object file size: **-75%** on Clang 23 Release (`4.44 → 1.11 MB`), **-31%** on GCC 13 Release
  - Compile time: **-17%** wall time (Clang 23 Release)
  - Peak RSS: **-12%** (Clang 23 Release)
- **Thin headers:** ~40,000 fewer preprocessed lines per TU when no format parser is included.
- **JSON read throughput:**
  - Small structs (`Record2`): **+10% to +23%** MB/s (Clang 23 / GCC 13)
  - Wide structs (`Record16`): **+14%** MB/s (GCC 13)
  - Write and large-document benchmarks: at parity

*Upcoming algorithmic-complexity optimizations ([refl-cpp-workbench#33](https://github.com/clockblocker/refl-cpp-workbench/issues/33)) will add their end-to-end numbers here once they join the queue.*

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
