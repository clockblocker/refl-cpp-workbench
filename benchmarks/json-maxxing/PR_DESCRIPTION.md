> *AI-authored below this line.*

## An alternative engine for `yyjson`

Replaces the hot path of `rfl::json::read`, `rfl::json::write`, and (via Stack +1 [`#351`](https://github.com/clockblocker/reflect-cpp/pull/351)) `rfl::Generic` with a single-pass compile-time-specialized zero-DOM engine (`DirectJsonReader`, `DirectJsonWriter`, `DirectJsonPrimitives`, `DirectJsonBuf`) built atop a format-agnostic Layer A reflection foundation ([`#354`](https://github.com/clockblocker/reflect-cpp/pull/354)), falling back automatically to `yyjson` for non-default flags, syntax/complex-schema diagnostics, and exotic shapes while preserving exact byte-for-byte wire parity (`40/40` + `12/12` golden FNV-1a hashes).

![Overall performance vs main and Glaze](https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/9e92f42a40fdd086fa9bb4114934f13711f76e64/benchmarks/json-maxxing/charts/overall_perf.png)

![Consumer workflow performance](https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/9e92f42a40fdd086fa9bb4114934f13711f76e64/benchmarks/json-maxxing/charts/consumer_workflows.png)

> **Decomposed 12-PR Main Stack + 1 Optional Side Compat PR (Two-Layer Split):**
> - **Layer A ([`clockblocker/reflect-cpp#354`](https://github.com/clockblocker/reflect-cpp/pull/354), `perf-queue/8-direct-core-foundation`, HEAD `3be507f35cb5`):** Format-agnostic `rfl::internal::direct::{TypeTraits,StructMeta,KeyHash}` (`+2,055` engine LOC, 0 JSON, 0 `Parser_default.hpp`, 0 `<chrono>`/`<filesystem>`/`<sstream>`/`<iomanip>`/`<locale>`/`<format>`), replacing recursive `std::tie` / `std::tuple<std::optional<...>...>` with flat `DirectFieldPtrs` & depth-1 `DirectFlatSlots` plus `mask_from_flags` (halving Clang Sema `MaxCFG` `517 → 259` on `wide64` and `1,029 → 515` on `wide128`), fixing `fast_key_eq` empty-key null-`memcmp` UBSan, and lifting format-agnostic aliasing/tuple/discriminator helpers.
> - **Layer B Core ([`clockblocker/reflect-cpp#335`](https://github.com/clockblocker/reflect-cpp/pull/335), `perf/json-maxxing`, HEAD `b0df63da14fc`):** **15 files / `+4,508 / -58` raw engine LOC** (`+2,604` tests, `+48` docs; **0 lines modified** in pre-existing `rfl/*.hpp`, `Writer.hpp`, `Writer.cpp`, or `is_atomic.hpp`; `DirectJsonTraits.hpp` decoupled from `Parser_default.hpp`, `Reader.hpp`, `<yyjson.h>`, `base64.hpp`, and SIMD at `75` raw / `78,541` PP LOC via a 12-line `DirectJsonLegacyHooks` seam; `<immintrin.h>` isolated in `.cpp` keeping `-mavx2` header delta at `+0` PP LOC; `DirectJsonBuf::to_string_large` eliminates the x86-64 ERMS 4K-aliasing cliff on `>= 64 KiB` outputs). Standalone Core [`#335`](https://github.com/clockblocker/reflect-cpp/pull/335) delivers **`2.269×`** on 40w (`2.530×` real consumers, **`-41.2%`** `libreflectcpp.a` vs `main`) and **`2.259×`** on 12w held-out adopters.
> - **Stack +1/+2/+3 ([`#351`](https://github.com/clockblocker/reflect-cpp/pull/351) → [`#352`](https://github.com/clockblocker/reflect-cpp/pull/352) → [`#353`](https://github.com/clockblocker/reflect-cpp/pull/353), full-stack tip `4a65ee9ecb4a`):** Brings the full stack to **`2.820×`** on 40w (**`3.628×`** real consumers), **`2.529×`** on 12w held-out adopters (compiling faster than `upstream/main`: `38.98 s` vs `39.53 s`), and **`1.314×`–`1.321×`** faster overall than `stephenberry/glaze` (**`29/30`** wins vs `Glaze_strict` in **both** 1-arg alloc and 2-arg reuse, sweeping **`14/14` writes** in both modes, and **`1.294×`** / **`1.257×`** faster on Glaze's In-Repo suite while compiling **`-19.1%` faster** than Glaze!).
> - **Optional Side Compat PR ([`clockblocker/reflect-cpp#355`](https://github.com/clockblocker/reflect-cpp/pull/355), `compat/json-legacy-dom-parser-hooks`, HEAD `00c8a6e73c39`):** Self-contained `+332` engine LOC opt-in compatibility header for v0.x users specializing legacy DOM `rfl::parsing::Parser<rfl::json::Reader, rfl::json::Writer, BuiltinOrAgg>` or relying on speculative destructor/move-count detection (0 file overlap / 0 merge conflicts atop Stack +3).

### Stack Navigation & Exact LOC Breakdown

| Layer | PR | Branch | HEAD | Files | Engine LOC (`+`/`-`) | Test LOC | Doc LOC | Scope |
| :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: | :--- |
| Layer 2 (base) | [`clockblocker/reflect-cpp#339`](https://github.com/clockblocker/reflect-cpp/pull/339) | `perf-queue/1-lazy-zero-alloc-error` | `baa064e2aa2e` | 3 | `+376 / -71` | `+0` | `+0` | Lazy zero-alloc `rfl::Error` (drops `<memory>`/`<ostream>` from 233 headers via `MatGuard`) |
| Layer 2 | [`clockblocker/reflect-cpp#340`](https://github.com/clockblocker/reflect-cpp/pull/340) | `perf-queue/2-flat-lazy-object-index` | `5eaf0d98ef6e` | 2 | `+324 / -42` | `+62` | `+0` | Flat lazy open-addressing `rfl::Object` index + zero-copy `find_ptr` |
| Layer 2 | [`clockblocker/reflect-cpp#341`](https://github.com/clockblocker/reflect-cpp/pull/341) | `perf-queue/3-generic-ptr-reader-fast-writer` | `182791628ed5` | 6 | `+433 / -7` | `+224` | `+0` | `generic::PtrReader` + `FastWriter` (zero-copy `from_generic` / `to_generic`) |
| Layer 2 | [`clockblocker/reflect-cpp#342`](https://github.com/clockblocker/reflect-cpp/pull/342) | `perf-queue/4-variant-lazy-probe-errors` | `1c0453f9bd98` | 18 | `+454 / -143` | `+497` | `+0` | `VariantProbeGuard` zero-alloc untagged variant probing |
| Layer 2 | [`clockblocker/reflect-cpp#348`](https://github.com/clockblocker/reflect-cpp/pull/348) | `perf-queue/5-fast-field-names` | `5ed9ef782e54` | 6 | `+1,103 / -101` | `+260` | `+0` | Value-level `DirectFieldNames` + standalone `FieldNameCache.hpp` split + `is_rename.hpp` fwd-decl (`FieldNameCache.hpp` `24.1K` PP LOC, `-48.9%`, 0 `Literal.hpp`) |
| Layer 2 | [`clockblocker/reflect-cpp#349`](https://github.com/clockblocker/reflect-cpp/pull/349) | `perf-queue/6-noexcept-and-json-io` | `b1ec6e26cae0` | 22 | `+519 / -177` | `+542` | `+0` | Conditional `noexcept` wrappers, P0 `rfl::Variant` self-alias UAF & valueless double-free/`swap()` fixes, `TaggedUnion` valueless `==`, chunked JSON stream I/O & `write(obj, std::string&)` |
| Layer 2 | [`clockblocker/reflect-cpp#350`](https://github.com/clockblocker/reflect-cpp/pull/350) | `perf-queue/7-fast-numconv` | `bc96cdae8cf2` | 4 | `+1,768 / -0` | `+312` | `+0` | Format-agnostic `rfl::internal::numconv` (Schubfach, Eisel-Lemire, `strtod_l` locale-safe fallback, branchless itoa, SWAR atoi) |
| **Layer A** | **[`clockblocker/reflect-cpp#354`](https://github.com/clockblocker/reflect-cpp/pull/354)** | **`perf-queue/8-direct-core-foundation`** | **`3be507f35cb5`** | **4** | **`+2,055 / -0`** | **`+272`** | **`+0`** | **Format-agnostic `rfl::internal::direct::{TypeTraits,StructMeta,KeyHash}` (`DirectFieldPtrs`, depth-1 `DirectFlatSlots`, `fast_key_eq` empty-key UBSan fix, `mask_from_flags`, lifted helpers; 0 JSON, 0 `Parser_default.hpp`)** |
| **Layer B (Core)** | **[`clockblocker/reflect-cpp#335`](https://github.com/clockblocker/reflect-cpp/pull/335)** | **`perf/json-maxxing`** | **`b0df63da14fc`** | **15** | **`+4,508 / -58`** | **`+2,604`** | **`+48`** | **Lean zero-DOM Direct JSON Engine (`DirectJsonTraits`/`KeyHash`/`Primitives`/`Buf`/`Reader`/`ReaderVariants`/`Writer`; `Reader.hpp`-free `DirectJsonTraits.hpp` at `78.5K` PP LOC, 12L `DirectJsonLegacyHooks` seam, 0 `<immintrin.h>` in headers, 4K-alias-free `to_string_large`)** |
| Stack +1 | [`clockblocker/reflect-cpp#351`](https://github.com/clockblocker/reflect-cpp/pull/351) | `perf/json-direct-generic` | `9068f04c821b` | 8 | `+622 / -8` | `+393` | `+0` | Zero-DOM `DirectGeneric` reader & writer (forward-declared `DirectJsonBuf`, `34.8K` PP LOC, 0 banned headers, RAII stack guards, Clang 15 clean) |
| Stack +2 | [`clockblocker/reflect-cpp#352`](https://github.com/clockblocker/reflect-cpp/pull/352) | `perf/json-fast-struct-writers` | `60d1a2047496` | 3 | `+761 / -55` | `+226` | `+0` | `DirectJsonFastWriters` single-ensure flat-struct & bounded-vector writers ($O(1)$ `dyn_rem`, single non-indexed `write_flat_str_escape_slow<S>` & zero-lambda helpers eliminating `48×` weak symbols / `-31..-45 KB` `.o` on `wide64`) |
| Stack +3 | [`clockblocker/reflect-cpp#353`](https://github.com/clockblocker/reflect-cpp/pull/353) | `perf/json-fast-error-and-micro` | `4a65ee9ecb4a` | 5 | `+508 / -26` | `+221` | `+33` | `DirectJsonFastError` zero-DOM `NoExtraFields`/`FailFast`, direct-target `read_leaf_struct_seq`, GeoJSON `[double,double]` pair reader (`DirectJsonReader.hpp` `1,490` CF LOC) |
| *Optional Compat* | [`clockblocker/reflect-cpp#355`](https://github.com/clockblocker/reflect-cpp/pull/355) | `compat/json-legacy-dom-parser-hooks` | `00c8a6e73c39` | 4 | `+332 / -0` | `+561` | `+0` | *Optional v0.x side PR*: `DirectJsonLegacyHooks.hpp` for legacy `Parser<json::Reader, json::Writer, BuiltinOrAgg>` & speculative user-dtor/move-count detection |

- **Upstream queue prerequisite:** [`clockblocker/reflect-cpp#209`](https://github.com/clockblocker/reflect-cpp/pull/209) (`origin/upstream-queue` @ `c4474acc0957`, including the complete `include/rfl/atomic/is_atomic.hpp` `IsAtomicValue<T>` + `is_atomic<T>` `ExtraFields`/reflector `PROBE-NEW1` fix also applied to [`clockblocker/reflect-cpp#294`](https://github.com/clockblocker/reflect-cpp/pull/294) @ `1093752de6af`).
- **Benchmarks, 3-tier `#103` conformance suite, 9 JSON receipts & chart script (`plot_pr_charts.py`):** [`clockblocker/refl-cpp-workbench#69`](https://github.com/clockblocker/refl-cpp-workbench/pull/69)
- **30-round measurement receipt:** [`clockblocker/refl-cpp-workbench#68`](https://github.com/clockblocker/refl-cpp-workbench/issues/68)
- **Speculative packet probing (`rfl::NoExtraFields` + `rfl::FailFast`, Stack +3 [`#353`](https://github.com/clockblocker/reflect-cpp/pull/353)):** default `rfl::json::read` ignores unknown keys (`22.46 us → 2.04 us`, **`10.99×`** vs `main`); plain `rfl::NoExtraFields` validates full syntax and collects all unexpected/missing-field errors zero-DOM (`70.80 us → 13.73 us`, **`5.16×`** vs `main` / **`3.14×`** vs `V1_uq`); adding `rfl::FailFast` aborts immediately on the first unexpected key without scanning the remaining payload on the default `flag == 0` direct JSON fast path for eligible root structs (`9.05 us → 0.87 us`, **`10.39×`** vs `main` `FailFast` and **`81.3×`** vs `main` `NoExtraFields`; documented in `docs/content/processors.md`).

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
<summary><strong>Core <code>clockblocker/reflect-cpp#335</code> Standalone vs Full Stack +3, Compile-Time &amp; <code>bssan</code> Audit, Real-World Citations &amp; Full Tables</strong></summary>

### Structural before / after

```text
// Before (upstream/main — two-pass generic DOM + heap-allocating errors):
write: struct -> ptr_named_tuple -> yyjson_mut_doc (24B/node + strncpy keys/vals)
              -> yyjson_mut_write_opts (malloc) -> copy to std::string -> free x2

read:  json_sv -> yyjson_read_opts (16B/token DOM + strbuf) -> Parser/ViewReader
               -> key lookup + Result<T> per field + string copy -> free DOM

// After (Two-Layer Direct Engine — Layer A #354 + Layer B #335 + Stack +1..+3):
write: struct -> Layer A DirectFieldPtrs/StructMeta -> DirectJsonWriter (+ #352 DirectJsonFastWriters:
               consteval baked ,"key": memcpy + SIMD/SWAR escaper + Schubfach / 4-digit itoa into
               DirectJsonBuf: direct into reused std::string& >= 4 KiB, stack/TLS scratch, or
               4K-alias-free 1 KiB chunked to_string_large() for >= 64 KiB)

read:  json_sv -> Layer A DirectFieldPtrs/DirectFlatSlots/KeyHash -> DirectJsonReader (+ #351 DirectGeneric
               + #353 DirectJsonFastError: straight-line memcmp or consteval open-addressed .rodata
               kHashTable + 1-shot SIMD/SWAR string scan + Eisel-Lemire/SWAR numbers directly into fields)
               -> cold yyjson fallback only for syntax/complex-schema diagnostics or non-zero flags
```

### Core `#335` Standalone (`b0df63da14fc`) vs Full Stack +3 (`4a65ee9ecb4a`)

Measured side-by-side (30 cyclic rounds, core 0, `results/core335_vs_stack3_40w_30r.json` and `results/core335_vs_stack3_gp12_30r.json`):

| Bucket | `V0_main` (`aaa991b54d21`) | Core [`#335`](https://github.com/clockblocker/reflect-cpp/pull/335) Standalone (`b0df63da14fc`) | Full Stack +3 [`#353`](https://github.com/clockblocker/reflect-cpp/pull/353) (`4a65ee9ecb4a`) | Primary Delta Drivers (`#351`–`#353`) |
| :--- | ---: | ---: | ---: | :--- |
| **40w All** | 1.000× | **2.269×** | **2.784×** | `#351` `DirectGeneric`, `#352` flat/bounded writers, `#353` leaf straight-line & GeoJSON pair reader |
| 40w Reads | 1.000× | **1.998×** | **2.431×** | `#351` (`slang_lsp_rpc_read`, `moqx_schema`, `holoscan`), `#353` (`record16_read`, `canada_read`, `citm_read`) |
| 40w Writes | 1.000× | **2.610×** | **3.235×** | `#351` (`slang_lsp_rpc_write`, `holoscan`, `wolf_openapi`), `#352` (`canada_write`, `record16_write`, `glaze_abc_write`) |
| 40w Real-Consumers | 1.000× | **2.530×** | **3.616×** | `#351` `DirectGeneric` drives `2.2×–3.1×` on `slang`/`moqx`/`holoscan`/`wolf_openapi` |
| 40w Official (+ synthetic) | 1.000× | **1.977×** | **2.005×** | `#352` + `#353` |
| 40w Glaze-Published | 1.000× | **2.017×** | **2.085×** | Core `#335` + Stack `+2`/`+3` |
| **12w Held-Out Adopters (All)** | 1.000× | **2.259×** | **2.530×** | `#351` (`obs_ws_frames_read`), `#352` + `#353` (`osmium`, `transmission`, `solidity`) |
| 12w Held-Out Adopters (Reads) | 1.000× | **2.227×** | **2.418×** | `#351` + `#353` |
| 12w Held-Out Adopters (Writes) | 1.000× | **2.291×** | **2.647×** | `#351` + `#352` |
| `libreflectcpp.a` | 1,498.2 KiB | **881.4 KiB (-41.2%)** | **941.3 KiB (-37.2%)** | Both dramatically smaller than `V0_main` |

### Compile-Time & `bssan` Header-Weight Verification

- **`bssan scan` (`-H -E -P`, `--no-cache`, `--flag-matrix default,-mavx2`):**
  - **`-mavx2` `<immintrin.h>` blowup eliminated:** `rfl/json.hpp` stays identical at `121,216` (`bssan`) / `121,419` (Clang) / `123,087` (GCC) PP LOC under both default and `-mavx2` (**`+0` PP LOC delta**, `-27,100+` PP LOC vs pre-isolation). `DirectJsonPrimitives.hpp` is `25,942` PP LOC (`-65.2%` under `-mavx2`), `DirectJsonBuf.hpp` is `26,110` PP LOC (`-71.7%`), and `DirectGeneric.hpp` is `34,826` PP LOC (`clean`, 0 banned).
  - **`is_rename.hpp` forward-declaration ([`#348`](https://github.com/clockblocker/reflect-cpp/pull/348)):** `is_rename.hpp` drops to `22,145` PP LOC (`-51.5%`), `FieldNameCache.hpp` drops to `24,148` PP LOC (`-48.9%`, `clean` — 0 `Literal.hpp` / `<functional>` / `<unordered_map>`), and `DirectFieldNames.hpp` drops to `36,247` PP LOC (`-24.8%`, `clean`).
  - **`DirectJsonTraits.hpp` (`75` raw / `78,541` PP LOC):** Decoupled from `Parser_default.hpp`, `Reader.hpp`, `<yyjson.h>`, `base64.hpp`, and SIMD (`-28.7K` PP LOC vs pre-split; 0 `<chrono>`/`<filesystem>`/`<format>`/`<iomanip>`/`<istream>`/`<locale>`/`<sstream>`/`<codecvt>`).
  - **Stack `+2` ([`#352`](https://github.com/clockblocker/reflect-cpp/pull/352)) single non-indexed `write_flat_str_escape_slow<S>` + zero-lambda static helpers:** Eliminates `48×` duplicated weak symbols (`34.6 KB`) and `155×` `[lambda-pack-explosion]` closures (`wide64`: exactly `1` `write_flat_str_escape_slow` symbol, `0` lambdas on both Clang 23 and GCC 13).
- **Single-TU `-j1` Compile-Time, `.o` & Peak-RSS (`bssan matrix`, Clang 23.1.6 & GCC 13.4.0):**

| Single-TU Case | `V1_uq` (`c4474acc0957`) | Core `#335` (`b0df63da14fc`) | Stack `+3` (`4a65ee9ecb4a`) | `Glaze_strict` (`bc55f19d8d55`) | Stack `+3` Notes |
| :--- | ---: | ---: | ---: | ---: | :--- |
| `wide64` Clang `-O2` | 2.43 s / 330 M / 180.0 K | 2.55 s / 326 M / 222.8 K | **2.58 s / 331 M / 220.2 K** | 2.98 s / 358 M / 265.3 K | **Beats Glaze** (`-13.4%` time, `-17.0%` `.o`); `.strtab` `54.7 K` = `V1_uq` parity; `Core335` `MaxCFG` `259` (`-50%`) |
| `wide64` GCC `-O2` | 3.54 s / 395 M / 208.7 K | 4.01 s / 430 M / 250.5 K | **4.26 s / 439 M / 251.7 K** | 5.02 s / 529 M / 387.9 K | **Beats Glaze** (`-15.1%` time, `-35.1%` `.o`); `.o` within `+1.2 KB` of `Core335` |
| `wide64` GCC `-O3` | 3.60 s / 393 M / 221.5 K | 4.33 s / 435 M / 258.6 K | **4.62 s / 447 M / 266.7 K** | 5.44 s / 529 M / 433.5 K | **Beats Glaze** (`-15.1%` time, `-38.5%` `.o`); `.strtab` `29.6 K` smaller than `V1_uq` |
| `wide128` Clang `-O2` | 3.83 s / 503 M / 320.9 K | 3.90 s / 457 M / 362.7 K | **3.93 s / 460 M / 364.0 K** | 4.29 s / 453 M / 491.8 K | **Beats Glaze** (`-8.4%` time, `-26.0%` `.o`); **`-43 M` RSS & `-28 M` AST below `V1_uq`** |
| `wide128` GCC `-O2` | 6.10 s / 489 M / 353.1 K | 6.91 s / 515 M / 460.3 K | **7.01 s / 533 M / 461.2 K** | 7.47 s / 584 M / 910.0 K | **Beats Glaze** (`-6.2%` time, **`0.51×` Glaze's `.o`**) |
| `wide128` GCC `-O3` | 6.23 s / 492 M / 359.0 K | 7.41 s / 515 M / 490.0 K | **7.56 s / 532 M / 489.2 K** | 8.11 s / 593 M / 993.5 K | **Beats Glaze** (`-6.8%` time, **`0.49×` Glaze's `.o`**) |
| `inrepo_discord` Clang `-O3` | 4.73 s / 469 M / 595.6 K | 5.16 s / 438 M / 751.9 K | **5.37 s / 442 M / 768.0 K** | 5.24 s / 499 M / 697.8 K | **`-27 M` RSS below `V1_uq`, `-57 M` RSS below Glaze** |
| `inrepo_discord` GCC `-O2` | 7.67 s / 578 M / 556.3 K | 9.72 s / 641 M / 743.4 K | **10.44 s / 645 M / 765.6 K** | 9.93 s / 674 M / 908.3 K | **`-143 KB` `.o` & `-29 M` RSS below Glaze** (`-360 ms` & `-36 KB` vs pre-S1) |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/46b6ef47ceb6f4a744e22c8decc3427645d0c4bc/benchmarks/json-maxxing/charts/compile_matrix_wide-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/46b6ef47ceb6f4a744e22c8decc3427645d0c4bc/benchmarks/json-maxxing/charts/compile_matrix_wide-light.svg">
  <img alt="BSSan Compile Matrix — Medium / Wide64 / Wide128 (V0_main → Stack3 vs Glaze_strict)" src="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/46b6ef47ceb6f4a744e22c8decc3427645d0c4bc/benchmarks/json-maxxing/charts/compile_matrix_wide-light.svg">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/46b6ef47ceb6f4a744e22c8decc3427645d0c4bc/benchmarks/json-maxxing/charts/compile_matrix_inrepo-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/46b6ef47ceb6f4a744e22c8decc3427645d0c4bc/benchmarks/json-maxxing/charts/compile_matrix_inrepo-light.svg">
  <img alt="BSSan Compile Matrix — In-Repo Consumers (V1_uq → Stack3 vs Glaze_strict)" src="https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/46b6ef47ceb6f4a744e22c8decc3427645d0c4bc/benchmarks/json-maxxing/charts/compile_matrix_inrepo-light.svg">
</picture>

### Real-world OSS consumer citations

| Project | Kind | Location | Concrete pain solved |
| :--- | :--- | :--- | :--- |
| `hudson-trading/slang-server` | Existing consumer | [`JsonRpcServer.h#L53-L132`](https://github.com/hudson-trading/slang-server/blob/1b413a4655877a55b3f8a450c23e4ba6c2bf4267/include/lsp/JsonRpcServer.h#L53-L132) | Every LSP request/response runs a 2-stage pipeline (`json::read<RpcRequest>` → `from_generic<P>`, `to_generic` → `json::write<RpcResponse>`, twice per keystroke for `DidChange`) with heavy untagged `rfl::Variant`s; sped up **6.09×** on RPC reads and **4.31×** on RPC writes. |
| `FANUC-CORPORATION/fanuc_driver` | Existing consumer | [`rmi.cpp#L290-L344`](https://github.com/FANUC-CORPORATION/fanuc_driver/blob/da5db3f611cdc9dffe687e056c4e79bea584bf5c/fanuc_libs/rmi/src/rmi.cpp#L290-L344) | Probes every incoming TCP JSON reply against `InstructionResponse` and queued response types until one matches; sped up **11.29×** (`10.99×` in dedicated probe harness) under default semantics, **5.16×** under `rfl::NoExtraFields`, and **10.39×** (`81.3×` vs `main` `NoExtraFields`) with `rfl::NoExtraFields, rfl::FailFast`. |
| `games-on-whales/wolf` | Existing consumer | [`openapi.cpp#L41-L103`](https://github.com/games-on-whales/wolf/blob/ac2461f68feda41fdc7a7c8e812b9ab4b80520b7/src/moonlight-server/api/openapi.cpp#L41-L103), [`endpoints.cpp#L25-L163`](https://github.com/games-on-whales/wolf/blob/ac2461f68feda41fdc7a7c8e812b9ab4b80520b7/src/moonlight-server/api/endpoints.cpp#L25-L163) | Assembles OpenAPI specs via `to_schema<T>` → `json::read<JSONSchema>` → `json::write` and serves 17–25 field REST/config structs containing `TaggedUnion` runners; sped up **3.17×** on OpenAPI builds and **2.67×** on API writes. |
| `openmoq/moqx` | Existing consumer | [`Loader.cpp#L78-L79`](https://github.com/openmoq/moqx/blob/60bab7f13925acbaf578670223e660d71e891547/src/config/Loader.cpp#L78-L79), [`LoaderTest.cpp#L368-L392`](https://github.com/openmoq/moqx/blob/60bab7f13925acbaf578670223e660d71e891547/test/config/LoaderTest.cpp#L368-L392) | Parses 84 KiB JSON schemas (`50`-key `$defs`) into `rfl::Generic` and validates typed `ParsedConfig` with `rfl::NoExtraFields`; sped up **5.28×** on schema reads and **7.04×** on config reads. |
| `nvidia-holoscan/holoscan-sdk` | Existing consumer | [`reflect_backend.cpp#L16-L31`](https://github.com/nvidia-holoscan/holoscan-sdk/blob/358c772f2d2e88d117651a961d6f6bf9b650cf8d/src/config/reflect_backend.cpp#L16-L31) | Loads 79–82 key dynamic JSON execution plans into `rfl::Generic` and queries nested `rfl::Object` maps via zero-copy `find_ptr`; sped up **11.89×** on writes, **3.83×** on reads, and **3.63×** on lookups. |

### Methodology

All runs use **Clang 23.1.6 (`-O3 -DNDEBUG`, portable SSE2 — no `-march=native` / no AVX2)**, 30 cyclic-interleaved rounds pinned to core 0, glibc `mallopt(M_MMAP_THRESHOLD, 16M)` + `M_TRIM_THRESHOLD=-1` at driver startup (eliminating `> 128 KiB` `mmap`/`munmap` threshold oscillation across `dlopen`'d variants), and single-threaded suite compilation (`--compile-jobs 1`) on Linux x86-64. Every receipt below was captured fresh on the exact pushed full-stack HEAD `4a65ee9ecb4a` (and Core [`#335`](https://github.com/clockblocker/reflect-cpp/pull/335) standalone HEAD `b0df63da14fc`):

- `V0_main`: `upstream/main` (`aaa991b54d21`, C++20)
- `V1_uq`: `origin/upstream-queue` (`c4474acc0957`, C++20) — exact git base of the 12-PR stack
- `V_core335`: Layer B Core `perf/json-maxxing` (`b0df63da14fc`, C++20)
- `V_json_max`: Full stack tip `perf/json-fast-error-and-micro` (`4a65ee9ecb4a`, C++20)
- `Glaze_strict` / `Glaze_default`: `stephenberry/glaze` `v9.1.0-64-gbc55f19d` (`bc55f19d8d55`, **C++23** header-only, no `yyjson` fallback; `Glaze_strict` sets `error_on_missing_keys=true`, `skip_null_members=true`). Both **1-arg** (`write(obj)`) and **2-arg reused-buffer** (`write(obj, buf)`) modes are reported below.

### 1. 40-workload `reflect-cpp` strict golden-parity suite (`40/40` exact FNV-1a parity)

Zero regressions vs `V0_main` or `V1_uq` across all 40 workloads (minimum speedup: `licenses_read` `1.25×` vs `V0_main`; median `V_json_max` IQR `0.8%`, max `2.3%` on `holoscan_generic_write`).

#### Speedup geomeans (vs `V0_main` and vs `V1_uq`)

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` (vs `main`) | `V_json_max` (vs `uq`) |
| --- | ---: | ---: | ---: | ---: | ---: |
| **All** | 40 | 1.000× | 1.188× | **2.820×** | **2.374×** |
| **Reads** | 21 | 1.000× | 1.142× | **2.388×** | **2.091×** |
| **Writes** | 19 | 1.000× | 1.241× | **3.388×** | **2.730×** |
| **Real-Consumers** | 22 | 1.000× | 1.353× | **3.628×** | **2.682×** |
| **Official (+ synthetic)** | 14 | 1.000× | 1.016× | **2.075×** | **2.042×** |
| **Glaze-Published** | 4 | 1.000× | 1.005× | **2.062×** | **2.052×** |
| `Consumer:holoscan` | 3 | 1.000× | 2.325× | **5.485×** | **2.359×** |
| `Consumer:moqx` | 3 | 1.000× | 1.353× | **5.060×** | **3.741×** |
| `Consumer:fanuc` | 3 | 1.000× | 1.145× | **4.298×** | **3.753×** |
| `Consumer:slang` | 8 | 1.000× | 1.312× | **3.581×** | **2.729×** |
| `Consumer:wolf` | 5 | 1.000× | 1.134× | **2.139×** | **1.887×** |

#### Build & binary footprint (`--compile-jobs 1`, 8 TUs)

| Variant | Commit | `libreflectcpp.a` | Total `.o` | `.so` | Total Compile |
| --- | --- | ---: | ---: | ---: | ---: |
| `V0_main` | `aaa991b54d21` | 1,498.2 KiB | 13.81 MiB (14,136.5 KiB) | 8,480.1 KiB | 83.48 s |
| `V1_uq` | `c4474acc0957` | 781.3 KiB | 12.47 MiB (12,773.1 KiB) | 7,376.0 KiB | 73.77 s |
| `V_core335` (Core `#335`) | `b0df63da14fc` | **881.4 KiB** | 17.63 MiB (18,049.2 KiB) | 10,057.0 KiB | 90.19 s |
| `V_json_max` (Full Stack) | `4a65ee9ecb4a` | **941.3 KiB** | 17.71 MiB (18,132.8 KiB) | 10,191.1 KiB | 91.32 s |
| Δ Full Stack vs `V0_main` | — | **-37.2%** | +28.3% | +20.2% | +9.4% |
| Δ Full Stack vs `V1_uq` | — | +20.5% | +42.0% | +38.2% | +23.8% |

#### Per-workload results (all 40 workloads, median of 30 rounds)

| Workload | Group | Dir | Bytes | `V0_main` us | `V0_main` MB/s | `V1_uq` us | `V1_uq` vs `main` | `V_json_max` us | `V_json_max` MB/s | `V_json_max` vs `main` | `V_json_max` vs `uq` | IQR% |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `citm_read` | official | read | 1,727,204 | 924.75 | 1867.8 | 895.09 | 1.03× | 655.73 | 2634.0 | **1.41×** | **1.37×** | 0.9% |
| `citm_write` | official | write | 479,887 | 451.86 | 1062.0 | 455.49 | 0.99× | 115.78 | 4144.7 | **3.90×** | **3.93×** | 1.3% |
| `canada_read` | official | read | 2,251,060 | 2781.14 | 809.4 | 2642.58 | 1.05× | 1590.93 | 1414.9 | **1.75×** | **1.66×** | 1.2% |
| `canada_write` | official | write | 2,090,326 | 2742.54 | 762.2 | 2734.15 | 1.00× | 2135.31 | 978.9 | **1.28×** | **1.28×** | 0.5% |
| `licenses_read` | official | read | 91,245 | 80.40 | 1134.8 | 76.77 | 1.05× | 64.17 | 1421.9 | **1.25×** | **1.20×** | 1.6% |
| `licenses_write` | official | write | 39,934 | 34.31 | 1164.0 | 34.26 | 1.00× | 9.22 | 4330.9 | **3.72×** | **3.72×** | 0.9% |
| `person_read` | official | read | 523 | 0.37 | 1418.1 | 0.35 | 1.07× | 0.22 | 2393.6 | **1.69×** | **1.58×** | 1.5% |
| `person_write` | official | write | 233 | 0.29 | 797.9 | 0.29 | 0.99× | 0.08 | 2998.7 | **3.76×** | **3.78×** | 0.8% |
| `record2_read` | official | read | 348,353 | 297.59 | 1170.6 | 295.64 | 1.01× | 232.31 | 1499.5 | **1.28×** | **1.27×** | 0.4% |
| `record2_write` | official | write | 348,353 | 506.99 | 687.1 | 503.32 | 1.01× | 224.54 | 1551.4 | **2.26×** | **2.24×** | 0.4% |
| `record16_read` | official | read | 2,288,353 | 2384.52 | 959.7 | 2317.78 | 1.03× | 1310.53 | 1746.1 | **1.82×** | **1.77×** | 0.4% |
| `record16_write` | official | write | 2,288,353 | 2696.80 | 848.5 | 2696.83 | 1.00× | 805.27 | 2841.7 | **3.35×** | **3.35×** | 1.0% |
| `telemetry_read` | synthetic | read | 1,850 | 2.29 | 807.1 | 2.28 | 1.00× | 1.47 | 1260.2 | **1.56×** | **1.55×** | 0.6% |
| `telemetry_write` | synthetic | write | 1,850 | 2.31 | 801.4 | 2.33 | 0.99× | 0.85 | 2181.6 | **2.72×** | **2.75×** | 0.6% |
| `slang_lsp_read` | slang | read | 55,210 | 81.64 | 676.2 | 82.22 | 0.99× | 51.00 | 1082.6 | **1.60×** | **1.61×** | 0.7% |
| `slang_lsp_write` | slang | write | 55,210 | 58.03 | 951.4 | 58.05 | 1.00× | 14.70 | 3755.9 | **3.95×** | **3.95×** | 0.6% |
| `slang_config_read` | slang | read | 1,754 | 10.20 | 172.0 | 8.27 | 1.23× | 2.79 | 628.8 | **3.66×** | **2.97×** | 1.0% |
| `slang_config_write` | slang | write | 1,495 | 3.40 | 440.1 | 1.58 | 2.14× | 0.55 | 2700.0 | **6.13×** | **2.86×** | 0.5% |
| `slang_wcp_read` | slang | read | 1,274 | 2.31 | 550.8 | 2.31 | 1.00× | 1.27 | 1006.2 | **1.83×** | **1.82×** | 0.8% |
| `slang_wcp_write` | slang | write | 1,274 | 1.76 | 724.9 | 1.76 | 1.00× | 0.44 | 2881.7 | **3.98×** | **3.99×** | 0.5% |
| `slang_lsp_rpc_read` | slang | read | 11,249 | 367.96 | 30.6 | 274.30 | 1.34× | 60.38 | 186.3 | **6.09×** | **4.54×** | 1.4% |
| `slang_lsp_rpc_write` | slang | write | 28,449 | 275.96 | 103.1 | 110.50 | 2.50× | 63.96 | 444.8 | **4.31×** | **1.73×** | 1.5% |
| `fanuc_rmi_read` | fanuc | read | 992 | 1.42 | 696.8 | 1.43 | 1.00× | 0.94 | 1056.4 | **1.52×** | **1.52×** | 0.6% |
| `fanuc_rmi_write` | fanuc | write | 992 | 1.46 | 679.9 | 1.50 | 0.97× | 0.31 | 3153.2 | **4.64×** | **4.78×** | 1.0% |
| `fanuc_rmi_probe_miss` | fanuc | read | 3,130 | 21.77 | 143.8 | 14.02 | 1.55× | 1.93 | 1623.9 | **11.29×** | **7.27×** | 0.3% |
| `wolf_config_read` | wolf | read | 15,046 | 19.17 | 784.7 | 18.92 | 1.01× | 9.84 | 1529.2 | **1.95×** | **1.92×** | 1.1% |
| `wolf_config_write` | wolf | write | 15,046 | 9.28 | 1621.8 | 9.29 | 1.00× | 4.62 | 3258.9 | **2.01×** | **2.01×** | 0.6% |
| `wolf_openapi_build` | wolf | write | 25,059 | 1087.05 | 23.1 | 599.29 | 1.81× | 343.24 | 73.0 | **3.17×** | **1.75×** | 0.8% |
| `wolf_api_read` | wolf | read | 17,677 | 27.37 | 645.9 | 27.15 | 1.01× | 20.28 | 871.8 | **1.35×** | **1.34×** | 0.8% |
| `wolf_api_write` | wolf | write | 17,677 | 14.45 | 1223.5 | 14.29 | 1.01× | 5.41 | 3269.1 | **2.67×** | **2.64×** | 0.6% |
| `moqx_config_read` | moqx | read | 942 | 11.73 | 80.3 | 8.21 | 1.43× | 1.67 | 565.4 | **7.04×** | **4.93×** | 0.8% |
| `moqx_config_write` | moqx | write | 942 | 1.35 | 699.9 | 1.39 | 0.97× | 0.39 | 2441.0 | **3.49×** | **3.61×** | 0.7% |
| `moqx_schema_generic_read` | moqx | read | 84,620 | 520.41 | 162.6 | 290.43 | 1.79× | 98.62 | 858.0 | **5.28×** | **2.94×** | 0.8% |
| `holoscan_generic_read` | holoscan | read | 90,144 | 808.73 | 111.5 | 516.20 | 1.57× | 211.36 | 426.5 | **3.83×** | **2.44×** | 0.8% |
| `holoscan_generic_write` | holoscan | write | 63,098 | 380.25 | 165.9 | 57.34 | 6.63× | 31.98 | 1973.3 | **11.89×** | **1.79×** | 2.3% |
| `holoscan_generic_lookup` | holoscan | read | 6,168 | 9.82 | 627.9 | 8.12 | 1.21× | 2.71 | 2276.7 | **3.63×** | **3.00×** | 0.8% |
| `glaze_obj_read` | glaze_pub | read | 671 | 1.24 | 542.3 | 1.23 | 1.00× | 0.72 | 932.1 | **1.72×** | **1.71×** | 0.7% |
| `glaze_obj_write` | glaze_pub | write | 748 | 1.07 | 698.0 | 1.06 | 1.01× | 0.64 | 1161.5 | **1.66×** | **1.65×** | 0.6% |
| `glaze_abc_read` | glaze_pub | read | 101,297 | 144.40 | 701.5 | 142.79 | 1.01× | 82.00 | 1235.3 | **1.76×** | **1.74×** | 0.3% |
| `glaze_abc_write` | glaze_pub | write | 101,297 | 132.30 | 765.7 | 132.59 | 1.00× | 36.85 | 2748.9 | **3.59×** | **3.60×** | 0.6% |

### 2. Speculative packet probing & `rfl::NoExtraFields` (`fanuc-libs`, 30-round receipt)

Measured via `bench_fanuc_probe_miss.py` (`results/fanuc_probe_miss_30r.json`, 30 cyclic rounds, core 0, 20 mismatched probes across 4 non-instruction FANUC RMI replies; `reflect-cpp` parses 3,130 bytes, while `Glaze_strict` parses 3,060 bytes):

```cpp
// Default rfl::json::read<T> ignores unknown keys (22.46 us -> 2.04 us, 10.99x):
auto r = rfl::json::read<InstructionResponse>(packet);

// Plain rfl::NoExtraFields validates full syntax and collects all errors zero-DOM (70.80 us -> 13.73 us, 5.16x vs main):
auto r = rfl::json::read<InstructionResponse, rfl::NoExtraFields>(packet);

// Opt-in rfl::NoExtraFields + rfl::FailFast aborts immediately on the 1st unexpected key
// (9.05 us -> 0.87 us, 10.39x vs main FailFast; 81.3x vs main NoExtraFields):
auto r = rfl::json::read<InstructionResponse, rfl::NoExtraFields, rfl::FailFast>(packet);
```

| Mode | `V0_main` | `V1_uq` | `V_json_max` (`4a65ee9ecb4a`) | Speedup vs `main` | `Glaze_strict` (3,060 B) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Default `rfl::json::read<T>` (ignores unknown keys) | 22.46 us (139.4 MB/s) | 14.51 us (215.7 MB/s) | **2.04 us** (1,531.9 MB/s) | **10.99×** | — |
| `rfl::NoExtraFields` (single-pass zero-DOM multi-error + full syntax) | 70.80 us (44.2 MB/s) | 43.15 us (72.5 MB/s) | **13.73 us** (227.9 MB/s) | **5.16×** (`3.14×` vs `uq`) | — |
| `rfl::NoExtraFields, rfl::FailFast` (immediate abort on 1st unexpected key) | 9.05 us (345.8 MB/s) | 5.92 us (528.6 MB/s) | **0.87 us** (3,592.3 MB/s) | **10.39×** (`6.80×` vs `uq`, `81.3×` vs `NoExtraFields`) | 0.30 us (10,160.9 MB/s)* |

### 3. Cross-library comparison vs `stephenberry/glaze` (`v9.1.0-64-gbc55f19d`)

#### 3A. 30-workload cross-library main suite — 1-arg `write(obj)` (`glaze_main30_30r.json`)

`V_json_max` wins **29/30 workloads** vs `Glaze_strict` (**28/30** vs `Glaze_default`; **15/16 reads**, **14/14 writes sweep**, **`1.321×` faster overall**, **`1.423×`** excl. probe miss, **`1.624×`** on writes). `V_json_max` beats `Glaze_strict` on **`canada_write`** (`2142.28 us` vs `2381.00 us`, `1.11×`), **`citm_write`** (`115.64 us` vs `210.05 us`, `1.82×`), **`record16_write`** (`804.38 us` vs `2788.56 us`, `3.47×`), **`record16_read`** (`1310.05 us` vs `2983.07 us`, `2.28×`), and **`wolf_api_read`** (`20.37 us` vs `21.97 us`). The sole workload where `Glaze_strict` leads is default-mode `fanuc_rmi_probe_miss` (`1.93 us` vs `0.29 us`, `0.153×`).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 30 | 1.000× | 1.160× | **2.505×** | 1.896× | 1.933× | **1.321× faster** |
| **All (excl. `fanuc_rmi_probe_miss`)** | 29 | 1.000× | 1.149× | **2.379×** | 1.672× | 1.707× | **1.423× faster** |
| **Reads** | 16 | 1.000× | 1.129× | **2.149×** | 1.948× | 1.995× | **1.103× faster** (`1.258×` excl. probe miss) |
| **Writes** | 14 | 1.000× | 1.197× | **2.986×** | 1.839× | 1.865× | **1.624× faster** (14/14 sweep) |
| **Real-Consumers** | 12 | 1.000× | 1.417× | **3.490×** | 3.029× | 3.070× | **1.152× faster** |
| **Official (+ synthetic)** | 14 | 1.000× | 1.018× | **1.994×** | 1.343× | 1.377× | **1.485× faster** |
| **Glaze-Published (`json_performance`)** | 4 | 1.000× | 1.005× | **2.060×** | 1.557× | 1.582× | **1.323× faster** |

#### 3B. 30-workload cross-library main suite — apples-to-apples 2-arg reused-buffer `write(obj, buf)` (`glaze_main30_reuse_30r.json`)

Eliminating Glaze's 1-arg `return {buffer};` extra copy via 2-arg `write(obj, buf)`, `V_json_max` still wins **29/30 workloads** vs `Glaze_strict` (**28/30** vs `Glaze_default`; **15/16 reads**, **14/14 writes sweep**, **`1.314×` faster overall**, **`1.628×`** on writes), beating `Glaze_strict` on every single workload except default-mode `fanuc_rmi_probe_miss` (`1.95 us` vs `0.30 us`, `0.151×`).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 30 | 1.000× | 1.154× | **2.634×** | 2.004× | 2.020× | **1.314× faster** |
| **All (excl. `fanuc_rmi_probe_miss`)** | 29 | 1.000× | 1.143× | **2.507×** | 1.771× | 1.787× | **1.416× faster** |
| **Reads** | 16 | 1.000× | 1.121× | **2.143×** | 1.967× | 1.990× | **1.090× faster** (`1.243×` excl. probe miss) |
| **Writes** | 14 | 1.000× | 1.193× | **3.333×** | 2.048× | 2.056× | **1.628× faster** (14/14 sweep) |
| **Real-Consumers** | 12 | 1.000× | 1.427× | **3.570×** | 3.198× | 3.237× | **1.117× faster** |
| **Official (+ synthetic)** | 14 | 1.000× | 1.009× | **2.154×** | 1.421× | 1.434× | **1.516× faster** |
| **Glaze-Published (`json_performance`)** | 4 | 1.000× | 0.975× | **2.135×** | 1.643× | 1.630× | **1.299× faster** |

#### 3C. 21-workload Glaze In-Repo Suite — 1-arg `write(obj)` (`glaze_inrepo21_30r.json`)

`V_json_max` wins **16/21 workloads** vs `Glaze_strict` (**17/21** vs `Glaze_default`, **`1.294×` faster overall**, **9/11 reads**, **7/10 writes**). Losses vs `Glaze_strict`: `glaze_big_mixed_write` (`1379.67 us` vs `1291.21 us`, `0.936×`), `glaze_num_u64_write` (`48.77 us` vs `36.12 us`, `0.741×`), `glaze_num_float_write` (`197.88 us` vs `135.44 us`, `0.684×`), `glaze_generic_small_read` (`0.39 us` vs `0.39 us`, `0.995×`), `glaze_generic_small_lookup` (`0.05 us` vs `0.05 us`, `0.892×`).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 21 | 1.000× | 1.174× | **2.264×** | 1.749× | 1.745× | **1.294× faster** |
| **Reads** | 11 | 1.000× | 1.045× | **1.866×** | 1.618× | 1.592× | **1.153× faster** (9/11 wins) |
| **Writes** | 10 | 1.000× | 1.335× | **2.800×** | 1.906× | 1.931× | **1.469× faster** (7/10 wins) |
| `InRepo:strings` | 4 | 1.000× | 0.897× | **2.014×** | 1.393× | 1.356× | **1.446× faster** |
| `InRepo:discord` (56-field guild) | 2 | 1.000× | 1.005× | **2.177×** | 1.437× | 1.444× | **1.515× faster** |
| `InRepo:generic` | 7 | 1.000× | 1.746× | **3.786×** | 2.531× | 2.524× | **1.496× faster** |
| `InRepo:numbers` | 6 | 1.000× | 0.986× | **1.657×** | 1.579× | 1.604× | **1.049× faster** |
| `InRepo:big_mixed` | 2 | 1.000× | 0.987× | **1.253×** | 1.254× | 1.237× | 0.999× |

#### 3D. 21-workload Glaze In-Repo Suite — apples-to-apples 2-arg reused-buffer `write(obj, buf)` (`glaze_inrepo21_reuse_30r.json`)

`V_json_max` wins **17/21 workloads** vs `Glaze_strict` (**18/21** vs `Glaze_default`, sweeping **11/11 reads** vs `Glaze_default`, **`1.257×` faster overall**). Losses vs `Glaze_strict`: `glaze_big_mixed_write` (`1341.09 us` vs `1223.64 us`, `0.912×`), `glaze_num_u64_write` (`47.19 us` vs `35.35 us`, `0.749×`), `glaze_num_float_write` (`195.16 us` vs `126.87 us`, `0.650×`), `glaze_generic_small_lookup` (`0.05 us` vs `0.05 us`, `0.966×`).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 21 | 1.000× | 1.174× | **2.315×** | 1.841× | 1.843× | **1.257× faster** |
| **Reads** | 11 | 1.000× | 1.047× | **1.857×** | 1.595× | 1.588× | **1.164× faster** (10/11 wins) |
| **Writes** | 10 | 1.000× | 1.331× | **2.950×** | 2.156× | 2.171× | **1.368× faster** (7/10 wins) |
| `InRepo:strings` | 4 | 1.000× | 0.905× | **2.091×** | 1.690× | 1.693× | **1.237× faster** |
| `InRepo:discord` (56-field guild) | 2 | 1.000× | 0.991× | **2.223×** | 1.446× | 1.505× | **1.537× faster** |
| `InRepo:generic` | 7 | 1.000× | 1.737× | **3.903×** | 2.607× | 2.599× | **1.497× faster** |
| `InRepo:numbers` | 6 | 1.000× | 0.986× | **1.673×** | 1.600× | 1.587× | **1.046× faster** |
| `InRepo:big_mixed` | 2 | 1.000× | 1.002× | **1.255×** | 1.255× | 1.258× | **1.000×** (parity) |

*Apples-to-apples 21w build footprint (`--compile-jobs 1`, 6 TUs):* `V_json_max` compiles in **`14.18 s`** (**`-19.1%`** vs `Glaze_strict` `17.52 s`; **`-8.0%`** vs `V0_main` `15.41 s`; `+10.8%` vs `V1_uq` `12.80 s`) with **`1.50 MiB`** `.o` (`-4.8%` vs Glaze `1.58 MiB`) and **`1,317.0 KiB`** `.so` (`-15.2%` vs `V0_main` `1,553.2 KiB`).

### 4. Held-out potential-adopter ("guinea-pig") suite (12 workloads, `12/12` exact golden parity)

Benchmarked on 4 held-out migration PoCs (`transmission`, `solidity`, `obs-websocket`, `osmium-tool`, 30 rounds, core 0, glibc `mallopt` stabilized). Overall geomean: **`2.529×` vs `V0_main`** (`Reads: 2.411×`, `Writes: 2.651×`) and **`2.405×` vs `V1_uq`** (`Reads: 2.221×`, `Writes: 2.605×`), zero regressions (min `1.34×` on `osmium_extract_write`; max `V_json_max` IQR `1.8%`). **Compile time beats `upstream/main`:** `38.98 s` (`-1.4%` vs `V0_main` `39.53 s`; Core `#335` `38.68 s`, `-2.0%`).

| Workload | Guinea Pig | Dir | Bytes | `V0_main` us | `V1_uq` vs `main` | `V_json_max` us (MB/s) | `V_json_max` vs `main` | `V_json_max` vs `uq` | IQR% |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `transmission_torrent_get_read` | transmission | read | 195,959 | 236.81 | 0.99× | **146.12** (1,341.1) | **1.62×** | **1.64×** | 0.6% |
| `transmission_torrent_get_write` | transmission | write | 195,959 | 143.03 | 1.00× | **49.20** (3,982.9) | **2.91×** | **2.89×** | 1.8% |
| `transmission_session_rpc_read` | transmission | read | 2,970 | 3.83 | 1.01× | **1.91** (1,553.7) | **2.01×** | **1.99×** | 0.5% |
| `transmission_session_rpc_write` | transmission | write | 2,970 | 2.48 | 1.02× | **0.96** (3,101.2) | **2.59×** | **2.53×** | 0.6% |
| `solidity_yul_ast_read` | solidity | read | 89,002 | 408.16 | 1.02× | **212.37** (419.1) | **1.92×** | **1.89×** | 1.1% |
| `solidity_yul_ast_write` | solidity | write | 89,002 | 105.43 | 1.02× | **32.24** (2,760.4) | **3.27×** | **3.21×** | 1.0% |
| `obs_ws_frames_read` | obs-websocket | read | 2,026 | 78.90 | 1.58× | **6.12** (331.1) | **12.89×** | **8.18×** | 0.8% |
| `obs_ws_frames_write` | obs-websocket | write | 2,026 | 3.11 | 1.07× | **0.90** (2,241.4) | **3.44×** | **3.21×** | 1.5% |
| `obs_ws_rpc_read` | obs-websocket | read | 2,560 | 3.12 | 1.02× | **2.12** (1,210.4) | **1.47×** | **1.45×** | 0.7% |
| `obs_ws_rpc_write` | obs-websocket | write | 2,560 | 1.95 | 0.99× | **0.64** (4,008.1) | **3.06×** | **3.08×** | 0.5% |
| `osmium_extract_read` | osmium-tool | read | 13,063 | 18.16 | 1.00× | **10.96** (1,191.8) | **1.66×** | **1.65×** | 0.5% |
| `osmium_extract_write` | osmium-tool | write | 13,063 | 16.96 | 0.99× | **12.67** (1,031.2) | **1.34×** | **1.35×** | 1.1% |

</details>

<details>
<summary><strong>For Agents</strong></summary>

### Branch & Commit Stack

- **Upstream base:** `upstream/main` (`aaa991b54d21`) → `origin/upstream-queue` (`c4474acc0957`, incl. complete `is_atomic.hpp` `IsAtomicValue<T>` + `is_atomic<T>` `PROBE-NEW1` guards also pushed to [`#294`](https://github.com/clockblocker/reflect-cpp/pull/294) @ `1093752de6af`)
- **Layer 2 prerequisites:** [`#339`](https://github.com/clockblocker/reflect-cpp/pull/339) (`baa064e2aa2e`) → [`#340`](https://github.com/clockblocker/reflect-cpp/pull/340) (`5eaf0d98ef6e`) → [`#341`](https://github.com/clockblocker/reflect-cpp/pull/341) (`182791628ed5`) → [`#342`](https://github.com/clockblocker/reflect-cpp/pull/342) (`1c0453f9bd98`) → [`#348`](https://github.com/clockblocker/reflect-cpp/pull/348) (`5ed9ef782e54`) → [`#349`](https://github.com/clockblocker/reflect-cpp/pull/349) (`b1ec6e26cae0`) → [`#350`](https://github.com/clockblocker/reflect-cpp/pull/350) (`bc96cdae8cf2`)
- **Layer A foundation:** [`#354`](https://github.com/clockblocker/reflect-cpp/pull/354) (`perf-queue/8-direct-core-foundation` @ `3be507f35cb5`)
- **Layer B Core PR:** [`#335`](https://github.com/clockblocker/reflect-cpp/pull/335) (`perf/json-maxxing` @ `b0df63da14fc`)
- **Stack +1..+3:** [`#351`](https://github.com/clockblocker/reflect-cpp/pull/351) (`9068f04c821b`) → [`#352`](https://github.com/clockblocker/reflect-cpp/pull/352) (`60d1a2047496`) → [`#353`](https://github.com/clockblocker/reflect-cpp/pull/353) (`4a65ee9ecb4a`)
- **Optional Side Compat PR:** [`#355`](https://github.com/clockblocker/reflect-cpp/pull/355) (`compat/json-legacy-dom-parser-hooks` @ `00c8a6e73c39`)
- **Wayfinder convergence maps completed:** `#70`, `#78`, `#84`, `#94`, `#104`, `#112`, `#119`
- **Companion workbench PR & issue:** [`clockblocker/refl-cpp-workbench#69`](https://github.com/clockblocker/refl-cpp-workbench/pull/69) (charts committed at `9e92f42a40fdd086fa9bb4114934f13711f76e64`), [`clockblocker/refl-cpp-workbench#68`](https://github.com/clockblocker/refl-cpp-workbench/issues/68)

### Verification Receipt (Exact Pushed SHAs: Core `#335` `b0df63da14fc`, Stack +3 `4a65ee9ecb4a`, Compat `#355` `00c8a6e73c39`)

| Check | Result | Notes |
| --- | --- | --- |
| `#103` 3-Tier External JSON Conformance (`run_conformance.py --tier all --sanitizers`) | **100% PASS (4/4 runs)** | Both Stack +3 (`4a65ee9ecb4a`) & Core `#335` (`b0df63da14fc`) on Clang 23 ASan+UBSan (`-gline-tables-only`) & GCC 13 `-O2`: **26/26 Tier 0 (`6,585/6,585` checks)** + **5/5 standalone compile+run probes (`PROBE-LR1`, `PROBE-W2R4`, `PROBE-W3C6`, `PROBE-W3A1`, `PROBE-NEW1`)** + **6/6 Tier 1 (`6,913/6,913` checks across 611 MIT `yyjson` fixtures)** + **4/4 Tier 2 (`5,738,615/5,738,615` checks: 409.4K special doubles + 5.30M nigeltao fxx + 29.4K `yyjson` num + all-Unicode bijection)** |
| Clang 23.1.6 static C++20 & C++23 (`-Wall -Wextra -Werror`) | **PASS** | Clean build + full direct/stack/Layer-A tests (`std::string::resize_and_overwrite` exercised in C++23) |
| Clang 23.1.6 shared (`-DREFLECTCPP_BUILD_SHARED=ON -fvisibility=hidden`) | **PASS** | Linked & ran direct generic, fast writers, and fast error suites (`RFL_API` verified) |
| Clang 23.1.6 mixed `-mavx2` TU vs non-AVX2 `libreflectcpp.a` | **PASS** | AVX2 isolated in `.cpp`; `+0` PP LOC delta on `rfl/json.hpp` under `-mavx2` (Clang & GCC) |
| Clang 23.1.6 `-stdlib=libc++` C++20 | **PASS** | `reflectcpp.cpp`, `reflectcpp_json.cpp`, `test_direct_core_foundation.cpp`, `test_direct_json_codec.cpp` compile `-Wall -Wextra -Werror` |
| Clang 23.1.6 `-DREFLECTCPP_JSON=OFF` | **PASS** | Layer A `test_direct_core_foundation`, `test_direct_field_names`, `test_numconv` build & pass without JSON |
| GCC 13.4.0 C++20, C++23 & strict `-O3 -Wall -Wextra -Werror` | **PASS** | Library + all direct/stack/Layer-A/`Variant`/`is_atomic` tests clean |
| Clang 15.0.7 (`src/reflectcpp_json.cpp` & `src/rfl/numconv.cpp`, `-O2 -Wall -Wextra -Werror`) | **PASS** | 0 warnings/errors |
| Standalone strict headers (23 Layer 2/A/B/Stack headers, Clang 23 & GCC 13 `-Wpedantic -Werror`) | **23/23 PASS** | `0` `clang-format` hunks across ALL 75 checked files (`#348`–`#355` all files + `#340`–`#342` new files) |
| `ASan + UBSan + LSan` C++20 & C++23 (`detect_leaks=1`, `halt_on_error=1`) | **PASS (11/11 TUs each)** | Covers new `Variant` self-alias UAF, `Box<AtomicAndExtra>`/`Box<AtomicAndRefl>`, `TaggedUnion` valueless `==`, and empty-key `fast_key_eq` UBSan regressions |
| `TSan` (Clang 23 C++20, 4-thread concurrent stress) | **PASS** | 0 data races across concurrent struct read/write, `NoExtraFields+FailFast`, and `DirectGeneric` |
| Optional Side Compat PR `#355` (`00c8a6e73c39`) | **PASS** | Standalone + reversed include order, multi-TU ODR, Clang 23 ASan+UBSan, GCC 13 `-Wall -Wextra -Werror`, conflict-free `git merge-tree` & live `ort` merge ASan+UBSan atop Stack +3 |
| 40w + 12w golden FNV-1a parity | **40/40 + 12/12 PASS** | Exact byte-for-byte parity vs `V0_main` on both Core `#335` (`b0df63da14fc`) and Stack +3 (`4a65ee9ecb4a`) |

</details>
