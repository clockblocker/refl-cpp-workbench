> *AI-authored below this line.*

## An alternative engine for `yyjson`

Replaces the hot path of `rfl::json::read`, `rfl::json::write`, and `rfl::Generic` with a single-pass compile-time-specialized zero-DOM engine (`DirectJsonReader`, `DirectJsonWriter`, `DirectJsonPrimitives`, `DirectJsonBuf`, `DirectGeneric`) that falls back automatically to `yyjson` for non-default flags, syntax/multi-error diagnostics, and exotic shapes while preserving exact byte-for-byte wire parity (`40/40` + `12/12` golden FNV-1a hashes).

![Overall performance vs main and Glaze](https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/be1ed2b8a62af5927f9bcc1eaea91208e8fd8c31/benchmarks/json-maxxing/charts/overall_perf.png)

![Consumer workflow performance](https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/be1ed2b8a62af5927f9bcc1eaea91208e8fd8c31/benchmarks/json-maxxing/charts/consumer_workflows.png)

> **Note:** This engine sits on top of [`upstream-queue` (`#209`)](https://github.com/clockblocker/reflect-cpp/pull/209) and 4 stacked engine-agnostic perf PRs: [`#339`](https://github.com/clockblocker/reflect-cpp/pull/339) (lazy zero-alloc `rfl::Error`) → [`#340`](https://github.com/clockblocker/reflect-cpp/pull/340) (flat lazy `rfl::Object` hash index) → [`#341`](https://github.com/clockblocker/reflect-cpp/pull/341) (`generic::PtrReader` + `FastWriter`) → [`#342`](https://github.com/clockblocker/reflect-cpp/pull/342) (`VariantProbeGuard`, base `86a7b13c30d5`), keeping this PR to **41 files / `+15,947 / -311`** (including 6 folded unit, hardening, differential fuzz, and Round 2 regression test suites; stacked test PR [`clockblocker/reflect-cpp#336`](https://github.com/clockblocker/reflect-cpp/pull/336) was folded directly in and closed as superseded).

- **Benchmarks, JSON receipts & chart script (`plot_pr_charts.py`):** [`clockblocker/refl-cpp-workbench#69`](https://github.com/clockblocker/refl-cpp-workbench/pull/69)
- **30-round measurement receipt:** [`clockblocker/refl-cpp-workbench#68`](https://github.com/clockblocker/refl-cpp-workbench/issues/68)
- **Speculative packet probing (`rfl::NoExtraFields` + `rfl::FailFast`):** default `rfl::json::read` ignores unknown keys (`22.36 us → 1.84 us`, **12.14×** vs `main`); plain `rfl::NoExtraFields` validates full syntax and collects all unexpected/missing-field errors zero-DOM (`70.50 us → 13.55 us`, **5.20×** vs `main` / **3.11×** vs `V1_uq`); adding `rfl::FailFast` aborts immediately on the first unexpected key without scanning the remaining payload (`9.00 us → 0.81 us`, **11.09×** vs `main` `FailFast` and **86.8×** vs `main` `NoExtraFields`; documented in `docs/content/processors.md`).

<details open>
<summary><strong>Q&amp;A: Is <code>yyjson</code> still needed? Why is this faster than <code>yyjson</code>?</strong></summary>

### Is `yyjson` still needed?

**Not really** — it is kept here for public API compatibility and cold fallbacks, but it could be removed.

- **Public API (breaking change to drop):** `yyjson_read_flag` / `yyjson_write_flag` (`rfl::json::pretty`), `yyjson_val*` (`Reader::InputVarType`, `from_json_obj`, custom `Parser` specializations), and `Writer::doc()`.
- **Cold fallbacks:** non-zero flags (`pretty`, comments, trailing commas), syntax and complex-schema diagnostics, `to_schema`, and non-direct shapes (`> 128` fields, `NoFieldNames`, `AddTagsToVariants`, `AddNamespacedTagsToVariants`, `AllowRawPtrs`, `rfl::NamedTuple`, and embedded custom-`Parser` fields).
- **Future removal:** `DirectJsonPrimitives` already replaces `yyjson`'s hot-path algorithms (AVX2/SSE2/NEON/SWAR string scan/escape, strict UTF-8/surrogates, Eisel-Lemire float parse, exact-parity Schubfach float format); dropping `yyjson` in a future major release only needs a pretty-printer, direct `to_schema`, native syntax/multi-error diagnostics, and replacing the `yyjson_*` API types.

### `yyjson` is already fast — why is this 2×–13× faster?

Same algorithmic floor (SIMD/SWAR string scan/escape, Eisel-Lemire, compact scalar `kDigits200` Schubfach, 4-digit `itoa`), minus everything a generic C DOM is forced to do:

- **One pass, zero DOM:** `yyjson` allocates a full DOM (`yyjson_doc` / 24 B `yyjson_mut_val` nodes), copies keys and strings into its pool, then walks everything a second time. `DirectJsonReader` reads directly from `std::string_view` into C++ fields, and `DirectJsonWriter` formats once into a re-entrancy-safe stack/TLS scratch buffer (`DirectJsonBuf` with `+2048 B` offset to avoid 4K-aliasing on `memcpy` and zero C++20 `std::string` zero-fill), assigning into the caller's `std::string&` in `rfl::json::write(obj, buf)` so output capacity is reused without repeated reallocations while keeping `write(s, s)` aliasing safe.
- **Compile-time schema knowledge:**
  - *Writes:* `consteval`-baked `,"key":` `memcpy` + upfront headroom checks per flat struct/array.
  - *Reads:* declaration-order `memcmp` fast path (falling back to a `consteval` word-hash `switch` in `DirectJsonKeyHash` when out of order), type-directed scalar parsing, 1-cycle leading-byte token masks to prune untagged `Variant` alternatives, grammar-only skipping of unknown fields, and immediate zero-DOM unknown-key rejection under `rfl::NoExtraFields, rfl::FailFast`.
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
               + kDigits200 Schubfach / 4-digit itoa into stack/TLS DirectJsonBuf)
               -> std::string (or assign into caller std::string& reusing capacity)

read:  json_sv -> DirectJsonReader (straight-line memcmp or DirectJsonKeyHash switch
               + 1-shot SIMD/SWAR string scan + Eisel-Lemire/SWAR numbers directly into fields)
               -> cold yyjson fallback only for syntax/complex-schema diagnostics or non-zero flags
```

### Real-world OSS consumer citations

| Project | Kind | Location | Concrete pain solved |
| :--- | :--- | :--- | :--- |
| `hudson-trading/slang-server` | Existing consumer | [`JsonRpcServer.h#L53-L132`](https://github.com/hudson-trading/slang-server/blob/1b413a4655877a55b3f8a450c23e4ba6c2bf4267/include/lsp/JsonRpcServer.h#L53-L132) | Every LSP request/response runs a 2-stage pipeline (`json::read<RpcRequest>` → `from_generic<P>`, `to_generic` → `json::write<RpcResponse>`, twice per keystroke for `DidChange`) with heavy untagged `rfl::Variant`s; sped up **6.12×** on RPC reads and **4.35×** on RPC writes. |
| `FANUC-CORPORATION/fanuc_driver` | Existing consumer | [`rmi.cpp#L290-L344`](https://github.com/FANUC-CORPORATION/fanuc_driver/blob/da5db3f611cdc9dffe687e056c4e79bea584bf5c/fanuc_libs/rmi/src/rmi.cpp#L290-L344) | Probes every incoming TCP JSON reply against `InstructionResponse` and queued response types until one matches; sped up **12.43×** (`12.14×` in dedicated probe harness) under default semantics, **5.20×** under `rfl::NoExtraFields`, and **11.09×** (`86.8×` vs `main` `NoExtraFields`) with `rfl::NoExtraFields, rfl::FailFast`. |
| `games-on-whales/wolf` | Existing consumer | [`openapi.cpp#L41-L103`](https://github.com/games-on-whales/wolf/blob/ac2461f68feda41fdc7a7c8e812b9ab4b80520b7/src/moonlight-server/api/openapi.cpp#L41-L103), [`endpoints.cpp#L25-L163`](https://github.com/games-on-whales/wolf/blob/ac2461f68feda41fdc7a7c8e812b9ab4b80520b7/src/moonlight-server/api/endpoints.cpp#L25-L163) | Assembles OpenAPI specs via `to_schema<T>` → `json::read<JSONSchema>` → `json::write` and serves 17–25 field REST/config structs containing `TaggedUnion` runners; sped up **3.20×** on OpenAPI builds and **2.84×** on API writes. |
| `openmoq/moqx` | Existing consumer | [`Loader.cpp#L78-L79`](https://github.com/openmoq/moqx/blob/60bab7f13925acbaf578670223e660d71e891547/src/config/Loader.cpp#L78-L79), [`LoaderTest.cpp#L368-L392`](https://github.com/openmoq/moqx/blob/60bab7f13925acbaf578670223e660d71e891547/test/config/LoaderTest.cpp#L368-L392) | Parses 84 KiB JSON schemas (`50`-key `$defs`) into `rfl::Generic` and validates typed `ParsedConfig` with `rfl::NoExtraFields`; sped up **5.41×** on schema reads and **7.25×** on config reads. |
| `nvidia-holoscan/holoscan-sdk` | Existing consumer | [`reflect_backend.cpp#L16-L31`](https://github.com/nvidia-holoscan/holoscan-sdk/blob/358c772f2d2e88d117651a961d6f6bf9b650cf8d/src/config/reflect_backend.cpp#L16-L31) | Loads 79–82 key dynamic JSON execution plans into `rfl::Generic` and queries nested `rfl::Object` maps via zero-copy `find_ptr`; sped up **12.12×** on writes, **3.79×** on reads, and **3.55×** on lookups. |

### Methodology

All runs use **Clang 23.1.6 (`-O3 -DNDEBUG`, portable SSE2 — no `-march=native` / no AVX2)**, 30 cyclic-interleaved rounds pinned to core 0, and single-threaded suite compilation (`--compile-jobs 1` / `--jobs 1`) on Linux x86-64. Every receipt below was captured fresh on the exact pushed HEAD `82e2a7cb9b1a`:

- `V0_main`: `upstream/main` (`aaa991b54d21`, C++20)
- `V1_uq`: `upstream-queue` (`c73e8a580b55`, C++20) — pre-Layer-2 baseline; note that `perf/json-maxxing` stacks on Layer 2 [`#339`](https://github.com/clockblocker/reflect-cpp/pull/339)–[`#342`](https://github.com/clockblocker/reflect-cpp/pull/342) (`86a7b13c30d5`), so `V_json_max` vs `V1_uq` reflects the combined Layer 2 + Direct Engine speedup, and footprint deltas are shown against both `V0_main` and `V1_uq`.
- `V_json_max`: `perf/json-maxxing` (`82e2a7cb9b1a`, C++20)
- `Glaze_strict` / `Glaze_default`: `stephenberry/glaze` `v9.1.0-64-gbc55f19d` (`bc55f19d`, **C++23** header-only, no `yyjson` fallback; `Glaze_strict` sets `error_on_missing_keys=true`, `skip_null_members=true` to match `reflect-cpp` required-field/optional semantics). Both **1-arg** (`rfl::json::write(obj)` vs `glz::write<Opts>(obj)`) and **2-arg reused-buffer** (`rfl::json::write(obj, buf)` vs `glz::write<Opts>(obj, buf)`) modes are reported below to eliminate Glaze's 1-arg `return {buffer};` extra copy distortion (`glaze/core/write.hpp:126`), and `holoscan_generic_lookup` uses zero-copy `obj.find_ptr(k)` to match Glaze's `obj.find(k)` (falling back to `obj.get(k)` on `V0_main`/`V1_uq` where `find_ptr` does not exist).

### 1. 40-workload `reflect-cpp` strict golden-parity suite (`40/40` exact FNV-1a parity)

Zero regressions vs `V0_main` or `V1_uq` across all 40 workloads (minimum speedup: `canada_write` `1.13×` vs `V0_main`, `1.12×` vs `V1_uq`; maximum IQR across all 40 workloads: `2.16%`).

#### Speedup geomeans (vs `V0_main` and vs `V1_uq`)

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` (vs `main`) | `V_json_max` (vs `uq`) |
| --- | ---: | ---: | ---: | ---: | ---: |
| **All** | 40 | **1.000×** | **1.178×** | **2.798×** | **2.376×** |
| **Reads** | 21 | **1.000×** | **1.129×** | **2.428×** | **2.151×** |
| **Writes** | 19 | **1.000×** | **1.235×** | **3.272×** | **2.651×** |
| **Real-Consumers** | 22 | **1.000×** | **1.350×** | **3.583×** | **2.658×** |
| **Official (+ synthetic)** | 14 | **1.000×** | **0.999×** | **2.077×** | **2.080×** |
| **Glaze-Published** | 4 | **1.000×** | **0.996×** | **2.036×** | **2.044×** |
| *Orig 29 (comparable w/ earlier runs)* | 29 | 1.000× | 1.158× | **2.688×** | **2.325×** |
| *New 7 (real-world consumer paths)* | 7 | 1.000× | 1.398× | **3.959×** | **2.834×** |
| `Consumer:holoscan` | 3 | 1.000× | 2.262× | **5.461×** | **2.416×** |
| `Consumer:moqx` | 3 | 1.000× | 1.368× | **4.700×** | **3.438×** |
| `Consumer:fanuc` | 3 | 1.000× | 1.155× | **3.807×** | **3.301×** |
| `Consumer:slang` | 8 | 1.000× | 1.311× | **3.617×** | **2.762×** |
| `Consumer:wolf` | 5 | 1.000× | 1.130× | **2.247×** | **1.990×** |

#### Build & binary footprint (`--compile-jobs 1`, 8 TUs)

| Variant | Commit | `libreflectcpp.a` (`.text`) | Total `.o` | `.so` (`.text`) | Total Compile |
| --- | --- | ---: | ---: | ---: | ---: |
| `V0_main` | `aaa991b54d21` | 1,498.2 KiB (698.2 KiB) | 13.81 MiB (14,136.5 KiB) | 8,480.1 KiB (5,041.9 KiB) | 84.13 s |
| `V1_uq` | `c73e8a580b55` | 782.3 KiB (425.2 KiB) | 12.47 MiB (12,773.1 KiB) | 7,376.0 KiB (4,097.9 KiB) | 74.39 s |
| `V_json_max` | `82e2a7cb9b1a` | 932.8 KiB (499.4 KiB) | 16.96 MiB (17,368.5 KiB) | 9,855.2 KiB (5,970.2 KiB) | 95.41 s |
| Δ vs `V0_main` | — | **-37.7%** (-28.5%) | +22.9% | +16.2% (+18.4%) | +13.4% |
| Δ vs `V1_uq` | — | +19.2% (+17.5%) | +36.0% | +33.6% (+45.7%) | +28.2% |

*Footprint note:* Dropping the 5.5k-LOC `TableVm` subsystem cut `libreflectcpp.a` by **−37.7%** vs `V0_main` (`932.8 KiB` vs `1,498.2 KiB`; `+19.2%` vs `V1_uq` `782.3 KiB`), and Round 2 EH-pad / out-of-line cold-helper trimming cut `V_json_max.so` `.text` by a further **−124.9 KiB** (`5,970.2 KiB` vs `6,095.1 KiB` on `4b62bf791b4a`). On the apples-to-apples 21-workload In-Repo suite, `V_json_max` compiles in `15.57 s` / `1.44 MiB .o` (`-2.8%` compile / `-0.4%` `.o` vs `V0_main`; `-14.0%` compile / `-8.5%` `.o` vs `Glaze_strict`). Per-TU `.o` vs `V0_main`: `official` `+10.6%`, `glaze_pub` `+6.0%`, `holoscan` `-3.5%`, `wolf` `+4.1%`, `fanuc` `+8.2%`, `moqx` `+33.8%`, `slang` `+33.4%`. Per-TU `.o` vs `V1_uq`: `official` `+37.5%`, `glaze_pub` `+32.5%`, `holoscan` `+17.7%`, `wolf` `+24.0%`, `fanuc` `+41.0%`, `moqx` `+43.0%`, `slang` `+38.9%`.

#### Per-workload results (all 40 workloads, median of 30 rounds)

| Workload | Group | Dir | Bytes | `V0_main` us | `V0_main` MB/s | `V1_uq` us | `V1_uq` vs `main` | `V_json_max` us | `V_json_max` MB/s | `V_json_max` vs `main` | `V_json_max` vs `uq` | IQR% |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `citm_read` | official | read | 1,727,204 | 897.78 | 1923.9 | 865.34 | 1.04× | 644.76 | 2678.8 | **1.39×** | **1.34×** | 1.4% |
| `citm_write` | official | write | 479,887 | 456.47 | 1051.3 | 457.32 | 1.00× | 120.91 | 3968.8 | **3.78×** | **3.79×** | 1.0% |
| `canada_read` | official | read | 2,251,060 | 2747.25 | 819.4 | 2605.12 | 1.05× | 1568.64 | 1435.0 | **1.75×** | **1.66×** | 0.3% |
| `canada_write` | official | write | 2,090,326 | 2766.92 | 755.5 | 2723.25 | 1.02× | 2440.07 | 856.7 | **1.13×** | **1.12×** | 0.4% |
| `licenses_read` | official | read | 91,245 | 79.40 | 1149.2 | 76.00 | 1.05× | 61.90 | 1474.1 | **1.28×** | **1.23×** | 0.5% |
| `licenses_write` | official | write | 39,934 | 33.83 | 1180.4 | 33.90 | 1.00× | 12.59 | 3172.1 | **2.69×** | **2.69×** | 0.6% |
| `person_read` | official | read | 523 | 0.37 | 1419.5 | 0.35 | 1.06× | 0.23 | 2287.4 | **1.61×** | **1.52×** | 1.6% |
| `person_write` | official | write | 233 | 0.29 | 797.4 | 0.30 | 0.98× | 0.08 | 3008.2 | **3.77×** | **3.86×** | 0.4% |
| `record2_read` | official | read | 348,353 | 297.98 | 1169.0 | 304.14 | 0.98× | 221.68 | 1571.5 | **1.34×** | **1.37×** | 0.3% |
| `record2_write` | official | write | 348,353 | 506.79 | 687.4 | 514.93 | 0.99× | 233.35 | 1492.8 | **2.17×** | **2.20×** | 0.4% |
| `record16_read` | official | read | 2,288,353 | 2355.11 | 971.7 | 2693.98 | 0.88× | 1335.81 | 1713.1 | **1.77×** | **2.02×** | 0.6% |
| `record16_write`* | official | write | 2,288,353 | 6996.77 | 327.1 | 7071.45 | 0.99× | 1265.03 | 1808.9 | **5.51×** | **5.59×** | 1.0% |
| `telemetry_read` | synthetic | read | 1,850 | 2.27 | 815.5 | 2.29 | 0.99× | 1.39 | 1330.7 | **1.63×** | **1.64×** | 0.8% |
| `telemetry_write` | synthetic | write | 1,850 | 2.28 | 810.5 | 2.30 | 0.99× | 0.83 | 2227.8 | **2.75×** | **2.77×** | 0.5% |
| `slang_lsp_read` | slang | read | 55,210 | 81.95 | 673.7 | 80.90 | 1.01× | 45.36 | 1217.2 | **1.81×** | **1.78×** | 0.7% |
| `slang_lsp_write` | slang | write | 55,210 | 57.54 | 959.5 | 58.49 | 0.98× | 14.28 | 3867.4 | **4.03×** | **4.09×** | 0.6% |
| `slang_config_read` | slang | read | 1,754 | 10.23 | 171.5 | 8.36 | 1.23× | 2.83 | 619.9 | **3.62×** | **2.95×** | 0.5% |
| `slang_config_write` | slang | write | 1,495 | 3.35 | 446.5 | 1.55 | 2.16× | 0.59 | 2547.9 | **5.70×** | **2.65×** | 0.6% |
| `slang_wcp_read` | slang | read | 1,274 | 2.31 | 552.4 | 2.28 | 1.01× | 1.21 | 1056.0 | **1.91×** | **1.89×** | 0.6% |
| `slang_wcp_write` | slang | write | 1,274 | 1.75 | 727.4 | 1.77 | 0.99× | 0.46 | 2791.5 | **3.84×** | **3.89×** | 1.4% |
| `slang_lsp_rpc_read` | slang | read | 11,249 | 370.76 | 30.3 | 277.08 | 1.33× | 60.68 | 185.4 | **6.12×** | **4.59×** | 1.4% |
| `slang_lsp_rpc_write` | slang | write | 28,449 | 276.54 | 102.9 | 111.89 | 2.47× | 63.57 | 447.5 | **4.35×** | **1.76×** | 1.2% |
| `fanuc_rmi_read` | fanuc | read | 992 | 1.41 | 705.2 | 1.38 | 1.02× | 0.93 | 1068.8 | **1.51×** | **1.49×** | 0.9% |
| `fanuc_rmi_write` | fanuc | write | 992 | 1.45 | 686.4 | 1.50 | 0.97× | 0.49 | 2017.3 | **2.94×** | **3.04×** | 0.8% |
| `fanuc_rmi_probe_miss` | fanuc | read | 3,130 | 22.11 | 141.6 | 14.11 | 1.57× | 1.78 | 1760.3 | **12.43×** | **7.93×** | 0.7% |
| `wolf_config_read` | wolf | read | 15,046 | 19.19 | 784.0 | 18.68 | 1.03× | 9.50 | 1584.6 | **2.02×** | **1.97×** | 1.1% |
| `wolf_config_write` | wolf | write | 15,046 | 9.19 | 1637.0 | 9.22 | 1.00× | 4.21 | 3576.0 | **2.19×** | **2.19×** | 0.7% |
| `wolf_openapi_build` | wolf | write | 25,059 | 1101.73 | 22.8 | 608.17 | 1.81× | 344.39 | 72.8 | **3.20×** | **1.76×** | 1.2% |
| `wolf_api_read` | wolf | read | 17,677 | 27.64 | 639.5 | 27.49 | 1.01× | 19.37 | 912.8 | **1.43×** | **1.42×** | 0.8% |
| `wolf_api_write` | wolf | write | 17,677 | 14.77 | 1196.5 | 14.98 | 0.99× | 5.19 | 3403.3 | **2.84×** | **2.88×** | 0.8% |
| `moqx_config_read` | moqx | read | 942 | 11.88 | 79.3 | 8.18 | 1.45× | 1.64 | 575.4 | **7.25×** | **4.99×** | 0.6% |
| `moqx_config_write` | moqx | write | 942 | 1.31 | 717.0 | 1.33 | 0.98× | 0.50 | 1898.4 | **2.65×** | **2.69×** | 1.3% |
| `moqx_schema_generic_read` | moqx | read | 84,620 | 525.02 | 161.2 | 293.30 | 1.79× | 97.02 | 872.2 | **5.41×** | **3.03×** | 1.1% |
| `holoscan_generic_read` | holoscan | read | 90,144 | 808.53 | 111.5 | 517.97 | 1.56× | 213.61 | 422.0 | **3.79×** | **2.43×** | 0.9% |
| `holoscan_generic_write` | holoscan | write | 63,098 | 377.35 | 167.2 | 57.05 | 6.62× | 31.17 | 2024.5 | **12.12×** | **1.83×** | 2.2% |
| `holoscan_generic_lookup` | holoscan | read | 6,168 | 9.74 | 633.5 | 8.70 | 1.12× | 2.74 | 2250.0 | **3.55×** | **3.17×** | 0.8% |
| `glaze_obj_read` | glaze_pub | read | 671 | 1.22 | 550.4 | 1.20 | 1.02× | 0.70 | 960.4 | **1.75×** | **1.72×** | 0.8% |
| `glaze_obj_write` | glaze_pub | write | 748 | 1.07 | 700.5 | 1.06 | 1.01× | 0.57 | 1311.4 | **1.88×** | **1.86×** | 1.1% |
| `glaze_abc_read` | glaze_pub | read | 101,297 | 144.77 | 699.7 | 148.33 | 0.98× | 86.87 | 1166.1 | **1.67×** | **1.71×** | 0.4% |
| `glaze_abc_write` | glaze_pub | write | 101,297 | 118.99 | 851.3 | 120.95 | 0.98× | 37.79 | 2680.7 | **3.15×** | **3.20×** | 0.6% |

*\*`record16_write`: `V0_main` and `V1_uq` allocate a 2.29 MB `yyjson_mut_write_opts` output buffer + `std::string` copy per call, crossing glibc's 128 KiB `M_MMAP_THRESHOLD` and triggering repeated `mmap`/`munmap` page-faults (`~7.0 ms`); `V_json_max` formats into its retained TLS `DirectJsonBuf` scratch arena (`1.27 ms`, `5.51×` vs `main`).*

### 2. Speculative packet probing & `rfl::NoExtraFields` (`fanuc-libs`, 30-round receipt)

Measured via `bench_fanuc_probe_miss.py` (`results/fanuc_probe_miss_30r.json`, 30 cyclic rounds, core 0, 20 mismatched probes across 4 non-instruction FANUC RMI replies / 3,130 bytes):

```cpp
// Default rfl::json::read<T> ignores unknown keys (22.36 us -> 1.84 us, 12.14x):
auto r = rfl::json::read<InstructionResponse>(packet);

// Plain rfl::NoExtraFields validates full syntax and collects all errors zero-DOM (70.50 us -> 13.55 us, 5.20x vs main / 3.11x vs V1_uq):
auto r = rfl::json::read<InstructionResponse, rfl::NoExtraFields>(packet);

// Opt-in rfl::NoExtraFields + rfl::FailFast aborts immediately on the first unexpected key
// without scanning the remaining payload (9.00 us -> 0.81 us, 11.09x vs main FailFast; 86.8x vs main NoExtraFields):
auto r = rfl::json::read<InstructionResponse, rfl::NoExtraFields, rfl::FailFast>(packet);
```

| Mode | `V0_main` | `V1_uq` | `V_json_max` (`82e2a7cb9b1a`) | Speedup vs `main` | `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: |
| Default `rfl::json::read<T>` (ignores unknown keys) | 22.36 us (140.0 MB/s) | 14.19 us (220.6 MB/s) | **1.84 us** (1,700.0 MB/s) | **12.14×** | — |
| `rfl::NoExtraFields` (single-pass zero-DOM multi-error + full syntax) | 70.50 us (44.4 MB/s) | 42.21 us (74.1 MB/s) | **13.55 us** (230.9 MB/s) | **5.20×** (`3.11×` vs `uq`) | — |
| `rfl::NoExtraFields, rfl::FailFast` (immediate abort on 1st unexpected key) | 9.00 us (347.6 MB/s) | 5.67 us (552.2 MB/s) | **0.81 us** (3,855.0 MB/s) | **11.09×** (`6.98×` vs `uq`, `86.8×` vs `NoExtraFields`) | 0.30 us (10,216.6 MB/s)* |

*\*Both `rfl::NoExtraFields, rfl::FailFast` and `Glaze_strict` return on the first unexpected key without scanning the rest of the payload. `rfl::json::read` additionally constructs a lazy `rfl::Error` / `rfl::Result<T>` carrying the unexpected key name and matches upstream `NamedTupleParser` semantics (`"Value named '<key>' not used."`), whereas `Glaze_strict` returns a numeric `error_ctx` code.*

### 3. Cross-library comparison vs `stephenberry/glaze` (`v9.1.0-64-gbc55f19d`)

#### 3A. 30-workload cross-library main suite — 1-arg `write(obj)` (`glaze_main30_30r.json`)

`V_json_max` wins **28/30 workloads** vs `Glaze_strict` (**27/30** vs `Glaze_default`; **15/16 reads**, **13/14 writes**, **`1.314×` faster overall**). Notably, `V_json_max` now beats `Glaze_strict` on both `glaze_abc_read` (`86.86 us` vs `92.62 us`, `1.07×`) and `holoscan_generic_lookup` (`2.77 us` vs `3.68 us`, `1.33×`). The only 2 workloads where `Glaze_strict` is faster are `fanuc_rmi_probe_miss` (`1.79 us` vs `0.29 us`, semantic difference above) and `canada_write` (`2447.26 us` vs `2394.89 us`, `0.98×`).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 30 | 1.000× | 1.172× | **2.539×** | 1.932× | 1.972× | **1.314× faster** |
| **All (excl. `fanuc_rmi_probe_miss`)** | 29 | 1.000× | 1.160× | **2.406×** | 1.704× | 1.741× | **1.412× faster** |
| **Reads** | 16 | 1.000× | 1.159× | **2.249×** | 2.017× | 2.077× | **1.115× faster** (`1.267×` excl. probe miss) |
| **Writes** | 14 | 1.000× | 1.186× | **2.916×** | 1.839× | 1.858× | **1.585× faster** (13/14 wins) |
| **Real-Consumers** | 12 | 1.000× | 1.409× | **3.459×** | 3.036× | 3.094× | **1.139× faster** |
| **Official (+ synthetic)** | 14 | 1.000× | 1.051× | **2.070×** | 1.393× | 1.426× | **1.485× faster** |
| **Glaze-Published (`json_performance`)** | 4 | 1.000× | 0.985× | **2.053×** | 1.564× | 1.587× | **1.313× faster** |

#### 3B. 30-workload cross-library main suite — apples-to-apples 2-arg reused-buffer `write(obj, buf)` (`glaze_main30_reuse_30r.json`)

Glaze's 1-arg `glz::write<Opts>(obj)` ends with `return {buffer};` (`glaze/core/write.hpp:126`), which forces an extra heap allocation + deep copy on every write call. Comparing 2-arg `rfl::json::write(obj, buf)` against `glz::write<Opts>(obj, buf)` eliminates that copy distortion — and `V_json_max` still wins **27/30 workloads** vs `Glaze_strict` (**26/30** vs `Glaze_default`; **15/16 reads**, **12/14 writes**, **`1.240×` faster overall**, **`1.425×` faster on writes**). The 3 workloads where `Glaze_strict` is faster are `fanuc_rmi_probe_miss` (`0.17×`), `canada_write` (`2418.18 us` vs `2237.61 us`, `0.93×`), and `glaze_abc_write` (`62.31 us` vs `56.67 us`, `0.91×`).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 30 | 1.000× | 1.176× | **2.534×** | 2.044× | 2.063× | **1.240× faster** |
| **All (excl. `fanuc_rmi_probe_miss`)** | 29 | 1.000× | 1.165× | **2.402×** | 1.807× | 1.825× | **1.329× faster** |
| **Reads** | 16 | 1.000× | 1.161× | **2.234×** | 2.035× | 2.079× | **1.098× faster** (`1.246×` excl. probe miss) |
| **Writes** | 14 | 1.000× | 1.193× | **2.928×** | 2.054× | 2.046× | **1.425× faster** (12/14 wins) |
| **Real-Consumers** | 12 | 1.000× | 1.426× | **3.525×** | 3.223× | 3.260× | **1.093× faster** |
| **Official (+ synthetic)** | 14 | 1.000× | 1.044× | **2.100×** | 1.477× | 1.493× | **1.422× faster** |
| **Glaze-Published (`json_performance`)** | 4 | 1.000× | 1.002× | **1.819×** | 1.624× | 1.622× | **1.120× faster** |

*Build note (30w cross-lib):* Glaze compiles as header-only **C++23** covering only the 30 common workloads (`35.42 s`, `4.57 MiB` `.o`, `2,469.2 KiB` `.so`, `1,534.5 KiB` `.text`), whereas the `reflect-cpp` `.so` (`9,855.2 KiB`, `5,970.2 KiB` `.text`) compiles **C++20**, links `libreflectcpp.a` + `yyjson` fallback, and includes all 40 workloads (including the large `slang` LSP & `moqx_config` TUs). See the apples-to-apples 21-workload In-Repo suite below where both libraries compile the exact same 21 workloads.

#### 3C. 21-workload Glaze In-Repo Suite — 1-arg `write(obj)` (`glaze_inrepo21_30r.json`)

`V_json_max` wins **17/21 workloads** vs `Glaze_strict` (**18/21** vs `Glaze_default`, **`1.285×` faster overall**, winning **all 5 groups**: `strings`, `discord`, `generic`, `big_mixed`, and `numbers`). The 4 workloads where `Glaze_strict` edges out `V_json_max` are `glaze_big_mixed_write` (`1348.01 us` vs `1277.49 us`, `0.95×`), `glaze_num_u64_write` (`44.11 us` vs `35.71 us`, `0.81×`), `glaze_num_float_write` (`206.56 us` vs `125.63 us`, `0.61×`), `glaze_generic_small_lookup` (`0.05 us` vs `0.05 us`, `0.97×`). Across all 21 workloads, `V_json_max` has **zero regressions vs `V0_main`** (minimum `1.03×` on `glaze_num_float_write`, where `reflect-cpp` widens `float` to `double` to preserve exact `V0_main` wire parity).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 21 | 1.000× | 1.204× | **2.272×** | 1.769× | 1.786× | **1.285× faster** |
| **Reads** | 11 | 1.000× | 1.099× | **1.920×** | 1.639× | 1.656× | **1.172× faster** (10/11 wins) |
| **Writes** | 10 | 1.000× | 1.332× | **2.733×** | 1.922× | 1.942× | **1.422× faster** (7/10 wins) |
| `InRepo:strings` | 4 | 1.000× | 1.040× | **1.981×** | 1.485× | 1.485× | **1.332× faster** |
| `InRepo:discord` (56-field guild) | 2 | 1.000× | 1.011× | **2.085×** | 1.433× | 1.471× | **1.457× faster** (both read & write won) |
| `InRepo:generic` | 7 | 1.000× | 1.721× | **3.949×** | 2.548× | 2.566× | **1.551× faster** |
| `InRepo:big_mixed` | 2 | 1.000× | 1.013× | **1.280×** | 1.257× | 1.261× | **1.023× faster** |
| `InRepo:numbers` | 6 | 1.000× | 0.984× | **1.627×** | 1.560× | 1.587× | **1.042× faster** (despite `float`→`double` parity emitting +52% bytes) |

#### 3D. 21-workload Glaze In-Repo Suite — apples-to-apples 2-arg reused-buffer `write(obj, buf)` (`glaze_inrepo21_reuse_30r.json`)

Eliminating Glaze's 1-arg `return {buffer};` copy via 2-arg `write(obj, buf)`, `V_json_max` still wins **17/21 workloads** vs both `Glaze_strict` and `Glaze_default` (**`1.205×` faster overall**, **11/11 read sweep**, **+25.1% faster on writes**, winning 4 of 5 groups: `strings`, `discord`, `generic`, `numbers`). The 4 workloads where `Glaze_strict` is faster are all writes: `glaze_strings_basic_write` (`407.04 us` vs `295.58 us`, `0.73×`), `glaze_big_mixed_write` (`1336.36 us` vs `1143.90 us`, `0.86×`), `glaze_num_u64_write` (`43.07 us` vs `35.28 us`, `0.82×`), `glaze_num_float_write` (`205.19 us` vs `128.88 us`, `0.63×`).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 21 | 1.000× | 1.199× | **2.227×** | 1.847× | 1.827× | **1.205× faster** |
| **Reads** | 11 | 1.000× | 1.093× | **1.873×** | 1.607× | 1.610× | **1.164× faster** (11/11 wins) |
| **Writes** | 10 | 1.000× | 1.326× | **2.693×** | 2.152× | 2.101× | **1.252× faster** (6/10 wins) |
| `InRepo:strings` | 4 | 1.000× | 1.025× | **1.808×** | 1.654× | 1.658× | **1.092× faster** |
| `InRepo:discord` (56-field guild) | 2 | 1.000× | 0.990× | **2.050×** | 1.462× | 1.500× | **1.402× faster** (both read & write won) |
| `InRepo:generic` | 7 | 1.000× | 1.733× | **4.001×** | 2.630× | 2.610× | **1.521× faster** |
| `InRepo:big_mixed` | 2 | 1.000× | 1.016× | 1.269× | **1.309×** | 1.311× | 0.968× |
| `InRepo:numbers` | 6 | 1.000× | 0.975× | **1.602×** | 1.596× | 1.534× | **1.003× faster** (despite `float`→`double` parity emitting +52% bytes) |

*Apples-to-apples 21w build footprint (`--compile-jobs 1`, 6 TUs):* `V_json_max` compiles in **`15.57 s`** (`-14.0%` vs `Glaze_strict` `18.11 s`; `-2.8%` vs `V0_main` `16.02 s`; `+16.2%` vs `V1_uq` `13.40 s`) with **`1.44 MiB`** `.o` (`-8.5%` vs Glaze `1.58 MiB`; `-0.4%` vs `V0_main`; `+22.6%` vs `V1_uq`) and **`1,290.3 KiB`** `.so` / **`995.1 KiB`** `.text` (`-16.9%` `.so` vs `V0_main` `1,553.2 KiB`; vs header-only C++23 `Glaze_strict` `868.7 KiB` `.so` / `539.5 KiB` `.text` which carries no `yyjson` fallback).

### 4. Held-out potential-adopter ("guinea-pig") suite (12 workloads, `12/12` exact golden parity)

Benchmarked on 4 held-out migration PoCs (`transmission`, `solidity`, `obs-websocket`, `osmium-tool`, 30 rounds, core 0, `--jobs 1`). Overall geomean: **`2.888×` vs `V0_main`** (`Reads: 2.630×`, `Writes: 3.171×`) and **`2.767×` vs `V1_uq`** (`Reads: 2.453×`, `Writes: 3.122×`), zero regressions (min `1.46×` vs `V0_main`, `1.47×` vs `V1_uq`). Build footprint: `37.05 s` (`+4.1%` vs `V0_main` `35.60 s`, `+24.6%` vs `V1_uq` `29.74 s`), `5.78 MiB` `.o` (`+27.2%` vs `V0_main`, `+37.6%` vs `V1_uq`), `3,796.7 KiB` `.so` / `2,550.8 KiB` `.text` (`+4.3%` `.text` vs `V0_main` `2,445.0 KiB`, `+41.3%` vs `V1_uq` `1,805.3 KiB`).

| Workload | Guinea Pig | Dir | Bytes | `V0_main` us | `V1_uq` vs `main` | `V_json_max` us (MB/s) | `V_json_max` vs `main` | `V_json_max` vs `uq` |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `transmission_torrent_get_read` | transmission | read | 195,959 | 236.17 | 1.00× | **130.42** (1,502.5) | **1.81×** | **1.81×** |
| `transmission_torrent_get_write` | transmission | write | 195,959 | 422.80* | 1.00× | **51.29** (3,820.7) | **8.25×*** | **8.23×** |
| `transmission_session_rpc_read` | transmission | read | 2,970 | 3.87 | 0.97× | **1.56** (1,906.1) | **2.48×** | **2.57×** |
| `transmission_session_rpc_write` | transmission | write | 2,970 | 2.47 | 1.00× | **0.76** (3,902.0) | **3.24×** | **3.22×** |
| `solidity_yul_ast_read` | solidity | read | 89,002 | 407.22 | 0.99× | **196.46** (453.0) | **2.08×** | **2.08×** |
| `solidity_yul_ast_write` | solidity | write | 89,002 | 104.76 | 1.00× | **38.18** (2,330.9) | **2.76×** | **2.73×** |
| `obs_ws_frames_read` | obs-websocket | read | 2,026 | 78.50 | 1.51× | **5.90** (343.3) | **13.30×** | **8.78×** |
| `obs_ws_frames_write` | obs-websocket | write | 2,026 | 3.12 | 1.07× | **0.89** (2,271.6) | **3.50×** | **3.29×** |
| `obs_ws_rpc_read` | obs-websocket | read | 2,560 | 3.13 | 1.04× | **1.98** (1,295.2) | **1.58×** | **1.52×** |
| `obs_ws_rpc_write` | obs-websocket | write | 2,560 | 2.00 | 1.02× | **0.74** (3,452.5) | **2.69×** | **2.65×** |
| `osmium_extract_read` | osmium-tool | read | 13,063 | 18.01 | 1.00× | **10.68** (1,223.0) | **1.69×** | **1.69×** |
| `osmium_extract_write` | osmium-tool | write | 13,063 | 17.00 | 1.00× | **11.62** (1,124.3) | **1.46×** | **1.47×** |

*\*`transmission_torrent_get_write`: `V0_main` allocates a 196 KiB output buffer per call, crossing glibc's default 128 KiB `M_MMAP_THRESHOLD` (`422.80 us` with `mmap`/`munmap`; `~145 us` when glibc raises its threshold). `V_json_max` formats into its retained TLS `DirectJsonBuf` scratch arena (`51.29 us` — **8.25×** faster on cold `mmap` and `~2.8×` faster even when `V0_main` avoids `mmap`).*

</details>

<details>
<summary><strong>For Agents</strong></summary>

### Branch & Commit Stack

- **Worktree:** `/root/refl-cpp-workbench/.work/reflect-cpp/wt-json-max`
- **Branch:** `perf/json-maxxing` (`82e2a7cb9b1a`, cleanly stacked on Layer 2 tip `origin/perf-queue/4-variant-lazy-probe-errors` `86a7b13c30d5` / [`clockblocker/reflect-cpp#342`](https://github.com/clockblocker/reflect-cpp/pull/342), which stacks on `origin/upstream-queue` `82ee76220940` and `upstream/main` `aaa991b54d21`).
- **Diffstat vs `86a7b13c30d5`:** 41 files changed, +15,947 / -311 lines (including 6 folded GTest suites totaling 38 new tests: `tests/generic/test_from_generic_ptr_reader.cpp`, `tests/json/test_direct_json_codec.cpp`, `tests/json/test_direct_json_hardening.cpp`, `tests/json/test_direct_json_differential.cpp`, `tests/json/test_direct_json_round2_regressions.cpp`, `tests/json/test_variant_lazy_probe.cpp`).
- **Wayfinder hardening maps completed:**
  - **Round 1 ([`clockblocker/refl-cpp-workbench#70`](https://github.com/clockblocker/refl-cpp-workbench/issues/70), all 7 tickets `#71`–`#77` resolved):** decoupled `DirectJsonCodec` and dropped 5.5k-LOC `TableVm`, hardened against crashes/OOM/UB, fixed cross-platform SIMD/visibility/locale/C++26 portability, split monolithic codec into `DirectJsonTraits`/`KeyHash`/`Reader`/`Writer`, added wrapper `noexcept`, compact scalar `kDigits200` Schubfach + `+2048 B` TLS offset, `write(obj, std::string&)`, chunked stream I/O, and folded PR [`clockblocker/reflect-cpp#336`](https://github.com/clockblocker/reflect-cpp/pull/336).
  - **Round 2 ([`clockblocker/refl-cpp-workbench#78`](https://github.com/clockblocker/refl-cpp-workbench/issues/78), all 5 tickets `#79`–`#83` resolved):**
    - `#79` Closed P0 data corruption (`const char*` reflector/reflection dangling lifetime), null `Writer::doc()` custom-parser/processor crashes, `bool`-underlying enum & variant bailout parity bugs, and user-destructor compile breaks.
    - `#80` Closed P1 TLS-teardown UAF in `DirectGeneric`, conditional `noexcept` violations (`std::terminate` on throwing move/default ctors), `std::deque`/stateful-allocator UB, `count_json_array_elements` trailing-`\` OOB read, and `std::istream` sentry/EOF/tie parity.
    - `#81` Closed P1 perf pessimisations: inlined integer hot paths, single-pass zero-DOM `NoExtraFields` & immediate-abort `NoExtraFields+FailFast`, stripped `DirectFastErr` EH pads & trimmed `V_json_max.so` `.text` by `−124.9 KiB`, fixed `write(s, s)` aliasing + fallback capacity preservation + >64 KiB string writes + `Width65..128` hi-word missing-field reporting.
    - `#82` Fixed docs links/wording (`processors.md`, `NoExtraFields.hpp`, `json.md`), fixed 3 false-confidence tests, caught & fixed `Reflector` precedence parity vs `Parser_default.hpp` (including custom-allocator vectors), added 6 Round 2 regression suites, and verified all 14 local matrix targets on `82e2a7cb9b1a`.
    - `#83` Added apples-to-apples 2-arg reused-buffer Glaze comparison (`--write-mode reuse`), switched `holoscan_generic_lookup` to zero-copy `find_ptr`, reconciled PR/QNA claims, and refreshed all 7 30-round core-0 receipts & charts on `82e2a7cb9b1a`.
- **Companion PRs & receipt:**
  - Engine-agnostic Layer 2 stack: [`clockblocker/reflect-cpp#339`](https://github.com/clockblocker/reflect-cpp/pull/339) (`Error`) → [`clockblocker/reflect-cpp#340`](https://github.com/clockblocker/reflect-cpp/pull/340) (`Object`) → [`clockblocker/reflect-cpp#341`](https://github.com/clockblocker/reflect-cpp/pull/341) (`PtrReader`/`FastWriter`) → [`clockblocker/reflect-cpp#342`](https://github.com/clockblocker/reflect-cpp/pull/342) (`VariantProbeGuard`)
  - Benchmark harnesses, 7 JSON receipts & chart script PR: [`clockblocker/refl-cpp-workbench#69`](https://github.com/clockblocker/refl-cpp-workbench/pull/69) (charts committed at `be1ed2b8a62af5927f9bcc1eaea91208e8fd8c31`)
  - Measurement issue: [`clockblocker/refl-cpp-workbench#68`](https://github.com/clockblocker/refl-cpp-workbench/issues/68)
  - Superseded stacked test PR: [`clockblocker/reflect-cpp#336`](https://github.com/clockblocker/reflect-cpp/pull/336) (folded & closed)

### Verification Receipt (exact HEAD `82e2a7cb9b1a`)

> Note: GitHub Actions is disabled at the repository level on `clockblocker/reflect-cpp` (`actions/permissions: enabled=false`), so `checks:none` on the fork PR; all 14 local compiler/sanitizer/header/visibility/AVX2/C++23/pedantic/Clang-15/no-JSON checks were verified on `82e2a7cb9b1a`:

| Check | Result | Notes |
| --- | --- | --- |
| Clang 23.1.6 static C++20 (`-DREFLECTCPP_STRICT_WARNINGS=ON`) | **657/657 PASS** | 0 warnings (1 pre-existing locale skip; includes all 6 new/Round 2 suites) |
| Clang 23.1.6 shared (`-DBUILD_SHARED_LIBS=ON -fvisibility=hidden`, strict) | **657/657 PASS** | 0 warnings; verifies `RFL_API` exports & zero direct `yyjson_*` test linkage |
| Clang 23.1.6 `-mavx2` (`-DREFLECTCPP_STRICT_WARNINGS=ON`) | **657/657 PASS** | Exercises AVX2 SIMD string scanning & escaping paths |
| Clang 23.1.6 C++23 (`libreflectcpp.a` + all new/Round 2 test suites) | **39/39 PASS** | (`tests/generic/test_box.cpp` hits a pre-existing `upstream/main` unconstrained `Box::Box()` C++23 issue under Clang 23) |
| GCC 13.4.0 static C++20 (`-DREFLECTCPP_STRICT_WARNINGS=ON`) | **657/657 PASS** | 0 warnings |
| GCC 13.4.0 static C++23 (`-DCMAKE_CXX_STANDARD=23`) | **664/664 PASS** | 0 warnings |
| GCC 13.4.0 strict `-O3 -Wall -Werror` (no `-Wno-maybe-uninitialized`) | **39/39 PASS** | 0 warnings across `reflectcpp_json.cpp` + all new/Round 2 test suites |
| GCC 13.4.0 `-std=c++20 -O2 -Wall -Wextra -Wpedantic -Werror=pedantic` | **PASS** | 0 warnings on public JSON headers |
| Clang 15 `-std=c++20` syntax check (PR headers) | **PASS** | 0 PR errors |
| Clang 23.1.6 `-DREFLECTCPP_JSON=OFF` | **PASS** | `libreflectcpp.a` builds cleanly & links/passes `test_from_generic_ptr_reader` (`3/3`) |
| Standalone headers (20 public + split internal JSON headers) | **20/20 PASS** | `clang++ -std=c++20 -O2 -Wall -Werror` |
| `ASan + UBSan + LSan` (all new/Round 2 suites, `-fno-sanitize-recover=all`) | **39/39 PASS** | `detect_leaks=1:strict_string_checks=1`, 0 errors, 0 UB, 0 leaks |
| `TSan` (Clang 23 C++20, all new/Round 2 suites) | **39/39 PASS** | Deterministic post-TLS-teardown `DirectGeneric` read, concurrent `Object`/`Error` CAS, `DirectJsonBuf` spills, 0 data races |
| `.github/workflows/code-checks.yaml` relative-includes check | **0 errors** | All `#include "..."` directives under `include/` verified relative |
| 40w + 12w golden FNV-1a parity (`main_40w_30r.json`, `guinea_pigs_12w_30r.json`) | **40/40 + 12/12 PASS** | Exact byte-for-byte parity vs `V0_main` (`aaa991b54d21`) |

### Committed Benchmark Receipts & Reproduction Commands

Committed in [`clockblocker/refl-cpp-workbench#69`](https://github.com/clockblocker/refl-cpp-workbench/pull/69) under `benchmarks/json-maxxing/results/`:
- `main_40w_30r.json` (40w strict golden-parity)
- `glaze_main30_30r.json` (30w cross-lib vs Glaze, 1-arg `write(obj)`)
- `glaze_main30_reuse_30r.json` (30w cross-lib vs Glaze, 2-arg reused-buffer `write(obj, buf)`)
- `glaze_inrepo21_30r.json` (21w Glaze In-Repo, 1-arg `write(obj)`)
- `glaze_inrepo21_reuse_30r.json` (21w Glaze In-Repo, 2-arg reused-buffer `write(obj, buf)`)
- `guinea_pigs_12w_30r.json` (12w held-out potential adopters)
- `fanuc_probe_miss_30r.json` (30r dedicated `rfl::NoExtraFields` / `rfl::FailFast` packet-probing receipt)

```bash
# Regenerate both PNG charts directly from the committed JSON receipts
python3 benchmarks/json-maxxing/plot_pr_charts.py

# Suite A: 40-workload reflect-cpp strict golden-parity
python3 benchmarks/json-maxxing/run_bench.py   --build-dir .work/json-maxxing-build --rebuild   --variants V0_main=.work/reflect-cpp/wt-A V1_uq=.work/reflect-cpp/wt-B V_json_max=.work/reflect-cpp/wt-json-max   --rounds 30 --core 0 --compile-jobs 1 --lib-jobs 4

# Suite B (1-arg & 2-arg reused-buffer): 30-workload cross-lib vs Glaze
python3 benchmarks/json-maxxing/run_bench.py   --build-dir .work/json-maxxing-glaze-build --rebuild --cross-lib --write-mode alloc   --variants V0_main=.work/reflect-cpp/wt-A V1_uq=.work/reflect-cpp/wt-B V_json_max=.work/reflect-cpp/wt-json-max Glaze_strict=glaze:.work/repos/glaze Glaze_default=glaze-default:.work/repos/glaze   --rounds 30 --core 0 --compile-jobs 1 --lib-jobs 4
python3 benchmarks/json-maxxing/run_bench.py   --build-dir .work/json-maxxing-glaze-build --rebuild --cross-lib --write-mode reuse   --variants V0_main=.work/reflect-cpp/wt-A V1_uq=.work/reflect-cpp/wt-B V_json_max=.work/reflect-cpp/wt-json-max Glaze_strict=glaze:.work/repos/glaze Glaze_default=glaze-default:.work/repos/glaze   --rounds 30 --core 0 --compile-jobs 1 --lib-jobs 4

# Suite C (1-arg & 2-arg reused-buffer): 21-workload Glaze In-Repo Suite
python3 benchmarks/json-maxxing/run_glaze_inrepo.py   --build-dir .work/json-maxxing-glaze-build --write-mode alloc   --variants V0_main=.work/reflect-cpp/wt-A V1_uq=.work/reflect-cpp/wt-B V_json_max=.work/reflect-cpp/wt-json-max Glaze_strict=glaze:.work/repos/glaze Glaze_default=glaze-default:.work/repos/glaze   --rounds 30 --core 0 --compile-jobs 1 --lib-jobs 4
python3 benchmarks/json-maxxing/run_glaze_inrepo.py   --build-dir .work/json-maxxing-glaze-build --write-mode reuse   --variants V0_main=.work/reflect-cpp/wt-A V1_uq=.work/reflect-cpp/wt-B V_json_max=.work/reflect-cpp/wt-json-max Glaze_strict=glaze:.work/repos/glaze Glaze_default=glaze-default:.work/repos/glaze   --rounds 30 --core 0 --compile-jobs 1 --lib-jobs 4

# Suite D: 12-workload held-out potential adopters
python3 benchmarks/json-guinea-pigs/run_bench.py   --build-dir .work/json-guinea-pigs-build --rebuild-libs   --variants V0_main=.work/reflect-cpp/wt-A V1_uq=.work/reflect-cpp/wt-B V_json_max=.work/reflect-cpp/wt-json-max   --rounds 30 --core 0 --jobs 1   --out benchmarks/json-maxxing/results/guinea_pigs_12w_30r.json

# Suite E: 30-round FANUC RMI packet-probing receipt (default vs NoExtraFields vs FailFast vs Glaze)
python3 benchmarks/json-maxxing/bench_fanuc_probe_miss.py   --v0 .work/reflect-cpp/wt-A --v1 .work/reflect-cpp/wt-B --vjm .work/reflect-cpp/wt-json-max   --glaze .work/repos/glaze --lib-dir .work/json-maxxing-build   --build-dir .work/json-maxxing-probe-build --rounds 30 --core 0   --out benchmarks/json-maxxing/results/fanuc_probe_miss_30r.json
```

</details>
