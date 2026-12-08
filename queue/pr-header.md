# Upstream PR Queue (`upstream-queue`)

Single-branch queue of **small, single-concern, prod-only PRs** for [`munich-data-engineering/reflect-cpp`](https://github.com/munich-data-engineering/reflect-cpp), drip-fed **1–2 PRs at a time** onto `upstream/main` in easiest-first, dependency-safe order.

- **67 crisp PRs on `upstream/main` (`aaa991b5`):** **60 standalone PRs** directly on `main` + **7 minimal 1-hop children** (max DAG depth `1`, `0` base-drift, **`+4,912 / -4,315` prod LOC** = `+597` net prod LOC across `include/` + `src/`; pre-tighten 100-PR branch preserved on `archive/upstream-queue-100pr-pre-tighten` at `5bf0c600`).
- **Parked Phase-2 / RFC proposals:** JSON I/O engine wave (standalone direct writer `#320`, hybrid JSON VM `#269`, streaming reader `#321`), large TMP refactors (`#250`, `#251`, `#274`, `#313`–`#316`), speculative public APIs (`#23`, `#67`, `#236`–`#241`, `#261`, `#264` Part B), and CMake packaging changes (`#253`, `#254`, `#256`) are parked as Draft PRs so Wave 1 stays strictly small, low-bloat, and easy to merge.

> **Draft PR — do not merge wholesale.** Cherry-pick commits bottom-up onto `upstream/main`.
>
> **External test suite ([`refl-cpp-workbench/queue-tests/`](https://github.com/clockblocker/refl-cpp-workbench/tree/main/queue-tests)):** All regression, edge-case, and scale unit tests live in `refl-cpp-workbench/queue-tests/` (leaving `upstream-queue` and each fork PR branch focused strictly on production library code + minimal existing-test CI compatibility edits). When an upstream maintainer requests focused tests on an individual PR, copy the linked file from `queue-tests/`.
>
> **Code-generated — do not edit this PR description or its generated comments via GitHub UI, `gh`, or `bgh`.** Edit [`queue/`](https://github.com/clockblocker/refl-cpp-workbench/tree/main/queue) in [`refl-cpp-workbench`](https://github.com/clockblocker/refl-cpp-workbench) and run `refl-wb queue sync` (or `python3 wb.py queue sync`).
>
> <!-- jump-links -->

---

## Highlights

### Correctness, safety & compiler hygiene

- **Open upstream PRs (5, fresh on `aaa991b5`):** MSVC 14.52 `decltype` fix (`#806`, 176/176 CI), public-header `-Wall -Wextra -Wsign-conversion -Wextra-semi` cleanup (`#803`), XML array/indent fix (`#800`), YAML recursive-alias guard (`#801`), and zero-alloc `std::string_view` `string_to_enum` (`#802`).
- **High-severity bugfixes ready to drip-feed:** `rfl::to_named_tuple` lvalue move bug (`#289`), `rfl::Object` moved-from cursor reset (`#310`), `rfl::OneOf` validation composition (`#211`), JSON `uint64` signed-wrap guard (`#132`), `std::byte` enum exclusion (`#272` with `ArrowTypes.hpp` header fix), signed bitflag MSB UB (`#287`), BSON UB & leak fixes (`#288`), Cap'n Proto `kj::Exception` -> `rfl::Error` safety (`#224`) + enum sanitization (`#271`) + `Vectorstring` (`#214`), YAML integer bounds (`#217`) + non-scalar keys (`#219`), `noexcept` terminate boundaries (`#220`), `ExtraFields` key collisions (`#221`), MSVC `STL4038`/`getenv_s`/64-bit enum fixes (`#213`, `#218`, `#226`), and swapped `ptr_*_tuple_t.hpp` header guards (`#323`).

### Runtime & compile-time speedups (small, surgical PRs)

- **Boilerplate deletion (`#333`, `-2,704` net LOC):** Deduplicates the 2,817-line C++20 `field_extractor` macro table in `get_ith_field_from_fake_object.hpp` directly onto `constexpr apply_to_fields_impl` (`#126`) + O(1) `FieldPtrPack`.
- **Surgical format & container wins (1 problem per PR):** O(D) `bson::Writer` deque stack (`#245`, **15.8×**), O(1) Cap'n Proto union `which()` (`#328`, **2.05×**), O(log M) FlexBuffers/CBOR/UBJSON key lookups (`#329` **21.8×**, `#330` **9.4×**, `#331` **9.5×**), `cli::Reader` `lower_bound` (`#332`, **1.38×**), XML lazy run-index (`#312`), Boost.Serialization `VectorOutputStreamBuf` (`#311`, **2.58×**), FlexBuffers single-buffer write (`#327`), Cap'n Proto numeric-list fast path (`#216`) + `VectorCharOutputStream` (`#263`), zero-alloc `Hex`/`Oct` parsing (`#303`), `MapReader`/`VectorReader` reserve + `emplace_hint` + `from_chars` (`#215`, `#304`, `#305`), `rfl::Generic` zero-copy moves (`#232`), `NamedTuple` rvalue moves (`#325`, **3.58×**), and `rfl::Object` transparent `string_view` lookups (`#310`).
- **Low-blast-radius compile-time & code-size wins:** Direct `yyjson` JSON Schema emitter & `to_schema.hpp` decoupling (`#268`, **-45% `libreflectcpp.a`**, **-70%+** schema runtime), cold error-formatter & schema-wrapper outlining dropping `<sstream>` from 9 core parsing headers (`#267`), `NamedTupleParser` `<= 4`-field inline gating (`#291`), thin STL header diets (`#135`, `#266`, `#302`, `#326`), `num_fields` binary search (`#233`), `nth_element_t` / `field_names_t` (`#246`), `apply_to_fields` (`#126`, `#294`), `Tuple` positions/lambdas (`#229`), marker processors (`#308`), leaf-scalar processor dedup (`#290`), and `schema::Type` reserve + out-of-line move/variant constructors (`#257`, `#307`).
- **JSON Schema & packaging:** `oneOf` for `rfl::TaggedUnion` (`#212`), flattened `anyOf` for optional variants (`#227`), Avro/Cap'n Proto `Description`/`Deprecated` unwrapping (`#252`), and `THIRD_PARTY_NOTICES.md` (`#225`).

<!-- tracked-bench:linux-x86_64:start -->
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-linux-x86_64-dark.svg?v=7270d004-0011987c">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-linux-x86_64-light.svg?v=7270d004-0011987c">
  <img alt="Tracked A/B benchmark summary (Linux x86_64: main aaa991b5 vs upstream-queue 7270d004)" src="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-linux-x86_64-dark.svg?v=7270d004-0011987c" width="728">
</picture>

*AMD Ryzen 5 5600X 6-Core Processor (12 cores, 22 GiB RAM), Ubuntu 22.04.1 LTS (kernel 6.18.33.2-microsoft-standard-WSL2) x86_64 · `Clang 23.1.6`, `Release` (`ccache=off`) · `aaa991b5` → `7270d004` (2026-12-09) — [rollup receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7521236679) · detailed cross-platform tables collapsed in the **For Agents** comment below.*
<!-- tracked-bench:linux-x86_64:end -->

<!-- tracked-bench:macos-arm64:start -->
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-macos-arm64-dark.svg?v=a9b6dc20-bef682d0">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-macos-arm64-light.svg?v=a9b6dc20-bef682d0">
  <img alt="Tracked A/B benchmark summary (macOS arm64: main aaa991b5 vs upstream-queue a9b6dc20)" src="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-macos-arm64-dark.svg?v=a9b6dc20-bef682d0" width="728">
</picture>

*Apple M1 (8 cores, 16 GiB RAM), macOS 27.2.1 (26B131) arm64 · `AppleClang 17.0.0`, `Release` (`ccache=off`) · `aaa991b5` → `a9b6dc20` (2026-12-08) — [rollup receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7529548184) · detailed cross-platform tables collapsed in the **For Agents** comment below.*
<!-- tracked-bench:macos-arm64:end -->
