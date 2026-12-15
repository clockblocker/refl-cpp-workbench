> *AI-authored below this line.*

## An alternative engine for `yyjson`

Replaces the hot path of `rfl::json::read`, `rfl::json::write`, and (via Stack +1 [`#351`](https://github.com/clockblocker/reflect-cpp/pull/351)) `rfl::Generic` with a single-pass compile-time-specialized zero-DOM engine (`DirectJsonReader`, `DirectJsonWriter`, `DirectJsonPrimitives`, `DirectJsonBuf`) built atop a format-agnostic Layer A reflection foundation ([`#354`](https://github.com/clockblocker/reflect-cpp/pull/354)), falling back automatically to `yyjson` for non-default flags, syntax/complex-schema diagnostics, and exotic shapes while preserving exact byte-for-byte wire parity (`40/40` + `12/12` golden FNV-1a hashes).

![Overall performance vs main and Glaze](https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/bfafc0f1a19e5781a34901b95e4b153951fcea5d/benchmarks/json-maxxing/charts/overall_perf.png)

![Consumer workflow performance](https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/bfafc0f1a19e5781a34901b95e4b153951fcea5d/benchmarks/json-maxxing/charts/consumer_workflows.png)

> **Decomposed 12-PR Main Stack + 1 Optional Side Compat PR (Round 6 Two-Layer Split):**
> - **Layer A ([`clockblocker/reflect-cpp#354`](https://github.com/clockblocker/reflect-cpp/pull/354), `perf-queue/8-direct-core-foundation`, HEAD `52b92a3aeb78`):** Format-agnostic `rfl::internal::direct::{TypeTraits,StructMeta,KeyHash}` (`+1,966` engine LOC, 0 JSON, 0 `Parser_default.hpp`), replacing recursive `std::tie` / `std::tuple<std::optional<...>...>` with flat `DirectFieldPtrs` & depth-1 `DirectFlatSlots` — cutting `wide128` Clang `-O2` compile time **`5.72 s → 3.85 s` (`-32.7%`, faster than `V1_uq` `3.95 s`!)** and Peak RSS **`750 → 429 MB` (`-42.8%`)**.
> - **Layer B Core ([`clockblocker/reflect-cpp#335`](https://github.com/clockblocker/reflect-cpp/pull/335), `perf/json-maxxing`, HEAD `3f03f21cc893`):** Slimmed from `6,365` to **15 files / `+4,706 / -58` raw engine LOC** (`+2,599` tests, `+48` docs; **0 lines modified** in pre-existing `rfl/*.hpp`, `Writer.hpp`, `Writer.cpp`, or `is_atomic.hpp`; `DirectJsonTraits.hpp` decoupled from `Parser_default.hpp` via a 12-line `DirectJsonLegacyHooks` seam; `<immintrin.h>` isolated in `.cpp` cutting `-mavx2` header bloat by `-27.1K` PP LOC; `DirectJsonBuf::to_string_large` eliminates the x86-64 ERMS 4K-aliasing cliff on `>= 64 KiB` outputs). Standalone Core [`#335`](https://github.com/clockblocker/reflect-cpp/pull/335) delivers **`2.254×`** on 40w (`2.536×` real consumers, **`-41.2%`** `libreflectcpp.a` vs `main`) and **`2.220×`** on 12w held-out adopters.
> - **Stack +1/+2/+3 ([`#351`](https://github.com/clockblocker/reflect-cpp/pull/351) → [`#352`](https://github.com/clockblocker/reflect-cpp/pull/352) → [`#353`](https://github.com/clockblocker/reflect-cpp/pull/353), full-stack tip `aba328e2af25`):** Brings the full stack to **`2.802×`** on 40w (`3.531×` real consumers), **`2.459×`** on 12w held-out adopters (compiling faster than `upstream/main`: `33.84 s` vs `34.71 s`), and **`1.291×`–`1.340×`** faster overall than `stephenberry/glaze` (**`29/30`** wins vs `Glaze_strict` in **both** 1-arg alloc and 2-arg reuse, sweeping **`14/14` writes** in both modes, and **`18/21`** on Glaze's In-Repo suite sweeping **`11/11` reads**!).
> - **Optional Side Compat PR ([`clockblocker/reflect-cpp#355`](https://github.com/clockblocker/reflect-cpp/pull/355), `compat/json-legacy-dom-parser-hooks`, HEAD `0bcd827fc3e9`):** Self-contained `+319` engine LOC opt-in compatibility header for v0.x users specializing legacy DOM `rfl::parsing::Parser<rfl::json::Reader, rfl::json::Writer, BuiltinOrAgg>` or relying on speculative destructor/move-count detection.

### Stack Navigation & Exact LOC Breakdown

| Layer | PR | Branch | HEAD | Files | Engine LOC (`+`/`-`) | Test LOC | Doc LOC | Scope |
| :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: | :--- |
| Layer 2 (base) | [`clockblocker/reflect-cpp#339`](https://github.com/clockblocker/reflect-cpp/pull/339) | `perf-queue/1-lazy-zero-alloc-error` | `09e8a0cab885` | 3 | `+376 / -71` | `+0` | `+0` | Lazy zero-alloc `rfl::Error` (drops `<memory>`/`<ostream>` from 233 headers via `MatGuard`) |
| Layer 2 | [`clockblocker/reflect-cpp#340`](https://github.com/clockblocker/reflect-cpp/pull/340) | `perf-queue/2-flat-lazy-object-index` | `0d3bea9afa8e` | 2 | `+324 / -42` | `+61` | `+0` | Flat lazy open-addressing `rfl::Object` index + zero-copy `find_ptr` |
| Layer 2 | [`clockblocker/reflect-cpp#341`](https://github.com/clockblocker/reflect-cpp/pull/341) | `perf-queue/3-generic-ptr-reader-fast-writer` | `22c49e39ccae` | 6 | `+433 / -7` | `+226` | `+0` | `generic::PtrReader` + `FastWriter` |
| Layer 2 | [`clockblocker/reflect-cpp#342`](https://github.com/clockblocker/reflect-cpp/pull/342) | `perf-queue/4-variant-lazy-probe-errors` | `c6985cb53d19` | 18 | `+456 / -143` | `+364` | `+0` | `VariantProbeGuard` zero-alloc variant probing |
| Layer 2 | [`clockblocker/reflect-cpp#348`](https://github.com/clockblocker/reflect-cpp/pull/348) | `perf-queue/5-fast-field-names` | `0b545c2f48de` | 5 | `+1,099 / -100` | `+260` | `+0` | Value-level `DirectFieldNames` + standalone `FieldNameCache.hpp` split (incl. Clang `operator<<`/`>>`/`->` local-struct field-name parsing fix) |
| Layer 2 | [`clockblocker/reflect-cpp#349`](https://github.com/clockblocker/reflect-cpp/pull/349) | `perf-queue/6-noexcept-and-json-io` | `e96b41ffd140` | 21 | `+478 / -156` | `+475` | `+0` | Conditional `noexcept` wrappers, P0 `rfl::Variant` valueless double-free/`swap()` fix, `Writer.hpp` empty `string_view` & `Deprecated.hpp` header trim, live wired chunked JSON stream I/O & `write(obj, std::string&)` |
| Layer 2 | [`clockblocker/reflect-cpp#350`](https://github.com/clockblocker/reflect-cpp/pull/350) | `perf-queue/7-fast-numconv` | `f010dca3a422` | 4 | `+1,768 / -0` | `+312` | `+0` | Format-agnostic `rfl::internal::numconv` (Schubfach, Eisel-Lemire, `strtod_l` locale-safe fallback, branchless itoa, SWAR atoi) |
| **Layer A** | **[`clockblocker/reflect-cpp#354`](https://github.com/clockblocker/reflect-cpp/pull/354)** | **`perf-queue/8-direct-core-foundation`** | **`52b92a3aeb78`** | **4** | **`+1,966 / -0`** | **`+219`** | **`+0`** | **Format-agnostic `rfl::internal::direct::{TypeTraits,StructMeta,KeyHash}` (`DirectFieldPtrs`, depth-1 `DirectFlatSlots`, `nth_element_t`; 0 JSON, 0 `Parser_default.hpp`)** |
| **Layer B (Core)** | **[`clockblocker/reflect-cpp#335`](https://github.com/clockblocker/reflect-cpp/pull/335)** | **`perf/json-maxxing`** | **`3f03f21cc893`** | **15** | **`+4,706 / -58`** | **`+2,599`** | **`+48`** | **Lean zero-DOM Direct JSON Engine (`DirectJsonTraits`/`KeyHash`/`Primitives`/`Buf`/`Reader`/`ReaderVariants`/`Writer`; 12L `DirectJsonLegacyHooks` seam, 0 `<immintrin.h>` in headers, 4K-alias-free `to_string_large`)** |
| Stack +1 | [`clockblocker/reflect-cpp#351`](https://github.com/clockblocker/reflect-cpp/pull/351) | `perf/json-direct-generic` | `8c239d8ab6f2` | 8 | `+651 / -8` | `+393` | `+0` | Zero-DOM `DirectGeneric` reader & writer (forward-declared `DirectJsonBuf`, `34.8K` PP LOC, 0 banned headers) |
| Stack +2 | [`clockblocker/reflect-cpp#352`](https://github.com/clockblocker/reflect-cpp/pull/352) | `perf/json-fast-struct-writers` | `92d04ae10a59` | 3 | `+760 / -55` | `+226` | `+0` | `DirectJsonFastWriters` single-ensure flat-struct & bounded-vector writers ($O(1)$ `dyn_rem`, inline float `kInlineF64`, cold rewind fallback) |
| Stack +3 | [`clockblocker/reflect-cpp#353`](https://github.com/clockblocker/reflect-cpp/pull/353) | `perf/json-fast-error-and-micro` | `aba328e2af25` | 5 | `+510 / -24` | `+221` | `+33` | `DirectJsonFastError` zero-DOM `NoExtraFields`/`FailFast`, direct-target `read_leaf_struct_seq`, GeoJSON `[double,double]` pair reader |
| *Optional Compat* | [`clockblocker/reflect-cpp#355`](https://github.com/clockblocker/reflect-cpp/pull/355) | `compat/json-legacy-dom-parser-hooks` | `0bcd827fc3e9` | 4 | `+319 / -0` | `+561` | `+0` | *Optional v0.x side PR*: `DirectJsonLegacyHooks.hpp` for legacy `Parser<json::Reader, json::Writer, BuiltinOrAgg>` & speculative user-dtor/move-count detection |

- **Upstream queue prerequisite:** [`clockblocker/reflect-cpp#209`](https://github.com/clockblocker/reflect-cpp/pull/209) (`origin/upstream-queue` @ `c53e99613fb0`, including the `include/rfl/atomic/is_atomic.hpp` `ExtraFields`/reflector `PROBE-NEW1` fix also applied to [`clockblocker/reflect-cpp#294`](https://github.com/clockblocker/reflect-cpp/pull/294) @ `2864331cc0ba`).
- **Benchmarks, 3-tier `#103` conformance suite, 9 JSON receipts & chart script (`plot_pr_charts.py`):** [`clockblocker/refl-cpp-workbench#69`](https://github.com/clockblocker/refl-cpp-workbench/pull/69)
- **30-round measurement receipt:** [`clockblocker/refl-cpp-workbench#68`](https://github.com/clockblocker/refl-cpp-workbench/issues/68)
- **Speculative packet probing (`rfl::NoExtraFields` + `rfl::FailFast`, Stack +3 [`#353`](https://github.com/clockblocker/reflect-cpp/pull/353)):** default `rfl::json::read` ignores unknown keys (`22.64 us → 2.07 us`, **`10.93×`** vs `main`); plain `rfl::NoExtraFields` validates full syntax and collects all unexpected/missing-field errors zero-DOM (`71.10 us → 13.94 us`, **`5.10×`** vs `main` / **`3.10×`** vs `V1_uq`); adding `rfl::FailFast` aborts immediately on the first unexpected key without scanning the remaining payload on the default `flag == 0` direct JSON fast path for eligible root structs (`9.04 us → 0.88 us`, **`10.27×`** vs `main` `FailFast` and **`80.8×`** vs `main` `NoExtraFields`; documented in `docs/content/processors.md`).

<details open>
<summary><strong>Q&amp;A: Is <code>yyjson</code> still needed? Why is this faster than <code>yyjson</code>?</strong></summary>

### Is `yyjson` still needed?

**Not really** — it is kept here for public API compatibility and cold fallbacks, but it could be removed.

- **Public API (breaking change to drop):** `yyjson_read_flag` / `yyjson_write_flag` (`rfl::json::pretty`), `yyjson_val*` (`Reader::InputVarType`, `from_json_obj`, custom `Parser` specializations), and `Writer::doc()`.
- **Cold fallbacks:** non-zero flags (`pretty`, comments, trailing commas), syntax and complex-schema diagnostics, `to_schema`, and non-direct shapes (`> 128` fields, `NoFieldNames`, `AddTagsToVariants`, `AddNamespacedTagsToVariants`, `AllowRawPtrs` on reads — supported directly on writes, `rfl::NamedTuple`, and embedded custom-`Parser` fields; legacy aggregate `Parser<json::Reader, json::Writer, BuiltinOrAgg>` overrides are supported via optional side PR [`#355`](https://github.com/clockblocker/reflect-cpp/pull/355)).
- **Future removal:** `rfl::internal::numconv` ([`#350`](https://github.com/clockblocker/reflect-cpp/pull/350)), Layer A `rfl::internal::direct` ([`#354`](https://github.com/clockblocker/reflect-cpp/pull/354)), and `DirectJsonPrimitives` ([`#335`](https://github.com/clockblocker/reflect-cpp/pull/335)) already replace `yyjson`'s hot-path algorithms (AVX2/SSE2/NEON/SWAR string scan/escape, strict UTF-8/surrogates, Eisel-Lemire float parse, exact-parity Schubfach float format); dropping `yyjson` in a future major release only needs a pretty-printer, direct `to_schema`, native syntax/multi-error diagnostics, and replacing the `yyjson_*` API types.

### `yyjson` is already fast — why is this 2×–13× faster?

Same algorithmic floor (SIMD/SWAR string scan/escape, Eisel-Lemire, compact scalar `kDigits200` Schubfach, 4-digit `itoa`), minus everything a generic C DOM is forced to do:

- **One pass, zero DOM:** `yyjson` allocates a full DOM (`yyjson_doc` / 24 B `yyjson_mut_val` nodes), copies keys and strings into its pool, then walks everything a second time. `DirectJsonReader` reads directly from `std::string_view` into C++ fields, and `DirectJsonWriter` formats once into a single-frame `DirectJsonBuf`: `rfl::json::write(obj, out)` writes **directly** into reused non-aliasing `out.data()` when `out.size() >= 4096` (spilling out-of-capacity growth to TLS scratch and finalizing once via legal C++23 `resize_and_overwrite` / C++20 `assign` or a 2-instruction iterator-range `erase`), while 1-arg `write(obj)` stages in `alignas(64) stack_[4096]` or a re-entrancy-safe TLS scratch buffer (`+2048 B` offset + out-of-line 1 KiB chunked `to_string_large()` for `>= 64 KiB` outputs, eliminating the 10×–15× x86-64 ERMS 4K-aliasing cliff on `brk`-heap copies).
- **Compile-time schema knowledge:**
  - *Writes:* `consteval`-baked `,"key":` `memcpy` + upfront headroom checks per flat struct/array ([`#352`](https://github.com/clockblocker/reflect-cpp/pull/352)).
  - *Reads:* declaration-order `memcmp` fast path (falling back to a `consteval` open-addressed `.rodata` hash table `kHashTable` in Layer A `KeyHash` when out of order), type-directed scalar parsing, 1-cycle leading-byte token masks to prune untagged `Variant` alternatives, grammar-only skipping of unknown fields, and immediate zero-DOM unknown-key rejection under `rfl::NoExtraFields, rfl::FailFast` ([`#353`](https://github.com/clockblocker/reflect-cpp/pull/353), on the default `flag == 0` direct JSON fast path for eligible root structs).
- **`rfl::Generic` without reflection tax:** `main` deserialized `Generic` by probing `std::variant` alternatives with heap-allocated `Error` strings on misses and linearly scanned `rfl::Object` keys; `DirectGeneric` ([`#351`](https://github.com/clockblocker/reflect-cpp/pull/351)) + [`#339`](https://github.com/clockblocker/reflect-cpp/pull/339)–[`#342`](https://github.com/clockblocker/reflect-cpp/pull/342) eliminate both.

</details>

<details>
<summary><strong>Core <code>#335</code> Standalone vs Full Stack +3, Compile-Time &amp; <code>bssan</code> Audit, Real-World Citations &amp; Full Tables</strong></summary>

### Structural before / after

```text
// Before (upstream/main — two-pass generic DOM + heap-allocating errors):
write: struct -> ptr_named_tuple -> yyjson_mut_doc (24B/node + strncpy keys/vals)
              -> yyjson_mut_write_opts (malloc) -> copy to std::string -> free x2

read:  json_sv -> yyjson_read_opts (16B/token DOM + strbuf) -> Parser/ViewReader
               -> key lookup + Result<T> per field + string copy -> free DOM

// After (Round 6 Two-Layer Direct Engine — Layer A #354 + Layer B #335 + Stack +1..+3):
write: struct -> Layer A DirectFieldPtrs/StructMeta -> DirectJsonWriter (+ #352 DirectJsonFastWriters:
               consteval baked ,"key": memcpy + SIMD/SWAR escaper + Schubfach / 4-digit itoa into
               DirectJsonBuf: direct into reused std::string& >= 4 KiB, stack/TLS scratch, or
               4K-alias-free 1 KiB chunked to_string_large() for >= 64 KiB)

read:  json_sv -> Layer A DirectFieldPtrs/DirectFlatSlots/KeyHash -> DirectJsonReader (+ #351 DirectGeneric
               + #353 DirectJsonFastError: straight-line memcmp or consteval open-addressed .rodata
               kHashTable + 1-shot SIMD/SWAR string scan + Eisel-Lemire/SWAR numbers directly into fields)
               -> cold yyjson fallback only for syntax/complex-schema diagnostics or non-zero flags
```

### Core `#335` Standalone (`3f03f21cc893`) vs Full Stack +3 (`aba328e2af25`)

Measured side-by-side (30 cyclic rounds, core 0, `results/core335_vs_stack3_40w_30r.json` and `results/core335_vs_stack3_gp12_30r.json`):

| Bucket | `V0_main` (`aaa991b54d21`) | Core [`#335`](https://github.com/clockblocker/reflect-cpp/pull/335) Standalone (`3f03f21cc893`) | Full Stack +3 [`#353`](https://github.com/clockblocker/reflect-cpp/pull/353) (`aba328e2af25`) | Primary Delta Drivers (`#351`–`#353`) |
| :--- | ---: | ---: | ---: | :--- |
| **40w All** | 1.000× | **2.254×** | **2.772×** | `#351` `DirectGeneric`, `#352` flat/bounded writers, `#353` leaf straight-line & GeoJSON pair reader |
| 40w Reads | 1.000× | **1.958×** | **2.416×** | `#351` (`slang_lsp_rpc_read`, `moqx_schema`, `holoscan`), `#353` (`record16_read`, `canada_read`, `citm_read`) |
| 40w Writes | 1.000× | **2.634×** | **3.228×** | `#351` (`slang_lsp_rpc_write`, `holoscan`, `wolf_openapi`), `#352` (`canada_write`, `record16_write`, `glaze_abc_write`) |
| 40w Real-Consumers | 1.000× | **2.536×** | **3.529×** | `#351` `DirectGeneric` drives `2.2×–3.1×` on `slang`/`moqx`/`holoscan`/`wolf_openapi` |
| 40w Official (+ synthetic) | 1.000× | **1.934×** | **2.072×** | `#352` + `#353` |
| 40w Glaze-Published | 1.000× | **2.016×** | **2.038×** | Core `#335` + Stack +2/`+3` |
| **12w Held-Out Adopters (All)** | 1.000× | **2.220×** | **2.442×** | `#351` (`obs_ws_frames_read` `8.74× → 12.52×`), `#352` + `#353` (`osmium`, `transmission`, `solidity`) |
| 12w Held-Out Adopters (Reads) | 1.000× | **2.222×** | **2.424×** | `#351` + `#353` |
| 12w Held-Out Adopters (Writes) | 1.000× | **2.218×** | **2.461×** | `#351` + `#352` |
| `libreflectcpp.a` | 1,498.2 KiB | **881.6 KiB (-41.2%)** | **945.3 KiB (-36.9%)** | Both dramatically smaller than `V0_main` |

### Compile-Time & `bssan` Header-Weight Overhaul (Round 5 → Round 6)

- **`bssan` Pass 1 (`-H -E -P`, `--no-cache`, default & `--preset avx2`):**
  - **`-mavx2` `<immintrin.h>` blowup eliminated:** `rfl/json.hpp` stays identical at `121,294` PP LOC under both default and `-mavx2` (down from `148,395` in R5, **`-27,101` PP LOC**); `DirectJsonPrimitives.hpp` drops `74,579 → 25,944` PP LOC under `-mavx2` (`-65.2%`); `DirectJsonBuf.hpp` drops `92,114 → 26,112` PP LOC (`-71.7%`); `DirectGeneric.hpp` drops `92,717 → 34,826` PP LOC (`-62.4%`, `clean` — 0 banned headers).
  - **`DirectJsonTraits.hpp` decoupled from `Parser_default.hpp`:** `107,280 → 85,258` PP LOC (`-22,022`, zero `<codecvt>`, `<filesystem>`, `<format>`, `<iomanip>`, `<istream>`, `<locale>`, `<sstream>`).
  - **`rfl/internal/Error.hpp` (`#339`):** `42,681 → 32,215` PP LOC (`clean` — drops `<memory>` / `<ostream>` from 233 headers).
- **Single-TU `-j1` Compile-Time & Peak-RSS A/B (Clang 23.1.6 & GCC 13.4.0, `V1_uq` `c53e9961` vs Round 5 vs Round 6):**

| Single-TU Case | `V1_uq` (`c53e9961`) | R5 `Stack +3` | R6 `Core #335` | R6 `Stack +3` | R6 `Stack +3` vs `V1_uq` |
| :--- | ---: | ---: | ---: | ---: | ---: |
| `minimal_hdr` Clang `-O2 -mavx2` | 1.21 s / 213 M | 1.42 s / 243 M | 1.41 s / 221 M | **1.35 s / 223 M** | +11.5% (0 AVX2 RSS blowup) |
| `minimal_hdr` GCC `-O2 -mavx2` | 1.52 s / 279 M | 2.05 s / 361 M | 1.65 s / 313 M | **1.69 s / 315 M** | +11.1% (`-360 ms` vs R5) |
| `wide64` Clang `-O2` | 2.49 s / 326 M / 177 K | 3.34 s / 408 M / 307 K | 2.56 s / 316 M / 203 K | **2.74 s / 320 M / 239 K** | +10.3% (**`-6 M` RSS below `V1_uq`**) |
| `wide64` GCC `-O2` | 3.75 s / 395 M / 210 K | 5.93 s / 470 M / 391 K | 4.00 s / 411 M / 218 K | **4.45 s / 431 M / 261 K** | +18.6% (`-25.0%` time vs R5) |
| `wide128` Clang `-O2` | 3.95 s / 490 M / 318 K | 5.72 s / 750 M / 381 K | 3.90 s / 426 M / 334 K | **3.85 s / 429 M / 334 K** | **-2.5% faster & `-61 M` RSS below `V1_uq`!** |
| `wide128` GCC `-O2` | 6.18 s / 487 M / 359 K | 9.71 s / 647 M / 515 K | 6.90 s / 537 M / 399 K | **6.63 s / 552 M / 399 K** | +7.3% (`-31.7%` time vs R5) |
| `inrepo_discord` Clang `-O3` | 5.02 s / 469 M / 596 K | 6.26 s / 542 M / 790 K | 5.55 s / 439 M / 751 K | **5.79 s / 444 M / 784 K** | +15.4% (**`-25 M` below `V1_uq`, `-54 M` below Glaze**) |
| `inrepo_discord` GCC `-O2` | 8.03 s / 577 M / 555 K | 11.97 s / 675 M / 812 K | 10.14 s / 643 M / 743 K | **11.01 s / 650 M / 801 K** | +37.1% (`-0.96 s` vs R5) |

### Real-world OSS consumer citations

| Project | Kind | Location | Concrete pain solved |
| :--- | :--- | :--- | :--- |
| `hudson-trading/slang-server` | Existing consumer | [`JsonRpcServer.h#L53-L132`](https://github.com/hudson-trading/slang-server/blob/1b413a4655877a55b3f8a450c23e4ba6c2bf4267/include/lsp/JsonRpcServer.h#L53-L132) | Every LSP request/response runs a 2-stage pipeline (`json::read<RpcRequest>` → `from_generic<P>`, `to_generic` → `json::write<RpcResponse>`, twice per keystroke for `DidChange`) with heavy untagged `rfl::Variant`s; sped up **6.07×** on RPC reads and **4.38×** on RPC writes. |
| `FANUC-CORPORATION/fanuc_driver` | Existing consumer | [`rmi.cpp#L290-L344`](https://github.com/FANUC-CORPORATION/fanuc_driver/blob/da5db3f611cdc9dffe687e056c4e79bea584bf5c/fanuc_libs/rmi/src/rmi.cpp#L290-L344) | Probes every incoming TCP JSON reply against `InstructionResponse` and queued response types until one matches; sped up **11.29×** (`10.93×` in dedicated probe harness) under default semantics, **5.10×** under `rfl::NoExtraFields`, and **10.27×** (`80.8×` vs `main` `NoExtraFields`) with `rfl::NoExtraFields, rfl::FailFast`. |
| `games-on-whales/wolf` | Existing consumer | [`openapi.cpp#L41-L103`](https://github.com/games-on-whales/wolf/blob/ac2461f68feda41fdc7a7c8e812b9ab4b80520b7/src/moonlight-server/api/openapi.cpp#L41-L103), [`endpoints.cpp#L25-L163`](https://github.com/games-on-whales/wolf/blob/ac2461f68feda41fdc7a7c8e812b9ab4b80520b7/src/moonlight-server/api/endpoints.cpp#L25-L163) | Assembles OpenAPI specs via `to_schema<T>` → `json::read<JSONSchema>` → `json::write` and serves 17–25 field REST/config structs containing `TaggedUnion` runners; sped up **3.17×** on OpenAPI builds and **2.67×** on API writes. |
| `openmoq/moqx` | Existing consumer | [`Loader.cpp#L78-L79`](https://github.com/openmoq/moqx/blob/60bab7f13925acbaf578670223e660d71e891547/src/config/Loader.cpp#L78-L79), [`LoaderTest.cpp#L368-L392`](https://github.com/openmoq/moqx/blob/60bab7f13925acbaf578670223e660d71e891547/test/config/LoaderTest.cpp#L368-L392) | Parses 84 KiB JSON schemas (`50`-key `$defs`) into `rfl::Generic` and validates typed `ParsedConfig` with `rfl::NoExtraFields`; sped up **5.39×** on schema reads and **6.99×** on config reads. |
| `nvidia-holoscan/holoscan-sdk` | Existing consumer | [`reflect_backend.cpp#L16-L31`](https://github.com/nvidia-holoscan/holoscan-sdk/blob/358c772f2d2e88d117651a961d6f6bf9b650cf8d/src/config/reflect_backend.cpp#L16-L31) | Loads 79–82 key dynamic JSON execution plans into `rfl::Generic` and queries nested `rfl::Object` maps via zero-copy `find_ptr`; sped up **11.71×** on writes, **3.86×** on reads, and **3.67×** on lookups. |

### Methodology

All runs use **Clang 23.1.6 (`-O3 -DNDEBUG`, portable SSE2 — no `-march=native` / no AVX2)**, 30 cyclic-interleaved rounds pinned to core 0, glibc `mallopt(M_MMAP_THRESHOLD, 16M)` + `M_TRIM_THRESHOLD=-1` at driver startup (eliminating `> 128 KiB` `mmap`/`munmap` threshold oscillation across `dlopen`'d variants), and single-threaded suite compilation (`--compile-jobs 1` / `--jobs 1`) on Linux x86-64. Every receipt below was captured fresh on the exact pushed full-stack HEAD `aba328e2af25` (and Core [`#335`](https://github.com/clockblocker/reflect-cpp/pull/335) standalone HEAD `3f03f21cc893`):

- `V0_main`: `upstream/main` (`aaa991b54d21`, C++20)
- `V1_uq`: `origin/upstream-queue` (`c53e99613fb0`, C++20) — exact git base of the 12-PR stack
- `V_core335`: Layer B Core `perf/json-maxxing` (`3f03f21cc893`, C++20)
- `V_json_max`: Full stack tip `perf/json-fast-error-and-micro` (`aba328e2af25`, C++20)
- `Glaze_strict` / `Glaze_default`: `stephenberry/glaze` `v9.1.0-64-gbc55f19d` (`bc55f19d8d55`, **C++23** header-only, no `yyjson` fallback; `Glaze_strict` sets `error_on_missing_keys=true`, `skip_null_members=true`). Both **1-arg** (`write(obj)`) and **2-arg reused-buffer** (`write(obj, buf)`) modes are reported below.

### 1. 40-workload `reflect-cpp` strict golden-parity suite (`40/40` exact FNV-1a parity)

Zero regressions vs `V0_main` or `V1_uq` across all 40 workloads (minimum speedup: `canada_write` `1.28×` vs `V0_main`; median `V_json_max` IQR `0.8%`, max `2.8%` on `glaze_obj_write`).

#### Speedup geomeans (vs `V0_main` and vs `V1_uq`)

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` (vs `main`) | `V_json_max` (vs `uq`) |
| --- | ---: | ---: | ---: | ---: | ---: |
| **All** | 40 | 1.000× | 1.191× | **2.802×** | **2.352×** |
| **Reads** | 21 | 1.000× | 1.145× | **2.404×** | **2.099×** |
| **Writes** | 19 | 1.000× | 1.244× | **3.318×** | **2.666×** |
| **Real-Consumers** | 22 | 1.000× | 1.360× | **3.531×** | **2.596×** |
| **Official (+ synthetic)** | 14 | 1.000× | 1.015× | **2.079×** | **2.048×** |
| **Glaze-Published** | 4 | 1.000× | 1.007× | **2.231×** | **2.215×** |
| `Consumer:holoscan` | 3 | 1.000× | 2.315× | **5.493×** | **2.373×** |
| `Consumer:moqx` | 3 | 1.000× | 1.372× | **4.592×** | **3.347×** |
| `Consumer:fanuc` | 3 | 1.000× | 1.151× | **3.910×** | **3.397×** |
| `Consumer:slang` | 8 | 1.000× | 1.321× | **3.567×** | **2.699×** |
| `Consumer:wolf` | 5 | 1.000× | 1.137× | **2.140×** | **1.882×** |

#### Build & binary footprint (`--compile-jobs 1`, 8 TUs)

| Variant | Commit | `libreflectcpp.a` | Total `.o` | `.so` | Total Compile |
| --- | --- | ---: | ---: | ---: | ---: |
| `V0_main` | `aaa991b54d21` | 1,498.2 KiB | 13.81 MiB (14,136.5 KiB) | 8,480.1 KiB | 83.10 s |
| `V1_uq` | `c53e99613fb0` | 781.3 KiB | 12.47 MiB (12,773.1 KiB) | 7,376.0 KiB | 74.12 s |
| `V_core335` (Core `#335`) | `3f03f21cc893` | **881.6 KiB** | 17.62 MiB (18,047.8 KiB) | 10,057.4 KiB | 90.62 s |
| `V_json_max` (Full Stack) | `aba328e2af25` | **945.3 KiB** | 17.78 MiB (18,210.5 KiB) | 10,236.3 KiB | 92.17 s |
| Δ Full Stack vs `V0_main` | — | **-36.9%** | +28.8% | +20.7% | +10.9% |
| Δ Full Stack vs `V1_uq` | — | +21.0% | +42.6% | +38.8% | +24.4% |

#### Per-workload results (all 40 workloads, median of 30 rounds)

| Workload | Group | Dir | Bytes | `V0_main` us | `V0_main` MB/s | `V1_uq` us | `V1_uq` vs `main` | `V_json_max` us | `V_json_max` MB/s | `V_json_max` vs `main` | `V_json_max` vs `uq` | IQR% |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `citm_read` | official | read | 1,727,204 | 907.75 | 1902.7 | 873.57 | 1.04× | 623.76 | 2769.0 | **1.46×** | **1.40×** | 1.2% |
| `citm_write` | official | write | 479,887 | 453.28 | 1058.7 | 457.03 | 0.99× | 116.07 | 4134.5 | **3.91×** | **3.94×** | 1.1% |
| `canada_read` | official | read | 2,251,060 | 2750.64 | 818.4 | 2650.82 | 1.04× | 1612.93 | 1395.6 | **1.71×** | **1.64×** | 0.7% |
| `canada_write` | official | write | 2,090,326 | 2740.45 | 762.8 | 2737.54 | 1.00× | 2138.96 | 977.3 | **1.28×** | **1.28×** | 0.7% |
| `licenses_read` | official | read | 91,245 | 80.71 | 1130.5 | 77.11 | 1.05× | 61.74 | 1477.8 | **1.31×** | **1.25×** | 0.5% |
| `licenses_write` | official | write | 39,934 | 33.84 | 1180.2 | 34.03 | 0.99× | 9.44 | 4229.9 | **3.58×** | **3.60×** | 0.9% |
| `person_read` | official | read | 523 | 0.37 | 1414.7 | 0.35 | 1.07× | 0.23 | 2300.5 | **1.63×** | **1.52×** | 0.6% |
| `person_write` | official | write | 233 | 0.30 | 786.1 | 0.30 | 1.00× | 0.08 | 3050.5 | **3.88×** | **3.89×** | 0.8% |
| `record2_read` | official | read | 348,353 | 298.36 | 1167.5 | 296.79 | 1.01× | 229.63 | 1517.0 | **1.30×** | **1.29×** | 0.6% |
| `record2_write` | official | write | 348,353 | 505.28 | 689.4 | 506.24 | 1.00× | 226.03 | 1541.2 | **2.24×** | **2.24×** | 0.3% |
| `record16_read` | official | read | 2,288,353 | 2359.01 | 970.0 | 2287.91 | 1.03× | 1302.88 | 1756.4 | **1.81×** | **1.76×** | 0.6% |
| `record16_write` | official | write | 2,288,353 | 2696.08 | 848.8 | 2713.56 | 0.99× | 813.54 | 2812.8 | **3.31×** | **3.34×** | 1.2% |
| `telemetry_read` | synthetic | read | 1,850 | 2.34 | 791.4 | 2.30 | 1.02× | 1.43 | 1289.5 | **1.63×** | **1.60×** | 0.8% |
| `telemetry_write` | synthetic | write | 1,850 | 2.35 | 787.8 | 2.36 | 1.00× | 0.87 | 2133.2 | **2.71×** | **2.72×** | 0.9% |
| `slang_lsp_read` | slang | read | 55,210 | 81.69 | 675.9 | 82.25 | 0.99× | 49.68 | 1111.2 | **1.64×** | **1.66×** | 0.9% |
| `slang_lsp_write` | slang | write | 55,210 | 57.41 | 961.7 | 57.61 | 1.00× | 15.20 | 3632.5 | **3.78×** | **3.79×** | 0.6% |
| `slang_config_read` | slang | read | 1,754 | 10.20 | 171.9 | 8.33 | 1.23× | 2.83 | 619.1 | **3.60×** | **2.94×** | 0.8% |
| `slang_config_write` | slang | write | 1,495 | 3.54 | 422.7 | 1.55 | 2.28× | 0.57 | 2634.8 | **6.23×** | **2.74×** | 0.8% |
| `slang_wcp_read` | slang | read | 1,274 | 2.30 | 554.3 | 2.30 | 1.00× | 1.28 | 992.0 | **1.79×** | **1.79×** | 0.8% |
| `slang_wcp_write` | slang | write | 1,274 | 1.79 | 713.0 | 1.78 | 1.01× | 0.45 | 2817.9 | **3.95×** | **3.93×** | 0.6% |
| `slang_lsp_rpc_read` | slang | read | 11,249 | 366.31 | 30.7 | 272.47 | 1.34× | 60.37 | 186.3 | **6.07×** | **4.51×** | 1.0% |
| `slang_lsp_rpc_write` | slang | write | 28,449 | 274.37 | 103.7 | 109.85 | 2.50× | 62.64 | 454.1 | **4.38×** | **1.75×** | 1.2% |
| `fanuc_rmi_read` | fanuc | read | 992 | 1.41 | 703.8 | 1.42 | 0.99× | 0.95 | 1048.4 | **1.49×** | **1.50×** | 0.7% |
| `fanuc_rmi_write` | fanuc | write | 992 | 1.47 | 672.7 | 1.50 | 0.98× | 0.41 | 2390.7 | **3.55×** | **3.63×** | 1.3% |
| `fanuc_rmi_probe_miss` | fanuc | read | 3,130 | 21.59 | 145.0 | 13.81 | 1.56× | 1.91 | 1636.2 | **11.29×** | **7.22×** | 0.6% |
| `wolf_config_read` | wolf | read | 15,046 | 19.08 | 788.5 | 18.99 | 1.00× | 9.79 | 1536.2 | **1.95×** | **1.94×** | 2.0% |
| `wolf_config_write` | wolf | write | 15,046 | 9.11 | 1651.0 | 9.12 | 1.00× | 4.66 | 3225.4 | **1.95×** | **1.96×** | 0.5% |
| `wolf_openapi_build` | wolf | write | 25,059 | 1098.13 | 22.8 | 603.34 | 1.82× | 346.52 | 72.3 | **3.17×** | **1.74×** | 1.0% |
| `wolf_api_read` | wolf | read | 17,677 | 27.77 | 636.5 | 27.13 | 1.02× | 19.93 | 887.0 | **1.39×** | **1.36×** | 1.0% |
| `wolf_api_write` | wolf | write | 17,677 | 14.61 | 1209.5 | 14.37 | 1.02× | 5.47 | 3231.2 | **2.67×** | **2.63×** | 0.6% |
| `moqx_config_read` | moqx | read | 942 | 11.78 | 80.0 | 8.03 | 1.47× | 1.69 | 558.5 | **6.99×** | **4.76×** | 0.6% |
| `moqx_config_write` | moqx | write | 942 | 1.32 | 713.6 | 1.36 | 0.97× | 0.51 | 1833.9 | **2.57×** | **2.64×** | 1.5% |
| `moqx_schema_generic_read` | moqx | read | 84,620 | 525.15 | 161.1 | 290.60 | 1.81× | 97.34 | 869.3 | **5.39×** | **2.99×** | 1.2% |
| `holoscan_generic_read` | holoscan | read | 90,144 | 813.84 | 110.8 | 516.11 | 1.58× | 210.90 | 427.4 | **3.86×** | **2.45×** | 0.9% |
| `holoscan_generic_write` | holoscan | write | 63,098 | 378.04 | 166.9 | 58.00 | 6.52× | 32.27 | 1955.2 | **11.71×** | **1.80×** | 2.8% |
| `holoscan_generic_lookup` | holoscan | read | 6,168 | 9.90 | 623.2 | 8.20 | 1.21× | 2.70 | 2284.6 | **3.67×** | **3.04×** | 0.7% |
| `glaze_obj_read` | glaze_pub | read | 671 | 1.25 | 537.3 | 1.23 | 1.02× | 0.69 | 965.5 | **1.80×** | **1.77×** | 0.8% |
| `glaze_obj_write` | glaze_pub | write | 748 | 1.49 | 502.1 | 1.49 | 1.00× | 0.61 | 1223.2 | **2.44×** | **2.44×** | 2.8% |
| `glaze_abc_read` | glaze_pub | read | 101,297 | 144.71 | 700.0 | 142.61 | 1.01× | 82.06 | 1234.4 | **1.76×** | **1.74×** | 0.5% |
| `glaze_abc_write` | glaze_pub | write | 101,297 | 122.64 | 826.0 | 122.83 | 1.00× | 38.24 | 2649.1 | **3.21×** | **3.21×** | 0.7% |

### 2. Speculative packet probing & `rfl::NoExtraFields` (`fanuc-libs`, 30-round receipt)

Measured via `bench_fanuc_probe_miss.py` (`results/fanuc_probe_miss_30r.json`, 30 cyclic rounds, core 0, 20 mismatched probes across 4 non-instruction FANUC RMI replies; `reflect-cpp` parses 3,130 bytes, while `Glaze_strict` parses 3,060 bytes):

```cpp
// Default rfl::json::read<T> ignores unknown keys (22.64 us -> 2.07 us, 10.93x):
auto r = rfl::json::read<InstructionResponse>(packet);

// Plain rfl::NoExtraFields validates full syntax and collects all errors zero-DOM (71.10 us -> 13.94 us, 5.10x vs main):
auto r = rfl::json::read<InstructionResponse, rfl::NoExtraFields>(packet);

// Opt-in rfl::NoExtraFields + rfl::FailFast aborts immediately on the 1st unexpected key
// (9.04 us -> 0.88 us, 10.27x vs main FailFast; 80.8x vs main NoExtraFields):
auto r = rfl::json::read<InstructionResponse, rfl::NoExtraFields, rfl::FailFast>(packet);
```

| Mode | `V0_main` | `V1_uq` | `V_json_max` (`aba328e2af25`) | Speedup vs `main` | `Glaze_strict` (3,060 B) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Default `rfl::json::read<T>` (ignores unknown keys) | 22.64 us (138.3 MB/s) | 14.65 us (213.6 MB/s) | **2.07 us** (1,511.1 MB/s) | **10.93×** | — |
| `rfl::NoExtraFields` (single-pass zero-DOM multi-error + full syntax) | 71.10 us (44.0 MB/s) | 43.16 us (72.5 MB/s) | **13.94 us** (224.6 MB/s) | **5.10×** (`3.10×` vs `uq`) | — |
| `rfl::NoExtraFields, rfl::FailFast` (immediate abort on 1st unexpected key) | 9.04 us (346.3 MB/s) | 5.93 us (527.8 MB/s) | **0.88 us** (3,557.2 MB/s) | **10.27×** (`6.74×` vs `uq`, `80.8×` vs `NoExtraFields`) | 0.30 us (10,215.0 MB/s)* |

### 3. Cross-library comparison vs `stephenberry/glaze` (`v9.1.0-64-gbc55f19d`)

#### 3A. 30-workload cross-library main suite — 1-arg `write(obj)` (`glaze_main30_30r.json`)

`V_json_max` wins **29/30 workloads** vs `Glaze_strict` (**28/30** vs `Glaze_default`; **15/16 reads**, **14/14 writes sweep**, **`1.340×` faster overall**, **`1.444×`** excl. probe miss, **`1.668×`** on writes). With `DirectJsonBuf::to_string_large` (eliminating the 4K-aliasing cliff) + inline float bounded writers (`#352`), `V_json_max` now beats `Glaze_strict` on **`canada_write`** (`2133.82 us` vs `2371.09 us`, `1.11×`), **`citm_write`** (`115.20 us` vs `210.29 us`, `1.83×`), **`record16_write`** (`812.26 us` vs `2793.30 us`, `3.44×`), **`record16_read`** (`1307.43 us` vs `2973.96 us`, `2.27×`), and **`wolf_api_read`** (`20.17 us` vs `22.04 us`). The sole workload where `Glaze_strict` leads is default-mode `fanuc_rmi_probe_miss` (`1.91 us` vs `0.29 us`, `0.155×`).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 30 | 1.000× | 1.157× | **2.535×** | 1.891× | 1.920× | **1.340× faster** |
| **All (excl. `fanuc_rmi_probe_miss`)** | 29 | 1.000× | 1.144× | **2.405×** | 1.666× | 1.693× | **1.444× faster** |
| **Reads** | 16 | 1.000× | 1.129× | **2.165×** | 1.956× | 1.992× | **1.107× faster** (`1.262×` excl. probe miss) |
| **Writes** | 14 | 1.000× | 1.190× | **3.036×** | 1.820× | 1.842× | **1.668× faster** (14/14 sweep) |
| **Real-Consumers** | 12 | 1.000× | 1.414× | **3.414×** | 3.043× | 3.068× | **1.122× faster** |
| **Official (+ synthetic)** | 14 | 1.000× | 1.014× | **2.075×** | 1.328× | 1.361× | **1.563× faster** |
| **Glaze-Published (`json_performance`)** | 4 | 1.000× | 1.007× | **2.091×** | 1.567× | 1.573× | **1.335× faster** |

#### 3B. 30-workload cross-library main suite — apples-to-apples 2-arg reused-buffer `write(obj, buf)` (`glaze_main30_reuse_30r.json`)

Eliminating Glaze's 1-arg `return {buffer};` extra copy via 2-arg `write(obj, buf)`, `V_json_max` still wins **29/30 workloads** vs `Glaze_strict` (**28/30** vs `Glaze_default`; **15/16 reads**, **14/14 writes sweep**, **`1.291×` faster overall**, **`1.566×`** on writes), beating `Glaze_strict` on every single workload except default-mode `fanuc_rmi_probe_miss` (`1.94 us` vs `0.30 us`, `0.153×`).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 30 | 1.000× | 1.156× | **2.590×** | 2.006× | 2.021× | **1.291× faster** |
| **All (excl. `fanuc_rmi_probe_miss`)** | 29 | 1.000× | 1.145× | **2.462×** | 1.772× | 1.787× | **1.389× faster** |
| **Reads** | 16 | 1.000× | 1.124× | **2.138×** | 1.962× | 1.991× | **1.090× faster** (`1.242×` excl. probe miss) |
| **Writes** | 14 | 1.000× | 1.193× | **3.223×** | 2.059× | 2.057× | **1.566× faster** (14/14 sweep) |
| **Real-Consumers** | 12 | 1.000× | 1.426× | **3.459×** | 3.208× | 3.241× | **1.078× faster** |
| **Official (+ synthetic)** | 14 | 1.000× | 1.005× | **2.140×** | 1.425× | 1.432× | **1.502× faster** |
| **Glaze-Published (`json_performance`)** | 4 | 1.000× | 1.005× | **2.118×** | 1.626× | 1.639× | **1.303× faster** |

#### 3C. 21-workload Glaze In-Repo Suite — 1-arg `write(obj)` (`glaze_inrepo21_30r.json`)

`V_json_max` wins **18/21 workloads** vs `Glaze_strict` (**18/21** vs `Glaze_default`, **`1.303×` faster overall**, **11/11 reads sweep**, **7/10 writes**). Losses: `glaze_big_mixed_write` (`1381.49 us` vs `1273.50 us`, `0.922×`), `glaze_num_u64_write` (`45.03 us` vs `36.51 us`, `0.811×`), `glaze_num_float_write` (`200.14 us` vs `125.42 us`, `0.627×`).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 21 | 1.000× | 1.178× | **2.294×** | 1.761× | 1.776× | **1.303× faster** |
| **Reads** | 11 | 1.000× | 1.050× | **1.940×** | 1.627× | 1.646× | **1.192× faster** (11/11 wins) |
| **Writes** | 10 | 1.000× | 1.337× | **2.759×** | 1.922× | 1.931× | **1.436× faster** (7/10 wins) |
| `InRepo:strings` | 4 | 1.000× | 0.903× | **2.032×** | 1.405× | 1.410× | **1.446× faster** |
| `InRepo:discord` (56-field guild) | 2 | 1.000× | 1.010× | **1.953×** | 1.394× | 1.467× | **1.401× faster** (both read & write won) |
| `InRepo:generic` | 7 | 1.000× | 1.754× | **3.922×** | 2.554× | 2.555× | **1.536× faster** |
| `InRepo:numbers` | 6 | 1.000× | 0.987× | **1.704×** | 1.605× | 1.620× | **1.062× faster** (despite `float`→`double` +52% bytes) |
| `InRepo:big_mixed` | 2 | 1.000× | 0.987× | **1.282×** | 1.257× | 1.258× | **1.020× faster** |

#### 3D. 21-workload Glaze In-Repo Suite — apples-to-apples 2-arg reused-buffer `write(obj, buf)` (`glaze_inrepo21_reuse_30r.json`)

`V_json_max` wins **17/21 workloads** vs `Glaze_strict` (**17/21** vs `Glaze_default`, **`1.276×` faster overall**, beating `Glaze_strict` in **all 5/5 In-Repo bucket geomeans**, including `InRepo:numbers` and `InRepo:big_mixed`). Losses: `glaze_strings_escaped_read` (`2629.26 us` vs `2621.93 us`, `0.997×`), `glaze_big_mixed_write` (`1366.68 us` vs `1288.42 us`, `0.943×`), `glaze_num_u64_write` (`42.99 us` vs `35.56 us`, `0.827×`), `glaze_num_float_write` (`195.76 us` vs `123.25 us`, `0.630×`).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 21 | 1.000× | 1.191× | **2.358×** | 1.848× | 1.867× | **1.276× faster** |
| **Reads** | 11 | 1.000× | 1.075× | **1.931×** | 1.636× | 1.652× | **1.180× faster** (10/11 wins) |
| **Writes** | 10 | 1.000× | 1.333× | **2.939×** | 2.112× | 2.135× | **1.391× faster** (7/10 wins) |
| `InRepo:strings` | 4 | 1.000× | 0.905× | **2.045×** | 1.609× | 1.610× | **1.271× faster** |
| `InRepo:discord` (56-field guild) | 2 | 1.000× | 1.003× | **2.029×** | 1.471× | 1.511× | **1.379× faster** (both read & write won) |
| `InRepo:generic` | 7 | 1.000× | 1.752× | **4.041×** | 2.614× | 2.647× | **1.546× faster** |
| `InRepo:numbers` | 6 | 1.000× | 1.024× | **1.777×** | 1.649× | 1.667× | **1.078× faster** (despite `float`→`double` +52% bytes) |
| `InRepo:big_mixed` | 2 | 1.000× | 0.996× | **1.294×** | 1.280× | 1.284× | **1.011× faster** |

*Apples-to-apples 21w build footprint (`--compile-jobs 1`, 6 TUs):* `V_json_max` compiles in **`14.19 s`** (**`-19.7%`** vs `Glaze_strict` `17.67 s`; **`-8.5%`** vs `V0_main` `15.51 s`; `+9.9%` vs `V1_uq` `12.91 s`) with **`1.52 MiB`** `.o` (`-3.7%` vs Glaze `1.58 MiB`) and **`1,328.9 KiB`** `.so` (`-14.4%` vs `V0_main` `1,553.2 KiB`).

### 4. Held-out potential-adopter ("guinea-pig") suite (12 workloads, `12/12` exact golden parity)

Benchmarked on 4 held-out migration PoCs (`transmission`, `solidity`, `obs-websocket`, `osmium-tool`, 30 rounds, core 0, `--jobs 1`, glibc `mallopt` stabilized). Overall geomean: **`2.459×` vs `V0_main`** (`Reads: 2.428×`, `Writes: 2.489×`) and **`2.347×` vs `V1_uq`** (`Reads: 2.237×`, `Writes: 2.462×`), zero regressions (min `1.35×` on `osmium_extract_write`; max `V_json_max` IQR `1.2%`). **Compile time beats `upstream/main`:** `33.84 s` (`-2.5%` vs `V0_main` `34.71 s`; Core `#335` `33.08 s`, `-4.7%`).

| Workload | Guinea Pig | Dir | Bytes | `V0_main` us | `V1_uq` vs `main` | `V_json_max` us (MB/s) | `V_json_max` vs `main` | `V_json_max` vs `uq` | IQR% |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `transmission_torrent_get_read` | transmission | read | 195,959 | 234.58 | 0.98× | **142.08** (1,379.2) | **1.65×** | **1.68×** | 1.2% |
| `transmission_torrent_get_write` | transmission | write | 195,959 | 143.07 | 1.00× | **59.13** (3,314.3) | **2.42×** | **2.43×** | 0.7% |
| `transmission_session_rpc_read` | transmission | read | 2,970 | 3.83 | 1.00× | **1.90** (1,559.1) | **2.01×** | **2.01×** | 0.7% |
| `transmission_session_rpc_write` | transmission | write | 2,970 | 2.54 | 1.02× | **0.95** (3,123.4) | **2.67×** | **2.63×** | 0.7% |
| `solidity_yul_ast_read` | solidity | read | 89,002 | 409.57 | 1.02× | **209.67** (424.5) | **1.95×** | **1.91×** | 0.8% |
| `solidity_yul_ast_write` | solidity | write | 89,002 | 105.53 | 1.01× | **37.32** (2,385.1) | **2.83×** | **2.80×** | 1.1% |
| `obs_ws_frames_read` | obs-websocket | read | 2,026 | 78.81 | 1.57× | **6.28** (322.8) | **12.56×** | **7.98×** | 0.8% |
| `obs_ws_frames_write` | obs-websocket | write | 2,026 | 3.13 | 1.05× | **0.93** (2,179.5) | **3.37×** | **3.20×** | 1.2% |
| `obs_ws_rpc_read` | obs-websocket | read | 2,560 | 3.15 | 1.02× | **2.08** (1,232.5) | **1.52×** | **1.49×** | 0.5% |
| `obs_ws_rpc_write` | obs-websocket | write | 2,560 | 2.02 | 1.00× | **0.70** (3,632.6) | **2.86×** | **2.85×** | 0.9% |
| `osmium_extract_read` | osmium-tool | read | 13,063 | 18.22 | 1.02× | **10.96** (1,191.9) | **1.66×** | **1.64×** | 0.6% |
| `osmium_extract_write` | osmium-tool | write | 13,063 | 17.07 | 0.99× | **12.65** (1,032.7) | **1.35×** | **1.37×** | 0.4% |

</details>

<details>
<summary><strong>For Agents</strong></summary>

### Branch & Commit Stack (Round 6 Final)

- **Upstream base:** `upstream/main` (`aaa991b54d21`) → `origin/upstream-queue` (`c53e99613fb0`, incl. `is_atomic.hpp` `PROBE-NEW1` fix also pushed to [`#294`](https://github.com/clockblocker/reflect-cpp/pull/294) @ `2864331cc0ba`)
- **Layer 2 prerequisites:** [`#339`](https://github.com/clockblocker/reflect-cpp/pull/339) (`09e8a0cab885`) → [`#340`](https://github.com/clockblocker/reflect-cpp/pull/340) (`0d3bea9afa8e`) → [`#341`](https://github.com/clockblocker/reflect-cpp/pull/341) (`22c49e39ccae`) → [`#342`](https://github.com/clockblocker/reflect-cpp/pull/342) (`c6985cb53d19`) → [`#348`](https://github.com/clockblocker/reflect-cpp/pull/348) (`0b545c2f48de`) → [`#349`](https://github.com/clockblocker/reflect-cpp/pull/349) (`e96b41ffd140`) → [`#350`](https://github.com/clockblocker/reflect-cpp/pull/350) (`f010dca3a422`)
- **Layer A foundation:** [`#354`](https://github.com/clockblocker/reflect-cpp/pull/354) (`perf-queue/8-direct-core-foundation` @ `52b92a3aeb78`)
- **Layer B Core PR:** [`#335`](https://github.com/clockblocker/reflect-cpp/pull/335) (`perf/json-maxxing` @ `3f03f21cc893`)
- **Stack +1..+3:** [`#351`](https://github.com/clockblocker/reflect-cpp/pull/351) (`8c239d8ab6f2`) → [`#352`](https://github.com/clockblocker/reflect-cpp/pull/352) (`92d04ae10a59`) → [`#353`](https://github.com/clockblocker/reflect-cpp/pull/353) (`aba328e2af25`)
- **Optional Side Compat PR:** [`#355`](https://github.com/clockblocker/reflect-cpp/pull/355) (`compat/json-legacy-dom-parser-hooks` @ `0bcd827fc3e9`)
- **Wayfinder convergence maps completed:** `#70` (R1), `#78` (R2), `#84` (R3), `#94` (R4), `#104` (R5), **`#112` (R6 — v1.0 Two-Layer Split, P0 `Variant` valueless ASan double-free fix, `is_atomic.hpp` `PROBE-NEW1` fix, `Error.hpp` `<memory>`/`<ostream>` removal, `FieldNameCache.hpp` split, `DirectJsonTraits.hpp` decoupling + optional side PR `#355`, `<immintrin.h>` isolation, `DirectJsonBuf::to_string_large` 4K-aliasing fix, `DirectJsonFastWriters` $O(1)$ `dyn_rem` + `kInlineF64`, direct-target `read_leaf_struct_seq`, GCC 13 `-O3 -Werror` set fix, narrowed `kCoreNeedExactReserve`, `M_MMAP_THRESHOLD` + `-gline-tables-only` harness polish)**
- **Companion workbench PR & issue:** [`clockblocker/refl-cpp-workbench#69`](https://github.com/clockblocker/refl-cpp-workbench/pull/69) (charts committed at `bfafc0f1a19e5781a34901b95e4b153951fcea5d`), [`clockblocker/refl-cpp-workbench#68`](https://github.com/clockblocker/refl-cpp-workbench/issues/68)

### Verification Receipt (exact final pushed Stack +3 `aba328e2af25` & Core `#335` `3f03f21cc893` & Compat `#355` `0bcd827fc3e9`)

| Check | Result | Notes |
| --- | --- | --- |
| `#103` 3-Tier External JSON Conformance (`run_conformance.py --tier all --no-fetch --sanitizers --enable-compile-gated-tests`) | **100% PASS (4/4 runs)** | Both Stack +3 (`aba328e2af25`) & Core `#335` (`3f03f21cc893`) on Clang 23 ASan+UBSan (`-gline-tables-only`) & GCC 13 `-O2`: **27/27 Tier 0 (`6,590/6,590` checks)** + **5/5 compile probes (incl. `PROBE-NEW1` & `PROBE-LR1`!)** + **6/6 Tier 1 (`6,913/6,913` checks across 611 MIT `yyjson` fixtures)** + **Tier 2 (`409,400/409,400` special real doubles)** |
| Clang 23.1.6 static C++20 full suite | **474/474 PASS** (`353` JSON + `121` generic) | 0 warnings |
| Clang 23.1.6 shared (`-DBUILD_SHARED_LIBS=ON -fvisibility=hidden`) | **19/19 PASS** | All direct/stack/Layer-A tests (`RFL_API` visibility verified) |
| Clang 23.1.6 `-mavx2` | **19/19 PASS** | Exercises AVX2 SIMD string scanning & escaping |
| Clang 23.1.6 C++23 direct tests | **19/19 PASS** | Exercises C++23 `std::string::resize_and_overwrite` |
| Clang 23.1.6 `-stdlib=libc++` C++20 & C++23 | **PASS (both)** | `libreflectcpp.a` + all 6 direct TUs (`-Wall -Wextra -Werror`) + live runtime smoke test |
| GCC 13.4.0 static C++20 & C++23 full suites | **481/481 PASS** (`357` JSON + `124` generic) | 0 warnings across all direct JSON headers (`test_set`/`test_unordered_set` clean at `-O3 -Werror`) |
| Clang 15.0.7 (`src/reflectcpp_json.cpp`, `-std=c++20 -O2 -Wall -Wextra -Werror`) | **PASS** | 0 warnings/errors |
| Clang 23.1.6 `-DREFLECTCPP_JSON=OFF` | **4/4 PASS** | Layer A `test_direct_core_foundation.cpp` builds & passes with JSON disabled |
| Standalone strict headers (15 Layer A + Layer B + Stack headers, Clang 23 & GCC 13 `-Wpedantic -Werror`) | **15/15 PASS** | All relative includes, 0 unguarded `<yyjson.h>`, 0 `clang-format` hunks on `#348`–`#355` |
| `ASan + UBSan + LSan` C++20 & C++23 (`detect_leaks=1`, `halt_on_error=1`) | **19/19 PASS** (each) | 0 memory errors, 0 UB, 0 leaks |
| `TSan` (Clang 23 C++20) | **19/19 PASS** | 0 data races |
| Optional Side Compat PR `#355` (`0bcd827fc3e9`) | **PASS** | Clang 23 static (`348+121`), shared, GCC 13 C++20/23, ASan+UBSan+LSan, TSan, `bssan` hygiene `0` findings, conflict-free dry-run `ort` merge atop Stack +3 |
| 40w + 12w golden FNV-1a parity | **40/40 + 12/12 PASS** | Exact byte-for-byte parity vs `V0_main` on both Core `#335` (`3f03f21cc893`) and Stack +3 (`aba328e2af25`) |

</details>
