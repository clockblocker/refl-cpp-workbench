> *AI-authored below this line.*

## An alternative engine for `yyjson`

Replaces the hot path of `rfl::json::read`, `rfl::json::write`, and `rfl::Generic` with a single-pass compile-time-specialized zero-DOM engine (`DirectJsonReader`, `DirectJsonWriter`, `DirectJsonPrimitives`, `DirectJsonBuf`, `DirectGeneric`) that falls back automatically to `yyjson` for non-default flags, syntax/multi-error diagnostics, and exotic shapes while preserving exact byte-for-byte wire parity (`40/40` + `12/12` golden FNV-1a hashes).

![Overall performance vs main and Glaze](https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/d781502bae68d2306b3bb3f5bbd37ba1888bbd61/benchmarks/json-maxxing/charts/overall_perf.png)

![Consumer workflow performance](https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/d781502bae68d2306b3bb3f5bbd37ba1888bbd61/benchmarks/json-maxxing/charts/consumer_workflows.png)

> **Note:** This engine sits on top of [`upstream-queue` (`#209`)](https://github.com/clockblocker/reflect-cpp/pull/209) and 4 stacked engine-agnostic perf PRs: [`#339`](https://github.com/clockblocker/reflect-cpp/pull/339) (lazy zero-alloc `rfl::Error`) → [`#340`](https://github.com/clockblocker/reflect-cpp/pull/340) (flat lazy `rfl::Object` hash index) → [`#341`](https://github.com/clockblocker/reflect-cpp/pull/341) (`generic::PtrReader` + `FastWriter`) → [`#342`](https://github.com/clockblocker/reflect-cpp/pull/342) (`VariantProbeGuard`, base `86a7b13c30d5`), keeping this PR to **39 files / `+14,288 / -279`** (including 5 folded unit, hardening, and differential fuzz test suites; stacked test PR [`clockblocker/reflect-cpp#336`](https://github.com/clockblocker/reflect-cpp/pull/336) has been folded directly in and closed as superseded).

- **Benchmarks, JSON receipts & chart script (`plot_pr_charts.py`):** [`clockblocker/refl-cpp-workbench#69`](https://github.com/clockblocker/refl-cpp-workbench/pull/69)
- **30-round measurement receipt:** [`clockblocker/refl-cpp-workbench#68`](https://github.com/clockblocker/refl-cpp-workbench/issues/68)
- **Speculative packet probing (`rfl::NoExtraFields` + `rfl::FailFast`):** default `rfl::json::read` ignores unknown keys (`22.41 us → 1.92 us`, **11.69×** vs `main`); opt-in `rfl::NoExtraFields, rfl::FailFast` rejects the first unexpected key zero-DOM while still validating trailing JSON syntax (`9.01 us → 2.02 us`, **4.47×** vs `main` `FailFast` and **35.0×** vs `main` `NoExtraFields`; documented in `docs/content/processors.md`).

<details open>
<summary><strong>Q&amp;A: Is <code>yyjson</code> still needed? Why is this faster than <code>yyjson</code>?</strong></summary>

### Is `yyjson` still needed?

**Not really** — it is kept here for public API compatibility and cold fallbacks, but it could be removed.

- **Public API (breaking change to drop):** `yyjson_read_flag` / `yyjson_write_flag` (`rfl::json::pretty`), `yyjson_val*` (`Reader::InputVarType`, `from_json_obj`, custom `Parser` specializations), and `Writer::doc()`.
- **Cold fallbacks:** non-zero flags (`pretty`, comments, trailing commas), syntax and multi-error schema diagnostics, `to_schema`, and non-direct shapes (`> 128` fields, `NoFieldNames`, `AddTagsToVariants`, `AddNamespacedTagsToVariants`, `AllowRawPtrs`, `rfl::NamedTuple`, and embedded custom-`Parser` fields).
- **Future removal:** `DirectJsonPrimitives` already replaces `yyjson`'s hot-path algorithms (AVX2/SSE2/NEON/SWAR string scan/escape, strict UTF-8/surrogates, Eisel-Lemire float parse, exact-parity Schubfach float format); dropping `yyjson` in a future major release only needs a pretty-printer, direct `to_schema`, native multi-error diagnostics, and replacing the `yyjson_*` API types.

### `yyjson` is already fast — why is this 2×–13× faster?

Same algorithmic floor (SIMD/SWAR string scan/escape, Eisel-Lemire, compact scalar `kDigits200` Schubfach, 4-digit `itoa`), minus everything a generic C DOM is forced to do:

- **One pass, zero DOM:** `yyjson` allocates a full DOM (`yyjson_doc` / 24 B `yyjson_mut_val` nodes), copies keys and strings into its pool, then walks everything a second time. `DirectJsonReader` reads directly from `std::string_view` into C++ fields and `DirectJsonWriter` writes once into a retained TLS scratch buffer (`DirectJsonBuf` with `+2048 B` offset to prevent 4K-aliasing on `memcpy` and zero C++20 `std::string` zero-fill) or directly into a caller-supplied `std::string&`.
- **Compile-time schema knowledge:**
  - *Writes:* `consteval`-baked `,"key":` `memcpy` + upfront headroom checks per flat struct/array.
  - *Reads:* declaration-order `memcmp` fast path (falling back to a `consteval` word-hash `switch` in `DirectJsonKeyHash` when out of order), type-directed scalar parsing, 1-cycle leading-byte token masks to prune untagged `Variant` alternatives, and grammar-only skipping of unknown fields.
- **`rfl::Generic` without reflection tax:** `main` deserialized `Generic` by probing `std::variant` alternatives with heap-allocated `Error` strings on misses and linearly scanned `rfl::Object` keys; `DirectGeneric` + [`#339`](https://github.com/clockblocker/reflect-cpp/pull/339)–[`#342`](https://github.com/clockblocker/reflect-cpp/pull/342) eliminate both.

</details>

<details>
<summary><strong>Real-world OSS consumer citations &amp; full per-workload tables</strong></summary>

### Structural before / after

```text
// Before (upstream/main — two-pass generic DOM + heap-allocating errors):
write: struct -> ptr_named_tuple -> yyjson_mut_doc (24B/node + strncpy keys/vals)
              -> yyjson_mut_write_opts (malloc) -> copy to std::string -> free x2

read:  json_sv -> yyjson_read_opts (16B/token DOM + strbuf) -> Parser/ViewReader
               -> key lookup + Result<T> per field + string copy -> free DOM

// After (perf/json-maxxing — single-pass zero-DOM split headers):
write: struct -> DirectJsonWriter (consteval baked ,"key": memcpy + SIMD/SWAR escaper
               + kDigits200 Schubfach / 4-digit itoa into TLS DirectJsonBuf) -> std::string

read:  json_sv -> DirectJsonReader (straight-line memcmp or DirectJsonKeyHash switch
               + 1-shot SIMD/SWAR string scan + Eisel-Lemire/SWAR numbers directly into fields)
               -> cold yyjson fallback only for syntax/multi-error diagnostics or non-zero flags
```

### Real-world OSS consumer citations

| Project | Kind | Location | Concrete pain solved |
| :--- | :--- | :--- | :--- |
| `hudson-trading/slang-server` | Existing consumer | [`JsonRpcServer.h#L53-L132`](https://github.com/hudson-trading/slang-server/blob/1b413a4655877a55b3f8a450c23e4ba6c2bf4267/include/lsp/JsonRpcServer.h#L53-L132) | Every LSP request/response runs a 2-stage pipeline (`json::read<RpcRequest>` → `from_generic<P>`, `to_generic` → `json::write<RpcResponse>`, twice per keystroke for `DidChange`) with heavy untagged `rfl::Variant`s; sped up **6.04×** on RPC reads and **4.31×** on RPC writes. |
| `FANUC-CORPORATION/fanuc_driver` | Existing consumer | [`rmi.cpp#L290-L344`](https://github.com/FANUC-CORPORATION/fanuc_driver/blob/da5db3f611cdc9dffe687e056c4e79bea584bf5c/fanuc_libs/rmi/src/rmi.cpp#L290-L344) | Probes every incoming TCP JSON reply against `InstructionResponse` and queued response types until one matches; sped up **11.67×** under default semantics and **4.47×** (`35.0×` vs `main` `NoExtraFields`) with `rfl::NoExtraFields, rfl::FailFast`. |
| `games-on-whales/wolf` | Existing consumer | [`openapi.cpp#L41-L103`](https://github.com/games-on-whales/wolf/blob/ac2461f68feda41fdc7a7c8e812b9ab4b80520b7/src/moonlight-server/api/openapi.cpp#L41-L103), [`endpoints.cpp#L25-L163`](https://github.com/games-on-whales/wolf/blob/ac2461f68feda41fdc7a7c8e812b9ab4b80520b7/src/moonlight-server/api/endpoints.cpp#L25-L163) | Assembles OpenAPI specs via `to_schema<T>` → `json::read<JSONSchema>` → `json::write` and serves 17–25 field REST/config structs containing `TaggedUnion` runners; sped up **3.18×** on OpenAPI builds and **2.84×** on API writes. |
| `openmoq/moqx` | Existing consumer | [`Loader.cpp#L78-L79`](https://github.com/openmoq/moqx/blob/60bab7f13925acbaf578670223e660d71e891547/src/config/Loader.cpp#L78-L79), [`LoaderTest.cpp#L368-L392`](https://github.com/openmoq/moqx/blob/60bab7f13925acbaf578670223e660d71e891547/test/config/LoaderTest.cpp#L368-L392) | Parses 84 KiB JSON schemas (`50`-key `$defs`) into `rfl::Generic` and validates typed `ParsedConfig` with `DefaultIfMissing`; sped up **5.12×** on schema reads and **7.48×** on config reads. |
| `nvidia-holoscan/holoscan-sdk` | Existing consumer | [`reflect_backend.cpp#L16-L31`](https://github.com/nvidia-holoscan/holoscan-sdk/blob/358c772f2d2e88d117651a961d6f6bf9b650cf8d/src/config/reflect_backend.cpp#L16-L31) | Loads 79–82 key dynamic JSON execution plans into `rfl::Generic` and queries nested `rfl::Object` maps; sped up **11.89×** on writes, **3.71×** on reads, and **2.47×** on lookups. |

### Methodology

All runs use **Clang 23.1.6 (`-O3 -DNDEBUG`, portable SSE2 — no `-march=native` / no AVX2)**, 30 cyclic-interleaved rounds pinned to core 0, and single-threaded suite compilation (`--compile-jobs 1`) on Linux x86-64. Every receipt below was captured fresh on the exact pushed HEAD `4b62bf791b4a`:

- `V0_main`: `upstream/main` (`aaa991b54d21`, C++20)
- `V1_uq`: `upstream-queue` (`c73e8a580b55`, C++20) — pre-Layer-2 baseline; note that `perf/json-maxxing` stacks on Layer 2 [`#339`](https://github.com/clockblocker/reflect-cpp/pull/339)–[`#342`](https://github.com/clockblocker/reflect-cpp/pull/342) (`86a7b13c30d5`), so `V_json_max` vs `V1_uq` reflects the combined Layer 2 + Direct Engine speedup, and footprint deltas are shown against both `V0_main` and `V1_uq`.
- `V_json_max`: `perf/json-maxxing` (`4b62bf791b4a`, C++20)
- `Glaze_strict` / `Glaze_default`: `stephenberry/glaze` `v9.1.0-64-gbc55f19d` (`bc55f19d`, **C++23** header-only, no `yyjson` fallback; `Glaze_strict` sets `error_on_missing_keys=true`, `skip_null_members=true` to match `reflect-cpp` required-field/optional semantics)

### 1. 40-workload `reflect-cpp` strict golden-parity suite (`40/40` exact FNV-1a parity)

Zero regressions vs `V0_main` or `V1_uq` across all 40 workloads (minimum speedup: `canada_write` `1.12×` vs both `V0_main` and `V1_uq`).

#### Speedup geomeans (vs `V0_main` and vs `V1_uq`)

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` (vs `main`) | `V_json_max` (vs `uq`) |
| --- | ---: | ---: | ---: | ---: | ---: |
| **All** | 40 | **1.000×** | **1.180×** | **2.731×** | **2.315×** |
| **Reads** | 21 | **1.000×** | **1.125×** | **2.401×** | **2.134×** |
| **Writes** | 19 | **1.000×** | **1.244×** | **3.150×** | **2.533×** |
| **Real-Consumers** | 22 | **1.000×** | **1.345×** | **3.516×** | **2.614×** |
| **Official (+ synthetic)** | 14 | **1.000×** | **1.004×** | **2.053×** | **2.047×** |
| **Glaze-Published** | 4 | **1.000×** | **1.011×** | **1.849×** | **1.829×** |
| *Orig 29 (comparable w/ earlier runs)* | 29 | 1.000× | 1.155× | **2.676×** | **2.318×** |
| *New 7 (real-world consumer paths)* | 7 | 1.000× | 1.410× | **3.714×** | **2.636×** |
| `Consumer:holoscan` | 3 | 1.000× | 2.280× | **4.776×** | **2.093×** |
| `Consumer:moqx` | 3 | 1.000× | 1.360× | **4.684×** | **3.442×** |
| `Consumer:fanuc` | 3 | 1.000× | 1.152× | **3.815×** | **3.313×** |
| `Consumer:slang` | 8 | 1.000× | 1.307× | **3.595×** | **2.751×** |
| `Consumer:wolf` | 5 | 1.000× | 1.118× | **2.263×** | **2.023×** |

#### Build & binary footprint (`--compile-jobs 1`, 8 TUs)

| Variant | Commit | `libreflectcpp.a` (`.text`) | Total `.o` | `.so` (`.text`) | Total Compile |
| --- | --- | ---: | ---: | ---: | ---: |
| `V0_main` | `aaa991b54d21` | 1,498.2 KiB (698.2 KiB) | 13.80 MiB (14,133.0 KiB) | 8,479.9 KiB (5,040.1 KiB) | 84.25 s |
| `V1_uq` | `c73e8a580b55` | 782.3 KiB (425.2 KiB) | 12.47 MiB (12,769.7 KiB) | 7,375.7 KiB (4,096.2 KiB) | 75.55 s |
| `V_json_max` | `4b62bf791b4a` | 926.4 KiB (496.1 KiB) | 17.20 MiB (17,611.5 KiB) | 9,972.2 KiB (6,095.1 KiB) | 95.53 s |
| Δ vs `V0_main` | — | **-38.2%** (-28.9%) | +24.6% | +17.6% (+20.9%) | +13.4% |
| Δ vs `V1_uq` | — | +18.4% (+16.7%) | +37.9% | +35.2% (+48.8%) | +26.4% |

*Footprint note:* Dropping the 5.5k-LOC `TableVm` subsystem cut `libreflectcpp.a` by **−38.2%** vs `V0_main` (`926.4 KiB` vs `1,498.2 KiB`; `+18.4%` vs `V1_uq` `782.3 KiB`), while TUs with large schemas instantiate both `DirectJsonReader`/`DirectJsonWriter` and the cold `yyjson` `NamedTupleParser` fallback. Splitting `DirectJsonCodec.hpp` and canonicalizing processor tags brought the 21-workload In-Repo suite down to `15.22 s` / `1.45 MiB .o` (`−4.9%` compile / `+0.0%` `.o` vs `V0_main`; `−18.6%` compile / `−20.8%` `.o` vs `Glaze_strict`). Per-TU `.o` vs `V0_main`: `official` `+13.0%`, `glaze_pub` `+6.9%`, `holoscan` `-4.4%`, `wolf` `+5.9%`, `fanuc` `+11.0%`, `moqx` `+34.7%`, `slang` `+35.5%`. Per-TU `.o` vs `V1_uq`: `official` `+40.6%`, `glaze_pub` `+33.6%`, `holoscan` `+16.6%`, `wolf` `+26.0%`, `fanuc` `+44.7%`, `moqx` `+44.0%`, `slang` `+41.1%`.

#### Per-workload results (all 40 workloads, median of 30 rounds)

| Workload | Group | Dir | Bytes | `V0_main` us | `V0_main` MB/s | `V1_uq` us | `V1_uq` vs `main` | `V_json_max` us | `V_json_max` MB/s | `V_json_max` vs `main` | `V_json_max` vs `uq` | IQR% |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `citm_read` | official | read | 1,727,204 | 910.42 | 1897.2 | 892.00 | 1.02× | 594.71 | 2904.3 | **1.54×** | **1.50×** | 4.5% |
| `citm_write` | official | write | 479,887 | 457.59 | 1048.7 | 456.20 | 1.00× | 228.81 | 2097.3 | **2.00×** | **1.99×** | 1.1% |
| `canada_read` | official | read | 2,251,060 | 2775.63 | 811.0 | 2851.19 | 0.97× | 1568.02 | 1435.6 | **1.77×** | **1.82×** | 0.6% |
| `canada_write` | official | write | 2,090,326 | 2719.69 | 768.6 | 2727.05 | 1.00× | 2429.05 | 860.5 | **1.12×** | **1.12×** | 0.8% |
| `licenses_read` | official | read | 91,245 | 77.94 | 1170.7 | 78.26 | 0.99× | 60.41 | 1510.3 | **1.29×** | **1.30×** | 0.7% |
| `licenses_write` | official | write | 39,934 | 34.10 | 1171.2 | 34.33 | 0.99× | 12.51 | 3193.3 | **2.73×** | **2.75×** | 1.1% |
| `person_read` | official | read | 523 | 0.37 | 1417.9 | 0.36 | 1.03× | 0.21 | 2472.8 | **1.74×** | **1.69×** | 1.4% |
| `person_write` | official | write | 233 | 0.30 | 782.6 | 0.30 | 1.00× | 0.08 | 3017.5 | **3.85×** | **3.87×** | 0.9% |
| `record2_read` | official | read | 348,353 | 303.80 | 1146.7 | 296.19 | 1.03× | 184.15 | 1891.7 | **1.65×** | **1.61×** | 0.8% |
| `record2_write` | official | write | 348,353 | 511.76 | 680.7 | 503.03 | 1.02× | 229.99 | 1514.6 | **2.22×** | **2.19×** | 0.7% |
| `record16_read` | official | read | 2,288,353 | 2339.04 | 978.3 | 2255.64 | 1.04× | 1283.90 | 1782.3 | **1.82×** | **1.76×** | 0.7% |
| `record16_write`* | official | write | 2,288,353 | 7023.27 | 325.8 | 7060.95 | 0.99× | 1215.04 | 1883.3 | **5.77×** | **5.83×** | 1.6% |
| `telemetry_read` | synthetic | read | 1,850 | 2.24 | 827.6 | 2.29 | 0.98× | 1.44 | 1285.8 | **1.56×** | **1.59×** | 1.1% |
| `telemetry_write` | synthetic | write | 1,850 | 2.30 | 806.0 | 2.32 | 0.99× | 0.84 | 2211.1 | **2.75×** | **2.78×** | 0.8% |
| `slang_lsp_read` | slang | read | 55,210 | 80.74 | 683.8 | 81.82 | 0.99× | 48.05 | 1149.1 | **1.68×** | **1.70×** | 1.5% |
| `slang_lsp_write` | slang | write | 55,210 | 58.03 | 951.4 | 57.74 | 1.00× | 14.43 | 3826.2 | **4.02×** | **4.00×** | 0.8% |
| `slang_config_read` | slang | read | 1,754 | 10.16 | 172.6 | 8.52 | 1.19× | 2.80 | 625.5 | **3.62×** | **3.04×** | 0.6% |
| `slang_config_write` | slang | write | 1,495 | 3.32 | 449.9 | 1.55 | 2.15× | 0.58 | 2555.6 | **5.69×** | **2.65×** | 1.2% |
| `slang_wcp_read` | slang | read | 1,274 | 2.34 | 543.5 | 2.34 | 1.00× | 1.23 | 1034.5 | **1.91×** | **1.90×** | 0.9% |
| `slang_wcp_write` | slang | write | 1,274 | 1.81 | 702.6 | 1.77 | 1.02× | 0.45 | 2820.1 | **4.03×** | **3.93×** | 1.4% |
| `slang_lsp_rpc_read` | slang | read | 11,249 | 366.78 | 30.7 | 278.82 | 1.32× | 60.75 | 185.2 | **6.04×** | **4.58×** | 1.2% |
| `slang_lsp_rpc_write` | slang | write | 28,449 | 271.43 | 104.8 | 109.66 | 2.49× | 62.97 | 451.8 | **4.31×** | **1.75×** | 1.8% |
| `fanuc_rmi_read` | fanuc | read | 992 | 1.43 | 692.0 | 1.46 | 0.98× | 0.89 | 1120.2 | **1.62×** | **1.65×** | 1.3% |
| `fanuc_rmi_write` | fanuc | write | 992 | 1.50 | 662.6 | 1.50 | 1.00× | 0.51 | 1943.1 | **2.93×** | **2.94×** | 0.9% |
| `fanuc_rmi_probe_miss` | fanuc | read | 3,130 | 21.43 | 146.0 | 13.74 | 1.56× | 1.84 | 1704.8 | **11.67×** | **7.49×** | 0.5% |
| `wolf_config_read` | wolf | read | 15,046 | 18.44 | 816.1 | 18.66 | 0.99× | 8.94 | 1682.2 | **2.06×** | **2.09×** | 0.7% |
| `wolf_config_write` | wolf | write | 15,046 | 9.17 | 1640.6 | 9.45 | 0.97× | 4.14 | 3631.4 | **2.21×** | **2.28×** | 0.8% |
| `wolf_openapi_build` | wolf | write | 25,059 | 1089.20 | 23.0 | 603.65 | 1.81× | 344.24 | 72.8 | **3.18×** | **1.75×** | 1.3% |
| `wolf_api_read` | wolf | read | 17,677 | 27.33 | 646.9 | 27.36 | 1.00× | 18.98 | 931.4 | **1.44×** | **1.44×** | 0.9% |
| `wolf_api_write` | wolf | write | 17,677 | 14.77 | 1196.8 | 14.66 | 1.01× | 5.20 | 3398.5 | **2.84×** | **2.82×** | 0.8% |
| `moqx_config_read` | moqx | read | 942 | 11.83 | 79.6 | 8.17 | 1.45× | 1.58 | 595.0 | **7.48×** | **5.15×** | 0.5% |
| `moqx_config_write` | moqx | write | 942 | 1.34 | 705.5 | 1.35 | 0.99× | 0.50 | 1891.2 | **2.68×** | **2.71×** | 1.6% |
| `moqx_schema_generic_read` | moqx | read | 84,620 | 519.14 | 163.0 | 297.02 | 1.75× | 101.68 | 832.2 | **5.12×** | **2.92×** | 0.9% |
| `holoscan_generic_read` | holoscan | read | 90,144 | 799.62 | 112.7 | 519.80 | 1.54× | 215.60 | 418.1 | **3.71×** | **2.41×** | 1.1% |
| `holoscan_generic_write` | holoscan | write | 63,098 | 378.09 | 166.9 | 58.31 | 6.48× | 31.81 | 1983.4 | **11.89×** | **1.84×** | 1.7% |
| `holoscan_generic_lookup` | holoscan | read | 6,168 | 9.36 | 658.8 | 7.85 | 1.19× | 3.79 | 1625.6 | **2.47×** | **2.07×** | 1.2% |
| `glaze_obj_read` | glaze_pub | read | 671 | 1.20 | 557.0 | 1.21 | 0.99× | 0.64 | 1047.5 | **1.88×** | **1.89×** | 1.0% |
| `glaze_obj_write` | glaze_pub | write | 748 | 1.09 | 686.9 | 1.07 | 1.01× | 0.59 | 1274.4 | **1.86×** | **1.83×** | 1.6% |
| `glaze_abc_read` | glaze_pub | read | 101,297 | 149.51 | 677.5 | 145.43 | 1.03× | 114.05 | 888.2 | **1.31×** | **1.28×** | 1.1% |
| `glaze_abc_write` | glaze_pub | write | 101,297 | 121.46 | 834.0 | 120.37 | 1.01× | 47.47 | 2133.8 | **2.56×** | **2.54×** | 1.0% |

*\*`record16_write`: `V0_main` and `V1_uq` allocate a 2.29 MB `yyjson_mut_write_opts` output buffer + `std::string` copy per call, crossing glibc's 128 KiB `M_MMAP_THRESHOLD` and triggering repeated `mmap`/`munmap` page-faults (`~7.0 ms`); `V_json_max` formats directly into its retained TLS `DirectJsonBuf` scratch arena (`1.22 ms`, `5.78×` vs `main`).*

### 2. Speculative packet probing & `rfl::NoExtraFields` (`fanuc-libs`, 30-round receipt)

Measured via `bench_fanuc_probe_miss.py` (`results/fanuc_probe_miss_30r.json`, 30 cyclic rounds, core 0, 20 mismatched probes across 4 non-instruction FANUC RMI replies / 3,130 bytes):

```cpp
// Default rfl::json::read<T> ignores unknown keys (22.41 us -> 1.92 us, 11.69x):
auto r = rfl::json::read<InstructionResponse>(packet);

// Opt-in rfl::NoExtraFields + rfl::FailFast rejects the first unexpected key zero-DOM
// while still validating trailing JSON syntax (9.01 us -> 2.02 us, 4.47x vs main FailFast; 35.0x vs main NoExtraFields):
auto r = rfl::json::read<InstructionResponse, rfl::NoExtraFields, rfl::FailFast>(packet);
```

| Mode | `V0_main` | `V1_uq` | `V_json_max` (`4b62bf791b4a`) | Speedup vs `main` | `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: |
| Default `rfl::json::read<T>` (ignores unknown keys) | 22.41 us (139.7 MB/s) | 14.39 us (217.5 MB/s) | **1.92 us** (1,633.6 MB/s) | **11.69×** | — |
| `rfl::NoExtraFields, rfl::FailFast` (single-error + full syntax check) | 9.01 us (347.3 MB/s) | 5.75 us (544.8 MB/s) | **2.02 us** (1,551.0 MB/s) | **4.47×** (`35.0×` vs `NoExtraFields`) | 0.30 us (10,254.7 MB/s)* |
| `rfl::NoExtraFields` (multi-error parity without `FailFast`) | 70.71 us (44.3 MB/s) | 42.93 us (72.9 MB/s) | 47.31 us (66.2 MB/s) | **1.49×** | — |

*\*`Glaze_strict` returns immediately at the first unknown key (~byte 11) without validating the remainder of the JSON payload. `rfl::NoExtraFields` without `rfl::FailFast` must collect every unused-key and missing-field error in the object to match upstream `NamedTupleParser`, so multi-error mismatches intentionally fall back to `yyjson` + `NamedTupleParser`; adding `rfl::FailFast` stays zero-DOM while still validating trailing JSON grammar to preserve exact syntax-error parity.*

### 3. Cross-library comparison vs `stephenberry/glaze` (`v9.1.0-64-gbc55f19d`)

#### 30-workload cross-library main suite (Tier 1 + Tier 2 + `stephenberry/json_performance`)

`V_json_max` wins **27/30 workloads** vs `Glaze_strict` (**28/30** vs `Glaze_default`, **14/14 writes sweep**). The 3 workloads where `Glaze_strict` is faster are `fanuc_rmi_probe_miss` (`1.84 us` vs `0.30 us`, semantic difference above), `glaze_abc_read` (`115.02 us` vs `98.33 us`, `0.86×`), and `holoscan_generic_lookup` (`3.84 us` vs `3.79 us`, `0.99×`).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 30 | 1.000× | 1.158× | **2.486×** | 1.911× | 1.940× | **1.301× faster** |
| **All (excl. `fanuc_rmi_probe_miss`)** | 29 | 1.000× | 1.146× | **2.357×** | 1.686× | 1.712× | **1.398× faster** |
| **Reads** | 16 | 1.000× | 1.127× | **2.156×** | 1.976× | 2.013× | **1.092× faster** (`1.239×` excl. probe miss) |
| **Writes** | 14 | 1.000× | 1.194× | **2.926×** | 1.839× | 1.859× | **1.591× faster** (14/14 sweep) |
| **Real-Consumers** | 12 | 1.000× | 1.403× | **3.354×** | 3.023× | 3.064× | **1.110× faster** |
| **Official (+ synthetic)** | 14 | 1.000× | 1.021× | **2.092×** | 1.369× | 1.383× | **1.529× faster** |
| **Glaze-Published (`json_performance`)** | 4 | 1.000× | 1.007× | **1.852×** | 1.553× | 1.609× | **1.193× faster** |

*Build note (30w cross-lib):* Glaze compiles as header-only **C++23** covering only the 30 common workloads (`36.49 s`, `5.06 MiB` `.o`, `2,791.7 KiB` `.so`, `1,663.5 KiB` `.text`), whereas the `reflect-cpp` `.so` (`9,972.2 KiB`, `6,095.1 KiB` `.text`) compiles **C++20**, links `libreflectcpp.a` + `yyjson` fallback, and includes all 40 workloads (including the large `slang` LSP & `moqx_config` TUs). See the apples-to-apples 21-workload In-Repo suite below where both libraries compile the exact same 21 workloads.

#### 21-workload Glaze In-Repo Suite (`tests/json_performance/` + `benchmarks/generic_benchmark.cpp`)

`V_json_max` wins **18/21 workloads** vs both `Glaze_strict` and `Glaze_default` (**1.237× faster overall**, winning 4 of 5 groups including `strings`, `discord`, `generic`, and `big_mixed`). The 3 workloads where `Glaze_strict` is faster are numeric microbenchmarks: `glaze_num_u64_read` (`79.21 us` vs `70.48 us`, `0.89×`), `glaze_num_u64_write` (`49.05 us` vs `36.23 us`, `0.74×`), and `glaze_num_float_write` (`206.63 us` vs `125.33 us`, `0.61×`, where `reflect-cpp` widens `float` to `double` to preserve exact `V0_main` wire parity, still `1.04×` faster than `V0_main` `214.97 us`). Across all 21 workloads, `V_json_max` has **zero regressions vs `V0_main`** (minimum `1.04×` on `glaze_num_float_write`; vs `V1_uq`, `glaze_generic_small_lookup` is effectively tied at `0.05 us` vs `0.05 us`, `1.39×` vs `V0_main` and `1.07×` vs `Glaze_strict`).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 21 | 1.000× | 1.213× | **2.206×** | 1.783× | 1.805× | **1.237× faster** |
| **Reads** | 11 | 1.000× | 1.109× | **1.871×** | 1.629× | 1.649× | **1.149× faster** |
| **Writes** | 10 | 1.000× | 1.340× | **2.645×** | 1.970× | 1.993× | **1.342× faster** |
| `InRepo:strings` | 4 | 1.000× | 1.037× | **1.902×** | 1.578× | 1.577× | **1.206× faster** |
| `InRepo:discord` (56-field guild) | 2 | 1.000× | 1.003× | **2.076×** | 1.413× | 1.469× | **1.464× faster** (both read & write won) |
| `InRepo:generic` | 7 | 1.000× | 1.752× | **3.929×** | 2.529× | 2.560× | **1.554× faster** (7/7 sweep) |
| `InRepo:big_mixed` | 2 | 1.000× | 1.010× | **1.209×** | 1.107× | 1.130× | **1.090× faster** (both read & write won) |
| `InRepo:numbers` | 6 | 1.000× | 0.994× | 1.549× | **1.630×** | 1.644× | 0.951× (Note: `float` casts to `double` for exact `V0_main` wire parity, emitting +52% bytes) |

*Apples-to-apples 21w build footprint (`--compile-jobs 1`, 6 TUs):* `V_json_max` compiles in **`15.22 s`** (`-18.6%` vs `Glaze_strict` `18.70 s`; `-4.9%` vs `V0_main` `16.01 s`; `+15.7%` vs `V1_uq` `13.16 s`) with **`1.45 MiB`** `.o` (`-20.8%` vs Glaze `1.83 MiB`; `+0.0%` vs `V0_main`; `+23.3%` vs `V1_uq`) and **`1,288.7 KiB`** `.so` / **`994.6 KiB`** `.text` (`-17.0%` `.so` vs `V0_main` `1,552.9 KiB`; vs header-only C++23 `Glaze_strict` `1,037.4 KiB` `.so` / `609.0 KiB` `.text` which carries no `yyjson` fallback).

### 4. Held-out potential-adopter ("guinea-pig") suite (12 workloads, `12/12` exact golden parity)

Benchmarked on 4 held-out migration PoCs (`transmission`, `solidity`, `obs-websocket`, `osmium-tool`, 30 rounds, core 0, `--jobs 1`). Overall geomean: **`2.866×` vs `V0_main`** (`Reads: 2.616×`, `Writes: 3.140×`) and **`2.747×` vs `V1_uq`** (`Reads: 2.448×`, `Writes: 3.082×`), zero regressions (min `1.47×`). Build footprint: `36.50 s` (`+4.8%` vs `V0_main` `34.83 s`, `+25.6%` vs `V1_uq` `29.05 s`), `5.84 MiB` `.o` (`+28.3%` vs `V0_main`, `+38.8%` vs `V1_uq`), `3,814.8 KiB` `.so` / `2,573.3 KiB` `.text` (`+5.2%` `.text` vs `V0_main`, `+42.5%` vs `V1_uq`).

| Workload | Guinea Pig | Dir | Bytes | `V0_main` us | `V1_uq` vs `main` | `V_json_max` us (MB/s) | `V_json_max` vs `main` | `V_json_max` vs `uq` |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `transmission_torrent_get_read` | transmission | read | 195,959 | 234.23 | 1.00× | **131.40** (1,491.3) | **1.79×** | **1.78×** |
| `transmission_torrent_get_write` | transmission | write | 195,959 | 425.90* | 1.00× | **53.28** (3,678.0) | **8.00×*** | **7.98×** |
| `transmission_session_rpc_read` | transmission | read | 2,970 | 3.83 | 1.00× | **1.57** (1,895.0) | **2.45×** | **2.44×** |
| `transmission_session_rpc_write` | transmission | write | 2,970 | 2.51 | 1.02× | **0.80** (3,689.9) | **3.11×** | **3.04×** |
| `solidity_yul_ast_read` | solidity | read | 89,002 | 408.92 | 1.00× | **192.11** (463.3) | **2.12×** | **2.12×** |
| `solidity_yul_ast_write` | solidity | write | 89,002 | 105.12 | 1.00× | **37.59** (2,367.8) | **2.80×** | **2.81×** |
| `obs_ws_frames_read` | obs-websocket | read | 2,026 | 79.80 | 1.42× | **6.07** (333.6) | **13.11×** | **9.26×** |
| `obs_ws_frames_write` | obs-websocket | write | 2,026 | 3.21 | 1.07× | **0.89** (2,283.2) | **3.63×** | **3.37×** |
| `obs_ws_rpc_read` | obs-websocket | read | 2,560 | 3.16 | 1.03× | **2.04** (1,256.4) | **1.55×** | **1.50×** |
| `obs_ws_rpc_write` | obs-websocket | write | 2,560 | 2.05 | 1.02× | **0.79** (3,221.8) | **2.58×** | **2.54×** |
| `osmium_extract_read` | osmium-tool | read | 13,063 | 18.33 | 1.01× | **10.78** (1,212.2) | **1.70×** | **1.68×** |
| `osmium_extract_write` | osmium-tool | write | 13,063 | 17.22 | 1.00× | **11.74** (1,112.3) | **1.47×** | **1.46×** |

*\*`transmission_torrent_get_write`: `V0_main` allocates a 196 KiB output buffer per call, crossing glibc's default 128 KiB `M_MMAP_THRESHOLD` (`425.90 us` with `mmap`/`munmap`; `144.96 us` when glibc raises its threshold). `V_json_max` writes into its retained TLS `DirectJsonBuf` scratch arena (`53.28 us` — **8.00×** faster on cold `mmap` and **2.72×** faster even when `V0_main` avoids `mmap`).*

</details>

<details>
<summary><strong>For Agents</strong></summary>

### Branch & Commit Stack

- **Worktree:** `/root/refl-cpp-workbench/.work/reflect-cpp/wt-json-max`
- **Branch:** `perf/json-maxxing` (`4b62bf791b4a`, cleanly stacked on Layer 2 tip `origin/perf-queue/4-variant-lazy-probe-errors` `86a7b13c30d5` / [`clockblocker/reflect-cpp#342`](https://github.com/clockblocker/reflect-cpp/pull/342), which stacks on `origin/upstream-queue` `82ee76220940` and `upstream/main` `aaa991b54d21`).
- **Diffstat vs `86a7b13c30d5`:** 39 files changed, +14,288 / -279 lines (including 5 folded GTest suites: `tests/generic/test_from_generic_ptr_reader.cpp`, `tests/json/test_direct_json_codec.cpp`, `tests/json/test_direct_json_hardening.cpp`, `tests/json/test_direct_json_differential.cpp`, `tests/json/test_variant_lazy_probe.cpp`).
- **Wayfinder hardening map completed:** [`clockblocker/refl-cpp-workbench#70`](https://github.com/clockblocker/refl-cpp-workbench/issues/70) (all 7 tickets `#71`–`#77` resolved):
  - `#71` Decoupled `DirectJsonCodec` and dropped legacy 5.5k-LOC `TableVm` subsystem.
  - `#72` Hardened zero-DOM reader/writer/buffer against crashes, OOM/DoS vectors, leaks, and UB.
  - `#73` Fixed 6 compile regressions and semantic parity bugs vs `yyjson` / `NamedTupleParser`.
  - `#74` Fixed cross-platform SIMD (MSVC x64, ARM64/NEON, ARM32, big-endian, AVX2), `RFL_API` visibility, float locale, and C++26 portability.
  - `#75` Split monolithic `DirectJsonCodec.hpp` into `DirectJsonTraits.hpp`, `DirectJsonKeyHash.hpp`, `DirectJsonReader.hpp`, `DirectJsonWriter.hpp` and cut `.text`/compile bloat via `RFL_NOINLINE` and processor canonicalization.
  - `#76` Added `noexcept` to wrapper default constructors, compact scalar `kDigits200` Schubfach + `+2048 B` TLS offset (fixing Zen 3 4K-aliasing & float-write regressions), `write(obj, std::string&)` buffer reuse, and chunked `istream`/`ostream` I/O.
  - `#77` Folded PR [`#336`](https://github.com/clockblocker/reflect-cpp/pull/336) tests + added hardening & differential fuzz suites, closed `#336` as superseded, passed full local verification matrix, and regenerated all 5 30-round core-0 receipts & charts on exact HEAD `4b62bf791b4a`.
- **Companion PRs & receipt:**
  - Engine-agnostic Layer 2 stack: [`clockblocker/reflect-cpp#339`](https://github.com/clockblocker/reflect-cpp/pull/339) (`Error`) → [`clockblocker/reflect-cpp#340`](https://github.com/clockblocker/reflect-cpp/pull/340) (`Object`) → [`clockblocker/reflect-cpp#341`](https://github.com/clockblocker/reflect-cpp/pull/341) (`PtrReader`/`FastWriter`) → [`clockblocker/reflect-cpp#342`](https://github.com/clockblocker/reflect-cpp/pull/342) (`VariantProbeGuard`)
  - Benchmark harnesses, 5 JSON receipts & chart script PR: [`clockblocker/refl-cpp-workbench#69`](https://github.com/clockblocker/refl-cpp-workbench/pull/69) (charts committed at `d781502bae68`)
  - Measurement issue: [`clockblocker/refl-cpp-workbench#68`](https://github.com/clockblocker/refl-cpp-workbench/issues/68)
  - Superseded stacked test PR: [`clockblocker/reflect-cpp#336`](https://github.com/clockblocker/reflect-cpp/pull/336) (folded & closed)

### Verification Receipt (exact HEAD `4b62bf791b4a`)

> Note: GitHub Actions is disabled at the repository level on `clockblocker/reflect-cpp` (`actions/permissions: enabled=false`), so `checks:none` on the fork PR; all Linux/sanitizer/header/visibility/AVX2/C++23/no-JSON checks were verified locally on `4b62bf791b4a`:

| Check | Result | Notes |
| --- | --- | --- |
| Clang 23.1.6 static C++20 (`-DREFLECTCPP_STRICT_WARNINGS=ON`) | **651/651 PASS** | 0 warnings (incl. all 32 new unit, hardening & differential tests) |
| Clang 23.1.6 shared (`-DBUILD_SHARED_LIBS=ON -fvisibility=hidden`, strict) | **651/651 PASS** | 0 warnings; verifies `RFL_API` exports & zero direct `yyjson_*` test linkage |
| Clang 23.1.6 `-mavx2` (`-DREFLECTCPP_STRICT_WARNINGS=ON`) | **651/651 PASS** | Exercises AVX2 SIMD string scanning & escaping paths |
| GCC 13.4.0 static C++20 (`-DREFLECTCPP_STRICT_WARNINGS=ON`) | **651/651 PASS** | Plus strict `-O3 -Wall -Werror` (without `-Wno-maybe-uninitialized`) PASS on `reflectcpp_json.cpp` + all 5 new test files |
| GCC 13.4.0 static C++23 (`-DCMAKE_CXX_STANDARD=23`) | **658/658 PASS** | Plus strict `-O3 -Wall -Werror` (without `-Wno-maybe-uninitialized`) PASS on `reflectcpp_json.cpp` + all 5 new test files |
| Clang 23.1.6 C++23 (`libreflectcpp.a` + all 5 new test suites) | **32/32 PASS** | (`tests/generic/test_box.cpp` hits a pre-existing `upstream/main` unconstrained `Box::Box()` C++23 issue under Clang 23) |
| Clang 23.1.6 `-DREFLECTCPP_JSON=OFF` | **PASS** | `libreflectcpp.a` builds cleanly & links/passes `test_from_generic_ptr_reader` (`3/3`) |
| Standalone headers (20 public + split internal JSON headers) | **20/20 PASS** | Both Clang 23 (`-Wall -Wextra -Werror -Wsign-conversion -Wextra-semi`) & GCC 13.4 (`-Wall -Wextra -Werror -Wextra-semi`) |
| `ASan + UBSan + LSan` (all 5 new test suites, `-fno-sanitize-recover=all`) | **32/32 PASS** | `detect_leaks=1:strict_string_checks=1`, 0 errors, 0 UB, 0 leaks (incl. 400 struct + 400 `Generic` + 2,500 float + 500 malformed fuzz cases) |
| `TSan` (`test_direct_json_codec` + `test_direct_json_hardening`) | **20/20 PASS** | Concurrent `rfl::Object` CAS index, lazy `rfl::Error` CAS, multi-threaded `DirectJsonBuf` spills & cross-thread migration, 0 data races |
| `.github/workflows/code-checks.yaml` relative-includes check | **0 errors** | All `#include "..."` directives under `include/` verified relative |
| 40w + 12w golden FNV-1a parity (`main_40w_30r.json`, `guinea_pigs_12w_30r.json`) | **40/40 + 12/12 PASS** | Exact byte-for-byte parity vs `V0_main` (`aaa991b54d21`) |

### Committed Benchmark Receipts & Reproduction Commands

Committed in [`clockblocker/refl-cpp-workbench#69`](https://github.com/clockblocker/refl-cpp-workbench/pull/69) under `benchmarks/json-maxxing/results/`:
- `main_40w_30r.json` (40w strict golden-parity)
- `glaze_main30_30r.json` (30w cross-lib vs Glaze)
- `glaze_inrepo21_30r.json` (21w Glaze In-Repo)
- `guinea_pigs_12w_30r.json` (12w held-out potential adopters)
- `fanuc_probe_miss_30r.json` (30r dedicated `rfl::NoExtraFields` / `rfl::FailFast` packet-probing receipt)

```bash
# Regenerate both PNG charts directly from the committed JSON receipts
python3 benchmarks/json-maxxing/plot_pr_charts.py

# Suite A: 40-workload reflect-cpp strict golden-parity
python3 /root/refl-cpp-workbench/benchmarks/json-maxxing/run_bench.py   --build-dir /root/refl-cpp-workbench/.work/json-maxxing-build --rebuild   --variants     V0_main=/root/refl-cpp-workbench/.work/reflect-cpp/wt-A     V1_uq=/root/refl-cpp-workbench/.work/reflect-cpp/wt-B     V_json_max=/root/refl-cpp-workbench/.work/reflect-cpp/wt-json-max   --rounds 30 --core 0 --compile-jobs 1 --lib-jobs 4

# Suite B: 30-workload cross-lib vs Glaze
python3 /root/refl-cpp-workbench/benchmarks/json-maxxing/run_bench.py   --build-dir /root/refl-cpp-workbench/.work/json-maxxing-glaze-build --rebuild --cross-lib   --variants     V0_main=/root/refl-cpp-workbench/.work/reflect-cpp/wt-A     V1_uq=/root/refl-cpp-workbench/.work/reflect-cpp/wt-B     V_json_max=/root/refl-cpp-workbench/.work/reflect-cpp/wt-json-max     Glaze_strict=glaze:/root/refl-cpp-workbench/.work/repos/glaze     Glaze_default=glaze-default:/root/refl-cpp-workbench/.work/repos/glaze   --rounds 30 --core 0 --compile-jobs 1 --lib-jobs 4

# Suite C: 21-workload Glaze In-Repo Suite
python3 /root/refl-cpp-workbench/benchmarks/json-maxxing/run_glaze_inrepo.py   --build-dir /root/refl-cpp-workbench/.work/json-maxxing-glaze-build   --variants     V0_main=/root/refl-cpp-workbench/.work/reflect-cpp/wt-A     V1_uq=/root/refl-cpp-workbench/.work/reflect-cpp/wt-B     V_json_max=/root/refl-cpp-workbench/.work/reflect-cpp/wt-json-max     Glaze_strict=glaze:/root/refl-cpp-workbench/.work/repos/glaze     Glaze_default=glaze-default:/root/refl-cpp-workbench/.work/repos/glaze   --rounds 30 --core 0 --compile-jobs 1 --lib-jobs 4

# Suite D: 12-workload held-out potential adopters
python3 /root/refl-cpp-workbench/benchmarks/json-guinea-pigs/run_bench.py   --build-dir /root/refl-cpp-workbench/.work/json-guinea-pigs-build --rebuild-libs   --variants     V0_main=/root/refl-cpp-workbench/.work/reflect-cpp/wt-A     V1_uq=/root/refl-cpp-workbench/.work/reflect-cpp/wt-B     V_json_max=/root/refl-cpp-workbench/.work/reflect-cpp/wt-json-max   --rounds 30 --core 0 --jobs 1   --out benchmarks/json-maxxing/results/guinea_pigs_12w_30r.json

# Suite E: 30-round FANUC RMI packet-probing receipt (default vs NoExtraFields vs FailFast vs Glaze)
python3 benchmarks/json-maxxing/bench_fanuc_probe_miss.py   --v0 /root/refl-cpp-workbench/.work/reflect-cpp/wt-A   --v1 /root/refl-cpp-workbench/.work/reflect-cpp/wt-B   --vjm /root/refl-cpp-workbench/.work/reflect-cpp/wt-json-max   --glaze /root/refl-cpp-workbench/.work/repos/glaze   --lib-dir /root/refl-cpp-workbench/.work/json-maxxing-build   --build-dir /root/refl-cpp-workbench/.work/json-maxxing-probe-build   --rounds 30 --core 0   --out benchmarks/json-maxxing/results/fanuc_probe_miss_30r.json
```

</details>
