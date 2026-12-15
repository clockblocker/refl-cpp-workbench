> *AI-authored below this line.*

## An alternative engine for `yyjson`

Replaces the hot path of `rfl::json::read`, `rfl::json::write`, and (via Stack +1 [`#351`](https://github.com/clockblocker/reflect-cpp/pull/351)) `rfl::Generic` with a single-pass compile-time-specialized zero-DOM engine (`DirectJsonReader`, `DirectJsonWriter`, `DirectJsonPrimitives`, `DirectJsonBuf`) that falls back automatically to `yyjson` for non-default flags, syntax/complex-schema diagnostics, and exotic shapes while preserving exact byte-for-byte wire parity (`40/40` + `12/12` golden FNV-1a hashes).

![Overall performance vs main and Glaze](https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/474dd5e4b5dbbee47187704725b17cd64dc713b5/benchmarks/json-maxxing/charts/overall_perf.png)

![Consumer workflow performance](https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/474dd5e4b5dbbee47187704725b17cd64dc713b5/benchmarks/json-maxxing/charts/consumer_workflows.png)

> **Decomposed 11-PR Stack (Round 5):** Core PR [`clockblocker/reflect-cpp#335`](https://github.com/clockblocker/reflect-cpp/pull/335) (`perf/json-maxxing`, HEAD `4b95baeda1a2`) is slimmed to **15 files / `+6,365 / -51` raw engine LOC** (`+2,798` tests, `+48` docs; **0 lines modified** in pre-existing `rfl/*.hpp`, `Writer.hpp`, `Writer.cpp`, or `is_atomic.hpp`; `DirectJsonReader.hpp` at `1,523` raw / `1,602` `clang-format` LOC) and alone delivers **`2.343×`** on the 40-workload suite (`2.611×` real consumers, **`-42.0%`** `libreflectcpp.a` vs `main`) and **`2.616×`** on the 12-workload held-out adopter suite. Format-agnostic prerequisites live below in Layer 2 ([`#339`](https://github.com/clockblocker/reflect-cpp/pull/339)–[`#342`](https://github.com/clockblocker/reflect-cpp/pull/342), [`#348`](https://github.com/clockblocker/reflect-cpp/pull/348)–[`#350`](https://github.com/clockblocker/reflect-cpp/pull/350)), and 3 cleanly isolated opt-in accelerators stack above ([`#351`](https://github.com/clockblocker/reflect-cpp/pull/351) `DirectGeneric` → [`#352`](https://github.com/clockblocker/reflect-cpp/pull/352) `DirectJsonFastWriters` → [`#353`](https://github.com/clockblocker/reflect-cpp/pull/353) `DirectJsonFastError` zero-DOM `NoExtraFields`/`FailFast` & micro-fast-paths, full-stack tip `3cd9b35e4077`), bringing the full stack to **`2.773×`** on 40w (`3.531×` real consumers), **`2.828×`** on 12w held-out adopters, and **`1.23×–1.32×`** faster overall than `stephenberry/glaze` across both 1-arg and 2-arg reused-buffer modes (**`29/30`** wins vs `Glaze_strict` in 2-arg reuse mode, sweeping **`14/14` writes**).

### Stack Navigation & Exact LOC Breakdown

| Layer | PR | Branch | HEAD | Files | Engine LOC (`+`/`-`) | Test LOC | Doc LOC | Scope |
| :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: | :--- |
| Layer 2 (base) | [`clockblocker/reflect-cpp#339`](https://github.com/clockblocker/reflect-cpp/pull/339) | `perf-queue/1-lazy-zero-alloc-error` | `35b9981e8bd1` | 3 | `+372 / -70` | `+0` | `+0` | Lazy zero-alloc `rfl::Error` |
| Layer 2 | [`clockblocker/reflect-cpp#340`](https://github.com/clockblocker/reflect-cpp/pull/340) | `perf-queue/2-flat-lazy-object-index` | `94ff6c03afb1` | 2 | `+324 / -42` | `+61` | `+0` | Flat lazy open-addressing `rfl::Object` index + `find_ptr` |
| Layer 2 | [`clockblocker/reflect-cpp#341`](https://github.com/clockblocker/reflect-cpp/pull/341) | `perf-queue/3-generic-ptr-reader-fast-writer` | `4b55de3cf349` | 6 | `+433 / -7` | `+226` | `+0` | `generic::PtrReader` + `FastWriter` |
| Layer 2 | [`clockblocker/reflect-cpp#342`](https://github.com/clockblocker/reflect-cpp/pull/342) | `perf-queue/4-variant-lazy-probe-errors` | `537d2812994e` | 18 | `+456 / -143` | `+364` | `+0` | `VariantProbeGuard` zero-alloc variant probing |
| Layer 2 | [`clockblocker/reflect-cpp#348`](https://github.com/clockblocker/reflect-cpp/pull/348) | `perf-queue/5-fast-field-names` | `b08066a9373d` | 4 | `+1,031 / -67` | `+222` | `+0` | Value-level `DirectFieldNames` + single-NTTP `FieldNameCache` (incl. `[[no_unique_address]]`/empty-field C++20 fix) |
| Layer 2 | [`clockblocker/reflect-cpp#349`](https://github.com/clockblocker/reflect-cpp/pull/349) | `perf-queue/6-noexcept-and-json-io` | `0ea099a320a6` | 21 | `+326 / -85` | `+356` | `+0` | Conditional `noexcept` wrappers, `ViewReaderWithDefault` const fix, live wired chunked JSON stream I/O |
| Layer 2 | [`clockblocker/reflect-cpp#350`](https://github.com/clockblocker/reflect-cpp/pull/350) | `perf-queue/7-fast-numconv` | `a1b1a9aea5d9` | 4 | `+1,772 / -0` | `+265` | `+0` | Format-agnostic `rfl::internal::numconv` (Schubfach, Eisel-Lemire, `strtod_l` locale-safe fallback, branchless itoa, SWAR atoi) |
| **Core Engine** | **[`clockblocker/reflect-cpp#335`](https://github.com/clockblocker/reflect-cpp/pull/335)** | **`perf/json-maxxing`** | **`4b95baeda1a2`** | **15** | **`+6,365 / -51`** | **`+2,798`** | **`+48 / -0`** | **Slim zero-DOM Direct JSON Engine (`DirectJsonTraits`/`KeyHash`/`Primitives`/`Buf`/`Reader`/`ReaderVariants`/`Writer`) + differential/hardening tests** |
| Stack +1 | [`clockblocker/reflect-cpp#351`](https://github.com/clockblocker/reflect-cpp/pull/351) | `perf/json-direct-generic` | `312bbd967a93` | 8 | `+631 / -4` | `+391` | `+0` | Zero-DOM `DirectGeneric` reader & writer (with `rfl::Generic` / `rfl::Object` / `rfl::ExtraFields` fast path) |
| Stack +2 | [`clockblocker/reflect-cpp#352`](https://github.com/clockblocker/reflect-cpp/pull/352) | `perf/json-fast-struct-writers` | `e10128d6fc34` | 3 | `+867 / -55` | `+221` | `+0` | `DirectJsonFastWriters` single-ensure register-pointer flat-struct & bounded-vector writers |
| Stack +3 | [`clockblocker/reflect-cpp#353`](https://github.com/clockblocker/reflect-cpp/pull/353) | `perf/json-fast-error-and-micro` | `3cd9b35e4077` | 5 | `+452 / -15` | `+223` | `+33` | `DirectJsonFastError`: zero-DOM `NoExtraFields`/`FailFast`, leaf straight-line reader, GeoJSON `[double,double]` pair fast path |

- **Benchmarks, 9 JSON receipts & chart script (`plot_pr_charts.py`):** [`clockblocker/refl-cpp-workbench#69`](https://github.com/clockblocker/refl-cpp-workbench/pull/69)
- **30-round measurement receipt:** [`clockblocker/refl-cpp-workbench#68`](https://github.com/clockblocker/refl-cpp-workbench/issues/68)
- **Speculative packet probing (`rfl::NoExtraFields` + `rfl::FailFast`, Stack +3 [`#353`](https://github.com/clockblocker/reflect-cpp/pull/353)):** default `rfl::json::read` ignores unknown keys (`22.41 us → 2.01 us`, **11.17×** vs `main`); plain `rfl::NoExtraFields` validates full syntax and collects all unexpected/missing-field errors zero-DOM (`70.78 us → 13.66 us`, **5.18×** vs `main` / **3.13×** vs `V1_uq`); adding `rfl::FailFast` aborts immediately on the first unexpected key without scanning the remaining payload on the default `flag == 0` direct JSON fast path for eligible root structs (`9.12 us → 0.89 us`, **10.29×** vs `main` `FailFast` and **79.8×** vs `main` `NoExtraFields`; documented in `docs/content/processors.md`).

<details open>
<summary><strong>Q&amp;A: Is <code>yyjson</code> still needed? Why is this faster than <code>yyjson</code>?</strong></summary>

### Is `yyjson` still needed?

**Not really** — it is kept here for public API compatibility and cold fallbacks, but it could be removed.

- **Public API (breaking change to drop):** `yyjson_read_flag` / `yyjson_write_flag` (`rfl::json::pretty`), `yyjson_val*` (`Reader::InputVarType`, `from_json_obj`, custom `Parser` specializations), and `Writer::doc()`.
- **Cold fallbacks:** non-zero flags (`pretty`, comments, trailing commas), syntax and complex-schema diagnostics, `to_schema`, and non-direct shapes (`> 128` fields, `NoFieldNames`, `AddTagsToVariants`, `AddNamespacedTagsToVariants`, `AllowRawPtrs` on reads — supported directly on writes, `rfl::NamedTuple`, and embedded custom-`Parser` fields).
- **Future removal:** `rfl::internal::numconv` ([`#350`](https://github.com/clockblocker/reflect-cpp/pull/350)) and `DirectJsonPrimitives` ([`#335`](https://github.com/clockblocker/reflect-cpp/pull/335)) already replace `yyjson`'s hot-path algorithms (AVX2/SSE2/NEON/SWAR string scan/escape, strict UTF-8/surrogates, Eisel-Lemire float parse, exact-parity Schubfach float format); dropping `yyjson` in a future major release only needs a pretty-printer, direct `to_schema`, native syntax/multi-error diagnostics, and replacing the `yyjson_*` API types.

### `yyjson` is already fast — why is this 2×–13× faster?

Same algorithmic floor (SIMD/SWAR string scan/escape, Eisel-Lemire, compact scalar `kDigits200` Schubfach, 4-digit `itoa`), minus everything a generic C DOM is forced to do:

- **One pass, zero DOM:** `yyjson` allocates a full DOM (`yyjson_doc` / 24 B `yyjson_mut_val` nodes), copies keys and strings into its pool, then walks everything a second time. `DirectJsonReader` reads directly from `std::string_view` into C++ fields, and `DirectJsonWriter` formats once into a single-frame `DirectJsonBuf`: `rfl::json::write(obj, out)` writes **directly** into reused non-aliasing `out.data()` when `out.size() >= 4096` (with capped incremental growth, spilling out-of-capacity growth to raw TLS scratch and finalizing once via legal C++23 `resize_and_overwrite` / C++20 `assign` or a 2-instruction iterator-range `erase`, eliminating both the staging copy and libstdc++ 2× doubling bloat), while 1-arg `write(obj)` and small (`< 4096 B`), empty, or directly-aliased (`write(s, s)`) outputs stage in `alignas(64) stack_[4096]` or a re-entrancy-safe TLS scratch buffer (`+2048 B` offset to avoid 4K-aliasing on `memcpy`).
- **Compile-time schema knowledge:**
  - *Writes:* `consteval`-baked `,"key":` `memcpy` + upfront headroom checks per flat struct/array ([`#352`](https://github.com/clockblocker/reflect-cpp/pull/352)).
  - *Reads:* declaration-order `memcmp` fast path (falling back to a `consteval` open-addressed `.rodata` hash table `kHashTable` in `DirectJsonKeyHash` when out of order), type-directed scalar parsing, 1-cycle leading-byte token masks to prune untagged `Variant` alternatives, grammar-only skipping of unknown fields, and immediate zero-DOM unknown-key rejection under `rfl::NoExtraFields, rfl::FailFast` ([`#353`](https://github.com/clockblocker/reflect-cpp/pull/353), on the default `flag == 0` direct JSON fast path for eligible root structs).
- **`rfl::Generic` without reflection tax:** `main` deserialized `Generic` by probing `std::variant` alternatives with heap-allocated `Error` strings on misses and linearly scanned `rfl::Object` keys; `DirectGeneric` ([`#351`](https://github.com/clockblocker/reflect-cpp/pull/351)) + [`#339`](https://github.com/clockblocker/reflect-cpp/pull/339)–[`#342`](https://github.com/clockblocker/reflect-cpp/pull/342) eliminate both.

</details>

<details>
<summary><strong>Core <code>#335</code> Standalone vs Full Stack +3 + Real-World Citations &amp; Full Per-Workload Tables</strong></summary>

### Structural before / after

```text
// Before (upstream/main — two-pass generic DOM + heap-allocating errors):
write: struct -> ptr_named_tuple -> yyjson_mut_doc (24B/node + strncpy keys/vals)
              -> yyjson_mut_write_opts (malloc) -> copy to std::string -> free x2

read:  json_sv -> yyjson_read_opts (16B/token DOM + strbuf) -> Parser/ViewReader
               -> key lookup + Result<T> per field + string copy -> free DOM

// After (perf/json-maxxing stack — single-pass zero-DOM split headers):
write: struct -> DirectJsonWriter (+ DirectJsonFastWriters in #352: consteval baked ,"key":
               memcpy + SIMD/SWAR escaper + kDigits200 Schubfach / 4-digit itoa into DirectJsonBuf:
               directly into reused non-aliasing std::string& >= 4 KiB, or stack/TLS scratch)

read:  json_sv -> DirectJsonReader (+ DirectJsonReaderVariants + DirectGeneric in #351 +
               DirectJsonFastError in #353: straight-line memcmp or consteval open-addressed
               .rodata hash table kHashTable + 1-shot SIMD/SWAR string scan + Eisel-Lemire/SWAR
               numbers directly into fields)
               -> cold yyjson fallback only for syntax/complex-schema diagnostics or non-zero flags
```

### Core `#335` Standalone (`4b95baeda1a2`) vs Full Stack +3 (`3cd9b35e4077`)

Measured side-by-side (30 cyclic rounds, core 0, `results/core335_vs_stack3_40w_30r.json` and `results/core335_vs_stack3_gp12_30r.json`):

| Bucket | `V0_main` (`aaa991b54d21`) | Core [`#335`](https://github.com/clockblocker/reflect-cpp/pull/335) Standalone (`4b95baeda1a2`) | Full Stack +3 [`#353`](https://github.com/clockblocker/reflect-cpp/pull/353) (`3cd9b35e4077`) | Primary Delta Drivers (`#351`–`#353`) |
| :--- | ---: | ---: | ---: | :--- |
| **40w All** | 1.000× | **2.343×** | **2.792×** | `#351` `DirectGeneric` (`Generic` reads/writes), `#352` flat/bounded writers, `#353` GeoJSON/leaf readers |
| 40w Reads | 1.000× | **1.999×** | **2.386×** | `#351` (`slang_lsp_rpc_read`, `moqx_schema`, `holoscan`), `#353` (`citm_read`, `canada_read`, `record16_read`) |
| 40w Writes | 1.000× | **2.792×** | **3.320×** | `#351` (`slang_lsp_rpc_write`, `holoscan`, `wolf_openapi`), `#352` (`licenses`/`record2`/`record16`/`glaze_abc`/`slang_lsp`) |
| 40w Real-Consumers | 1.000× | **2.611×** | **3.548×** | `#351` `DirectGeneric` drives `2.2×–3.1×` on `slang`/`moqx`/`holoscan`/`wolf_openapi` |
| 40w Official (+ synthetic) | 1.000× | **2.058×** | **2.098×** | `#352` + `#353` |
| 40w Glaze-Published | 1.000× | **2.034×** | **2.027×** | Core `#335` hits `1.75×` `glaze_abc_read` / `2.94×` `glaze_abc_write`; Stack +2 reaches `3.11×` `glaze_abc_write` |
| **12w Held-Out Adopters (All)** | 1.000× | **2.616×** | **2.816×** | `#351` (`obs_ws_frames_read` `8.74× -> 12.98×`), `#352` + `#353` (`transmission`, `solidity`, `osmium`) |
| 12w Held-Out Adopters (Reads) | 1.000× | **2.379×** | **2.569×** | `#351` + `#353` |
| 12w Held-Out Adopters (Writes) | 1.000× | **2.877×** | **3.086×** | `#351` + `#352` |
| `libreflectcpp.a` (`.text`) | 1,498.2 KiB (698.2 KiB) | **868.4 KiB (473.5 KiB, −42.0%)** | **931.6 KiB (500.0 KiB, −37.8%)** | Both dramatically smaller than `V0_main` |

### Real-world OSS consumer citations

| Project | Kind | Location | Concrete pain solved |
| :--- | :--- | :--- | :--- |
| `hudson-trading/slang-server` | Existing consumer | [`JsonRpcServer.h#L53-L132`](https://github.com/hudson-trading/slang-server/blob/1b413a4655877a55b3f8a450c23e4ba6c2bf4267/include/lsp/JsonRpcServer.h#L53-L132) | Every LSP request/response runs a 2-stage pipeline (`json::read<RpcRequest>` → `from_generic<P>`, `to_generic` → `json::write<RpcResponse>`, twice per keystroke for `DidChange`) with heavy untagged `rfl::Variant`s; sped up **6.03×** on RPC reads and **4.18×** on RPC writes. |
| `FANUC-CORPORATION/fanuc_driver` | Existing consumer | [`rmi.cpp#L290-L344`](https://github.com/FANUC-CORPORATION/fanuc_driver/blob/da5db3f611cdc9dffe687e056c4e79bea584bf5c/fanuc_libs/rmi/src/rmi.cpp#L290-L344) | Probes every incoming TCP JSON reply against `InstructionResponse` and queued response types until one matches; sped up **11.18×** (`11.17×` in dedicated probe harness) under default semantics, **5.18×** under `rfl::NoExtraFields`, and **10.29×** (`79.8×` vs `main` `NoExtraFields`) with `rfl::NoExtraFields, rfl::FailFast`. |
| `games-on-whales/wolf` | Existing consumer | [`openapi.cpp#L41-L103`](https://github.com/games-on-whales/wolf/blob/ac2461f68feda41fdc7a7c8e812b9ab4b80520b7/src/moonlight-server/api/openapi.cpp#L41-L103), [`endpoints.cpp#L25-L163`](https://github.com/games-on-whales/wolf/blob/ac2461f68feda41fdc7a7c8e812b9ab4b80520b7/src/moonlight-server/api/endpoints.cpp#L25-L163) | Assembles OpenAPI specs via `to_schema<T>` → `json::read<JSONSchema>` → `json::write` and serves 17–25 field REST/config structs containing `TaggedUnion` runners; sped up **3.10×** on OpenAPI builds and **2.66×** on API writes. |
| `openmoq/moqx` | Existing consumer | [`Loader.cpp#L78-L79`](https://github.com/openmoq/moqx/blob/60bab7f13925acbaf578670223e660d71e891547/src/config/Loader.cpp#L78-L79), [`LoaderTest.cpp#L368-L392`](https://github.com/openmoq/moqx/blob/60bab7f13925acbaf578670223e660d71e891547/test/config/LoaderTest.cpp#L368-L392) | Parses 84 KiB JSON schemas (`50`-key `$defs`) into `rfl::Generic` and validates typed `ParsedConfig` with `rfl::NoExtraFields`; sped up **5.15×** on schema reads and **7.49×** on config reads. |
| `nvidia-holoscan/holoscan-sdk` | Existing consumer | [`reflect_backend.cpp#L16-L31`](https://github.com/nvidia-holoscan/holoscan-sdk/blob/358c772f2d2e88d117651a961d6f6bf9b650cf8d/src/config/reflect_backend.cpp#L16-L31) | Loads 79–82 key dynamic JSON execution plans into `rfl::Generic` and queries nested `rfl::Object` maps via zero-copy `find_ptr`; sped up **12.12×** on writes, **3.73×** on reads, and **3.60×** on lookups. |

### Methodology

All runs use **Clang 23.1.6 (`-O3 -DNDEBUG`, portable SSE2 — no `-march=native` / no AVX2)**, 30 cyclic-interleaved rounds pinned to core 0, and single-threaded suite compilation (`--compile-jobs 1` / `--jobs 1`) on Linux x86-64. Every receipt below was captured fresh on the exact pushed full-stack HEAD `3cd9b35e4077` (and Core [`#335`](https://github.com/clockblocker/reflect-cpp/pull/335) standalone HEAD `4b95baeda1a2` above):

- `V0_main`: `upstream/main` (`aaa991b54d21`, C++20)
- `V1_uq`: `upstream-queue` benchmark checkout (`c73e8a580b55`, C++20) — pre-Layer-2 baseline (the git branch stack begins at `origin/upstream-queue` → Layer 2 [`#339`](https://github.com/clockblocker/reflect-cpp/pull/339)–[`#342`](https://github.com/clockblocker/reflect-cpp/pull/342), [`#348`](https://github.com/clockblocker/reflect-cpp/pull/348)–[`#350`](https://github.com/clockblocker/reflect-cpp/pull/350) → Core [`#335`](https://github.com/clockblocker/reflect-cpp/pull/335) → Stack +1/+2/+3 [`#351`](https://github.com/clockblocker/reflect-cpp/pull/351)–[`#353`](https://github.com/clockblocker/reflect-cpp/pull/353), so `V_json_max` vs `V1_uq` reflects the combined Layer 2 + Direct Engine + Stack +1/+2/+3 speedup, and footprint deltas are shown against both `V0_main` and `V1_uq`).
- `V_json_max`: full JSON-Maxxing stack tip `perf/json-fast-error-and-micro` (`3cd9b35e4077`, C++20)
- `Glaze_strict` / `Glaze_default`: `stephenberry/glaze` `v9.1.0-64-gbc55f19d` (`bc55f19d8d55`, **C++23** header-only, no `yyjson` fallback; `Glaze_strict` sets `error_on_missing_keys=true`, `skip_null_members=true` to match `reflect-cpp` required-field/optional semantics). Both **1-arg** (`rfl::json::write(obj)` vs `glz::write<Opts>(obj)`) and **2-arg reused-buffer** (`rfl::json::write(obj, buf)` vs `glz::write<Opts>(obj, buf)`) modes are reported below to eliminate Glaze's 1-arg `return {buffer};` extra copy distortion (`glaze/core/write.hpp:126`), and `holoscan_generic_lookup` uses zero-copy `obj.find_ptr(k)` to match Glaze's `obj.find(k)` (falling back to `obj.get(k)` on `V0_main`/`V1_uq` where `find_ptr` does not exist).

### 1. 40-workload `reflect-cpp` strict golden-parity suite (`40/40` exact FNV-1a parity)

Zero regressions vs `V0_main` or `V1_uq` across all 40 workloads (minimum speedup: `canada_write` `1.14×` vs `V0_main`, `1.13×` vs `V1_uq`; median `V_json_max` IQR `0.7%`, max `2.7%` on `holoscan_generic_write`).

#### Speedup geomeans (vs `V0_main` and vs `V1_uq`)

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` (vs `main`) | `V_json_max` (vs `uq`) |
| --- | ---: | ---: | ---: | ---: | ---: |
| **All** | 40 | **1.000×** | **1.180×** | **2.773×** | **2.351×** |
| **Reads** | 21 | **1.000×** | **1.130×** | **2.396×** | **2.119×** |
| **Writes** | 19 | **1.000×** | **1.236×** | **3.260×** | **2.638×** |
| **Real-Consumers** | 22 | **1.000×** | **1.352×** | **3.531×** | **2.611×** |
| **Official (+ synthetic)** | 14 | **1.000×** | **1.001×** | **2.071×** | **2.071×** |
| **Glaze-Published** | 4 | **1.000×** | **0.989×** | **2.039×** | **2.061×** |
| *Orig 29 (comparable w/ earlier runs)* | 29 | 1.000× | 1.136× | **2.628×** | **2.314×** |
| *New 7 (real-world consumer paths)* | 7 | 1.000× | 1.522× | **4.130×** | **2.711×** |
| `Consumer:holoscan` | 3 | 1.000× | 2.277× | **5.456×** | **2.396×** |
| `Consumer:moqx` | 3 | 1.000× | 1.378× | **4.560×** | **3.305×** |
| `Consumer:fanuc` | 3 | 1.000× | 1.149× | **3.869×** | **3.364×** |
| `Consumer:slang` | 8 | 1.000× | 1.314× | **3.625×** | **2.758×** |
| `Consumer:wolf` | 5 | 1.000× | 1.128× | **2.117×** | **1.876×** |

#### Build & binary footprint (`--compile-jobs 1`, 8 TUs)

| Variant | Commit | `libreflectcpp.a` (`.text`) | Total `.o` | `.so` (`.text`) | Total Compile |
| --- | --- | ---: | ---: | ---: | ---: |
| `V0_main` | `aaa991b54d21` | 1,498.2 KiB (698.2 KiB) | 13.81 MiB (14,136.5 KiB) | 8,480.1 KiB (5,041.9 KiB) | 84.68 s |
| `V1_uq` | `c73e8a580b55` | 782.3 KiB (425.2 KiB) | 12.47 MiB (12,773.1 KiB) | 7,376.0 KiB (4,097.9 KiB) | 75.07 s |
| `V_core335` (Core `#335`) | `4b95baeda1a2` | **868.4 KiB (473.5 KiB)** | 17.21 MiB (17,623.1 KiB) | 9,904.5 KiB (5,965.1 KiB) | 98.75 s |
| `V_json_max` (Full Stack) | `3cd9b35e4077` | **931.6 KiB (500.0 KiB)** | 17.50 MiB (17,922.9 KiB) | 10,177.6 KiB (6,173.5 KiB) | 101.63 s |
| Δ Full Stack vs `V0_main` | — | **-37.8%** (-28.4%) | +26.8% | +20.0% (+22.4%) | +20.0% |
| Δ Full Stack vs `V1_uq` | — | +19.1% (+17.6%) | +40.3% | +38.0% (+50.7%) | +35.4% |

*Footprint note:* Dropping the 5.5k-LOC `TableVm` subsystem cut `libreflectcpp.a` by **-42.0%** on Core [`#335`](https://github.com/clockblocker/reflect-cpp/pull/335) (`868.4 KiB`) and **-37.8%** on the full stack (`931.6 KiB` vs `V0_main` `1,498.2 KiB`). On the apples-to-apples 21-workload In-Repo suite, `V_json_max` compiles in `15.87 s` / `1.51 MiB .o` (`+0.3%` compile vs `V0_main`; `-12.1%` compile / `-4.0%` `.o` vs `Glaze_strict`). Per-TU `.o` vs `V0_main`: `official` `+15.0%`, `glaze_pub` `+11.9%`, `holoscan` `-3.5%`, `wolf` `+5.6%`, `fanuc` `+26.1%`, `moqx` `+40.0%`, `slang` `+36.4%`. Per-TU `.o` vs `V1_uq`: `official` `+43.0%`, `glaze_pub` `+39.8%`, `holoscan` `+17.7%`, `wolf` `+25.7%`, `fanuc` `+64.4%`, `moqx` `+49.7%`, `slang` `+42.0%`.

#### Per-workload results (all 40 workloads, median of 30 rounds)

| Workload | Group | Dir | Bytes | `V0_main` us | `V0_main` MB/s | `V1_uq` us | `V1_uq` vs `main` | `V_json_max` us | `V_json_max` MB/s | `V_json_max` vs `main` | `V_json_max` vs `uq` | IQR% |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `citm_read` | official | read | 1,727,204 | 906.57 | 1905.2 | 878.56 | 1.03× | 626.83 | 2755.4 | **1.45×** | **1.40×** | 0.7% |
| `citm_write` | official | write | 479,887 | 452.50 | 1060.5 | 453.07 | 1.00× | 116.79 | 4109.0 | **3.90×** | **3.90×** | 1.4% |
| `canada_read` | official | read | 2,251,060 | 2746.60 | 819.6 | 2658.83 | 1.03× | 1602.90 | 1404.4 | **1.71×** | **1.66×** | 1.1% |
| `canada_write` | official | write | 2,090,326 | 2743.00 | 762.1 | 2726.35 | 1.01× | 2405.06 | 869.1 | **1.14×** | **1.13×** | 0.4% |
| `licenses_read` | official | read | 91,245 | 80.69 | 1130.8 | 77.54 | 1.04× | 61.68 | 1479.4 | **1.31×** | **1.26×** | 0.8% |
| `licenses_write` | official | write | 39,934 | 34.18 | 1168.3 | 34.17 | 1.00× | 8.92 | 4479.4 | **3.83×** | **3.83×** | 1.2% |
| `person_read` | official | read | 523 | 0.37 | 1427.5 | 0.36 | 1.02× | 0.23 | 2314.2 | **1.62×** | **1.60×** | 0.6% |
| `person_write` | official | write | 233 | 0.29 | 802.9 | 0.30 | 0.98× | 0.08 | 2995.3 | **3.74×** | **3.82×** | 0.6% |
| `record2_read` | official | read | 348,353 | 292.83 | 1189.6 | 296.39 | 0.99× | 232.34 | 1499.4 | **1.26×** | **1.28×** | 0.8% |
| `record2_write` | official | write | 348,353 | 503.09 | 692.4 | 510.54 | 0.98× | 219.93 | 1583.9 | **2.28×** | **2.32×** | 0.3% |
| `record16_read` | official | read | 2,288,353 | 2379.39 | 961.7 | 2443.56 | 0.97× | 1442.64 | 1586.2 | **1.64×** | **1.69×** | 1.2% |
| `record16_write`* | official | write | 2,288,353 | 7140.81 | 320.5 | 7397.84 | 0.98× | 1839.48 | 1244.0 | **3.88×** | **4.03×** | 0.6% |
| `telemetry_read` | synthetic | read | 1,850 | 2.29 | 807.4 | 2.29 | 1.00× | 1.46 | 1266.0 | **1.57×** | **1.57×** | 0.5% |
| `telemetry_write` | synthetic | write | 1,850 | 2.28 | 812.6 | 2.30 | 0.99× | 0.82 | 2249.9 | **2.77×** | **2.79×** | 0.6% |
| `slang_lsp_read` | slang | read | 55,210 | 80.87 | 682.7 | 80.70 | 1.00× | 46.56 | 1185.9 | **1.74×** | **1.73×** | 0.4% |
| `slang_lsp_write` | slang | write | 55,210 | 64.03 | 862.3 | 64.79 | 0.99× | 14.60 | 3782.2 | **4.38×** | **4.43×** | 0.4% |
| `slang_config_read` | slang | read | 1,754 | 10.29 | 170.5 | 8.41 | 1.22× | 3.00 | 585.1 | **3.44×** | **2.81×** | 0.3% |
| `slang_config_write` | slang | write | 1,495 | 3.41 | 438.9 | 1.55 | 2.20× | 0.58 | 2587.2 | **5.90×** | **2.68×** | 0.5% |
| `slang_wcp_read` | slang | read | 1,274 | 2.32 | 548.8 | 2.29 | 1.01× | 1.16 | 1094.9 | **2.00×** | **1.97×** | 0.5% |
| `slang_wcp_write` | slang | write | 1,274 | 1.75 | 728.1 | 1.76 | 0.99× | 0.46 | 2794.6 | **3.84×** | **3.87×** | 0.6% |
| `slang_lsp_rpc_read` | slang | read | 11,249 | 369.40 | 30.4 | 275.34 | 1.34× | 61.27 | 183.6 | **6.03×** | **4.50×** | 1.1% |
| `slang_lsp_rpc_write` | slang | write | 28,449 | 275.01 | 103.5 | 111.09 | 2.47× | 65.84 | 432.1 | **4.18×** | **1.69×** | 1.1% |
| `fanuc_rmi_read` | fanuc | read | 992 | 1.41 | 702.1 | 1.41 | 1.00× | 0.89 | 1110.6 | **1.58×** | **1.58×** | 0.4% |
| `fanuc_rmi_write` | fanuc | write | 992 | 1.47 | 674.4 | 1.52 | 0.97× | 0.45 | 2205.8 | **3.27×** | **3.38×** | 0.7% |
| `fanuc_rmi_probe_miss` | fanuc | read | 3,130 | 21.44 | 146.0 | 13.70 | 1.57× | 1.92 | 1631.5 | **11.18×** | **7.14×** | 1.6% |
| `wolf_config_read` | wolf | read | 15,046 | 19.19 | 784.2 | 18.68 | 1.03× | 9.36 | 1608.3 | **2.05×** | **2.00×** | 0.6% |
| `wolf_config_write` | wolf | write | 15,046 | 9.20 | 1635.8 | 9.24 | 0.99× | 4.60 | 3267.8 | **1.99×** | **2.00×** | 0.8% |
| `wolf_openapi_build` | wolf | write | 25,059 | 1082.35 | 23.1 | 602.21 | 1.80× | 348.86 | 71.8 | **3.10×** | **1.72×** | 0.9% |
| `wolf_api_read` | wolf | read | 17,677 | 27.73 | 637.5 | 27.51 | 1.01× | 21.93 | 806.0 | **1.26×** | **1.25×** | 1.0% |
| `wolf_api_write` | wolf | write | 17,677 | 14.36 | 1231.1 | 14.54 | 0.99× | 5.40 | 3272.9 | **2.66×** | **2.69×** | 0.6% |
| `moqx_config_read` | moqx | read | 942 | 11.84 | 79.5 | 8.13 | 1.46× | 1.58 | 595.6 | **7.49×** | **5.14×** | 0.6% |
| `moqx_config_write` | moqx | write | 942 | 1.30 | 725.9 | 1.29 | 1.00× | 0.53 | 1782.0 | **2.46×** | **2.44×** | 0.5% |
| `moqx_schema_generic_read` | moqx | read | 84,620 | 519.25 | 163.0 | 290.37 | 1.79× | 101.04 | 837.5 | **5.15×** | **2.87×** | 0.7% |
| `holoscan_generic_read` | holoscan | read | 90,144 | 808.12 | 111.5 | 516.82 | 1.56× | 217.23 | 415.0 | **3.73×** | **2.38×** | 0.8% |
| `holoscan_generic_write` | holoscan | write | 63,098 | 376.43 | 167.6 | 56.27 | 6.69× | 31.04 | 2032.9 | **12.12×** | **1.81×** | 2.7% |
| `holoscan_generic_lookup` | holoscan | read | 6,168 | 9.81 | 628.5 | 8.68 | 1.13× | 2.73 | 2261.9 | **3.60×** | **3.19×** | 0.9% |
| `glaze_obj_read` | glaze_pub | read | 671 | 1.25 | 536.0 | 1.20 | 1.04× | 0.68 | 987.3 | **1.84×** | **1.77×** | 0.7% |
| `glaze_obj_write` | glaze_pub | write | 748 | 1.06 | 702.7 | 1.07 | 0.99× | 0.62 | 1200.4 | **1.71×** | **1.73×** | 1.6% |
| `glaze_abc_read` | glaze_pub | read | 101,297 | 141.89 | 713.9 | 150.98 | 0.94× | 82.19 | 1232.4 | **1.73×** | **1.83×** | 0.5% |
| `glaze_abc_write` | glaze_pub | write | 101,297 | 119.88 | 845.0 | 121.51 | 0.99× | 37.78 | 2681.1 | **3.17×** | **3.21×** | 0.8% |

*\*`record16_write`: `V0_main` and `V1_uq` allocate a 2.29 MB `yyjson_mut_write_opts` output buffer + `std::string` copy per call (`7.14 ms`, with glibc `mmap`/`munmap` overhead when crossing `M_MMAP_THRESHOLD`); `V_json_max` formats into its retained TLS `DirectJsonBuf` scratch arena (`1.84 ms` / `3.88×` in 1-arg `alloc`, and `0.80 ms` in 2-arg `reuse` mode — note 1-arg `> 128 KiB` writes are sensitive to glibc's dynamic `M_MMAP_THRESHOLD` across `dlopen`'d variants).*

### 2. Speculative packet probing & `rfl::NoExtraFields` (`fanuc-libs`, 30-round receipt)

Measured via `bench_fanuc_probe_miss.py` (`results/fanuc_probe_miss_30r.json`, 30 cyclic rounds, core 0, 20 mismatched probes across 4 non-instruction FANUC RMI replies; `reflect-cpp` parses 3,130 bytes, while `Glaze_strict` parses 3,060 bytes due to minor whitespace/field differences in its Glaze struct fixture):

```cpp
// Default rfl::json::read<T> ignores unknown keys (22.41 us -> 2.01 us, 11.17x):
auto r = rfl::json::read<InstructionResponse>(packet);

// Plain rfl::NoExtraFields validates full syntax and collects all errors zero-DOM (70.78 us -> 13.66 us, 5.18x vs main / 3.13x vs V1_uq):
auto r = rfl::json::read<InstructionResponse, rfl::NoExtraFields>(packet);

// Opt-in rfl::NoExtraFields + rfl::FailFast aborts immediately on the first unexpected key
// without scanning the remaining payload on the default flag==0 direct JSON fast path
// (9.12 us -> 0.89 us, 10.29x vs main FailFast; 79.8x vs main NoExtraFields):
auto r = rfl::json::read<InstructionResponse, rfl::NoExtraFields, rfl::FailFast>(packet);
```

| Mode | `V0_main` | `V1_uq` | `V_json_max` (`3cd9b35e4077`) | Speedup vs `main` | `Glaze_strict` (3,060 B) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Default `rfl::json::read<T>` (ignores unknown keys) | 22.41 us (139.7 MB/s) | 14.29 us (219.0 MB/s) | **2.01 us** (1,560.0 MB/s) | **11.17×** | — |
| `rfl::NoExtraFields` (single-pass zero-DOM multi-error + full syntax) | 70.78 us (44.2 MB/s) | 42.69 us (73.3 MB/s) | **13.66 us** (229.1 MB/s) | **5.18×** (`3.13×` vs `uq`) | — |
| `rfl::NoExtraFields, rfl::FailFast` (immediate abort on 1st unexpected key) | 9.12 us (343.3 MB/s) | 5.81 us (538.6 MB/s) | **0.89 us** (3,532.6 MB/s) | **10.29×** (`6.55×` vs `uq`, `79.8×` vs `NoExtraFields`) | 0.30 us (10,231.5 MB/s)* |

*\*Both `rfl::NoExtraFields, rfl::FailFast` (on the default `flag == 0` direct JSON fast path for eligible root structs) and `Glaze_strict` return on the first unexpected key without scanning the rest of the payload. `rfl::json::read` additionally constructs a lazy `rfl::Error` / `rfl::Result<T>` carrying the unexpected key name and matches upstream `NamedTupleParser` semantics (`"Value named '<key>' not used."`), whereas `Glaze_strict` returns a numeric `error_ctx` code.*

### 3. Cross-library comparison vs `stephenberry/glaze` (`v9.1.0-64-gbc55f19d`)

#### 3A. 30-workload cross-library main suite — 1-arg `write(obj)` (`glaze_main30_30r.json`)

`V_json_max` wins **27/30 workloads** vs `Glaze_strict` (**27/30** vs `Glaze_default`; **14/16 reads**, **13/14 writes**, **`1.318×` faster overall**). Notably, `V_json_max` beats `Glaze_strict` on `glaze_abc_read` (`82.05 us` vs `92.92 us`, `1.13×`), `glaze_abc_write` (`37.87 us` vs `64.09 us`, `1.69×`), `licenses_write` (`9.04 us` vs `20.31 us`, `2.25×`), `wolf_config_write` (`4.62 us` vs `5.19 us`, `1.12×`), and `holoscan_generic_lookup` (`2.67 us` vs `3.70 us`, `1.38×`). The only 3 workloads where `Glaze_strict` edges out `V_json_max` are `fanuc_rmi_probe_miss` (`1.91 us` vs `0.29 us`, `0.15×`), `canada_write` (`2386.17 us` vs `2378.14 us`, `0.997×`, −0.3%), and `wolf_api_read` (`21.95 us` vs `21.79 us`, `0.992×`, −0.8%).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 30 | 1.000× | 1.165× | **2.530×** | 1.920× | 1.968× | **1.317× faster** |
| **All (excl. `fanuc_rmi_probe_miss`)** | 29 | 1.000× | 1.153× | **2.403×** | 1.693× | 1.739× | **1.419× faster** |
| **Reads** | 16 | 1.000× | 1.149× | **2.195×** | 2.004× | 2.061× | **1.095× faster** (`1.250×` excl. probe miss) |
| **Writes** | 14 | 1.000× | 1.184× | **2.976×** | 1.829× | 1.867× | **1.627× faster** (13/14 wins) |
| **Real-Consumers** | 12 | 1.000× | 1.406× | **3.374×** | 3.021× | 3.103× | **1.117× faster** |
| **Official (+ synthetic)** | 14 | 1.000× | 1.040× | **2.098×** | 1.385× | 1.420× | **1.514× faster** |
| **Glaze-Published (`json_performance`)** | 4 | 1.000× | 0.984× | **2.054×** | 1.549× | 1.575× | **1.326× faster** |

#### 3B. 30-workload cross-library main suite — apples-to-apples 2-arg reused-buffer `write(obj, buf)` (`glaze_main30_reuse_30r.json`)

Glaze's 1-arg `glz::write<Opts>(obj)` ends with `return {buffer};` (`glaze/core/write.hpp:126`), which forces an extra heap allocation + deep copy on every write call. Comparing 2-arg `rfl::json::write(obj, buf)` against `glz::write<Opts>(obj, buf)` eliminates that copy distortion — and with our zero-copy, zero-bloat direct-to-`std::string&` write path, `V_json_max` wins **29/30 workloads** vs `Glaze_strict` (**28/30** vs `Glaze_default`; **15/16 reads**, **14/14 writes sweep**, **`1.293×` faster overall**, **`1.607×` faster on writes**), beating `Glaze_strict` on **every single workload except default-mode `fanuc_rmi_probe_miss`** (`1.90 us` vs `0.29 us`, `0.16×`) — including `canada_write` (`2146.32 us` vs `2231.74 us`, `1.04×`), `wolf_config_write` (`4.29 us` vs `4.66 us`, `1.09×`), `wolf_api_read` (`21.88 us` vs `22.46 us`, `1.03×`), `licenses_write` (`8.00 us` vs `17.92 us`, `2.24×`), `glaze_abc_read` (`79.31 us` vs `98.13 us`, `1.24×`), and `glaze_abc_write` (`35.34 us` vs `55.80 us`, `1.58×`).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 30 | 1.000× | 1.181× | **2.636×** | 2.038× | 2.047× | **1.293× faster** |
| **All (excl. `fanuc_rmi_probe_miss`)** | 29 | 1.000× | 1.170× | **2.507×** | 1.802× | 1.810× | **1.392× faster** |
| **Reads** | 16 | 1.000× | 1.165× | **2.189×** | 2.047× | 2.070× | **1.069× faster** (`1.216×` excl. probe miss) |
| **Writes** | 14 | 1.000× | 1.200× | **3.259×** | 2.028× | 2.020× | **1.607× faster** (14/14 sweep) |
| **Real-Consumers** | 12 | 1.000× | 1.425× | **3.461×** | 3.198× | 3.228× | **1.082× faster** |
| **Official (+ synthetic)** | 14 | 1.000× | 1.048× | **2.195×** | 1.463× | 1.464× | **1.501× faster** |
| **Glaze-Published (`json_performance`)** | 4 | 1.000× | 1.022× | **2.207×** | 1.683× | 1.684× | **1.313× faster** |

*Build note (30w cross-lib):* Glaze compiles as header-only **C++23** covering only the 30 common workloads (`35.50 s`, `4.57 MiB` `.o`, `2,469.2 KiB` `.so`, `1,534.5 KiB` `.text`), whereas the `reflect-cpp` `.so` (`10,177.6 KiB`, `6,173.5 KiB` `.text`) compiles **C++20**, links `libreflectcpp.a` + `yyjson` fallback, and includes all 40 workloads (including the large `slang` LSP & `moqx_config` TUs). See the apples-to-apples 21-workload In-Repo suite below where both libraries compile the exact same 21 workloads.

#### 3C. 21-workload Glaze In-Repo Suite — 1-arg `write(obj)` (`glaze_inrepo21_30r.json`)

`V_json_max` wins **17/21 workloads** vs `Glaze_strict` (**17/21** vs `Glaze_default`, **`1.241×` faster overall**, **10/11 reads**, **7/10 writes**). The 4 workloads where `Glaze_strict` edges out `V_json_max` are `glaze_num_u64_write` (`73.06 us` vs `35.45 us`, `0.49×` — 1-arg `> 128 KiB` glibc `M_MMAP_THRESHOLD` artifact; drops to `43.58 us` in 2-arg reuse), `glaze_num_float_write` (`197.89 us` vs `126.11 us`, `0.64×`), `glaze_big_mixed_write` (`1451.63 us` vs `1285.82 us`, `0.89×`), and `glaze_generic_small_lookup` (`0.05 us` vs `0.05 us`, `0.91×`).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 21 | 1.000× | 1.175× | **2.146×** | 1.730× | 1.746× | **1.241× faster** |
| **Reads** | 11 | 1.000× | 1.052× | **1.831×** | 1.563× | 1.576× | **1.171× faster** (10/11 wins) |
| **Writes** | 10 | 1.000× | 1.327× | **2.554×** | 1.933× | 1.954× | **1.323× faster** (7/10 wins) |
| `InRepo:strings` | 4 | 1.000× | 1.025× | **1.931×** | 1.459× | 1.464× | **1.324× faster** |
| `InRepo:discord` (56-field guild) | 2 | 1.000× | 1.005× | **2.042×** | 1.420× | 1.454× | **1.444× faster** (both read & write won) |
| `InRepo:generic` | 7 | 1.000× | 1.611× | **3.600×** | 2.374× | 2.386× | **1.518× faster** |
| `InRepo:big_mixed` | 2 | 1.000× | 1.016× | 1.234× | **1.258×** | 1.263× | 0.980× |
| `InRepo:numbers` | 6 | 1.000× | 0.986× | 1.538× | **1.591×** | 1.614× | 0.967× (`float`→`double` parity emits +52% bytes) |

#### 3D. 21-workload Glaze In-Repo Suite — apples-to-apples 2-arg reused-buffer `write(obj, buf)` (`glaze_inrepo21_reuse_30r.json`)

Eliminating Glaze's 1-arg `return {buffer};` copy via 2-arg `write(obj, buf)`, `V_json_max` wins **17/21 workloads** vs `Glaze_strict` (**16/21** vs `Glaze_default`, **`1.230×` faster overall**, **10/11 reads**, **7/10 writes**, zero regressions vs `V0_main` min `1.06×`), winning `glaze_strings_basic_write` (`267.52 us` / **`9,640 MB/s`** vs Glaze `290.21 us`, `1.08×`), `glaze_strings_escaped_read` (`2596.08 us` vs Glaze `2621.09 us`, `1.01×`), `glaze_discord_write` (`7.66 us` vs Glaze `12.13 us`, `1.58×`), and even the **`InRepo:numbers` geomean (`1.705×` vs Glaze `1.613×`, `1.057×` faster)**. The 4 workloads where `Glaze_strict` is faster are `glaze_num_float_write` (`194.26 us` vs `124.11 us`, `0.64×`), `glaze_num_u64_write` (`43.58 us` vs `34.78 us`, `0.80×`), `glaze_big_mixed_write` (`1352.60 us` vs `1176.41 us`, `0.87×`), and `glaze_generic_small_lookup` (`0.05 us` vs `0.05 us`, `0.90×`).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 21 | 1.000× | 1.192× | **2.273×** | 1.848× | 1.861× | **1.230× faster** |
| **Reads** | 11 | 1.000× | 1.086× | **1.848×** | 1.611× | 1.621× | **1.147× faster** (10/11 wins) |
| **Writes** | 10 | 1.000× | 1.319× | **2.853×** | 2.148× | 2.167× | **1.329× faster** (7/10 wins) |
| `InRepo:strings` | 4 | 1.000× | 1.027× | **1.980×** | 1.671× | 1.672× | **1.185× faster** |
| `InRepo:discord` (56-field guild) | 2 | 1.000× | 1.000× | **2.076×** | 1.462× | 1.504× | **1.421× faster** (both read & write won) |
| `InRepo:generic` | 7 | 1.000× | 1.694× | **3.834×** | 2.601× | 2.615× | **1.474× faster** |
| `InRepo:numbers` | 6 | 1.000× | 0.979× | **1.705×** | 1.613× | 1.626× | **1.057× faster** (despite `float`→`double` +52% bytes) |
| `InRepo:big_mixed` | 2 | 1.000× | 1.006× | 1.244× | **1.299×** | 1.298× | 0.959× |

*Apples-to-apples 21w build footprint (`--compile-jobs 1`, 6 TUs):* `V_json_max` compiles in **`15.87 s`** (`-12.1%` vs `Glaze_strict` `18.05 s`; `+0.3%` vs `V0_main` `15.82 s`; `+20.9%` vs `V1_uq` `13.13 s`) with **`1.51 MiB`** `.o` (`-4.0%` vs Glaze `1.58 MiB`; `+4.4%` vs `V0_main`; `+28.6%` vs `V1_uq`) and **`1,321.3 KiB`** `.so` / **`1,020.1 KiB`** `.text` (`-14.9%` `.so` vs `V0_main` `1,553.2 KiB`; vs header-only C++23 `Glaze_strict` `868.7 KiB` `.so` / `539.5 KiB` `.text` which carries no `yyjson` fallback).

### 4. Held-out potential-adopter ("guinea-pig") suite (12 workloads, `12/12` exact golden parity)

Benchmarked on 4 held-out migration PoCs (`transmission`, `solidity`, `obs-websocket`, `osmium-tool`, 30 rounds, core 0, `--jobs 1`). Overall geomean: **`2.828×` vs `V0_main`** (`Reads: 2.577×`, `Writes: 3.104×`) and **`2.690×` vs `V1_uq`** (`Reads: 2.388×`, `Writes: 3.030×`), zero regressions (min `1.42×` vs `V0_main` and `1.41×` vs `V1_uq`; max `V_json_max` IQR `1.2%` on `solidity_yul_ast_write`, max `V1_uq` IQR `2.0%`). Build footprint: `39.02 s` (`+11.5%` vs `V0_main` `34.99 s`, `+33.1%` vs `V1_uq` `29.32 s`), `6.05 MiB` `.o` (`+33.1%` vs `V0_main`, `+44.0%` vs `V1_uq`), `3,950.5 KiB` `.so` / `2,639.0 KiB` `.text` (`+7.9%` `.text` vs `V0_main` `2,445.0 KiB`, `+46.2%` vs `V1_uq` `1,805.3 KiB`).

| Workload | Guinea Pig | Dir | Bytes | `V0_main` us | `V1_uq` vs `main` | `V_json_max` us (MB/s) | `V_json_max` vs `main` | `V_json_max` vs `uq` |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `transmission_torrent_get_read` | transmission | read | 195,959 | 233.75 | 1.00× | **128.89** (1,520.4) | **1.81×** | **1.81×** |
| `transmission_torrent_get_write` | transmission | write | 195,959 | 423.82* | 1.00× | **54.30** (3,608.8) | **7.76×*** | **7.75×** |
| `transmission_session_rpc_read` | transmission | read | 2,970 | 3.83 | 1.01× | **1.63** (1,818.7) | **2.35×** | **2.33×** |
| `transmission_session_rpc_write` | transmission | write | 2,970 | 2.68 | 1.09× | **0.83** (3,591.8) | **3.24×** | **2.98×** |
| `solidity_yul_ast_read` | solidity | read | 89,002 | 406.66 | 1.00× | **196.19** (453.7) | **2.07×** | **2.07×** |
| `solidity_yul_ast_write` | solidity | write | 89,002 | 105.66 | 1.00× | **37.88** (2,349.3) | **2.78×** | **2.78×** |
| `obs_ws_frames_read` | obs-websocket | read | 2,026 | 79.18 | 1.51× | **6.03** (335.9) | **13.12×** | **8.70×** |
| `obs_ws_frames_write` | obs-websocket | write | 2,026 | 3.15 | 1.06× | **0.88** (2,293.6) | **3.56×** | **3.36×** |
| `obs_ws_rpc_read` | obs-websocket | read | 2,560 | 3.16 | 1.04× | **2.05** (1,249.2) | **1.54×** | **1.47×** |
| `obs_ws_rpc_write` | obs-websocket | write | 2,560 | 1.96 | 1.00× | **0.77** (3,311.0) | **2.54×** | **2.54×** |
| `osmium_extract_read` | osmium-tool | read | 13,063 | 18.09 | 0.99× | **11.04** (1,183.6) | **1.64×** | **1.66×** |
| `osmium_extract_write` | osmium-tool | write | 13,063 | 17.09 | 1.00× | **12.09** (1,080.8) | **1.42×** | **1.41×** |

*\*`transmission_torrent_get_write`: `V0_main` allocates a 196 KiB output buffer per call, crossing glibc's default 128 KiB `M_MMAP_THRESHOLD` (`423.82 us` with `mmap`/`munmap`; `~145 us` when glibc raises its threshold). `V_json_max` formats into its retained TLS `DirectJsonBuf` scratch arena (`54.30 us` — **7.76×** faster on cold `mmap` and `~2.7×` faster even when `V0_main` avoids `mmap`).*

</details>

<details>
<summary><strong>For Agents</strong></summary>

### Branch & Commit Stack

- **Core PR worktree:** `/root/refl-cpp-workbench/.work/reflect-cpp/wt-json-max` (`perf/json-maxxing`, `4b95baeda1a2`, stacked on `origin/perf-queue/7-fast-numconv` `a1b1a9aea5d9`)
- **Full-stack tip worktree:** `/root/refl-cpp-workbench/.work/reflect-cpp/wt-stack-work` (`perf/json-fast-error-and-micro`, `3cd9b35e4077`, stacked on `#335` → `#351` → `#352` → `#353`)
- **Base chain:** `upstream/main` (`aaa991b54d21`) → `origin/upstream-queue` (`82ee76220940`; benchmark checkout `V1_uq` `c73e8a580b55`) → Layer 2 [`#339`](https://github.com/clockblocker/reflect-cpp/pull/339) → [`#340`](https://github.com/clockblocker/reflect-cpp/pull/340) → [`#341`](https://github.com/clockblocker/reflect-cpp/pull/341) → [`#342`](https://github.com/clockblocker/reflect-cpp/pull/342) → [`#348`](https://github.com/clockblocker/reflect-cpp/pull/348) → [`#349`](https://github.com/clockblocker/reflect-cpp/pull/349) → [`#350`](https://github.com/clockblocker/reflect-cpp/pull/350) → Core [`#335`](https://github.com/clockblocker/reflect-cpp/pull/335) → Stack +1 [`#351`](https://github.com/clockblocker/reflect-cpp/pull/351) → Stack +2 [`#352`](https://github.com/clockblocker/reflect-cpp/pull/352) → Stack +3 [`#353`](https://github.com/clockblocker/reflect-cpp/pull/353)
- **Wayfinder hardening maps completed:**
  - **Round 1 ([`clockblocker/refl-cpp-workbench#70`](https://github.com/clockblocker/refl-cpp-workbench/issues/70), `#71`–`#77` resolved):** decoupled `DirectJsonCodec`, dropped 5.5k-LOC `TableVm`, hardened against crashes/OOM/UB, split monolithic codec into `DirectJsonTraits`/`KeyHash`/`Reader`/`Writer`, added wrapper `noexcept`, compact scalar `kDigits200` Schubfach + `+2048 B` TLS offset, `write(obj, std::string&)`, chunked stream I/O, and folded [`clockblocker/reflect-cpp#336`](https://github.com/clockblocker/reflect-cpp/pull/336).
  - **Round 2 ([`clockblocker/refl-cpp-workbench#78`](https://github.com/clockblocker/refl-cpp-workbench/issues/78), `#79`–`#83` resolved):** closed `const char*` lifetime & null `Writer::doc()` custom-parser crashes, TLS-teardown UAF / `noexcept` / `deque` / trailing-`\` / `istream` parity, zero-DOM `NoExtraFields` / `NoExtraFields+FailFast`, `Reflector` precedence parity, and 2-arg reused-buffer Glaze comparison.
  - **Round 3 ([`clockblocker/refl-cpp-workbench#84`](https://github.com/clockblocker/refl-cpp-workbench/issues/84), `#85`–`#87` resolved):** hardened custom `Parser` / `Reflector` hook precedence across nested structs/containers/variants and `rfl::Rename`, `const char*` / `string_view` write-only reflectors, `NoExtraFields` `>16`-key unescaped spill, `std::deque` allocator & `std::chrono::system_clock` `libc++` portability, `DirectGeneric` post-teardown parity, trailing-comma skipped fields, `istream` empty-read `eofbit` parity, direct-to-`std::string&` single-frame `DirectJsonBuf`, and 15-target verification.
  - **Round 4 ([`clockblocker/refl-cpp-workbench#94`](https://github.com/clockblocker/refl-cpp-workbench/issues/94), `#95`–`#102` resolved):** closed all P0/P1 audit & OSS golden-audit findings (`DirectJsonBuf` legal C++23 `resize_and_overwrite` + zero-bloat spill-and-commit, expanded `direct_output_may_alias`, dropped `Writer(&buf)` from `Writer.hpp`, bare `"-0"` `+0.0` parity, strict RFC 8259 `is_json_ws`, nested `ExtraFields` default restoration, `DirectBailoutGuard` RAII, `read_yyjson_fallback` `_flag == 0` differential oracle), extracted Layer 2 [`#348`](https://github.com/clockblocker/reflect-cpp/pull/348)–[`#350`](https://github.com/clockblocker/reflect-cpp/pull/350) and Stack +1/+2/+3 [`#351`](https://github.com/clockblocker/reflect-cpp/pull/351)–[`#353`](https://github.com/clockblocker/reflect-cpp/pull/353).
  - **Round 5 ([`clockblocker/refl-cpp-workbench#104`](https://github.com/clockblocker/refl-cpp-workbench/issues/104), `#105`–`#111` resolved):**
    - Layer 2 hardening: fixed `[[no_unique_address]]` / empty-field pointer collision in `FieldNameCache` (`#348`), wired `stream_io` live into `read.hpp`/`write.hpp` + `rfl::Variant` self-move/copy-assign safety (`#349`), added `strtod_l` locale-safe fallback & `>128`-char subnormal handling in `numconv.cpp` (`#350`).
    - Core `#335` (`4b95baeda1a2`): fixed incomplete types inside `rfl::Skip<...>` (`LR-1`), zero-field aggregates (`W2-R1`), empty-string `TaggedUnion` discriminators via 8-byte `const std::string_view*` register ABI (`W2-R2`), `NEW-1` `direct_is_atomic_v<T>` avoiding `ExtraFields` aggregate decomposition, standalone `vector<numeric|bool|string>` reuse guards, capped `DirectJsonBuf::grow()` slack resize (eliminating 25× zero-fill cliff), `write_string_slow` 8-byte tail staging, `RFL_API RFL_COLD RFL_NOINLINE write_{u64,i64,double}_slow` split (recovering `wolf_config_write` & `wolf_api_write`), un-jammed 16-way binary-split `dispatch_read_field_range` + `DirectJsonReaderVariants.hpp` (`DirectJsonReader.hpp` `1,523` raw / `1,602` CF LOC), reverted `json.md` hunk-2 corruption, and restored all 6 dropped R8 regression tests.
    - Stack +1 (`#351`): `is_direct_processor_pack_v` root `Generic` guard + `valueless_by_exception()` throws `std::bad_variant_access` (live-tested on `-stdlib=libc++`).
    - Stack +2 (`#352`): restored exact `rem_need` + cold per-field fallback in `write_struct_flat_str`, unified single-loop `write_bounded_vector` with `RFL_ALWAYS_INLINE write_bounded_raw` and zero out-of-line `write_bounded_*` symbols (recovering `glaze_abc_write` `53.3 → 37.8 us`, `canada_write` beating Glaze in reuse `1.04×`, `licenses_write` `13.0 → 8.9 us`).
    - Stack +3 (`#353`): extracted `DirectJsonFastError.hpp` (`349` L), kept `DirectJsonReader.hpp` at `1,597` raw / `1,677` CF LOC with zero-spill cold escaped-key locals (`fanuc_rmi_probe_miss` `NoExtraFields+FailFast` `0.89 us`).
- **Companion PRs & receipts:**
  - Benchmark harnesses, 9 JSON receipts & chart script PR: [`clockblocker/refl-cpp-workbench#69`](https://github.com/clockblocker/refl-cpp-workbench/pull/69) (charts committed at `474dd5e4b5dbbee47187704725b17cd64dc713b5`)
  - Measurement issue: [`clockblocker/refl-cpp-workbench#68`](https://github.com/clockblocker/refl-cpp-workbench/issues/68)
  - Superseded stacked test PR: [`clockblocker/reflect-cpp#336`](https://github.com/clockblocker/reflect-cpp/pull/336) (folded & closed)

### Verification Receipt (exact full-stack HEAD `3cd9b35e4077` & Core `#335` `4b95baeda1a2`)

> Note: GitHub Actions is disabled at the repository level on `clockblocker/reflect-cpp` (`actions/permissions: enabled=false`), so `checks:none` on fork PRs; all 15 local compiler/stdlib/sanitizer/header/visibility/AVX2/C++23/pedantic/Clang-15/no-JSON checks passed cleanly on exact pushed HEAD `3cd9b35e4077` (and Core [`#335`](https://github.com/clockblocker/reflect-cpp/pull/335) `4b95baeda1a2`):

| Check | Result | Notes |
| --- | --- | --- |
| Clang 23.1.6 static C++20 (`-DREFLECTCPP_STRICT_WARNINGS=ON`) | **657/657 PASS** (`356/356` JSON) | 0 warnings |
| Clang 23.1.6 shared (`-DBUILD_SHARED_LIBS=ON -fvisibility=hidden`, strict) | **657/657 PASS** (`356/356` JSON) | 0 warnings; verifies `RFL_API` exports & zero direct `yyjson_*` test linkage |
| Clang 23.1.6 `-mavx2` (`-DREFLECTCPP_STRICT_WARNINGS=ON`) | **657/657 PASS** (`356/356` JSON) | Exercises AVX2 SIMD string scanning & escaping paths |
| Clang 23.1.6 C++23 (`libreflectcpp.a` + all 7 direct/stack/Layer-2 test TUs, `-Wall -Wextra -Werror`) | **19/19 PASS** | Exercises legal `std::string::resize_and_overwrite` (`tests/generic/test_box.cpp` hits a pre-existing `upstream/main` unconstrained `Box::Box()` C++23 issue under Clang 23 + libstdc++13) |
| Clang 23.1.6 `-stdlib=libc++` C++20 & C++23 (`-Wall -Wextra -Werror` + runtime suite) | **19/19 PASS** (each) | `reflectcpp.cpp` + `reflectcpp_json.cpp` + all 7 direct/stack test TUs compile & pass cleanly against LLVM 23 `libc++` (including live `valueless_by_exception()` throw tests) |
| GCC 13.4.0 static C++20 (`-DREFLECTCPP_STRICT_WARNINGS=ON`) | **664/664 PASS** (`360/360` JSON) | 0 warnings |
| GCC 13.4.0 static C++23 (`-DCMAKE_CXX_STANDARD=23`) | **664/664 PASS** (`360/360` JSON) | 0 warnings; exercises C++23 `std::string::resize_and_overwrite` |
| GCC 13.4.0 strict `-O2 -Wall -Wextra -Wpedantic -Werror` | **PASS** | 0 warnings across `reflectcpp_json.cpp` and all 12 standalone JSON/numconv headers |
| Clang 15.0.7 `-std=c++20 -O2 -Wall -Wextra` (`src/reflectcpp_json.cpp`) | **PASS** | 0 warnings/errors |
| Clang 23.1.6 `-DREFLECTCPP_JSON=OFF` | **PASS** | `libreflectcpp.a` + non-JSON tests build & pass cleanly without JSON enabled |
| Standalone headers (12 JSON/internal headers, Clang 23 & GCC 13 `-Wpedantic -Werror`) | **12/12 PASS** | Includes `DirectJsonReaderVariants.hpp`, `DirectJsonFastError.hpp`, `DirectJsonFastWriters.hpp`, `DirectGeneric.hpp`, `stream_io.hpp`, `NoExtraFields.hpp` |
| `ASan + UBSan + LSan` C++20 & C++23 (`detect_leaks=1`, `halt_on_error=1`) | **19/19 PASS** (each) | 0 memory errors, 0 UB, 0 leaks across all 7 direct + stack + Layer-2 test TUs |
| `TSan` (Clang 23 C++20, `halt_on_error=1`) | **19/19 PASS** | Concurrent `Object`/`Error` CAS, `DirectJsonBuf` spills, post-teardown `DirectGeneric`, 0 data races |
| Relative includes & zero unguarded `<yyjson.h>` | **0 errors** | All `#include "..."` under `include/rfl/json/internal/` verified relative; 0 unguarded `<yyjson.h>` |
| 40w + 12w golden FNV-1a parity (`main_40w_30r.json`, `guinea_pigs_12w_30r.json`) | **40/40 + 12/12 PASS** | Exact byte-for-byte parity vs `V0_main` (`aaa991b54d21`) on both Core `#335` (`4b95baeda1a2`) and Full Stack +3 (`3cd9b35e4077`) |

### Committed Benchmark Receipts & Reproduction Commands

Committed in [`clockblocker/refl-cpp-workbench#69`](https://github.com/clockblocker/refl-cpp-workbench/pull/69) under `benchmarks/json-maxxing/results/`:
- `main_40w_30r.json` (40w strict golden-parity)
- `glaze_main30_30r.json` (30w cross-lib vs Glaze, 1-arg `write(obj)`)
- `glaze_main30_reuse_30r.json` (30w cross-lib vs Glaze, 2-arg reused-buffer `write(obj, buf)`)
- `glaze_inrepo21_30r.json` (21w Glaze In-Repo, 1-arg `write(obj)`)
- `glaze_inrepo21_reuse_30r.json` (21w Glaze In-Repo, 2-arg reused-buffer `write(obj, buf)`)
- `guinea_pigs_12w_30r.json` (12w held-out potential adopters)
- `fanuc_probe_miss_30r.json` (30r dedicated `rfl::NoExtraFields` / `rfl::FailFast` packet-probing receipt)
- `core335_vs_stack3_40w_30r.json` & `core335_vs_stack3_gp12_30r.json` (Core `#335` standalone vs Stack +3 tip comparison)

```bash
# Regenerate both PNG charts directly from the committed JSON receipts
python3 benchmarks/json-maxxing/plot_pr_charts.py

# Suite A: 40-workload reflect-cpp strict golden-parity
python3 benchmarks/json-maxxing/run_bench.py \
  --build-dir .work/json-maxxing-r5-final \
  --variants V0_main=.work/reflect-cpp/wt-A V1_uq=.work/reflect-cpp/wt-B V_json_max=.work/reflect-cpp/wt-stack-work \
  --rounds 30 --core 0 --compile-jobs 1 --lib-jobs 4

# Suite B (1-arg & 2-arg reused-buffer): 30-workload cross-lib vs Glaze
python3 benchmarks/json-maxxing/run_bench.py \
  --build-dir .work/json-maxxing-r5-final --cross-lib --write-mode alloc \
  --variants V0_main=.work/reflect-cpp/wt-A V1_uq=.work/reflect-cpp/wt-B V_json_max=.work/reflect-cpp/wt-stack-work Glaze_strict=glaze:.work/repos/glaze Glaze_default=glaze-default:.work/repos/glaze \
  --rounds 30 --core 0 --compile-jobs 1 --lib-jobs 4
python3 benchmarks/json-maxxing/run_bench.py \
  --build-dir .work/json-maxxing-r5-final --cross-lib --write-mode reuse \
  --variants V0_main=.work/reflect-cpp/wt-A V1_uq=.work/reflect-cpp/wt-B V_json_max=.work/reflect-cpp/wt-stack-work Glaze_strict=glaze:.work/repos/glaze Glaze_default=glaze-default:.work/repos/glaze \
  --rounds 30 --core 0 --compile-jobs 1 --lib-jobs 4

# Suite C (1-arg & 2-arg reused-buffer): 21-workload Glaze In-Repo Suite
python3 benchmarks/json-maxxing/run_glaze_inrepo.py \
  --build-dir .work/json-maxxing-r5-final --write-mode alloc \
  --variants V0_main=.work/reflect-cpp/wt-A V1_uq=.work/reflect-cpp/wt-B V_json_max=.work/reflect-cpp/wt-stack-work Glaze_strict=glaze:.work/repos/glaze Glaze_default=glaze-default:.work/repos/glaze \
  --rounds 30 --core 0 --compile-jobs 1 --lib-jobs 4
python3 benchmarks/json-maxxing/run_glaze_inrepo.py \
  --build-dir .work/json-maxxing-r5-final --write-mode reuse \
  --variants V0_main=.work/reflect-cpp/wt-A V1_uq=.work/reflect-cpp/wt-B V_json_max=.work/reflect-cpp/wt-stack-work Glaze_strict=glaze:.work/repos/glaze Glaze_default=glaze-default:.work/repos/glaze \
  --rounds 30 --core 0 --compile-jobs 1 --lib-jobs 4

# Suite D: 12-workload held-out potential adopters
python3 benchmarks/json-guinea-pigs/run_bench.py \
  --build-dir .work/json-guinea-pigs-r5-final \
  --variants V0_main=.work/reflect-cpp/wt-A V1_uq=.work/reflect-cpp/wt-B V_json_max=.work/reflect-cpp/wt-stack-work \
  --rounds 30 --core 0 --jobs 1 \
  --out benchmarks/json-maxxing/results/guinea_pigs_12w_30r.json

# Suite E: 30-round FANUC RMI packet-probing receipt (default vs NoExtraFields vs FailFast vs Glaze)
python3 benchmarks/json-maxxing/bench_fanuc_probe_miss.py \
  --v0 .work/reflect-cpp/wt-A --v1 .work/reflect-cpp/wt-B --vjm .work/reflect-cpp/wt-stack-work \
  --glaze .work/repos/glaze --lib-dir .work/json-maxxing-r5-final \
  --build-dir .work/json-fanuc-r5-final --rounds 30 --core 0 \
  --out benchmarks/json-maxxing/results/fanuc_probe_miss_30r.json

# Suite F: Core #335 standalone vs Full Stack +3 tip (40w + 12w)
python3 benchmarks/json-maxxing/run_bench.py \
  --build-dir .work/json-maxxing-r5-final --suite main --write-mode alloc \
  --variants V0_main=.work/reflect-cpp/wt-A V_core335=.work/reflect-cpp/wt-json-max V_json_max=.work/reflect-cpp/wt-stack-work \
  --rounds 30 --core 0 --compile-jobs 1 --lib-jobs 4 \
  --out benchmarks/json-maxxing/results/core335_vs_stack3_40w_30r.json
python3 benchmarks/json-guinea-pigs/run_bench.py \
  --build-dir .work/json-guinea-pigs-r5-final \
  --variants V0_main=.work/reflect-cpp/wt-A V_core335=.work/reflect-cpp/wt-json-max V_json_max=.work/reflect-cpp/wt-stack-work \
  --rounds 30 --core 0 --jobs 1 \
  --out benchmarks/json-maxxing/results/core335_vs_stack3_gp12_30r.json
```

</details>
