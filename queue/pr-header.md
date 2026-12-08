# Upstream PR Queue (`upstream-queue`)

Single-branch queue of **small, single-concern, self-tested PRs** for [`munich-data-engineering/reflect-cpp`](https://github.com/munich-data-engineering/reflect-cpp), drip-fed **1–2 PRs at a time** onto `upstream/main` in easiest-first, dependency-safe order.

- **64 crisp PRs on `upstream/main` (`aaa991b5`):** **58 standalone PRs** directly on `main` + **6 minimal 1-hop children** (max DAG depth `1`, `0` base-drift, `-80.3%` diff churn vs. the pre-tighten 100-PR branch preserved on `archive/upstream-queue-100pr-pre-tighten` at `5bf0c600`).
- **Parked Phase-2 / RFC proposals:** Large TMP refactors (`#250`, `#251`, `#274`, `#313`–`#316`), speculative public APIs (`#23`, `#67`, `#236`–`#241`, `#261`), CMake packaging changes (`#253`, `#254`, `#256`), and full JSON engine prototypes (`#269`, `#321`) are parked as Draft PRs so this queue stays laser-focused on low-friction upstream merges.

<!-- tracked-bench:macos-arm64:start -->
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-macos-arm64-dark.svg?v=dc8fa1e0-c9fa875f">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-macos-arm64-light.svg?v=dc8fa1e0-c9fa875f">
  <img alt="Tracked A/B benchmark summary (macOS arm64: main 290bdb24 vs upstream-queue dc8fa1e0)" src="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-macos-arm64-dark.svg?v=dc8fa1e0-c9fa875f" width="728">
</picture>

*Historical 100-PR tracked A/B receipt (`290bdb24` → `dc8fa1e0`, Apple M1 macOS 27.2.1 `AppleClang 17.0.0`, Release, 2026-12-08) — [rollup receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7506680308) · detailed cross-platform tables collapsed in the **For Agents** comment below.*
<!-- tracked-bench:macos-arm64:end -->

> **Draft PR — do not merge wholesale.** Cherry-pick commits bottom-up onto `upstream/main`.
>
> **Self-tested PRs:** Every active PR in this queue includes its own focused unit test file(s) directly under `tests/<format>/` (auto-discovered via `GLOB_RECURSE`, zero `CMakeLists.txt` conflicts) so upstream CI exercises each PR out of the box. Tests for parked RFCs remain in [`refl-cpp-workbench/queue-tests/`](https://github.com/clockblocker/refl-cpp-workbench/tree/main/queue-tests).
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

- **Direct compact JSON writer (`#320`, 4 files, standalone on `main`):** **1.38× geomean** faster across 9 official & OSS consumer writes vs. `upstream-queue` (**1.07× faster** than hand-written zero-copy raw `yyjson`, winning 6/9: `person` **2.12×**, `fanuc-libs` **1.83×**, `slang-server` LSP **1.61×**, `licenses` **1.57×**, `citm` **1.31×**; `+1.4%` `.o`, 19/19 FNV-1a byte-for-byte parity — [`#67`](https://github.com/clockblocker/refl-cpp-workbench/issues/67)).
- **Surgical format & container wins (1 problem per PR):** O(D) `bson::Writer` deque stack (`#245`, **15.8×**), O(1) Cap'n Proto union `which()` (`#328`, **2.05×**), O(log M) FlexBuffers/CBOR/UBJSON key lookups (`#329` **21.8×**, `#330` **9.4×**, `#331` **9.5×**), `cli::Reader` `lower_bound` (`#332`, **1.38×**), XML lazy run-index (`#312`), Boost.Serialization `VectorOutputStreamBuf` (`#311`, **2.58×**), FlexBuffers single-buffer write (`#327`), Cap'n Proto numeric-list fast path (`#216`) + `VectorCharOutputStream` (`#263`), zero-alloc `Hex`/`Oct` parsing (`#303`), `MapReader`/`VectorReader` reserve + `emplace_hint` + `from_chars` (`#215`, `#304`, `#305`), `rfl::Generic` zero-copy moves (`#232`), `NamedTuple` rvalue moves (`#325`, **3.58×**), and `rfl::Object` transparent `string_view` lookups (`#310`).
- **Low-blast-radius compile-time hygiene:** Thin STL header diets (`#135`, `#266`, `#302`, `#326`), `num_fields` binary search (`#233`), `nth_element_t` / `field_names_t` (`#246`), `apply_to_fields` (`#126`, `#294`), `Tuple` positions/lambdas (`#229`), marker processors (`#308`), leaf-scalar processor dedup (`#290`), and `schema::Type` reserve + out-of-line move/variant constructors (`#257`, `#307`).
- **JSON Schema & packaging:** `oneOf` for `rfl::TaggedUnion` (`#212`), flattened `anyOf` for optional variants (`#227`), Avro/Cap'n Proto `Description`/`Deprecated` unwrapping (`#252`), and `THIRD_PARTY_NOTICES.md` (`#225`).

<!-- tracked-bench:linux-x86_64:start -->
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-linux-x86_64-dark.svg?v=b1e5d46d-82955981">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-linux-x86_64-light.svg?v=b1e5d46d-82955981">
  <img alt="Tracked A/B benchmark summary (Linux x86_64: main 290bdb24 vs upstream-queue b1e5d46d)" src="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/main/queue/assets/tracked-bench-linux-x86_64-dark.svg?v=b1e5d46d-82955981" width="728">
</picture>

*Historical 100-PR tracked A/B receipt (`290bdb24` → `b1e5d46d`, Ryzen 5 5600X Linux `Clang 23.1.6`, Release, 2026-12-08) — [rollup receipt](https://github.com/clockblocker/refl-cpp-workbench/issues/34#issuecomment-7500184016) · detailed cross-platform tables collapsed in the **For Agents** comment below.*
<!-- tracked-bench:linux-x86_64:end -->
