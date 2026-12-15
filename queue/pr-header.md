# Upstream PR Queue (`upstream-queue`)

Single-branch queue of **73 small, prod-only PRs** on `upstream/main` (`aaa991b5`) for [`munich-data-engineering/reflect-cpp`](https://github.com/munich-data-engineering/reflect-cpp) — **64 standalone + 9 one-hop**, opened **1–2 PRs at a time** in easiest-first, dependency-safe order.

**Why these PRs exist:** Every fix, perf win, and API proposal in this effort (both here and in the parked design-heavy PRs) is driven by two concrete evidence suites:
- **Existing OSS consumers (7 repos, 34 verified workarounds in [`clockblocker/reflect-cpp#138`](https://github.com/clockblocker/reflect-cpp/issues/138)):** `NVIDIA/cuda-quantum`, `nvidia-holoscan/holoscan-sdk`, `openmoq/moqx`, `hudson-trading/slang-server`, `games-on-whales/wolf`, `munich-data-engineering/sqlgen`, and `FANUC-CORPORATION/fanuc_driver`.
- **Potential adopters — held-out migration PoCs (6 popular C++ projects ported onto `reflect-cpp` to surface real migration blockers):** [`clockblocker/solidity`](https://github.com/clockblocker/solidity/pulls), [`clockblocker/transmission`](https://github.com/clockblocker/transmission/pulls), [`clockblocker/obs-websocket`](https://github.com/clockblocker/obs-websocket/pulls), [`clockblocker/osmium-tool`](https://github.com/clockblocker/osmium-tool/pulls), [`clockblocker/ccache`](https://github.com/clockblocker/ccache/pulls), and [`clockblocker/cppcheck`](https://github.com/clockblocker/cppcheck/pulls).

Design-heavy proposals (JSON I/O engine wave, large TMP refactors, invasive wrapper/default rewrites, `rfl::ErrorKind`, `rfl::json::Raw`, `<rfl/nlohmann.hpp>`, dev-only `vcpkg` submodule removal) stay parked on [`discuss/ssot`](https://github.com/clockblocker/reflect-cpp/tree/discuss/ssot) and individual Draft PRs so this branch stays small, low-bloat, and easy to review.

<!-- tracked-bench:linux-x86_64:start -->
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-linux-x86_64-dark.svg?v=c73e8a58-6399c47b">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-linux-x86_64-light.svg?v=c73e8a58-6399c47b">
  <img alt="Tracked A/B benchmark summary (Linux x86_64: main aaa991b5 vs upstream-queue c73e8a58)" src="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-linux-x86_64-dark.svg?v=c73e8a58-6399c47b" width="728">
</picture>

*AMD Ryzen 5 5600X 6-Core Processor (12 cores, 22 GiB RAM), Ubuntu 22.04.1 LTS (kernel 6.18.33.2-microsoft-standard-WSL2) x86_64 · `Clang 23.1.6`, `Release` (`ccache=off`) · `aaa991b5` → `c73e8a58` (2026-12-09) — [rollup receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7549557170) · detailed cross-platform tables collapsed in the **For Agents** comment below.*
<!-- tracked-bench:linux-x86_64:end -->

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

- **5 open upstream PRs (fresh on `aaa991b5`):** `rfl::OneOf` validation composition fix, `rfl::to_named_tuple` lvalue move fix, XML array/indent fix, YAML recursive-alias guard, and zero-alloc `string_to_enum` (MSVC 14.52 `decltype` fix and public-header warning cleanup merged upstream).
- **UB, safety & portability fixes:** `rfl::to_named_tuple` lvalue move bug, `rfl::Object` moved-from cursor reset, `rfl::OneOf` validation composition, JSON `uint64` wrap guard, `std::byte` enum exclusion, signed bitflag MSB UB, BSON UB/leaks, Cap'n Proto `kj::Exception` → `rfl::Error`, YAML integer bounds & non-scalar keys, `noexcept` boundaries, `ExtraFields` key collisions, swapped header guards, and MSVC `STL4038`/`getenv_s`/64-bit enum fixes.
- **Public reflection & JSON Schema:** Thin public `rfl::type_name<T>()` and `rfl::StringLiteral` headers (replacing `rfl::internal::*` reach-ins), `oneOf` for `rfl::TaggedUnion`, flattened `anyOf` for optional variants, opt-in `rfl::IntegerBounds` and `rfl::VariantsAsOneOf`, and Avro/Cap'n Proto `Description`/`Deprecated` unwrapping.
- **CMake subproject & packaging:** CMake 3.20 floor, target-scoped `cxx_std_20` and `SYSTEM` includes, warning/linter/install/vcpkg isolation under `FetchContent`/`add_subdirectory`, hidden bundled `yyjson` visibility + external `yyjson` support, `reflectcpp::headers` interface target, and `THIRD_PARTY_NOTICES.md`.



