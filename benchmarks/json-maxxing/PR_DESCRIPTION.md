> *AI-authored below this line.*

## An alternative engine for `yyjson`

Replaces the hot path of `rfl::json::read`, `rfl::json::write`, and `rfl::Generic` with a single-pass compile-time-specialized zero-DOM engine (`DirectJsonReader`, `DirectJsonWriter`, `DirectJsonPrimitives`, `DirectJsonBuf`, `DirectGeneric`) that falls back automatically to `yyjson` for non-default flags, syntax/multi-error diagnostics, and exotic shapes while preserving exact byte-for-byte wire parity (`40/40` + `12/12` golden FNV-1a hashes).

![Overall performance vs main and Glaze](https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/f678de91bb407d9e8aec6b489428d711b011fa5c/benchmarks/json-maxxing/charts/overall_perf.png)

![Consumer workflow performance](https://raw.githubusercontent.com/clockblocker/refl-cpp-workbench/f678de91bb407d9e8aec6b489428d711b011fa5c/benchmarks/json-maxxing/charts/consumer_workflows.png)

> **Note:** This engine sits on top of [`upstream-queue` (`#209`)](https://github.com/clockblocker/reflect-cpp/pull/209) and 4 stacked engine-agnostic perf PRs: [`#339`](https://github.com/clockblocker/reflect-cpp/pull/339) (lazy zero-alloc `rfl::Error`) → [`#340`](https://github.com/clockblocker/reflect-cpp/pull/340) (flat lazy `rfl::Object` hash index) → [`#341`](https://github.com/clockblocker/reflect-cpp/pull/341) (`generic::PtrReader` + `FastWriter`) → [`#342`](https://github.com/clockblocker/reflect-cpp/pull/342) (`VariantProbeGuard`, base `86a7b13c30d5`), keeping this PR to **41 files / `+16,825 / -311`** (including 6 folded unit, hardening, differential fuzz, and Round 2/3 regression test suites; stacked test PR [`clockblocker/reflect-cpp#336`](https://github.com/clockblocker/reflect-cpp/pull/336) was folded directly in and closed as superseded).

- **Benchmarks, JSON receipts & chart script (`plot_pr_charts.py`):** [`clockblocker/refl-cpp-workbench#69`](https://github.com/clockblocker/refl-cpp-workbench/pull/69)
- **30-round measurement receipt:** [`clockblocker/refl-cpp-workbench#68`](https://github.com/clockblocker/refl-cpp-workbench/issues/68)
- **Speculative packet probing (`rfl::NoExtraFields` + `rfl::FailFast`):** default `rfl::json::read` ignores unknown keys (`22.90 us → 1.90 us`, **12.03×** vs `main`); plain `rfl::NoExtraFields` validates full syntax and collects all unexpected/missing-field errors zero-DOM (`72.21 us → 14.00 us`, **5.16×** vs `main` / **3.10×** vs `V1_uq`); adding `rfl::FailFast` aborts immediately on the first unexpected key without scanning the remaining payload on the default `flag == 0` direct JSON fast path for eligible root structs (`9.25 us → 0.82 us`, **11.22×** vs `main` `FailFast` and **87.6×** vs `main` `NoExtraFields`; documented in `docs/content/processors.md`).

<details open>
<summary><strong>Q&amp;A: Is <code>yyjson</code> still needed? Why is this faster than <code>yyjson</code>?</strong></summary>

### Is `yyjson` still needed?

**Not really** — it is kept here for public API compatibility and cold fallbacks, but it could be removed.

- **Public API (breaking change to drop):** `yyjson_read_flag` / `yyjson_write_flag` (`rfl::json::pretty`), `yyjson_val*` (`Reader::InputVarType`, `from_json_obj`, custom `Parser` specializations), and `Writer::doc()`.
- **Cold fallbacks:** non-zero flags (`pretty`, comments, trailing commas), syntax and complex-schema diagnostics, `to_schema`, and non-direct shapes (`> 128` fields, `NoFieldNames`, `AddTagsToVariants`, `AddNamespacedTagsToVariants`, `AllowRawPtrs`, `rfl::NamedTuple`, and embedded custom-`Parser` fields).
- **Future removal:** `DirectJsonPrimitives` already replaces `yyjson`'s hot-path algorithms (AVX2/SSE2/NEON/SWAR string scan/escape, strict UTF-8/surrogates, Eisel-Lemire float parse, exact-parity Schubfach float format); dropping `yyjson` in a future major release only needs a pretty-printer, direct `to_schema`, native syntax/multi-error diagnostics, and replacing the `yyjson_*` API types.

### `yyjson` is already fast — why is this 2×–13× faster?

Same algorithmic floor (SIMD/SWAR string scan/escape, Eisel-Lemire, compact scalar `kDigits200` Schubfach, 4-digit `itoa`), minus everything a generic C DOM is forced to do:

- **One pass, zero DOM:** `yyjson` allocates a full DOM (`yyjson_doc` / 24 B `yyjson_mut_val` nodes), copies keys and strings into its pool, then walks everything a second time. `DirectJsonReader` reads directly from `std::string_view` into C++ fields, and `DirectJsonWriter` formats once into a single-frame `DirectJsonBuf`: `rfl::json::write(obj, out)` writes **directly** into reused non-aliasing `out.data()` when `out.size() >= 4096` (using C++23 `resize_and_overwrite` or capped tail growth in C++20 and a 2-instruction iterator-range `erase`, eliminating the staging copy), while 1-arg `write(obj)` and small (`< 4096 B`), empty, or directly-aliased (`write(s, s)`) outputs stage in `alignas(64) stack_[4096]` or a re-entrancy-safe TLS scratch buffer (`+2048 B` offset to avoid 4K-aliasing on `memcpy`).
- **Compile-time schema knowledge:**
  - *Writes:* `consteval`-baked `,"key":` `memcpy` + upfront headroom checks per flat struct/array.
  - *Reads:* declaration-order `memcmp` fast path (falling back to a `consteval` word-hash `switch` in `DirectJsonKeyHash` when out of order), type-directed scalar parsing, 1-cycle leading-byte token masks to prune untagged `Variant` alternatives, grammar-only skipping of unknown fields, and immediate zero-DOM unknown-key rejection under `rfl::NoExtraFields, rfl::FailFast` (on the default `flag == 0` direct JSON fast path for eligible root structs).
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
               + kDigits200 Schubfach / 4-digit itoa into DirectJsonBuf:
               directly into reused non-aliasing std::string& >= 4 KiB, or stack/TLS scratch)

read:  json_sv -> DirectJsonReader (straight-line memcmp or DirectJsonKeyHash switch
               + 1-shot SIMD/SWAR string scan + Eisel-Lemire/SWAR numbers directly into fields)
               -> cold yyjson fallback only for syntax/complex-schema diagnostics or non-zero flags
```

### Real-world OSS consumer citations

| Project | Kind | Location | Concrete pain solved |
| :--- | :--- | :--- | :--- |
| `hudson-trading/slang-server` | Existing consumer | [`JsonRpcServer.h#L53-L132`](https://github.com/hudson-trading/slang-server/blob/1b413a4655877a55b3f8a450c23e4ba6c2bf4267/include/lsp/JsonRpcServer.h#L53-L132) | Every LSP request/response runs a 2-stage pipeline (`json::read<RpcRequest>` → `from_generic<P>`, `to_generic` → `json::write<RpcResponse>`, twice per keystroke for `DidChange`) with heavy untagged `rfl::Variant`s; sped up **6.15×** on RPC reads and **4.29×** on RPC writes. |
| `FANUC-CORPORATION/fanuc_driver` | Existing consumer | [`rmi.cpp#L290-L344`](https://github.com/FANUC-CORPORATION/fanuc_driver/blob/da5db3f611cdc9dffe687e056c4e79bea584bf5c/fanuc_libs/rmi/src/rmi.cpp#L290-L344) | Probes every incoming TCP JSON reply against `InstructionResponse` and queued response types until one matches; sped up **12.00×** (`12.03×` in dedicated probe harness) under default semantics, **5.16×** under `rfl::NoExtraFields`, and **11.22×** (`87.6×` vs `main` `NoExtraFields`) with `rfl::NoExtraFields, rfl::FailFast`. |
| `games-on-whales/wolf` | Existing consumer | [`openapi.cpp#L41-L103`](https://github.com/games-on-whales/wolf/blob/ac2461f68feda41fdc7a7c8e812b9ab4b80520b7/src/moonlight-server/api/openapi.cpp#L41-L103), [`endpoints.cpp#L25-L163`](https://github.com/games-on-whales/wolf/blob/ac2461f68feda41fdc7a7c8e812b9ab4b80520b7/src/moonlight-server/api/endpoints.cpp#L25-L163) | Assembles OpenAPI specs via `to_schema<T>` → `json::read<JSONSchema>` → `json::write` and serves 17–25 field REST/config structs containing `TaggedUnion` runners; sped up **3.17×** on OpenAPI builds and **2.80×** on API writes. |
| `openmoq/moqx` | Existing consumer | [`Loader.cpp#L78-L79`](https://github.com/openmoq/moqx/blob/60bab7f13925acbaf578670223e660d71e891547/src/config/Loader.cpp#L78-L79), [`LoaderTest.cpp#L368-L392`](https://github.com/openmoq/moqx/blob/60bab7f13925acbaf578670223e660d71e891547/test/config/LoaderTest.cpp#L368-L392) | Parses 84 KiB JSON schemas (`50`-key `$defs`) into `rfl::Generic` and validates typed `ParsedConfig` with `rfl::NoExtraFields`; sped up **5.40×** on schema reads and **7.40×** on config reads. |
| `nvidia-holoscan/holoscan-sdk` | Existing consumer | [`reflect_backend.cpp#L16-L31`](https://github.com/nvidia-holoscan/holoscan-sdk/blob/358c772f2d2e88d117651a961d6f6bf9b650cf8d/src/config/reflect_backend.cpp#L16-L31) | Loads 79–82 key dynamic JSON execution plans into `rfl::Generic` and queries nested `rfl::Object` maps via zero-copy `find_ptr`; sped up **12.54×** on writes, **3.81×** on reads, and **3.66×** on lookups. |

### Methodology

All runs use **Clang 23.1.6 (`-O3 -DNDEBUG`, portable SSE2 — no `-march=native` / no AVX2)**, 30 cyclic-interleaved rounds pinned to core 0, and single-threaded suite compilation (`--compile-jobs 1` / `--jobs 1`) on Linux x86-64. Every receipt below was captured fresh on the exact pushed HEAD `5f2a08ea4298`:

- `V0_main`: `upstream/main` (`aaa991b54d21`, C++20)
- `V1_uq`: `upstream-queue` (`c73e8a580b55`, C++20) — pre-Layer-2 baseline; note that `perf/json-maxxing` stacks on Layer 2 [`#339`](https://github.com/clockblocker/reflect-cpp/pull/339)–[`#342`](https://github.com/clockblocker/reflect-cpp/pull/342) (`86a7b13c30d5`), so `V_json_max` vs `V1_uq` reflects the combined Layer 2 + Direct Engine speedup, and footprint deltas are shown against both `V0_main` and `V1_uq`.
- `V_json_max`: `perf/json-maxxing` (`5f2a08ea4298`, C++20)
- `Glaze_strict` / `Glaze_default`: `stephenberry/glaze` `v9.1.0-64-gbc55f19d` (`bc55f19d`, **C++23** header-only, no `yyjson` fallback; `Glaze_strict` sets `error_on_missing_keys=true`, `skip_null_members=true` to match `reflect-cpp` required-field/optional semantics). Both **1-arg** (`rfl::json::write(obj)` vs `glz::write<Opts>(obj)`) and **2-arg reused-buffer** (`rfl::json::write(obj, buf)` vs `glz::write<Opts>(obj, buf)`) modes are reported below to eliminate Glaze's 1-arg `return {buffer};` extra copy distortion (`glaze/core/write.hpp:126`), and `holoscan_generic_lookup` uses zero-copy `obj.find_ptr(k)` to match Glaze's `obj.find(k)` (falling back to `obj.get(k)` on `V0_main`/`V1_uq` where `find_ptr` does not exist).

### 1. 40-workload `reflect-cpp` strict golden-parity suite (`40/40` exact FNV-1a parity)

Zero regressions vs `V0_main` or `V1_uq` across all 40 workloads (minimum speedup: `canada_write` `1.14×` vs `V0_main`, `canada_write` `1.13×` vs `V1_uq`; median IQR `1.2%`, max `6.7%`).

#### Speedup geomeans (vs `V0_main` and vs `V1_uq`)

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` (vs `main`) | `V_json_max` (vs `uq`) |
| --- | ---: | ---: | ---: | ---: | ---: |
| **All** | 40 | **1.000×** | **1.180×** | **2.773×** | **2.351×** |
| **Reads** | 21 | **1.000×** | **1.131×** | **2.432×** | **2.153×** |
| **Writes** | 19 | **1.000×** | **1.236×** | **3.205×** | **2.592×** |
| **Real-Consumers** | 22 | **1.000×** | **1.348×** | **3.603×** | **2.673×** |
| **Official (+ synthetic)** | 14 | **1.000×** | **1.006×** | **2.076×** | **2.066×** |
| **Glaze-Published** | 4 | **1.000×** | **0.989×** | **1.808×** | **1.828×** |
| *Orig 29 (comparable w/ earlier runs)* | 29 | 1.000× | 1.161× | **2.712×** | **2.336×** |
| *New 7 (real-world consumer paths)* | 7 | 1.000× | 1.393× | **3.881×** | **2.789×** |
| `Consumer:holoscan` | 3 | 1.000× | 2.259× | **5.592×** | **2.475×** |
| `Consumer:moqx` | 3 | 1.000× | 1.366× | **4.787×** | **3.498×** |
| `Consumer:fanuc` | 3 | 1.000× | 1.149× | **3.878×** | **3.373×** |
| `Consumer:slang` | 8 | 1.000× | 1.315× | **3.643×** | **2.769×** |
| `Consumer:wolf` | 5 | 1.000× | 1.121× | **2.195×** | **1.957×** |

#### Build & binary footprint (`--compile-jobs 1`, 8 TUs)

| Variant | Commit | `libreflectcpp.a` (`.text`) | Total `.o` | `.so` (`.text`) | Total Compile |
| --- | --- | ---: | ---: | ---: | ---: |
| `V0_main` | `aaa991b54d21` | 1,498.2 KiB (698.2 KiB) | 13.81 MiB (14,136.5 KiB) | 8,480.1 KiB (5,041.9 KiB) | 85.62 s |
| `V1_uq` | `c73e8a580b55` | 782.3 KiB (425.2 KiB) | 12.47 MiB (12,773.1 KiB) | 7,376.0 KiB (4,097.9 KiB) | 75.88 s |
| `V_json_max` | `5f2a08ea4298` | 935.4 KiB (500.3 KiB) | 16.91 MiB (17,312.1 KiB) | 9,824.8 KiB (5,950.0 KiB) | 100.18 s |
| Δ vs `V0_main` | — | **-37.6%** (-28.3%) | +22.5% | +15.9% (+18.0%) | +17.0% |
| Δ vs `V1_uq` | — | +19.6% (+17.7%) | +35.5% | +33.2% (+45.2%) | +32.0% |

*Footprint note:* Dropping the 5.5k-LOC `TableVm` subsystem cut `libreflectcpp.a` by **-37.6%** vs `V0_main` (`935.4 KiB` vs `1,498.2 KiB`; `+19.6%` vs `V1_uq` `782.3 KiB`), and Round 2+3 EH-pad / out-of-line cold-helper trimming cut `V_json_max.so` `.text` by **−145.1 KiB** (`5,950.0 KiB` vs `6,095.1 KiB` on Round 1 `4b62bf791b4a`). On the apples-to-apples 21-workload In-Repo suite, `V_json_max` compiles in `16.03 s` / `1.44 MiB .o` (`-1.8%` compile / `-0.4%` `.o` vs `V0_main`; `-15.6%` compile / `-8.4%` `.o` vs `Glaze_strict`). Per-TU `.o` vs `V0_main`: `official` `+10.6%`, `glaze_pub` `+6.0%`, `holoscan` `-3.5%`, `wolf` `+2.3%`, `fanuc` `+8.2%`, `moqx` `+33.8%`, `slang` `+33.4%`. Per-TU `.o` vs `V1_uq`: `official` `+37.6%`, `glaze_pub` `+32.6%`, `holoscan` `+17.7%`, `wolf` `+21.8%`, `fanuc` `+41.1%`, `moqx` `+43.0%`, `slang` `+38.9%`.

#### Per-workload results (all 40 workloads, median of 30 rounds)

| Workload | Group | Dir | Bytes | `V0_main` us | `V0_main` MB/s | `V1_uq` us | `V1_uq` vs `main` | `V_json_max` us | `V_json_max` MB/s | `V_json_max` vs `main` | `V_json_max` vs `uq` | IQR% |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `citm_read` | official | read | 1,727,204 | 899.70 | 1919.8 | 883.43 | 1.02× | 608.13 | 2840.2 | **1.48×** | **1.45×** | 2.3% |
| `citm_write` | official | write | 479,887 | 454.09 | 1056.8 | 456.66 | 1.00× | 120.17 | 3993.3 | **3.78×** | **3.80×** | 2.1% |
| `canada_read` | official | read | 2,251,060 | 2733.27 | 823.6 | 2638.24 | 1.04× | 1581.66 | 1423.2 | **1.73×** | **1.67×** | 1.4% |
| `canada_write` | official | write | 2,090,326 | 2773.69 | 753.6 | 2737.03 | 1.01× | 2433.50 | 859.0 | **1.14×** | **1.13×** | 0.7% |
| `licenses_read` | official | read | 91,245 | 80.09 | 1139.2 | 76.72 | 1.05× | 60.54 | 1507.1 | **1.32×** | **1.27×** | 0.8% |
| `licenses_write` | official | write | 39,934 | 34.09 | 1171.4 | 34.18 | 1.00× | 12.88 | 3101.0 | **2.64×** | **2.65×** | 0.8% |
| `person_read` | official | read | 523 | 0.37 | 1416.7 | 0.36 | 1.03× | 0.24 | 2181.3 | **1.54×** | **1.51×** | 2.9% |
| `person_write` | official | write | 233 | 0.29 | 799.7 | 0.30 | 0.98× | 0.08 | 2958.3 | **3.70×** | **3.78×** | 1.0% |
| `record2_read` | official | read | 348,353 | 295.69 | 1178.1 | 300.27 | 0.99× | 221.93 | 1569.7 | **1.33×** | **1.35×** | 0.7% |
| `record2_write` | official | write | 348,353 | 502.19 | 693.7 | 510.08 | 0.98× | 233.59 | 1491.3 | **2.15×** | **2.18×** | 0.6% |
| `record16_read` | official | read | 2,288,353 | 2385.62 | 959.2 | 2302.13 | 1.03× | 1322.06 | 1730.9 | **1.79×** | **1.73×** | 3.7% |
| `record16_write`* | official | write | 2,288,353 | 7125.69 | 321.1 | 7300.52 | 0.98× | 1279.43 | 1788.6 | **5.56×** | **5.68×** | 1.2% |
| `telemetry_read` | synthetic | read | 1,850 | 2.32 | 795.9 | 2.33 | 1.00× | 1.41 | 1314.5 | **1.65×** | **1.66×** | 0.8% |
| `telemetry_write` | synthetic | write | 1,850 | 2.29 | 809.0 | 2.30 | 0.99× | 0.86 | 2157.4 | **2.67×** | **2.69×** | 0.6% |
| `slang_lsp_read` | slang | read | 55,210 | 82.60 | 668.4 | 84.03 | 0.98× | 45.84 | 1204.3 | **1.80×** | **1.83×** | 1.5% |
| `slang_lsp_write` | slang | write | 55,210 | 57.76 | 955.9 | 57.84 | 1.00× | 14.61 | 3778.7 | **3.95×** | **3.96×** | 0.5% |
| `slang_config_read` | slang | read | 1,754 | 10.37 | 169.2 | 8.46 | 1.23× | 2.83 | 619.6 | **3.66×** | **2.98×** | 2.8% |
| `slang_config_write` | slang | write | 1,495 | 3.46 | 432.5 | 1.55 | 2.24× | 0.57 | 2633.7 | **6.09×** | **2.73×** | 2.2% |
| `slang_wcp_read` | slang | read | 1,274 | 2.32 | 549.6 | 2.28 | 1.02× | 1.20 | 1060.3 | **1.93×** | **1.89×** | 3.7% |
| `slang_wcp_write` | slang | write | 1,274 | 1.77 | 719.7 | 1.80 | 0.98× | 0.46 | 2764.3 | **3.85×** | **3.89×** | 1.9% |
| `slang_lsp_rpc_read` | slang | read | 11,249 | 372.86 | 30.2 | 277.52 | 1.35× | 60.47 | 186.0 | **6.15×** | **4.59×** | 3.3% |
| `slang_lsp_rpc_write` | slang | write | 28,449 | 276.30 | 103.0 | 111.56 | 2.47× | 64.49 | 441.1 | **4.29×** | **1.73×** | 1.2% |
| `fanuc_rmi_read` | fanuc | read | 992 | 1.43 | 696.1 | 1.43 | 1.00× | 0.93 | 1071.2 | **1.54×** | **1.54×** | 1.1% |
| `fanuc_rmi_write` | fanuc | write | 992 | 1.49 | 666.0 | 1.52 | 0.98× | 0.47 | 2097.4 | **3.16×** | **3.23×** | 2.1% |
| `fanuc_rmi_probe_miss` | fanuc | read | 3,130 | 21.69 | 144.3 | 13.89 | 1.56× | 1.81 | 1731.4 | **12.00×** | **7.70×** | 0.9% |
| `wolf_config_read` | wolf | read | 15,046 | 19.19 | 784.2 | 18.87 | 1.02× | 9.34 | 1610.4 | **2.05×** | **2.02×** | 1.3% |
| `wolf_config_write` | wolf | write | 15,046 | 9.15 | 1643.6 | 9.25 | 0.99× | 4.22 | 3563.9 | **2.17×** | **2.19×** | 1.2% |
| `wolf_openapi_build` | wolf | write | 25,059 | 1105.29 | 22.7 | 618.54 | 1.78× | 346.85 | 72.2 | **3.17×** | **1.77×** | 5.0% |
| `wolf_api_read` | wolf | read | 17,677 | 28.01 | 631.1 | 27.79 | 1.01× | 21.70 | 814.7 | **1.29×** | **1.28×** | 4.6% |
| `wolf_api_write` | wolf | write | 17,677 | 15.28 | 1156.7 | 15.58 | 0.98× | 5.41 | 3268.3 | **2.80×** | **2.88×** | 6.7% |
| `moqx_config_read` | moqx | read | 942 | 11.75 | 80.1 | 8.23 | 1.42× | 1.59 | 592.0 | **7.40×** | **5.18×** | 1.2% |
| `moqx_config_write` | moqx | write | 942 | 1.32 | 712.3 | 1.33 | 1.00× | 0.48 | 1953.8 | **2.74×** | **2.75×** | 1.2% |
| `moqx_schema_generic_read` | moqx | read | 84,620 | 522.59 | 161.9 | 291.10 | 1.79× | 96.77 | 874.4 | **5.40×** | **3.00×** | 0.8% |
| `holoscan_generic_read` | holoscan | read | 90,144 | 808.12 | 111.5 | 518.85 | 1.56× | 212.13 | 425.0 | **3.81×** | **2.45×** | 0.6% |
| `holoscan_generic_write` | holoscan | write | 63,098 | 379.69 | 166.2 | 57.38 | 6.66× | 30.42 | 2074.3 | **12.54×** | **1.87×** | 3.1% |
| `holoscan_generic_lookup` | holoscan | read | 6,168 | 9.74 | 633.1 | 8.75 | 1.11× | 2.66 | 2320.6 | **3.66×** | **3.30×** | 0.5% |
| `glaze_obj_read` | glaze_pub | read | 671 | 1.23 | 546.2 | 1.19 | 1.03× | 0.68 | 980.9 | **1.80×** | **1.75×** | 0.3% |
| `glaze_obj_write` | glaze_pub | write | 748 | 1.06 | 706.3 | 1.06 | 0.99× | 0.58 | 1299.3 | **1.84×** | **1.85×** | 0.9% |
| `glaze_abc_read` | glaze_pub | read | 101,297 | 141.79 | 714.4 | 149.54 | 0.95× | 87.14 | 1162.4 | **1.63×** | **1.71×** | 0.5% |
| `glaze_abc_write` | glaze_pub | write | 101,297 | 119.42 | 848.3 | 121.16 | 0.98× | 60.42 | 1676.6 | **1.98×** | **2.02×** | 2.4% |

*\*`record16_write`: `V0_main` and `V1_uq` allocate a 2.29 MB `yyjson_mut_write_opts` output buffer + `std::string` copy per call (`7.13 ms`, with glibc `mmap`/`munmap` overhead when crossing `M_MMAP_THRESHOLD`); `V_json_max` formats into its retained TLS `DirectJsonBuf` scratch arena (`1.28 ms`, `5.56×` vs `main`).*

### 2. Speculative packet probing & `rfl::NoExtraFields` (`fanuc-libs`, 30-round receipt)

Measured via `bench_fanuc_probe_miss.py` (`results/fanuc_probe_miss_30r.json`, 30 cyclic rounds, core 0, 20 mismatched probes across 4 non-instruction FANUC RMI replies / 3,130 bytes):

```cpp
// Default rfl::json::read<T> ignores unknown keys (22.90 us -> 1.90 us, 12.03x):
auto r = rfl::json::read<InstructionResponse>(packet);

// Plain rfl::NoExtraFields validates full syntax and collects all errors zero-DOM (72.21 us -> 14.00 us, 5.16x vs main / 3.10x vs V1_uq):
auto r = rfl::json::read<InstructionResponse, rfl::NoExtraFields>(packet);

// Opt-in rfl::NoExtraFields + rfl::FailFast aborts immediately on the first unexpected key
// without scanning the remaining payload on the default flag==0 direct JSON fast path
// (9.25 us -> 0.82 us, 11.22x vs main FailFast; 87.6x vs main NoExtraFields):
auto r = rfl::json::read<InstructionResponse, rfl::NoExtraFields, rfl::FailFast>(packet);
```

| Mode | `V0_main` | `V1_uq` | `V_json_max` (`5f2a08ea4298`) | Speedup vs `main` | `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: |
| Default `rfl::json::read<T>` (ignores unknown keys) | 22.90 us (136.7 MB/s) | 14.45 us (216.6 MB/s) | **1.90 us** (1,644.2 MB/s) | **12.03×** | — |
| `rfl::NoExtraFields` (single-pass zero-DOM multi-error + full syntax) | 72.21 us (43.3 MB/s) | 43.46 us (72.0 MB/s) | **14.00 us** (223.6 MB/s) | **5.16×** (`3.10×` vs `uq`) | — |
| `rfl::NoExtraFields, rfl::FailFast` (immediate abort on 1st unexpected key) | 9.25 us (338.5 MB/s) | 5.73 us (545.9 MB/s) | **0.82 us** (3,797.9 MB/s) | **11.22×** (`6.96×` vs `uq`, `87.6×` vs `NoExtraFields`) | 0.31 us (9,999.4 MB/s)* |

*\*Both `rfl::NoExtraFields, rfl::FailFast` (on the default `flag == 0` direct JSON fast path for eligible root structs) and `Glaze_strict` return on the first unexpected key without scanning the rest of the payload. `rfl::json::read` additionally constructs a lazy `rfl::Error` / `rfl::Result<T>` carrying the unexpected key name and matches upstream `NamedTupleParser` semantics (`"Value named '<key>' not used."`), whereas `Glaze_strict` returns a numeric `error_ctx` code.*

### 3. Cross-library comparison vs `stephenberry/glaze` (`v9.1.0-64-gbc55f19d`)

#### 3A. 30-workload cross-library main suite — 1-arg `write(obj)` (`glaze_main30_30r.json`)

`V_json_max` wins **28/30 workloads** vs `Glaze_strict` (**27/30** vs `Glaze_default`; **15/16 reads**, **13/14 writes**, **`1.313×` faster overall**). Notably, `V_json_max` beats `Glaze_strict` on both `glaze_abc_read` (`87.37 us` vs `93.64 us`, `1.07×`) and `holoscan_generic_lookup` (`2.73 us` vs `3.71 us`, `1.36×`). The only 2 workloads where `Glaze_strict` is faster are `fanuc_rmi_probe_miss` (`1.82 us` vs `0.30 us`, `0.16×`), `canada_write` (`2446.61 us` vs `2387.28 us`, `0.98×`).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 30 | 1.000× | 1.167× | **2.529×** | 1.927× | 1.967× | **1.313× faster** |
| **All (excl. `fanuc_rmi_probe_miss`)** | 29 | 1.000× | 1.155× | **2.397×** | 1.700× | 1.740× | **1.411× faster** |
| **Reads** | 16 | 1.000× | 1.155× | **2.242×** | 2.016× | 2.070× | **1.113× faster** (`1.266×` excl. probe miss) |
| **Writes** | 14 | 1.000× | 1.181× | **2.901×** | 1.831× | 1.855× | **1.585× faster** (13/14 wins) |
| **Real-Consumers** | 12 | 1.000× | 1.399× | **3.425×** | 3.026× | 3.075× | **1.132× faster** |
| **Official (+ synthetic)** | 14 | 1.000× | 1.048× | **2.069×** | 1.392× | 1.429× | **1.487× faster** |
| **Glaze-Published (`json_performance`)** | 4 | 1.000× | 0.985× | **2.054×** | 1.555× | 1.574× | **1.323× faster** |

#### 3B. 30-workload cross-library main suite — apples-to-apples 2-arg reused-buffer `write(obj, buf)` (`glaze_main30_reuse_30r.json`)

Glaze's 1-arg `glz::write<Opts>(obj)` ends with `return {buffer};` (`glaze/core/write.hpp:126`), which forces an extra heap allocation + deep copy on every write call. Comparing 2-arg `rfl::json::write(obj, buf)` against `glz::write<Opts>(obj, buf)` eliminates that copy distortion — and with Round 3's zero-copy direct-to-`std::string&` write path, `V_json_max` wins **27/30 workloads** vs both `Glaze_strict` and `Glaze_default` (**14/16 reads**, **13/14 writes**, **`1.286×` faster overall**, **`1.511×` faster on writes**), flipping `glaze_abc_write` to a clear win (`36.47 us` vs `56.22 us`, `1.54×`). The only 3 workloads where `Glaze_strict` is faster are `fanuc_rmi_probe_miss` (`1.77 us` vs `0.37 us`, `0.21×`), `canada_write` (`2271.79 us` vs `2256.73 us`, `0.99×`), `wolf_api_read` (`22.05 us` vs `22.04 us`, `1.00×`).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 30 | 1.000× | 1.182× | **2.602×** | 2.024× | 2.084× | **1.286× faster** |
| **All (excl. `fanuc_rmi_probe_miss`)** | 29 | 1.000× | 1.171× | **2.468×** | 1.803× | 1.846× | **1.369× faster** |
| **Reads** | 16 | 1.000× | 1.167× | **2.252×** | 2.017× | 2.094× | **1.117× faster** (`1.248×` excl. probe miss) |
| **Writes** | 14 | 1.000× | 1.199× | **3.070×** | 2.031× | 2.072× | **1.511× faster** (13/14 wins) |
| **Real-Consumers** | 12 | 1.000× | 1.439× | **3.543×** | 3.132× | 3.279× | **1.132× faster** |
| **Official (+ synthetic)** | 14 | 1.000× | 1.043× | **2.113×** | 1.470× | 1.504× | **1.437× faster** |
| **Glaze-Published (`json_performance`)** | 4 | 1.000× | 1.014× | **2.135×** | 1.669× | 1.677× | **1.278× faster** |

*Build note (30w cross-lib):* Glaze compiles as header-only **C++23** covering only the 30 common workloads (`36.43 s`, `4.57 MiB` `.o`, `2,469.2 KiB` `.so`, `1,534.5 KiB` `.text`), whereas the `reflect-cpp` `.so` (`9,824.8 KiB`, `5,950.0 KiB` `.text`) compiles **C++20**, links `libreflectcpp.a` + `yyjson` fallback, and includes all 40 workloads (including the large `slang` LSP & `moqx_config` TUs). See the apples-to-apples 21-workload In-Repo suite below where both libraries compile the exact same 21 workloads.

#### 3C. 21-workload Glaze In-Repo Suite — 1-arg `write(obj)` (`glaze_inrepo21_30r.json`)

`V_json_max` wins **17/21 workloads** vs `Glaze_strict` (**18/21** vs `Glaze_default`, **`1.264×` faster overall**, winning **all 5 groups**: `strings`, `discord`, `generic`, `big_mixed`, and `numbers`). The 4 workloads where `Glaze_strict` edges out `V_json_max` are `glaze_num_float_write` (`207.57 us` vs `126.81 us`, `0.61×`), `glaze_num_u64_write` (`44.36 us` vs `35.85 us`, `0.81×`), `glaze_generic_small_lookup` (`0.05 us` vs `0.05 us`, `0.96×`), `glaze_big_mixed_write` (`1349.87 us` vs `1307.57 us`, `0.97×`). Across all 21 workloads, `V_json_max` has **zero regressions vs `V0_main`** (minimum `1.03×` on `glaze_num_float_write`, where `reflect-cpp` widens `float` to `double` to preserve exact `V0_main` wire parity).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 21 | 1.000× | 1.211× | **2.259×** | 1.786× | 1.782× | **1.264× faster** |
| **Reads** | 11 | 1.000× | 1.105× | **1.894×** | 1.646× | 1.654× | **1.151× faster** (10/11 wins) |
| **Writes** | 10 | 1.000× | 1.338× | **2.743×** | 1.955× | 1.936× | **1.402× faster** (7/10 wins) |
| `InRepo:strings` | 4 | 1.000× | 1.041× | **1.977×** | 1.486× | 1.488× | **1.331× faster** |
| `InRepo:discord` (56-field guild) | 2 | 1.000× | 1.015× | **2.078×** | 1.420× | 1.457× | **1.463× faster** (both read & write won) |
| `InRepo:generic` | 7 | 1.000× | 1.738× | **3.909×** | 2.569× | 2.553× | **1.520× faster** |
| `InRepo:big_mixed` | 2 | 1.000× | 1.016× | **1.285×** | 1.252× | 1.256× | **1.026× faster** |
| `InRepo:numbers` | 6 | 1.000× | 0.987× | **1.617×** | 1.607× | 1.589× | **1.005× faster** (despite `float`→`double` parity emitting +52% bytes) |

#### 3D. 21-workload Glaze In-Repo Suite — apples-to-apples 2-arg reused-buffer `write(obj, buf)` (`glaze_inrepo21_reuse_30r.json`)

Eliminating Glaze's 1-arg `return {buffer};` copy via 2-arg `write(obj, buf)`, `V_json_max` wins **16/21 workloads** vs both `Glaze_strict` and `Glaze_default` (**`1.219×` faster overall**, **`1.332×` faster on writes**, winning 4 of 5 groups: `strings`, `discord`, `generic`, `numbers`, and flipping `glaze_strings_basic_write` to a win at `270.18 us` / `9,545 MB/s` vs Glaze `281.21 us`). The 5 workloads where `Glaze_strict` is faster are `glaze_num_float_write` (`204.82 us` vs `124.72 us`, `0.61×`), `glaze_num_u64_write` (`47.07 us` vs `35.31 us`, `0.75×`), `glaze_big_mixed_write` (`1341.94 us` vs `1135.04 us`, `0.85×`), `glaze_generic_small_lookup` (`0.05 us` vs `0.05 us`, `0.90×`), `glaze_strings_escaped_read` (`2704.40 us` vs `2624.86 us`, `0.97×`).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 21 | 1.000× | 1.199× | **2.270×** | 1.862× | 1.858× | **1.219× faster** |
| **Reads** | 11 | 1.000× | 1.085× | **1.816×** | 1.615× | 1.616× | **1.125× faster** (9/11 wins) |
| **Writes** | 10 | 1.000× | 1.338× | **2.902×** | 2.177× | 2.166× | **1.332× faster** (7/10 wins) |
| `InRepo:strings` | 4 | 1.000× | 1.028× | **2.092×** | 1.790× | 1.794× | **1.168× faster** |
| `InRepo:discord` (56-field guild) | 2 | 1.000× | 0.995× | **2.103×** | 1.451× | 1.495× | **1.450× faster** (both read & write won) |
| `InRepo:generic` | 7 | 1.000× | 1.732× | **3.931×** | 2.609× | 2.624× | **1.506× faster** |
| `InRepo:big_mixed` | 2 | 1.000× | 0.998× | 1.226× | **1.310×** | 1.315× | 0.938× |
| `InRepo:numbers` | 6 | 1.000× | 0.978× | **1.591×** | 1.575× | 1.534× | **1.010× faster** (despite `float`→`double` parity emitting +52% bytes) |

*Apples-to-apples 21w build footprint (`--compile-jobs 1`, 6 TUs):* `V_json_max` compiles in **`16.03 s`** (`-15.6%` vs `Glaze_strict` `19.00 s`; `-1.8%` vs `V0_main` `16.32 s`; `+19.8%` vs `V1_uq` `13.38 s`) with **`1.44 MiB`** `.o` (`-8.4%` vs Glaze `1.58 MiB`; `-0.4%` vs `V0_main`; `+22.7%` vs `V1_uq`) and **`1,290.7 KiB`** `.so` / **`996.4 KiB`** `.text` (`-16.9%` `.so` vs `V0_main` `1,553.2 KiB`; vs header-only C++23 `Glaze_strict` `868.7 KiB` `.so` / `539.5 KiB` `.text` which carries no `yyjson` fallback).

### 4. Held-out potential-adopter ("guinea-pig") suite (12 workloads, `12/12` exact golden parity)

Benchmarked on 4 held-out migration PoCs (`transmission`, `solidity`, `obs-websocket`, `osmium-tool`, 30 rounds, core 0, `--jobs 1`). Overall geomean: **`2.859×` vs `V0_main`** (`Reads: 2.584×`, `Writes: 3.163×`) and **`2.750×` vs `V1_uq`** (`Reads: 2.412×`, `Writes: 3.137×`), zero regressions (min `1.39×` vs `V0_main`, `1.38×` vs `V1_uq`; max IQR `1.4%`). Build footprint: `40.37 s` (`+4.8%` vs `V0_main` `38.52 s`, `+26.7%` vs `V1_uq` `31.86 s`), `5.79 MiB` `.o` (`+27.2%` vs `V0_main`, `+37.6%` vs `V1_uq`), `3,801.1 KiB` `.so` / `2,552.6 KiB` `.text` (`+4.4%` `.text` vs `V0_main` `2,445.0 KiB`, `+41.4%` vs `V1_uq` `1,805.3 KiB`).

| Workload | Guinea Pig | Dir | Bytes | `V0_main` us | `V1_uq` vs `main` | `V_json_max` us (MB/s) | `V_json_max` vs `main` | `V_json_max` vs `uq` |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `transmission_torrent_get_read` | transmission | read | 195,959 | 233.98 | 1.00× | **132.63** (1,477.5) | **1.76×** | **1.76×** |
| `transmission_torrent_get_write` | transmission | write | 195,959 | 416.21* | 1.00× | **51.16** (3,830.4) | **8.14×*** | **8.13×** |
| `transmission_session_rpc_read` | transmission | read | 2,970 | 3.81 | 0.99× | **1.58** (1,882.5) | **2.42×** | **2.43×** |
| `transmission_session_rpc_write` | transmission | write | 2,970 | 2.53 | 1.01× | **0.77** (3,852.8) | **3.29×** | **3.26×** |
| `solidity_yul_ast_read` | solidity | read | 89,002 | 406.91 | 1.00× | **196.15** (453.7) | **2.07×** | **2.09×** |
| `solidity_yul_ast_write` | solidity | write | 89,002 | 105.75 | 1.00× | **37.89** (2,349.2) | **2.80×** | **2.79×** |
| `obs_ws_frames_read` | obs-websocket | read | 2,026 | 78.36 | 1.44× | **5.97** (339.6) | **13.14×** | **9.14×** |
| `obs_ws_frames_write` | obs-websocket | write | 2,026 | 3.11 | 1.05× | **0.87** (2,317.9) | **3.56×** | **3.40×** |
| `obs_ws_rpc_read` | obs-websocket | read | 2,560 | 3.14 | 1.06× | **2.07** (1,237.7) | **1.52×** | **1.44×** |
| `obs_ws_rpc_write` | obs-websocket | write | 2,560 | 1.95 | 0.99× | **0.72** (3,538.6) | **2.71×** | **2.74×** |
| `osmium_extract_read` | osmium-tool | read | 13,063 | 18.12 | 1.02× | **10.64** (1,227.2) | **1.70×** | **1.68×** |
| `osmium_extract_write` | osmium-tool | write | 13,063 | 16.87 | 1.00× | **12.18** (1,072.5) | **1.39×** | **1.38×** |

*\*`transmission_torrent_get_write`: `V0_main` allocates a 196 KiB output buffer per call, crossing glibc's default 128 KiB `M_MMAP_THRESHOLD` (`416.21 us` with `mmap`/`munmap`; `~145 us` when glibc raises its threshold). `V_json_max` formats into its retained TLS `DirectJsonBuf` scratch arena (`51.16 us` — **8.14×** faster on cold `mmap` and `~2.8×` faster even when `V0_main` avoids `mmap`).*

</details>

<details>
<summary><strong>For Agents</strong></summary>

### Branch & Commit Stack

- **Worktree:** `/root/refl-cpp-workbench/.work/reflect-cpp/wt-json-max`
- **Branch:** `perf/json-maxxing` (`5f2a08ea4298`, cleanly stacked on Layer 2 tip `origin/perf-queue/4-variant-lazy-probe-errors` `86a7b13c30d5` / [`clockblocker/reflect-cpp#342`](https://github.com/clockblocker/reflect-cpp/pull/342), which stacks on `origin/upstream-queue` `82ee76220940` and `upstream/main` `aaa991b54d21`).
- **Diffstat vs `86a7b13c30d5`:** 41 files changed, +16,825 / -311 lines (including 6 folded GTest suites totaling 39 new tests: `tests/generic/test_from_generic_ptr_reader.cpp`, `tests/json/test_direct_json_codec.cpp`, `tests/json/test_direct_json_hardening.cpp`, `tests/json/test_direct_json_differential.cpp`, `tests/json/test_direct_json_round2_regressions.cpp`, `tests/json/test_variant_lazy_probe.cpp`).
- **Wayfinder hardening maps completed:**
  - **Round 1 ([`clockblocker/refl-cpp-workbench#70`](https://github.com/clockblocker/refl-cpp-workbench/issues/70), all 7 tickets `#71`–`#77` resolved):** decoupled `DirectJsonCodec` and dropped 5.5k-LOC `TableVm`, hardened against crashes/OOM/UB, fixed cross-platform SIMD/visibility/locale/C++26 portability, split monolithic codec into `DirectJsonTraits`/`KeyHash`/`Reader`/`Writer`, added wrapper `noexcept`, compact scalar `kDigits200` Schubfach + `+2048 B` TLS offset, `write(obj, std::string&)`, chunked stream I/O, and folded PR [`clockblocker/reflect-cpp#336`](https://github.com/clockblocker/reflect-cpp/pull/336).
  - **Round 2 ([`clockblocker/refl-cpp-workbench#78`](https://github.com/clockblocker/refl-cpp-workbench/issues/78), all 5 tickets `#79`–`#83` resolved):** closed `const char*` lifetime & null `Writer::doc()` custom-parser crashes (`#79`), TLS-teardown UAF / `noexcept` / `deque` / trailing-`\` / `istream` parity (`#80`), zero-DOM `NoExtraFields` / `NoExtraFields+FailFast` & `−124.9 KiB` EH-pad trim (`#81`), `Reflector` precedence parity & 14-target matrix (`#82`), and 2-arg reused-buffer Glaze comparison & `find_ptr` receipts (`#83`).
  - **Round 3 ([`clockblocker/refl-cpp-workbench#84`](https://github.com/clockblocker/refl-cpp-workbench/issues/84), all 3 tickets `#85`–`#87` resolved):**
    - `#85` Closed final 9 edge-case parity/UB/`libc++` issues: custom `Parser` write/read hook detection across nested fields/elements/containers/variants and `Processors<>` delegation, `rfl::Rename` + custom `Reflector`/`Parser` write precedence, `read_val` / `read_yyjson_fallback` `has_direct_read_hook` guards, `const char*` / `string_view` write-only reflector parity, `NoExtraFields` unescaped `>16`-extra-keys spill (`spill_unused_view_cold`), `std::deque` allocator & `std::chrono::system_clock` `libc++` portability, `DirectGeneric` post-teardown depth/overflow parity, `write_struct_fields` trailing-comma fix for skipped fields, and `std::istream` empty-read `eofbit` parity.
    - `#86` Zero-copy direct-to-`std::string&` in `rfl::json::write(obj, std::string&)` via single-frame `DirectJsonBuf` (`alignas(64) stack_[4096]`, `bind_output(std::string&)` for reused non-aliasing `out.size() >= 4096`, `direct_output_may_alias` covering self/member-subobject/root `string_view`/C-string, C++23 `resize_and_overwrite` + C++20 `+256 B` capped first-grow tail headroom, 2-instruction iterator-range `erase`, exception-safe `out_str_->clear()`), flipping `glaze_abc_write` (`1.54×` vs Glaze) and `glaze_strings_basic_write` (`1.04×` vs Glaze) to wins and shrinking `V_json_max.so` `.text` by a further `−20.2 KiB`.
    - `#87` Removed bare `#include <yyjson.h>` + `std::free` in Round 2/3 tests, replaced all 3 false-confidence tests with live-runtime parity & fallback assertions, qualified `NoExtraFields + FailFast` scope in `NoExtraFields.hpp` / `processors.md` and documented `#86` direct-write aliasing & exception guarantees in `json.md`, verified all 15 local matrix targets (adding Clang 23 `-stdlib=libc++`), and refreshed all 7 30-round core-0 receipts & charts on `5f2a08ea4298`.
- **Companion PRs & receipt:**
  - Engine-agnostic Layer 2 stack: [`clockblocker/reflect-cpp#339`](https://github.com/clockblocker/reflect-cpp/pull/339) (`Error`) → [`clockblocker/reflect-cpp#340`](https://github.com/clockblocker/reflect-cpp/pull/340) (`Object`) → [`clockblocker/reflect-cpp#341`](https://github.com/clockblocker/reflect-cpp/pull/341) (`PtrReader`/`FastWriter`) → [`clockblocker/reflect-cpp#342`](https://github.com/clockblocker/reflect-cpp/pull/342) (`VariantProbeGuard`)
  - Benchmark harnesses, 7 JSON receipts & chart script PR: [`clockblocker/refl-cpp-workbench#69`](https://github.com/clockblocker/refl-cpp-workbench/pull/69) (charts committed at `f678de91bb407d9e8aec6b489428d711b011fa5c`)
  - Measurement issue: [`clockblocker/refl-cpp-workbench#68`](https://github.com/clockblocker/refl-cpp-workbench/issues/68)
  - Superseded stacked test PR: [`clockblocker/reflect-cpp#336`](https://github.com/clockblocker/reflect-cpp/pull/336) (folded & closed)

### Verification Receipt (exact HEAD `5f2a08ea4298`)

> Note: GitHub Actions is disabled at the repository level on `clockblocker/reflect-cpp` (`actions/permissions: enabled=false`), so `checks:none` on the fork PR; all 15 local compiler/stdlib/sanitizer/header/visibility/AVX2/C++23/pedantic/Clang-15/no-JSON checks were verified on `5f2a08ea4298`:

| Check | Result | Notes |
| --- | --- | --- |
| Clang 23.1.6 static C++20 (`-DREFLECTCPP_STRICT_WARNINGS=ON`) | **658/658 PASS** | 0 warnings (1 pre-existing locale skip; includes all 6 new/Round 2+3 suites) |
| Clang 23.1.6 shared (`-DBUILD_SHARED_LIBS=ON -fvisibility=hidden`, strict) | **658/658 PASS** | 0 warnings; verifies `RFL_API` exports & zero direct `yyjson_*` test linkage |
| Clang 23.1.6 `-mavx2` (`-DREFLECTCPP_STRICT_WARNINGS=ON`) | **658/658 PASS** | Exercises AVX2 SIMD string scanning & escaping paths |
| Clang 23.1.6 C++23 (`libreflectcpp.a` + all 6 new/Round 2+3 suites) | **39/39 PASS** | Exercises `std::string::resize_and_overwrite` (`tests/generic/test_box.cpp` hits a pre-existing `upstream/main` unconstrained `Box::Box()` C++23 issue under Clang 23) |
| Clang 23.1.6 `-stdlib=libc++` C++20 (`-Wall -Werror` + runtime smoke) | **PASS** | `reflectcpp.cpp` + `reflectcpp_json.cpp` + all 6 test TUs compile & pass cleanly against LLVM `libc++` |
| GCC 13.4.0 static C++20 (`-DREFLECTCPP_STRICT_WARNINGS=ON`) | **658/658 PASS** | 0 warnings |
| GCC 13.4.0 static C++23 (`-DCMAKE_CXX_STANDARD=23`) | **665/665 PASS** | 0 warnings; exercises `std::string::resize_and_overwrite` |
| GCC 13.4.0 strict `-O3 -Wall -Werror` (no `-Wno-maybe-uninitialized`, C++20 & C++23) | **39/39 PASS** | 0 warnings across `reflectcpp_json.cpp` + all 6 new/Round 2+3 test suites |
| GCC 13.4.0 `-std=c++20 -O2 -Wall -Wextra -Wpedantic -Werror=pedantic` | **PASS** | 0 warnings on public JSON headers |
| Clang 15 `-std=c++20` syntax check (PR headers) | **PASS** | 0 PR errors |
| Clang 23.1.6 `-DREFLECTCPP_JSON=OFF` | **PASS** | `libreflectcpp.a` builds cleanly & links/passes `test_from_generic_ptr_reader` (`3/3`) |
| Standalone headers (20 public + split internal JSON headers, Clang 23 & GCC 13.4) | **20/20 PASS** | `-std=c++20 -O2 -Wall -Wextra -Werror` |
| `ASan + UBSan + LSan` (all 6 new/Round 2+3 suites, `-fno-sanitize-recover=all`) | **39/39 PASS** | `detect_leaks=1:strict_string_checks=1`, 0 errors, 0 UB, 0 leaks |
| `TSan` (Clang 23 C++20, all 6 new/Round 2+3 suites) | **39/39 PASS** | Deterministic post-TLS-teardown `DirectGeneric` read, concurrent `Object`/`Error` CAS, `DirectJsonBuf` spills, 0 data races |
| `.github/workflows/code-checks.yaml` relative-includes & zero bare `<yyjson.h>` in tests | **0 errors** | All `#include "..."` directives under `include/` verified relative; 0 bare `<yyjson.h>` / `yyjson_mut_write_opts` in new tests |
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
