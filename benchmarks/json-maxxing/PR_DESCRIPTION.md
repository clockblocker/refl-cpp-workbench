> *AI-authored below this line.*

## An alternative engine for `yyjson`

Replaces the hot path of `rfl::json::read`, `rfl::json::write`, and (via Stack +1 [`#351`](https://github.com/clockblocker/reflect-cpp/pull/351)) `rfl::Generic` with a single-pass compile-time-specialized zero-DOM engine (`DirectJsonReader`, `DirectJsonWriter`, `DirectJsonPrimitives`, `DirectJsonBuf`) that falls back automatically to `yyjson` for non-default flags, syntax/complex-schema diagnostics, and exotic shapes while preserving exact byte-for-byte wire parity (`40/40` + `12/12` golden FNV-1a hashes).

![Overall performance vs main and Glaze](https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/cea3d2de088ddf9ad4fccb76587681cb478c7f90/benchmarks/json-maxxing/charts/overall_perf.png)

![Consumer workflow performance](https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/cea3d2de088ddf9ad4fccb76587681cb478c7f90/benchmarks/json-maxxing/charts/consumer_workflows.png)

> **Decomposed 11-PR Stack (Round 4):** Core PR [`clockblocker/reflect-cpp#335`](https://github.com/clockblocker/reflect-cpp/pull/335) (`perf/json-maxxing`, HEAD `231028b00b6d`) is now slimmed to **14 files / `+6,167 / -57` raw engine LOC** (`+2,302` tests, `+50 / -5` docs; **0 lines modified** in pre-existing `rfl/*.hpp`, `Writer.hpp`, or `Writer.cpp`) and alone delivers **`2.268×`** on the 40-workload suite (`2.549×` real consumers, **`-42.4%`** `libreflectcpp.a` vs `main`) and **`2.569×`** on the 12-workload held-out adopter suite. Format-agnostic prerequisites live below in Layer 2 ([`#339`](https://github.com/clockblocker/reflect-cpp/pull/339)–[`#342`](https://github.com/clockblocker/reflect-cpp/pull/342), [`#348`](https://github.com/clockblocker/reflect-cpp/pull/348)–[`#350`](https://github.com/clockblocker/reflect-cpp/pull/350)), and 3 cleanly isolated opt-in accelerators stack above ([`#351`](https://github.com/clockblocker/reflect-cpp/pull/351) `DirectGeneric` → [`#352`](https://github.com/clockblocker/reflect-cpp/pull/352) `DirectJsonFastWriters` → [`#353`](https://github.com/clockblocker/reflect-cpp/pull/353) zero-DOM `NoExtraFields`/`FailFast` & micro-fast-paths, full-stack tip `9dd57e13a05e`), bringing the full stack to **`2.751×`** on 40w (`3.517×` real consumers), **`2.791×`** on 12w held-out adopters, and **`1.23×–1.28×`** faster overall than `stephenberry/glaze` across both 1-arg and 2-arg reused-buffer modes.

### Stack Navigation & Exact LOC Breakdown

| Layer | PR | Branch | HEAD | Files | Engine LOC (`+`/`-`) | Test LOC | Doc LOC | Scope |
| :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: | :--- |
| Layer 2 (base) | [`clockblocker/reflect-cpp#339`](https://github.com/clockblocker/reflect-cpp/pull/339) | `perf-queue/1-lazy-zero-alloc-error` | `35b9981e8bd1` | 3 | `+372 / -70` | `+0` | `+0` | Lazy zero-alloc `rfl::Error` |
| Layer 2 | [`clockblocker/reflect-cpp#340`](https://github.com/clockblocker/reflect-cpp/pull/340) | `perf-queue/2-flat-lazy-object-index` | `94ff6c03afb1` | 2 | `+324 / -42` | `+61` | `+0` | Flat lazy open-addressing `rfl::Object` index + `find_ptr` |
| Layer 2 | [`clockblocker/reflect-cpp#341`](https://github.com/clockblocker/reflect-cpp/pull/341) | `perf-queue/3-generic-ptr-reader-fast-writer` | `4b55de3cf349` | 6 | `+433 / -7` | `+226` | `+0` | `generic::PtrReader` + `FastWriter` |
| Layer 2 | [`clockblocker/reflect-cpp#342`](https://github.com/clockblocker/reflect-cpp/pull/342) | `perf-queue/4-variant-lazy-probe-errors` | `537d2812994e` | 18 | `+456 / -143` | `+364` | `+0` | `VariantProbeGuard` zero-alloc variant probing |
| Layer 2 | [`clockblocker/reflect-cpp#348`](https://github.com/clockblocker/reflect-cpp/pull/348) | `perf-queue/5-fast-field-names` | `2109d9332584` | 4 | `+992 / -67` | `+118` | `+0` | Value-level `DirectFieldNames` + single-NTTP `FieldNameCache` |
| Layer 2 | [`clockblocker/reflect-cpp#349`](https://github.com/clockblocker/reflect-cpp/pull/349) | `perf-queue/6-noexcept-and-json-io` | `204b9059043b` | 18 | `+260 / -50` | `+151` | `+0` | Conditional `noexcept` wrappers, `ViewReaderWithDefault` const fix, chunked JSON stream I/O |
| Layer 2 | [`clockblocker/reflect-cpp#350`](https://github.com/clockblocker/reflect-cpp/pull/350) | `perf-queue/7-fast-numconv` | `5216d18e3bbe` | 4 | `+1,716 / -0` | `+229` | `+0` | Format-agnostic `rfl::internal::numconv` (Schubfach, Eisel-Lemire, branchless itoa, SWAR atoi) |
| **Core Engine** | **[`clockblocker/reflect-cpp#335`](https://github.com/clockblocker/reflect-cpp/pull/335)** | **`perf/json-maxxing`** | **`231028b00b6d`** | **14** | **`+6,167 / -57`** | **`+2,302`** | **`+50 / -5`** | **Slim zero-DOM Direct JSON Engine (`DirectJsonTraits`/`KeyHash`/`Primitives`/`Buf`/`Reader`/`Writer`) + differential/hardening tests** |
| Stack +1 | [`clockblocker/reflect-cpp#351`](https://github.com/clockblocker/reflect-cpp/pull/351) | `perf/json-direct-generic` | `754009a57f2d` | 8 | `+624 / -4` | `+314` | `+0` | Zero-DOM `DirectGeneric` reader & writer (with `rfl::Generic` / `rfl::Object` / `rfl::ExtraFields` fast path) |
| Stack +2 | [`clockblocker/reflect-cpp#352`](https://github.com/clockblocker/reflect-cpp/pull/352) | `perf/json-fast-struct-writers` | `73479aeeedd8` | 3 | `+737 / -34` | `+169` | `+0` | `DirectJsonFastWriters` single-ensure register-pointer flat-struct & bounded-vector writers |
| Stack +3 | [`clockblocker/reflect-cpp#353`](https://github.com/clockblocker/reflect-cpp/pull/353) | `perf/json-fast-error-and-micro` | `9dd57e13a05e` | 4 | `+360 / -16` | `+211` | `+33` | Zero-DOM `NoExtraFields`/`FailFast`, leaf straight-line reader, GeoJSON `[double,double]` pair fast path |

- **Benchmarks, JSON receipts & chart script (`plot_pr_charts.py`):** [`clockblocker/refl-cpp-workbench#69`](https://github.com/clockblocker/refl-cpp-workbench/pull/69)
- **30-round measurement receipt:** [`clockblocker/refl-cpp-workbench#68`](https://github.com/clockblocker/refl-cpp-workbench/issues/68)
- **Speculative packet probing (`rfl::NoExtraFields` + `rfl::FailFast`, Stack +3 [`#353`](https://github.com/clockblocker/reflect-cpp/pull/353)):** default `rfl::json::read` ignores unknown keys (`22.54 us → 2.14 us`, **10.52×** vs `main`); plain `rfl::NoExtraFields` validates full syntax and collects all unexpected/missing-field errors zero-DOM (`71.60 us → 14.21 us`, **5.04×** vs `main` / **3.02×** vs `V1_uq`); adding `rfl::FailFast` aborts immediately on the first unexpected key without scanning the remaining payload on the default `flag == 0` direct JSON fast path for eligible root structs (`9.09 us → 0.90 us`, **10.08×** vs `main` `FailFast` and **79.4×** vs `main` `NoExtraFields`; documented in `docs/content/processors.md`).

<details open>
<summary><strong>Q&amp;A: Is <code>yyjson</code> still needed? Why is this faster than <code>yyjson</code>?</strong></summary>

### Is `yyjson` still needed?

**Not really** — it is kept here for public API compatibility and cold fallbacks, but it could be removed.

- **Public API (breaking change to drop):** `yyjson_read_flag` / `yyjson_write_flag` (`rfl::json::pretty`), `yyjson_val*` (`Reader::InputVarType`, `from_json_obj`, custom `Parser` specializations), and `Writer::doc()`.
- **Cold fallbacks:** non-zero flags (`pretty`, comments, trailing commas), syntax and complex-schema diagnostics, `to_schema`, and non-direct shapes (`> 128` fields, `NoFieldNames`, `AddTagsToVariants`, `AddNamespacedTagsToVariants`, `AllowRawPtrs` on reads — supported directly on writes, `rfl::NamedTuple`, and embedded custom-`Parser` fields).
- **Future removal:** `rfl::internal::numconv` ([`#350`](https://github.com/clockblocker/reflect-cpp/pull/350)) and `DirectJsonPrimitives` ([`#335`](https://github.com/clockblocker/reflect-cpp/pull/335)) already replace `yyjson`'s hot-path algorithms (AVX2/SSE2/NEON/SWAR string scan/escape, strict UTF-8/surrogates, Eisel-Lemire float parse, exact-parity Schubfach float format); dropping `yyjson` in a future major release only needs a pretty-printer, direct `to_schema`, native syntax/multi-error diagnostics, and replacing the `yyjson_*` API types.

### `yyjson` is already fast — why is this 2×–13× faster?

Same algorithmic floor (SIMD/SWAR string scan/escape, Eisel-Lemire, compact scalar `kDigits200` Schubfach, 4-digit `itoa`), minus everything a generic C DOM is forced to do:

- **One pass, zero DOM:** `yyjson` allocates a full DOM (`yyjson_doc` / 24 B `yyjson_mut_val` nodes), copies keys and strings into its pool, then walks everything a second time. `DirectJsonReader` reads directly from `std::string_view` into C++ fields, and `DirectJsonWriter` formats once into a single-frame `DirectJsonBuf`: `rfl::json::write(obj, out)` writes **directly** into reused non-aliasing `out.data()` when `out.size() >= 4096` (spilling out-of-capacity growth to raw TLS scratch and finalizing once via legal C++23 `resize_and_overwrite` / C++20 `assign` or a 2-instruction iterator-range `erase`, eliminating both the staging copy and libstdc++ 2× doubling bloat), while 1-arg `write(obj)` and small (`< 4096 B`), empty, or directly-aliased (`write(s, s)`) outputs stage in `alignas(64) stack_[4096]` or a re-entrancy-safe TLS scratch buffer (`+2048 B` offset to avoid 4K-aliasing on `memcpy`).
- **Compile-time schema knowledge:**
  - *Writes:* `consteval`-baked `,"key":` `memcpy` + upfront headroom checks per flat struct/array ([`#352`](https://github.com/clockblocker/reflect-cpp/pull/352)).
  - *Reads:* declaration-order `memcmp` fast path (falling back to a `consteval` O(1) word-hash `switch` in `DirectJsonKeyHash` when out of order), type-directed scalar parsing, 1-cycle leading-byte token masks to prune untagged `Variant` alternatives, grammar-only skipping of unknown fields, and immediate zero-DOM unknown-key rejection under `rfl::NoExtraFields, rfl::FailFast` ([`#353`](https://github.com/clockblocker/reflect-cpp/pull/353), on the default `flag == 0` direct JSON fast path for eligible root structs).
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

read:  json_sv -> DirectJsonReader (+ DirectGeneric in #351 + fast error/micro in #353:
               straight-line memcmp or DirectJsonKeyHash switch + 1-shot SIMD/SWAR string scan
               + Eisel-Lemire/SWAR numbers directly into fields)
               -> cold yyjson fallback only for syntax/complex-schema diagnostics or non-zero flags
```

### Core `#335` Standalone (`231028b00b6d`) vs Full Stack +3 (`9dd57e13a05e`)

Measured side-by-side (30 cyclic rounds, core 0, `results/core335_vs_stack3_40w_30r.json` and `results/core335_vs_stack3_gp12_30r.json`):

| Bucket | `V0_main` (`aaa991b54d21`) | Core [`#335`](https://github.com/clockblocker/reflect-cpp/pull/335) Standalone (`231028b00b6d`) | Full Stack +3 [`#353`](https://github.com/clockblocker/reflect-cpp/pull/353) (`9dd57e13a05e`) | Primary Delta Drivers (`#351`–`#353`) |
| :--- | ---: | ---: | ---: | :--- |
| **40w All** | 1.000× | **2.268×** | **2.729×** | `#351` `DirectGeneric` (`Generic` reads/writes), `#352` flat/bounded writers, `#353` GeoJSON/leaf readers |
| 40w Reads | 1.000× | **1.964×** | **2.412×** | `#351` (`slang_lsp_rpc_read`, `moqx_schema`, `holoscan`), `#353` (`citm_read`, `canada_read`, `record16_read`) |
| 40w Writes | 1.000× | **2.660×** | **3.128×** | `#351` (`slang_lsp_rpc_write`, `holoscan`, `wolf_openapi`), `#352` (`record2`/`record16`/`fanuc`) |
| 40w Real-Consumers | 1.000× | **2.549×** | **3.514×** | `#351` `DirectGeneric` drives `2.2×–3.1×` on `slang`/`moqx`/`holoscan`/`wolf_openapi` |
| 40w Official (+ synthetic) | 1.000× | **1.947×** | **2.031×** | `#352` + `#353` |
| 40w Glaze-Published | 1.000× | **2.037×** | **1.908×** | Core `#335` hits `1.80×` `glaze_abc_read` / `2.98×` `glaze_abc_write` standalone |
| **12w Held-Out Adopters (All)** | 1.000× | **2.569×** | **2.801×** | `#351` (`obs_ws_frames_read` `8.77× -> 13.01×`), `#352` + `#353` (`transmission`, `osmium`) |
| 12w Held-Out Adopters (Reads) | 1.000× | **2.349×** | **2.565×** | `#351` + `#353` |
| 12w Held-Out Adopters (Writes) | 1.000× | **2.809×** | **3.060×** | `#351` + `#352` |
| `libreflectcpp.a` (`.text`) | 1,498.2 KiB (698.2 KiB) | **862.8 KiB (469.0 KiB, −42.4%)** | **928.3 KiB (497.0 KiB, −38.0%)** | Both dramatically smaller than `V0_main` |

### Real-world OSS consumer citations

| Project | Kind | Location | Concrete pain solved |
| :--- | :--- | :--- | :--- |
| `hudson-trading/slang-server` | Existing consumer | [`JsonRpcServer.h#L53-L132`](https://github.com/hudson-trading/slang-server/blob/1b413a4655877a55b3f8a450c23e4ba6c2bf4267/include/lsp/JsonRpcServer.h#L53-L132) | Every LSP request/response runs a 2-stage pipeline (`json::read<RpcRequest>` → `from_generic<P>`, `to_generic` → `json::write<RpcResponse>`, twice per keystroke for `DidChange`) with heavy untagged `rfl::Variant`s; sped up **6.16×** on RPC reads and **4.34×** on RPC writes. |
| `FANUC-CORPORATION/fanuc_driver` | Existing consumer | [`rmi.cpp#L290-L344`](https://github.com/FANUC-CORPORATION/fanuc_driver/blob/da5db3f611cdc9dffe687e056c4e79bea584bf5c/fanuc_libs/rmi/src/rmi.cpp#L290-L344) | Probes every incoming TCP JSON reply against `InstructionResponse` and queued response types until one matches; sped up **11.05×** (`10.52×` in dedicated probe harness) under default semantics, **5.04×** under `rfl::NoExtraFields`, and **10.08×** (`79.4×` vs `main` `NoExtraFields`) with `rfl::NoExtraFields, rfl::FailFast`. |
| `games-on-whales/wolf` | Existing consumer | [`openapi.cpp#L41-L103`](https://github.com/games-on-whales/wolf/blob/ac2461f68feda41fdc7a7c8e812b9ab4b80520b7/src/moonlight-server/api/openapi.cpp#L41-L103), [`endpoints.cpp#L25-L163`](https://github.com/games-on-whales/wolf/blob/ac2461f68feda41fdc7a7c8e812b9ab4b80520b7/src/moonlight-server/api/endpoints.cpp#L25-L163) | Assembles OpenAPI specs via `to_schema<T>` → `json::read<JSONSchema>` → `json::write` and serves 17–25 field REST/config structs containing `TaggedUnion` runners; sped up **3.17×** on OpenAPI builds and **2.62×** on API writes. |
| `openmoq/moqx` | Existing consumer | [`Loader.cpp#L78-L79`](https://github.com/openmoq/moqx/blob/60bab7f13925acbaf578670223e660d71e891547/src/config/Loader.cpp#L78-L79), [`LoaderTest.cpp#L368-L392`](https://github.com/openmoq/moqx/blob/60bab7f13925acbaf578670223e660d71e891547/test/config/LoaderTest.cpp#L368-L392) | Parses 84 KiB JSON schemas (`50`-key `$defs`) into `rfl::Generic` and validates typed `ParsedConfig` with `rfl::NoExtraFields`; sped up **5.35×** on schema reads and **7.36×** on config reads. |
| `nvidia-holoscan/holoscan-sdk` | Existing consumer | [`reflect_backend.cpp#L16-L31`](https://github.com/nvidia-holoscan/holoscan-sdk/blob/358c772f2d2e88d117651a961d6f6bf9b650cf8d/src/config/reflect_backend.cpp#L16-L31) | Loads 79–82 key dynamic JSON execution plans into `rfl::Generic` and queries nested `rfl::Object` maps via zero-copy `find_ptr`; sped up **12.32×** on writes, **3.83×** on reads, and **3.55×** on lookups. |

### Methodology

All runs use **Clang 23.1.6 (`-O3 -DNDEBUG`, portable SSE2 — no `-march=native` / no AVX2)**, 30 cyclic-interleaved rounds pinned to core 0, and single-threaded suite compilation (`--compile-jobs 1` / `--jobs 1`) on Linux x86-64. Every receipt below was captured fresh on the exact pushed full-stack HEAD `9dd57e13a05e` (and Core [`#335`](https://github.com/clockblocker/reflect-cpp/pull/335) standalone HEAD `231028b00b6d` above):

- `V0_main`: `upstream/main` (`aaa991b54d21`, C++20)
- `V1_uq`: `upstream-queue` benchmark checkout (`c73e8a580b55`, C++20) — pre-Layer-2 baseline (note: the git branch stack begins at `origin/upstream-queue` `82ee76220940` → Layer 2 [`#339`](https://github.com/clockblocker/reflect-cpp/pull/339)–[`#342`](https://github.com/clockblocker/reflect-cpp/pull/342), [`#348`](https://github.com/clockblocker/reflect-cpp/pull/348)–[`#350`](https://github.com/clockblocker/reflect-cpp/pull/350) → Core [`#335`](https://github.com/clockblocker/reflect-cpp/pull/335) → Stack +1/+2/+3 [`#351`](https://github.com/clockblocker/reflect-cpp/pull/351)–[`#353`](https://github.com/clockblocker/reflect-cpp/pull/353), so `V_json_max` vs `V1_uq` reflects the combined Layer 2 + Direct Engine + Stack +1/+2/+3 speedup, and footprint deltas are shown against both `V0_main` and `V1_uq`).
- `V_json_max`: full JSON-Maxxing stack tip `perf/json-fast-error-and-micro` (`9dd57e13a05e`, C++20)
- `Glaze_strict` / `Glaze_default`: `stephenberry/glaze` `v9.1.0-64-gbc55f19d` (`bc55f19d`, **C++23** header-only, no `yyjson` fallback; `Glaze_strict` sets `error_on_missing_keys=true`, `skip_null_members=true` to match `reflect-cpp` required-field/optional semantics). Both **1-arg** (`rfl::json::write(obj)` vs `glz::write<Opts>(obj)`) and **2-arg reused-buffer** (`rfl::json::write(obj, buf)` vs `glz::write<Opts>(obj, buf)`) modes are reported below to eliminate Glaze's 1-arg `return {buffer};` extra copy distortion (`glaze/core/write.hpp:126`), and `holoscan_generic_lookup` uses zero-copy `obj.find_ptr(k)` to match Glaze's `obj.find(k)` (falling back to `obj.get(k)` on `V0_main`/`V1_uq` where `find_ptr` does not exist).

### 1. 40-workload `reflect-cpp` strict golden-parity suite (`40/40` exact FNV-1a parity)

Zero regressions vs `V0_main` or `V1_uq` across all 40 workloads (minimum speedup: `canada_write` `1.09×` vs `V0_main`, `1.08×` vs `V1_uq`; median `V_json_max` IQR `0.7%`, max `4.8%` on `slang_wcp_write`).

#### Speedup geomeans (vs `V0_main` and vs `V1_uq`)

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` (vs `main`) | `V_json_max` (vs `uq`) |
| --- | ---: | ---: | ---: | ---: | ---: |
| **All** | 40 | **1.000×** | **1.187×** | **2.751×** | **2.320×** |
| **Reads** | 21 | **1.000×** | **1.145×** | **2.415×** | **2.112×** |
| **Writes** | 19 | **1.000×** | **1.235×** | **3.177×** | **2.574×** |
| **Real-Consumers** | 22 | **1.000×** | **1.350×** | **3.517×** | **2.604×** |
| **Official (+ synthetic)** | 14 | **1.000×** | **1.018×** | **2.075×** | **2.044×** |
| **Glaze-Published** | 4 | **1.000×** | **1.000×** | **1.912×** | **1.915×** |
| *Orig 29 (comparable w/ earlier runs)* | 29 | 1.000× | 1.149× | **2.643×** | **2.303×** |
| *New 7 (real-world consumer paths)* | 7 | 1.000× | 1.497× | **3.997×** | **2.667×** |
| `Consumer:holoscan` | 3 | 1.000× | 2.265× | **5.514×** | **2.438×** |
| `Consumer:moqx` | 3 | 1.000× | 1.378× | **4.682×** | **3.397×** |
| `Consumer:fanuc` | 3 | 1.000× | 1.154× | **3.725×** | **3.226×** |
| `Consumer:slang` | 8 | 1.000× | 1.313× | **3.582×** | **2.729×** |
| `Consumer:wolf` | 5 | 1.000× | 1.124× | **2.121×** | **1.885×** |

#### Build & binary footprint (`--compile-jobs 1`, 8 TUs)

| Variant | Commit | `libreflectcpp.a` (`.text`) | Total `.o` | `.so` (`.text`) | Total Compile |
| --- | --- | ---: | ---: | ---: | ---: |
| `V0_main` | `aaa991b54d21` | 1,498.2 KiB (698.2 KiB) | 13.81 MiB (14,136.5 KiB) | 8,480.1 KiB (5,041.9 KiB) | 85.30 s |
| `V1_uq` | `c73e8a580b55` | 782.3 KiB (425.2 KiB) | 12.47 MiB (12,773.1 KiB) | 7,376.0 KiB (4,097.9 KiB) | 75.34 s |
| `V_core335` (Core `#335`) | `231028b00b6d` | **862.8 KiB (469.0 KiB)** | 17.19 MiB (17,598.6 KiB) | 9,870.3 KiB (5,946.5 KiB) | 99.37 s |
| `V_json_max` (Full Stack) | `9dd57e13a05e` | **928.3 KiB (497.0 KiB)** | 17.30 MiB (17,719.5 KiB) | 10,028.3 KiB (6,070.3 KiB) | 101.36 s |
| Δ Full Stack vs `V0_main` | — | **-38.0%** (-28.8%) | +25.3% | +18.3% (+20.4%) | +18.8% |
| Δ Full Stack vs `V1_uq` | — | +18.7% (+16.9%) | +38.7% | +36.0% (+48.1%) | +34.5% |

*Footprint note:* Dropping the 5.5k-LOC `TableVm` subsystem cut `libreflectcpp.a` by **-42.4%** on Core [`#335`](https://github.com/clockblocker/reflect-cpp/pull/335) (`862.8 KiB`) and **-38.0%** on the full stack (`928.3 KiB` vs `V0_main` `1,498.2 KiB`). On the apples-to-apples 21-workload In-Repo suite, `V_json_max` compiles in `15.46 s` / `1.47 MiB .o` (`-3.3%` compile vs `V0_main`; `-14.9%` compile / `-6.6%` `.o` vs `Glaze_strict`). Per-TU `.o` vs `V0_main`: `official` `+13.9%`, `glaze_pub` `+10.1%`, `holoscan` `-3.5%`, `wolf` `+4.1%`, `fanuc` `+12.5%`, `moqx` `+37.8%`, `slang` `+36.3%`. Per-TU `.o` vs `V1_uq`: `official` `+41.6%`, `glaze_pub` `+37.7%`, `holoscan` `+17.7%`, `wolf` `+23.9%`, `fanuc` `+46.7%`, `moqx` `+47.4%`, `slang` `+41.9%`.

#### Per-workload results (all 40 workloads, median of 30 rounds)

| Workload | Group | Dir | Bytes | `V0_main` us | `V0_main` MB/s | `V1_uq` us | `V1_uq` vs `main` | `V_json_max` us | `V_json_max` MB/s | `V_json_max` vs `main` | `V_json_max` vs `uq` | IQR% |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `citm_read` | official | read | 1,727,204 | 900.99 | 1917.0 | 867.14 | 1.04× | 618.65 | 2791.9 | **1.45×** | **1.40×** | 0.6% |
| `citm_write` | official | write | 479,887 | 453.87 | 1057.3 | 456.29 | 0.99× | 128.18 | 3744.0 | **3.54×** | **3.56×** | 0.6% |
| `canada_read` | official | read | 2,251,060 | 2756.82 | 816.5 | 2626.07 | 1.05× | 1597.46 | 1409.2 | **1.72×** | **1.65×** | 1.6% |
| `canada_write` | official | write | 2,090,326 | 2750.03 | 760.1 | 2727.81 | 1.01× | 2524.14 | 828.1 | **1.09×** | **1.08×** | 0.5% |
| `licenses_read` | official | read | 91,245 | 79.86 | 1142.6 | 76.55 | 1.04× | 62.81 | 1452.8 | **1.27×** | **1.22×** | 0.6% |
| `licenses_write` | official | write | 39,934 | 34.34 | 1162.8 | 34.20 | 1.01× | 12.98 | 3077.7 | **2.66×** | **2.64×** | 1.6% |
| `person_read` | official | read | 523 | 0.37 | 1413.0 | 0.35 | 1.07× | 0.23 | 2226.6 | **1.57×** | **1.48×** | 2.6% |
| `person_write` | official | write | 233 | 0.29 | 799.5 | 0.30 | 0.98× | 0.08 | 2955.1 | **3.70×** | **3.76×** | 0.5% |
| `record2_read` | official | read | 348,353 | 297.56 | 1170.7 | 302.99 | 0.98× | 227.38 | 1532.0 | **1.31×** | **1.33×** | 0.4% |
| `record2_write` | official | write | 348,353 | 503.82 | 691.4 | 512.10 | 0.98× | 231.61 | 1504.1 | **2.17×** | **2.21×** | 0.3% |
| `record16_read` | official | read | 2,288,353 | 2547.07 | 898.4 | 2262.53 | 1.13× | 1331.82 | 1718.2 | **1.91×** | **1.70×** | 0.6% |
| `record16_write`* | official | write | 2,288,353 | 7036.81 | 325.2 | 7334.00 | 0.98× | 1234.63 | 1853.5 | **5.72×** | **5.93×** | 0.6% |
| `telemetry_read` | synthetic | read | 1,850 | 2.30 | 805.8 | 2.31 | 1.00× | 1.43 | 1295.4 | **1.61×** | **1.61×** | 0.7% |
| `telemetry_write` | synthetic | write | 1,850 | 2.46 | 752.9 | 2.48 | 0.99× | 0.85 | 2172.0 | **2.89×** | **2.92×** | 1.0% |
| `slang_lsp_read` | slang | read | 55,210 | 81.96 | 673.6 | 81.79 | 1.00× | 46.61 | 1184.6 | **1.76×** | **1.75×** | 0.5% |
| `slang_lsp_write` | slang | write | 55,210 | 58.93 | 936.9 | 59.68 | 0.99× | 15.56 | 3547.9 | **3.79×** | **3.84×** | 0.7% |
| `slang_config_read` | slang | read | 1,754 | 10.55 | 166.2 | 8.46 | 1.24× | 2.85 | 615.7 | **3.69×** | **2.97×** | 0.6% |
| `slang_config_write` | slang | write | 1,495 | 3.56 | 419.9 | 1.70 | 2.10× | 0.58 | 2560.4 | **6.09×** | **2.91×** | 1.0% |
| `slang_wcp_read` | slang | read | 1,274 | 2.35 | 542.0 | 2.28 | 1.03× | 1.25 | 1018.4 | **1.88×** | **1.83×** | 0.4% |
| `slang_wcp_write` | slang | write | 1,274 | 1.74 | 731.7 | 1.76 | 0.99× | 0.49 | 2611.0 | **3.59×** | **3.61×** | 4.8% |
| `slang_lsp_rpc_read` | slang | read | 11,249 | 373.86 | 30.1 | 278.39 | 1.34× | 60.68 | 185.4 | **6.16×** | **4.60×** | 1.2% |
| `slang_lsp_rpc_write` | slang | write | 28,449 | 278.60 | 102.1 | 111.89 | 2.49× | 64.09 | 443.9 | **4.34×** | **1.75×** | 0.8% |
| `fanuc_rmi_read` | fanuc | read | 992 | 1.41 | 701.7 | 1.41 | 1.00× | 0.95 | 1047.2 | **1.50×** | **1.49×** | 0.7% |
| `fanuc_rmi_write` | fanuc | write | 992 | 1.48 | 669.6 | 1.52 | 0.97× | 0.47 | 2095.6 | **3.13×** | **3.22×** | 0.9% |
| `fanuc_rmi_probe_miss` | fanuc | read | 3,130 | 21.57 | 145.1 | 13.69 | 1.58× | 1.96 | 1600.8 | **11.05×** | **7.01×** | 0.5% |
| `wolf_config_read` | wolf | read | 15,046 | 19.43 | 774.6 | 19.32 | 1.00× | 9.37 | 1605.6 | **2.07×** | **2.06×** | 0.7% |
| `wolf_config_write` | wolf | write | 15,046 | 9.31 | 1616.3 | 9.33 | 1.00× | 4.62 | 3256.2 | **2.01×** | **2.02×** | 0.5% |
| `wolf_openapi_build` | wolf | write | 25,059 | 1103.61 | 22.7 | 612.00 | 1.81× | 347.76 | 72.1 | **3.17×** | **1.75×** | 1.7% |
| `wolf_api_read` | wolf | read | 17,677 | 27.26 | 648.4 | 27.34 | 1.00× | 21.97 | 804.5 | **1.24×** | **1.24×** | 1.1% |
| `wolf_api_write` | wolf | write | 17,677 | 14.65 | 1206.3 | 14.73 | 0.99× | 5.60 | 3155.5 | **2.62×** | **2.63×** | 0.6% |
| `moqx_config_read` | moqx | read | 942 | 11.89 | 79.2 | 8.11 | 1.47× | 1.62 | 582.9 | **7.36×** | **5.02×** | 0.7% |
| `moqx_config_write` | moqx | write | 942 | 1.31 | 720.9 | 1.31 | 1.00× | 0.50 | 1880.4 | **2.61×** | **2.61×** | 0.8% |
| `moqx_schema_generic_read` | moqx | read | 84,620 | 525.23 | 161.1 | 294.23 | 1.79× | 98.31 | 860.8 | **5.35×** | **2.99×** | 0.8% |
| `holoscan_generic_read` | holoscan | read | 90,144 | 815.66 | 110.5 | 523.05 | 1.56× | 212.21 | 424.8 | **3.83×** | **2.47×** | 0.8% |
| `holoscan_generic_write` | holoscan | write | 63,098 | 382.57 | 164.9 | 57.48 | 6.66× | 31.12 | 2027.4 | **12.32×** | **1.85×** | 1.9% |
| `holoscan_generic_lookup` | holoscan | read | 6,168 | 9.72 | 634.4 | 8.70 | 1.12× | 2.74 | 2252.1 | **3.55×** | **3.18×** | 0.6% |
| `glaze_obj_read` | glaze_pub | read | 671 | 1.21 | 554.2 | 1.18 | 1.03× | 0.71 | 950.0 | **1.71×** | **1.67×** | 0.5% |
| `glaze_obj_write` | glaze_pub | write | 748 | 1.08 | 692.1 | 1.08 | 1.00× | 0.58 | 1284.3 | **1.86×** | **1.86×** | 1.0% |
| `glaze_abc_read` | glaze_pub | read | 101,297 | 148.80 | 680.8 | 151.16 | 0.99× | 79.78 | 1269.7 | **1.86×** | **1.90×** | 0.7% |
| `glaze_abc_write` | glaze_pub | write | 101,297 | 120.16 | 843.0 | 121.72 | 0.99× | 53.25 | 1902.4 | **2.25×** | **2.28×** | 0.4% |

*\*`record16_write`: `V0_main` and `V1_uq` allocate a 2.29 MB `yyjson_mut_write_opts` output buffer + `std::string` copy per call (`7.04 ms`, with glibc `mmap`/`munmap` overhead when crossing `M_MMAP_THRESHOLD`); `V_json_max` formats into its retained TLS `DirectJsonBuf` scratch arena (`1.23 ms`, `5.72×` vs `main`, and `0.80 ms` in 2-arg reuse mode).*

### 2. Speculative packet probing & `rfl::NoExtraFields` (`fanuc-libs`, 30-round receipt)

Measured via `bench_fanuc_probe_miss.py` (`results/fanuc_probe_miss_30r.json`, 30 cyclic rounds, core 0, 20 mismatched probes across 4 non-instruction FANUC RMI replies; `reflect-cpp` parses 3,130 bytes, while `Glaze_strict` parses 3,060 bytes due to minor whitespace/field differences in its Glaze struct fixture):

```cpp
// Default rfl::json::read<T> ignores unknown keys (22.54 us -> 2.14 us, 10.52x):
auto r = rfl::json::read<InstructionResponse>(packet);

// Plain rfl::NoExtraFields validates full syntax and collects all errors zero-DOM (71.60 us -> 14.21 us, 5.04x vs main / 3.02x vs V1_uq):
auto r = rfl::json::read<InstructionResponse, rfl::NoExtraFields>(packet);

// Opt-in rfl::NoExtraFields + rfl::FailFast aborts immediately on the first unexpected key
// without scanning the remaining payload on the default flag==0 direct JSON fast path
// (9.09 us -> 0.90 us, 10.08x vs main FailFast; 79.4x vs main NoExtraFields):
auto r = rfl::json::read<InstructionResponse, rfl::NoExtraFields, rfl::FailFast>(packet);
```

| Mode | `V0_main` | `V1_uq` | `V_json_max` (`9dd57e13a05e`) | Speedup vs `main` | `Glaze_strict` (3,060 B) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Default `rfl::json::read<T>` (ignores unknown keys) | 22.54 us (138.9 MB/s) | 14.27 us (219.3 MB/s) | **2.14 us** (1,460.9 MB/s) | **10.52×** | — |
| `rfl::NoExtraFields` (single-pass zero-DOM multi-error + full syntax) | 71.60 us (43.7 MB/s) | 42.85 us (73.0 MB/s) | **14.21 us** (220.3 MB/s) | **5.04×** (`3.02×` vs `uq`) | — |
| `rfl::NoExtraFields, rfl::FailFast` (immediate abort on 1st unexpected key) | 9.09 us (344.2 MB/s) | 5.72 us (547.1 MB/s) | **0.90 us** (3,469.5 MB/s) | **10.08×** (`6.34×` vs `uq`, `79.4×` vs `NoExtraFields`) | 0.30 us (10,240.4 MB/s)* |

*\*Both `rfl::NoExtraFields, rfl::FailFast` (on the default `flag == 0` direct JSON fast path for eligible root structs) and `Glaze_strict` return on the first unexpected key without scanning the rest of the payload. `rfl::json::read` additionally constructs a lazy `rfl::Error` / `rfl::Result<T>` carrying the unexpected key name and matches upstream `NamedTupleParser` semantics (`"Value named '<key>' not used."`), whereas `Glaze_strict` returns a numeric `error_ctx` code.*

### 3. Cross-library comparison vs `stephenberry/glaze` (`v9.1.0-64-gbc55f19d`)

#### 3A. 30-workload cross-library main suite — 1-arg `write(obj)` (`glaze_main30_30r.json`)

`V_json_max` wins **28/30 workloads** vs `Glaze_strict` (**26/30** vs `Glaze_default`; **15/16 reads**, **13/14 writes**, **`1.284×` faster overall**). Notably, `V_json_max` beats `Glaze_strict` on `glaze_abc_read` (`79.80 us` vs `92.64 us`, `1.16×`), `glaze_abc_write` (`53.58 us` vs `65.15 us`, `1.22×`), and `holoscan_generic_lookup` (`2.72 us` vs `3.72 us`, `1.37×`). The only 2 workloads where `Glaze_strict` is faster are `fanuc_rmi_probe_miss` (`1.96 us` vs `0.29 us`, `0.15×`) and `canada_write` (`2549.44 us` vs `2378.50 us`, `0.93×`).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 30 | 1.000× | 1.166× | **2.464×** | 1.919× | 1.968× | **1.284× faster** |
| **All (excl. `fanuc_rmi_probe_miss`)** | 29 | 1.000× | 1.154× | **2.339×** | 1.692× | 1.738× | **1.383× faster** |
| **Reads** | 16 | 1.000× | 1.149× | **2.216×** | 1.993× | 2.071× | **1.113× faster** (`1.272×` excl. probe miss) |
| **Writes** | 14 | 1.000× | 1.185× | **2.780×** | 1.837× | 1.856× | **1.513× faster** (13/14 wins) |
| **Real-Consumers** | 12 | 1.000× | 1.396× | **3.357×** | 3.045× | 3.085× | **1.103× faster** |
| **Official (+ synthetic)** | 14 | 1.000× | 1.045× | **2.030×** | 1.364× | 1.419× | **1.489× faster** |
| **Glaze-Published (`json_performance`)** | 4 | 1.000× | 0.993× | **1.917×** | 1.587× | 1.602× | **1.210× faster** |

#### 3B. 30-workload cross-library main suite — apples-to-apples 2-arg reused-buffer `write(obj, buf)` (`glaze_main30_reuse_30r.json`)

Glaze's 1-arg `glz::write<Opts>(obj)` ends with `return {buffer};` (`glaze/core/write.hpp:126`), which forces an extra heap allocation + deep copy on every write call. Comparing 2-arg `rfl::json::write(obj, buf)` against `glz::write<Opts>(obj, buf)` eliminates that copy distortion — and with our zero-copy, zero-bloat direct-to-`std::string&` write path, `V_json_max` wins **27/30 workloads** vs `Glaze_strict` (**26/30** vs `Glaze_default`; **15/16 reads**, **12/14 writes**, **`1.248×` faster overall**, **`1.462×` faster on writes**), beating Glaze on `wolf_api_read` (`21.88 us` vs `22.07 us`, `1.01×`), `glaze_abc_read` (`79.23 us` vs `97.80 us`, `1.23×`), and `glaze_abc_write` (`50.93 us` vs `55.99 us`, `1.10×`). The only 3 workloads where `Glaze_strict` is faster are `fanuc_rmi_probe_miss` (`1.97 us` vs `0.30 us`, `0.15×`), `wolf_config_write` (`4.78 us` vs `4.62 us`, `0.97×`), and `canada_write` (`2254.48 us` vs `2238.25 us`, `0.99×`).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 30 | 1.000× | 1.183× | **2.567×** | 2.057× | 2.079× | **1.248× faster** |
| **All (excl. `fanuc_rmi_probe_miss`)** | 29 | 1.000× | 1.171× | **2.442×** | 1.819× | 1.839× | **1.342× faster** |
| **Reads** | 16 | 1.000× | 1.169× | **2.221×** | 2.046× | 2.085× | **1.086× faster** (`1.239×` excl. probe miss) |
| **Writes** | 14 | 1.000× | 1.199× | **3.029×** | 2.071× | 2.073× | **1.462× faster** (12/14 wins) |
| **Real-Consumers** | 12 | 1.000× | 1.425× | **3.436×** | 3.241× | 3.288× | **1.060× faster** |
| **Official (+ synthetic)** | 14 | 1.000× | 1.051× | **2.162×** | 1.486× | 1.500× | **1.455× faster** |
| **Glaze-Published (`json_performance`)** | 4 | 1.000× | 1.024× | **1.952×** | 1.645× | 1.648× | **1.187× faster** |

*Build note (30w cross-lib):* Glaze compiles as header-only **C++23** covering only the 30 common workloads (`35.41 s`, `4.57 MiB` `.o`, `2,469.2 KiB` `.so`, `1,534.5 KiB` `.text`), whereas the `reflect-cpp` `.so` (`10,028.3 KiB`, `6,070.3 KiB` `.text`) compiles **C++20**, links `libreflectcpp.a` + `yyjson` fallback, and includes all 40 workloads (including the large `slang` LSP & `moqx_config` TUs). See the apples-to-apples 21-workload In-Repo suite below where both libraries compile the exact same 21 workloads.

#### 3C. 21-workload Glaze In-Repo Suite — 1-arg `write(obj)` (`glaze_inrepo21_30r.json`)

`V_json_max` wins **17/21 workloads** vs `Glaze_strict` (**18/21** vs `Glaze_default`, **`1.231×` faster overall**, **10/11 reads**, **7/10 writes**). The 4 workloads where `Glaze_strict` edges out `V_json_max` are `glaze_num_u64_write` (`76.77 us` vs `35.68 us`, `0.46×`), `glaze_num_float_write` (`206.18 us` vs `126.25 us`, `0.61×`), `glaze_big_mixed_write` (`1403.89 us` vs `1280.92 us`, `0.91×`), and `glaze_generic_small_lookup` (`0.05 us` vs `0.05 us`, `0.97×`). Across all 21 workloads, `V_json_max` has **zero regressions vs `V0_main`** (minimum `1.01×`).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 21 | 1.000× | 1.191× | **2.153×** | 1.747× | 1.762× | **1.231× faster** |
| **Reads** | 11 | 1.000× | 1.076× | **1.851×** | 1.601× | 1.618× | **1.155× faster** (10/11 wins) |
| **Writes** | 10 | 1.000× | 1.332× | **2.542×** | 1.924× | 1.936× | **1.321× faster** (7/10 wins) |
| `InRepo:strings` | 4 | 1.000× | 1.023× | **1.935×** | 1.466× | 1.468× | **1.320× faster** |
| `InRepo:discord` (56-field guild) | 2 | 1.000× | 1.015× | **1.975×** | 1.435× | 1.487× | **1.378× faster** (both read & write won) |
| `InRepo:generic` | 7 | 1.000× | 1.680× | **3.808×** | 2.468× | 2.484× | **1.543× faster** |
| `InRepo:big_mixed` | 2 | 1.000× | 1.010× | **1.256×** | 1.255× | 1.259× | 0.999× |
| `InRepo:numbers` | 6 | 1.000× | 0.983× | 1.463× | **1.566×** | 1.579× | 0.934× (`float`→`double` parity emits +52% bytes) |

#### 3D. 21-workload Glaze In-Repo Suite — apples-to-apples 2-arg reused-buffer `write(obj, buf)` (`glaze_inrepo21_reuse_30r.json`)

Eliminating Glaze's 1-arg `return {buffer};` copy via 2-arg `write(obj, buf)`, `V_json_max` wins **17/21 workloads** vs `Glaze_strict` (**18/21** vs `Glaze_default`, **`1.243×` faster overall**, **10/11 reads**, **7/10 writes**), winning both `glaze_strings_basic_write` (`267.55 us` / **`9,639 MB/s`** vs Glaze `288.09 us`, `1.08×`) and `glaze_strings_escaped_read` (`2552.38 us` vs Glaze `2615.82 us`, `1.02×`). The 4 workloads where `Glaze_strict` is faster are `glaze_num_float_write` (`200.69 us` vs `123.38 us`, `0.61×`), `glaze_num_u64_write` (`42.60 us` vs `35.24 us`, `0.83×`), `glaze_big_mixed_write` (`1334.72 us` vs `1157.78 us`, `0.87×`), and `glaze_generic_small_lookup` (`0.05 us` vs `0.05 us`, `0.99×`).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 21 | 1.000× | 1.193× | **2.273×** | 1.828× | 1.842× | **1.243× faster** |
| **Reads** | 11 | 1.000× | 1.086× | **1.855×** | 1.578× | 1.601× | **1.174× faster** (10/11 wins) |
| **Writes** | 10 | 1.000× | 1.322× | **2.842×** | 2.148× | 2.150× | **1.323× faster** (7/10 wins) |
| `InRepo:strings` | 4 | 1.000× | 1.020× | **2.030×** | 1.656× | 1.655× | **1.225× faster** |
| `InRepo:discord` (56-field guild) | 2 | 1.000× | 0.998× | **2.021×** | 1.458× | 1.492× | **1.389× faster** (both read & write won) |
| `InRepo:generic` | 7 | 1.000× | 1.712× | **3.993×** | 2.534× | 2.590× | **1.573× faster** |
| `InRepo:big_mixed` | 2 | 1.000× | 1.003× | 1.281× | **1.301×** | 1.311× | 0.982× |
| `InRepo:numbers` | 6 | 1.000× | 0.977× | 1.599× | **1.609×** | 1.598× | 0.993× (`float`→`double` parity emits +52% bytes) |

*Apples-to-apples 21w build footprint (`--compile-jobs 1`, 6 TUs):* `V_json_max` compiles in **`15.46 s`** (`-14.9%` vs `Glaze_strict` `18.17 s`; `-3.3%` vs `V0_main` `15.99 s`; `+18.2%` vs `V1_uq` `13.08 s`) with **`1.47 MiB`** `.o` (`-6.6%` vs Glaze `1.58 MiB`; `+1.6%` vs `V0_main`; `+25.2%` vs `V1_uq`) and **`1,293.7 KiB`** `.so` / **`1,000.8 KiB`** `.text` (`-16.7%` `.so` vs `V0_main` `1,553.2 KiB`; vs header-only C++23 `Glaze_strict` `868.7 KiB` `.so` / `539.5 KiB` `.text` which carries no `yyjson` fallback).

### 4. Held-out potential-adopter ("guinea-pig") suite (12 workloads, `12/12` exact golden parity)

Benchmarked on 4 held-out migration PoCs (`transmission`, `solidity`, `obs-websocket`, `osmium-tool`, 30 rounds, core 0, `--jobs 1`). Overall geomean: **`2.791×` vs `V0_main`** (`Reads: 2.549×`, `Writes: 3.055×`) and **`2.668×` vs `V1_uq`** (`Reads: 2.350×`, `Writes: 3.028×`), zero regressions (min `1.38×` vs `V0_main` and `V1_uq`; max `V_json_max` IQR `1.2%` on `obs_ws_rpc_write`, max `V1_uq` IQR `1.1%`). Build footprint: `38.13 s` (`+7.2%` vs `V0_main` `35.56 s`, `+29.4%` vs `V1_uq` `29.47 s`), `6.00 MiB` `.o` (`+31.8%` vs `V0_main`, `+42.6%` vs `V1_uq`), `3,933.1 KiB` `.so` / `2,579.4 KiB` `.text` (`+5.5%` `.text` vs `V0_main` `2,445.0 KiB`, `+42.9%` vs `V1_uq` `1,805.3 KiB`).

| Workload | Guinea Pig | Dir | Bytes | `V0_main` us | `V1_uq` vs `main` | `V_json_max` us (MB/s) | `V_json_max` vs `main` | `V_json_max` vs `uq` |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `transmission_torrent_get_read` | transmission | read | 195,959 | 235.60 | 1.00× | **142.92** (1,371.1) | **1.65×** | **1.65×** |
| `transmission_torrent_get_write` | transmission | write | 195,959 | 423.93* | 1.00× | **53.07** (3,692.2) | **7.99×*** | **7.96×** |
| `transmission_session_rpc_read` | transmission | read | 2,970 | 3.81 | 1.01× | **1.55** (1,918.8) | **2.46×** | **2.44×** |
| `transmission_session_rpc_write` | transmission | write | 2,970 | 2.44 | 1.00× | **0.80** (3,723.4) | **3.06×** | **3.05×** |
| `solidity_yul_ast_read` | solidity | read | 89,002 | 409.17 | 1.01× | **197.57** (450.5) | **2.07×** | **2.05×** |
| `solidity_yul_ast_write` | solidity | write | 89,002 | 105.66 | 1.00× | **37.59** (2,367.6) | **2.81×** | **2.80×** |
| `obs_ws_frames_read` | obs-websocket | read | 2,026 | 78.75 | 1.52× | **6.07** (333.6) | **12.97×** | **8.54×** |
| `obs_ws_frames_write` | obs-websocket | write | 2,026 | 3.10 | 1.05× | **0.89** (2,269.7) | **3.47×** | **3.32×** |
| `obs_ws_rpc_read` | obs-websocket | read | 2,560 | 3.16 | 1.04× | **2.05** (1,248.7) | **1.54×** | **1.48×** |
| `obs_ws_rpc_write` | obs-websocket | write | 2,560 | 1.96 | 1.00× | **0.79** (3,227.7) | **2.47×** | **2.47×** |
| `osmium_extract_read` | osmium-tool | read | 13,063 | 18.20 | 1.01× | **11.15** (1,172.0) | **1.63×** | **1.62×** |
| `osmium_extract_write` | osmium-tool | write | 13,063 | 16.90 | 1.00× | **12.23** (1,068.3) | **1.38×** | **1.38×** |

*\*`transmission_torrent_get_write`: `V0_main` allocates a 196 KiB output buffer per call, crossing glibc's default 128 KiB `M_MMAP_THRESHOLD` (`423.93 us` with `mmap`/`munmap`; `~145 us` when glibc raises its threshold). `V_json_max` formats into its retained TLS `DirectJsonBuf` scratch arena (`53.07 us` — **7.99×** faster on cold `mmap` and `~2.7×` faster even when `V0_main` avoids `mmap`).*

</details>

<details>
<summary><strong>For Agents</strong></summary>

### Branch & Commit Stack

- **Core PR worktree:** `/root/refl-cpp-workbench/.work/reflect-cpp/wt-json-max` (`perf/json-maxxing`, `231028b00b6d`, stacked on `origin/perf-queue/7-fast-numconv` `5216d18e3bbe`)
- **Full-stack tip worktree:** `/root/refl-cpp-workbench/.work/reflect-cpp/wt-stack-work` (`perf/json-fast-error-and-micro`, `9dd57e13a05e`, stacked on `#335` → `#351` → `#352` → `#353`)
- **Base chain:** `upstream/main` (`aaa991b54d21`) → `origin/upstream-queue` (`82ee76220940`; benchmark checkout `V1_uq` `c73e8a580b55`) → Layer 2 [`#339`](https://github.com/clockblocker/reflect-cpp/pull/339) → [`#340`](https://github.com/clockblocker/reflect-cpp/pull/340) → [`#341`](https://github.com/clockblocker/reflect-cpp/pull/341) → [`#342`](https://github.com/clockblocker/reflect-cpp/pull/342) → [`#348`](https://github.com/clockblocker/reflect-cpp/pull/348) → [`#349`](https://github.com/clockblocker/reflect-cpp/pull/349) → [`#350`](https://github.com/clockblocker/reflect-cpp/pull/350) → Core [`#335`](https://github.com/clockblocker/reflect-cpp/pull/335) → Stack +1 [`#351`](https://github.com/clockblocker/reflect-cpp/pull/351) → Stack +2 [`#352`](https://github.com/clockblocker/reflect-cpp/pull/352) → Stack +3 [`#353`](https://github.com/clockblocker/reflect-cpp/pull/353)
- **Wayfinder hardening maps completed:**
  - **Round 1 ([`clockblocker/refl-cpp-workbench#70`](https://github.com/clockblocker/refl-cpp-workbench/issues/70), `#71`–`#77` resolved):** decoupled `DirectJsonCodec`, dropped 5.5k-LOC `TableVm`, hardened against crashes/OOM/UB, split monolithic codec into `DirectJsonTraits`/`KeyHash`/`Reader`/`Writer`, added wrapper `noexcept`, compact scalar `kDigits200` Schubfach + `+2048 B` TLS offset, `write(obj, std::string&)`, chunked stream I/O, and folded [`clockblocker/reflect-cpp#336`](https://github.com/clockblocker/reflect-cpp/pull/336).
  - **Round 2 ([`clockblocker/refl-cpp-workbench#78`](https://github.com/clockblocker/refl-cpp-workbench/issues/78), `#79`–`#83` resolved):** closed `const char*` lifetime & null `Writer::doc()` custom-parser crashes, TLS-teardown UAF / `noexcept` / `deque` / trailing-`\` / `istream` parity, zero-DOM `NoExtraFields` / `NoExtraFields+FailFast`, `Reflector` precedence parity, and 2-arg reused-buffer Glaze comparison.
  - **Round 3 ([`clockblocker/refl-cpp-workbench#84`](https://github.com/clockblocker/refl-cpp-workbench/issues/84), `#85`–`#87` resolved):** hardened custom `Parser` / `Reflector` hook precedence across nested structs/containers/variants and `rfl::Rename`, `const char*` / `string_view` write-only reflectors, `NoExtraFields` `>16`-key unescaped spill, `std::deque` allocator & `std::chrono::system_clock` `libc++` portability, `DirectGeneric` post-teardown parity, trailing-comma skipped fields, `istream` empty-read `eofbit` parity, direct-to-`std::string&` single-frame `DirectJsonBuf`, and 15-target verification.
  - **Round 4 ([`clockblocker/refl-cpp-workbench#94`](https://github.com/clockblocker/refl-cpp-workbench/issues/94), `#95`–`#102` resolved):** closed all P0/P1 audit & OSS golden-audit findings (`DirectJsonBuf` legal C++23 `resize_and_overwrite` + zero-bloat spill-and-commit in `grow()`/`finish_into()`, expanded `direct_output_may_alias` covering `span`/`reference_wrapper`/`optional`/smart pointers/transparent wrappers, dropped `Writer(&buf)` from `Writer.hpp` so 0 pre-existing `rfl/*.hpp`/`Writer.hpp`/`Writer.cpp` lines change in Core `#335`, unified `direct_is_skip_*` with `DefaultVal` unwrapping, `yyjson` bare `"-0"` `+0.0` parity, strict RFC 8259 `is_json_ws`, nested `ExtraFields` default restoration, `DirectBailoutGuard` RAII, `read_yyjson_fallback` `_flag == 0` differential oracle), extracted Layer 2 [`#348`](https://github.com/clockblocker/reflect-cpp/pull/348)–[`#350`](https://github.com/clockblocker/reflect-cpp/pull/350), slimmed Core [`#335`](https://github.com/clockblocker/reflect-cpp/pull/335) to 14 files / `+6,167 / -57` raw engine LOC, extracted Stack +1/+2/+3 [`#351`](https://github.com/clockblocker/reflect-cpp/pull/351)–[`#353`](https://github.com/clockblocker/reflect-cpp/pull/353), and certified 15/15 verification + 7 × 30-round + Core `#335` standalone receipts with zero regression.
- **Companion PRs & receipts:**
  - Benchmark harnesses, 9 JSON receipts & chart script PR: [`clockblocker/refl-cpp-workbench#69`](https://github.com/clockblocker/refl-cpp-workbench/pull/69) (charts committed at `cea3d2de088ddf9ad4fccb76587681cb478c7f90`)
  - Measurement issue: [`clockblocker/refl-cpp-workbench#68`](https://github.com/clockblocker/refl-cpp-workbench/issues/68)
  - Superseded stacked test PR: [`clockblocker/reflect-cpp#336`](https://github.com/clockblocker/reflect-cpp/pull/336) (folded & closed)

### Verification Receipt (exact full-stack HEAD `9dd57e13a05e` & Core `#335` `231028b00b6d`)

> Note: GitHub Actions is disabled at the repository level on `clockblocker/reflect-cpp` (`actions/permissions: enabled=false`), so `checks:none` on fork PRs; all 15 local compiler/stdlib/sanitizer/header/visibility/AVX2/C++23/pedantic/Clang-15/no-JSON checks passed cleanly on exact pushed HEAD `9dd57e13a05e` (and Core [`#335`](https://github.com/clockblocker/reflect-cpp/pull/335) `231028b00b6d`):

| Check | Result | Notes |
| --- | --- | --- |
| Clang 23.1.6 static C++20 (`-DREFLECTCPP_STRICT_WARNINGS=ON`) | **654/654 PASS** | 0 warnings (Core `#335` `647/647`, full stack `654/654`) |
| Clang 23.1.6 shared (`-DBUILD_SHARED_LIBS=ON -fvisibility=hidden`, strict) | **419/419 PASS** | 0 warnings (`json` + `generic`); verifies `RFL_API` exports & zero direct `yyjson_*` test linkage |
| Clang 23.1.6 `-mavx2` (`-DREFLECTCPP_STRICT_WARNINGS=ON`) | **346/346 PASS** | Exercises AVX2 SIMD string scanning & escaping paths (`json` suite) |
| Clang 23.1.6 C++23 (`libreflectcpp.a` + all direct/stack/Layer-2 suites) | **35/35 PASS** | Exercises legal `std::string::resize_and_overwrite` (`tests/generic/test_box.cpp` hits a pre-existing `upstream/main` unconstrained `Box::Box()` C++23 issue under Clang 23) |
| Clang 23.1.6 `-stdlib=libc++` C++20 & C++23 (`-Wall -Werror` + runtime smoke) | **PASS** | `reflectcpp.cpp` + `reflectcpp_json.cpp` + all direct test TUs compile & pass cleanly against LLVM 23 `libc++` |
| GCC 13.4.0 static C++20 (`-DREFLECTCPP_STRICT_WARNINGS=ON`) | **654/654 PASS** | 0 warnings |
| GCC 13.4.0 static C++23 (`-DCMAKE_CXX_STANDARD=23`) | **426/426 PASS** | 0 warnings (`json` + `generic`); exercises C++23 `std::string::resize_and_overwrite` |
| GCC 13.4.0 strict `-O3 -Wall -Wextra -Werror -Wpedantic -Werror=pedantic` | **PASS** | 0 warnings across `reflectcpp_json.cpp`, all new headers, and direct test TUs (no `-Wno-maybe-uninitialized`) |
| Clang 15 `-std=c++20 -O2 -Wall -Wextra -Werror` (`reflectcpp_json.cpp`) | **PASS** | 0 warnings/errors |
| Clang 23.1.6 `-DREFLECTCPP_JSON=OFF` | **PASS** | `libreflectcpp.a` builds cleanly without JSON enabled |
| Standalone headers (public + split internal JSON/numconv headers, Clang 23 & GCC 13 `-Wpedantic`) | **PASS** | `-std=c++20 -O2 -Wall -Wextra -Werror` |
| `ASan + UBSan + LSan` C++20 & C++23 (`detect_leaks=1`, `halt_on_error=1`) | **14/14 PASS** (each) | 0 memory errors, 0 UB, 0 leaks across all direct + stack test suites |
| `TSan` (Clang 23 C++20, `halt_on_error=1`) | **15/15 PASS** | Concurrent `Object`/`Error` CAS, `DirectJsonBuf` spills, post-teardown `DirectGeneric`, 0 data races |
| Relative includes & zero bare `<yyjson.h>` in tests | **0 errors** | All `#include "..."` under `include/` verified relative; 0 bare `<yyjson.h>` in new tests |
| 40w + 12w golden FNV-1a parity (`main_40w_30r.json`, `guinea_pigs_12w_30r.json`) | **40/40 + 12/12 PASS** | Exact byte-for-byte parity vs `V0_main` (`aaa991b54d21`) on both Core `#335` and Full Stack +3 |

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
  --build-dir .work/json-maxxing-r4-final \
  --variants V0_main=.work/reflect-cpp/wt-A V1_uq=.work/reflect-cpp/wt-B V_json_max=.work/reflect-cpp/wt-stack-work \
  --rounds 30 --core 0 --compile-jobs 1 --lib-jobs 4

# Suite B (1-arg & 2-arg reused-buffer): 30-workload cross-lib vs Glaze
python3 benchmarks/json-maxxing/run_bench.py \
  --build-dir .work/json-maxxing-r4-final --cross-lib --write-mode alloc \
  --variants V0_main=.work/reflect-cpp/wt-A V1_uq=.work/reflect-cpp/wt-B V_json_max=.work/reflect-cpp/wt-stack-work Glaze_strict=glaze:.work/repos/glaze Glaze_default=glaze-default:.work/repos/glaze \
  --rounds 30 --core 0 --compile-jobs 1 --lib-jobs 4
python3 benchmarks/json-maxxing/run_bench.py \
  --build-dir .work/json-maxxing-r4-final --cross-lib --write-mode reuse \
  --variants V0_main=.work/reflect-cpp/wt-A V1_uq=.work/reflect-cpp/wt-B V_json_max=.work/reflect-cpp/wt-stack-work Glaze_strict=glaze:.work/repos/glaze Glaze_default=glaze-default:.work/repos/glaze \
  --rounds 30 --core 0 --compile-jobs 1 --lib-jobs 4

# Suite C (1-arg & 2-arg reused-buffer): 21-workload Glaze In-Repo Suite
python3 benchmarks/json-maxxing/run_glaze_inrepo.py \
  --build-dir .work/json-maxxing-r4-final --write-mode alloc \
  --variants V0_main=.work/reflect-cpp/wt-A V1_uq=.work/reflect-cpp/wt-B V_json_max=.work/reflect-cpp/wt-stack-work Glaze_strict=glaze:.work/repos/glaze Glaze_default=glaze-default:.work/repos/glaze \
  --rounds 30 --core 0 --compile-jobs 1 --lib-jobs 4
python3 benchmarks/json-maxxing/run_glaze_inrepo.py \
  --build-dir .work/json-maxxing-r4-final --write-mode reuse \
  --variants V0_main=.work/reflect-cpp/wt-A V1_uq=.work/reflect-cpp/wt-B V_json_max=.work/reflect-cpp/wt-stack-work Glaze_strict=glaze:.work/repos/glaze Glaze_default=glaze-default:.work/repos/glaze \
  --rounds 30 --core 0 --compile-jobs 1 --lib-jobs 4

# Suite D: 12-workload held-out potential adopters
python3 benchmarks/json-guinea-pigs/run_bench.py \
  --build-dir .work/json-guinea-pigs-r4-final \
  --variants V0_main=.work/reflect-cpp/wt-A V1_uq=.work/reflect-cpp/wt-B V_json_max=.work/reflect-cpp/wt-stack-work \
  --rounds 30 --core 0 --jobs 1 \
  --out benchmarks/json-maxxing/results/guinea_pigs_12w_30r.json

# Suite E: 30-round FANUC RMI packet-probing receipt (default vs NoExtraFields vs FailFast vs Glaze)
python3 benchmarks/json-maxxing/bench_fanuc_probe_miss.py \
  --v0 .work/reflect-cpp/wt-A --v1 .work/reflect-cpp/wt-B --vjm .work/reflect-cpp/wt-stack-work \
  --glaze .work/repos/glaze --lib-dir .work/json-maxxing-r4-final \
  --build-dir .work/json-fanuc-r4-final --rounds 30 --core 0 \
  --out benchmarks/json-maxxing/results/fanuc_probe_miss_30r.json
```

</details>
