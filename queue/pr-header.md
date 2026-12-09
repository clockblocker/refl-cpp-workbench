# Upstream PR Queue (`upstream-queue`)

Single-branch queue of **73 small, prod-only PRs** on `upstream/main` (`aaa991b5`) for [`munich-data-engineering/reflect-cpp`](https://github.com/munich-data-engineering/reflect-cpp) — **64 standalone + 9 one-hop**, `+913` net prod LOC (`+5,304 / -4,391`), opened **1–2 PRs at a time** in easiest-first, dependency-safe order.

Design-heavy proposals (JSON I/O engine wave, large TMP refactors, invasive wrapper/default rewrites, dev-only `vcpkg` submodule removal) stay parked on [`discuss/ssot`](https://github.com/clockblocker/reflect-cpp/tree/discuss/ssot) so this branch stays small, low-bloat, and easy to review.

<!-- tracked-bench:macos-arm64:start -->
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-macos-arm64-dark.svg?v=a9b6dc20-4c4cda86">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-macos-arm64-light.svg?v=a9b6dc20-4c4cda86">
  <img alt="Tracked A/B benchmark summary (macOS arm64: main aaa991b5 vs upstream-queue a9b6dc20)" src="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-macos-arm64-dark.svg?v=a9b6dc20-4c4cda86" width="728">
</picture>

*Apple M1 (8 cores, 16 GiB RAM), macOS 27.2.1 (26B131) arm64 · `AppleClang 17.0.0`, `Release` (`ccache=off`) · `aaa991b5` → `a9b6dc20` (2026-12-08) — [rollup receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7529548184) · detailed cross-platform tables collapsed in the **For Agents** comment below.*
<!-- tracked-bench:macos-arm64:end -->

<!-- tracked-bench:linux-x86_64:start -->
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-linux-x86_64-dark.svg?v=353566d5-7193c6f5">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-linux-x86_64-light.svg?v=353566d5-7193c6f5">
  <img alt="Tracked A/B benchmark summary (Linux x86_64: main aaa991b5 vs upstream-queue 353566d5)" src="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-linux-x86_64-dark.svg?v=353566d5-7193c6f5" width="728">
</picture>

*AMD Ryzen 5 5600X 6-Core Processor (12 cores, 22 GiB RAM), Ubuntu 22.04.1 LTS (kernel 6.18.33.2-microsoft-standard-WSL2) x86_64 · `Clang 23.1.6`, `Release` (`ccache=off`) · `aaa991b5` → `353566d5` (2026-12-09) — [rollup receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7546877474) · detailed cross-platform tables collapsed in the **For Agents** comment below.*
<!-- tracked-bench:linux-x86_64:end -->

*Note: the macOS arm64 chart above is from `a9b6dc20` (pre-CMake/reflection/schema additions); detailed cross-platform tables remain in the **For Agents** comment below.*

> **Draft PR — do not merge wholesale.** Cherry-pick commits bottom-up onto `upstream/main`.
>
> **External test suite:** Regression and scale tests live in [`refl-cpp-workbench/queue-tests/`](https://github.com/clockblocker/refl-cpp-workbench/tree/main/queue-tests) to keep PR diffs focused on production library code; copy per-PR tests on maintainer request.
>
> **Generated from [`queue/`](https://github.com/clockblocker/refl-cpp-workbench/tree/main/queue)** — edit there and run `refl-wb queue sync` (do not edit via GitHub UI, `gh`, or `bgh`).
>
> <!-- jump-links -->

---

## Highlights

### Compile-time & binary size

- **Direct `yyjson` JSON Schema & cold-path outlining:** Direct `yyjson` schema emission decouples `to_schema.hpp` (**-44.9% `libreflectcpp.a`**, **-73.8%** `slang-server` schema runtime), paired with out-of-line cold error formatters dropping `<sstream>` from 9 core parsing headers and `<= 4`-field `NamedTupleParser` inline gating.
- **Macro boilerplate deletion (`-2,704` net LOC):** Replaces the 2,817-line C++20 `field_extractor` macro table in `get_ith_field_from_fake_object.hpp` with `constexpr apply_to_fields_impl` and O(1) `FieldPtrPack`.
- **Header & TMP diets:** Thinner STL includes, binary-search `num_fields`, cheaper `nth_element_t` / `field_names_t` / `Tuple` / `schema::Type`, and leaf-scalar processor deduplication.

### Runtime & format speedups

- **Algorithmic fixes across formats:** O(D) BSON writer stack (**15.8×**), O(1) Cap'n Proto union `which()` (**2.05×**), O(log M) FlexBuffers / CBOR / UBJSON lookups (**9×–22×**), `cli::Reader` binary search (**1.38×**), and lazy XML run-indexing.
- **Allocation & copy reductions:** `VectorOutputStreamBuf` for Boost.Serialization (**2.58×**), single-buffer FlexBuffers writes, Cap'n Proto numeric-list fast path, zero-alloc `Hex`/`Oct` and `string_to_enum`, and `MapReader`/`VectorReader` reserve + `from_chars`.
- **Zero-copy containers:** `NamedTuple` rvalue moves (**3.58×**), `rfl::Generic` moves, and transparent `std::string_view` lookups in `rfl::Object`.

### Correctness, ergonomics & CMake packaging

- **5 open upstream PRs (fresh on `aaa991b5`):** MSVC 14.52 `decltype` fix (`176/176` CI), public-header `-Wall -Wextra -Wsign-conversion -Wextra-semi` cleanup, XML array/indent fix, YAML recursive-alias guard, and zero-alloc `string_to_enum`.
- **UB, safety & portability fixes:** `rfl::to_named_tuple` lvalue move bug, `rfl::Object` moved-from cursor reset, `rfl::OneOf` validation composition, JSON `uint64` wrap guard, `std::byte` enum exclusion, signed bitflag MSB UB, BSON UB/leaks, Cap'n Proto `kj::Exception` → `rfl::Error`, YAML integer bounds & non-scalar keys, `noexcept` boundaries, `ExtraFields` key collisions, swapped header guards, and MSVC `STL4038`/`getenv_s`/64-bit enum fixes.
- **Public reflection & JSON Schema:** Thin public `rfl::type_name<T>()` and `rfl::StringLiteral` headers (replacing `rfl::internal::*` reach-ins), `oneOf` for `rfl::TaggedUnion`, flattened `anyOf` for optional variants, opt-in `rfl::IntegerBounds` and `rfl::VariantsAsOneOf`, and Avro/Cap'n Proto `Description`/`Deprecated` unwrapping.
- **CMake subproject & packaging:** CMake 3.20 floor, target-scoped `cxx_std_20` and `SYSTEM` includes, warning/linter/install/vcpkg isolation under `FetchContent`/`add_subdirectory`, hidden bundled `yyjson` visibility + external `yyjson` support, `reflectcpp::headers` interface target, and `THIRD_PARTY_NOTICES.md`.
