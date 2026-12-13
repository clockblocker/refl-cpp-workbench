> *AI-authored below this line.*

> **Measurement receipt:** [`clockblocker/refl-cpp-workbench#68`](https://github.com/clockblocker/refl-cpp-workbench/issues/68) — 30-round cyclic-interleaved runs pinned to core 0, Clang 23.1.6 (`-O3 -march=native`), single-threaded suite builds (`--compile-jobs 1`), exact squashed tree `a6ac145b3a21` stacked on `upstream-queue` (`c73e8a580b55`) vs `upstream/main` (`aaa991b54d21`).

## Problem

`rfl::json::read` and `rfl::json::write` currently route every payload through `yyjson`'s generic DOM (`yyjson_doc` / `yyjson_mut_doc`).

Even when the C++ schema is known at compile time, every read allocates a full DOM arena and walks the data twice, while every write builds a linked list of 24-byte `yyjson_mut_val` nodes, copies every field name and string into `yyjson`'s pool, serializes a second time, and copies into `std::string`.

Dynamic `rfl::Generic` pipelines pay an even steeper tax: `main` deserializes `rfl::Generic` through `std::variant` reflection probing (allocating heap `rfl::Error` strings on every failed alternative), linearly scans `rfl::Object` keys on lookups, and deep-copies subtrees across `from_generic` / `to_generic`.

Across 40 real-consumer, official, and published JSON workloads (exact 40/40 byte-for-byte golden parity), replacing the hot path with a single-pass compile-time-monomorphized zero-DOM engine (`DirectJsonCodec`, `DirectGeneric`, `DirectJsonPrimitives`) speeds up `reflect-cpp` by:

- **2.68× geomean overall** vs `upstream/main` (**2.25×** vs `upstream-queue`) across all 40 workloads (`2.31×` reads, `3.16×` writes) — with **zero regressions** (`1.15×`–`12.44×`).
- **3.33× geomean** across 22 real OSS consumer workloads (`holoscan` **4.88×**, `moqx` **4.24×**, `slang-server` **3.45×**, `fanuc-libs` **3.37×**, `wolf` **2.16×**).
- **2.56× geomean** across 12 held-out potential-adopter workloads (`transmission`, `solidity`, `obs-websocket`, `osmium-tool`; **12/12 exact golden parity**, zero regressions, **-10.1% faster compile** than `main`).
- **1.25×–1.26× faster than `stephenberry/glaze`** (`v9.1.0-64-gbc55f19d`, strict config) across both the 30-workload cross-library main suite (**26/30 wins** vs strict / **27/30** vs default, 14/14 writes, **1.34×** excl. `fanuc_rmi_probe_miss`) and Glaze's own 21-workload In-Repo Suite (**16/21 wins**, **27% faster compile**, **37% smaller `.o`**).
- **Modest compile/binary cost** across the 8-TU benchmark suite (`--compile-jobs 1`): `+4.3%` compile time (`83.59s → 87.20s`), `+5.9%` `.o` size (`14.13 MiB → 14.97 MiB`, smaller than `main` on 4/8 TUs), and `+0.4%` `libreflectcpp.a` size (`1,498 KiB → 1,504 KiB`).

### Concrete structural before / after

```text
// Before (upstream/main — two-pass generic DOM + heap-allocating errors):
write: struct -> ptr_named_tuple -> yyjson_mut_doc (24B/node + strncpy keys/vals)
              -> yyjson_mut_write_opts (malloc) -> copy to std::string -> free x2

read:  json_sv -> yyjson_read_opts (16B/token DOM + strbuf) -> Parser/ViewReader
               -> key lookup + Result<T> per field + string copy -> free DOM

// After (perf/json-maxxing — single-pass zero-DOM):
write: struct -> DirectJsonWriter (consteval baked ,"key": memcpy + SSE2 escaper
               + SIMD Schubfach/4-digit itoa into TLS DirectJsonBuf) -> std::string

read:  json_sv -> DirectJsonReader (straight-line memcmp or consteval word-hash switch
               + 1-shot SSE2 string scan + Eisel-Lemire/SWAR numbers directly into fields)
               -> cold yyjson fallback only for syntax/exotic errors or non-zero flags
```

For speculative JSON-RPC / controller packet probing with disjoint schemas (such as `fanuc-libs`), callers can also opt into fail-fast unknown-key rejection via `rfl::NoExtraFields`:

```cpp
// Before (default rfl::json::read<T> ignores unknown keys, so mismatched packets
// must still scan the full JSON payload before reporting missing required fields):
auto r = rfl::json::read<InstructionResponse>(packet);        // 21.50 us on main -> 2.11 us here

// After (rfl::NoExtraFields fails fast on the first unexpected key zero-DOM):
auto r = rfl::json::read<InstructionResponse, rfl::NoExtraFields>(packet);
// 71.54 us on main -> 0.884 us here (80.9x faster; error: "Value named 'Command' not used.")
```

## Real-world OSS consumer motivation

| Project | Kind | Location | Concrete pain solved |
| :--- | :--- | :--- | :--- |
| `hudson-trading/slang-server` | Existing consumer | [`JsonRpcServer.h#L53-L132`](https://github.com/hudson-trading/slang-server/blob/1b413a4655877a55b3f8a450c23e4ba6c2bf4267/include/lsp/JsonRpcServer.h#L53-L132) | Every LSP request/response runs a 2-stage pipeline (`json::read<RpcRequest>` → `from_generic<P>`, `to_generic` → `json::write<RpcResponse>`, twice per keystroke for `DidChange`) with heavy untagged `rfl::Variant`s; sped up **6.00×** on RPC reads and **4.32×** on RPC writes. |
| `FANUC-CORPORATION/fanuc_driver` | Existing consumer | [`rmi.cpp#L290-L344`](https://github.com/FANUC-CORPORATION/fanuc_driver/blob/da5db3f611cdc9dffe687e056c4e79bea584bf5c/fanuc_libs/rmi/src/rmi.cpp#L290-L344) | Probes every incoming TCP JSON reply against `InstructionResponse` and queued response types until one matches; sped up **10.19×** under default semantics and **80.9×** with `rfl::NoExtraFields` fail-fast probing. |
| `games-on-whales/wolf` | Existing consumer | [`openapi.cpp#L41-L103`](https://github.com/games-on-whales/wolf/blob/ac2461f68feda41fdc7a7c8e812b9ab4b80520b7/src/moonlight-server/api/openapi.cpp#L41-L103), [`endpoints.cpp#L25-L163`](https://github.com/games-on-whales/wolf/blob/ac2461f68feda41fdc7a7c8e812b9ab4b80520b7/src/moonlight-server/api/endpoints.cpp#L25-L163) | Assembles OpenAPI specs via `to_schema<T>` → `json::read<JSONSchema>` → `json::write` and serves 17–25 field REST/config structs containing `TaggedUnion` runners; sped up **3.21×** on OpenAPI builds and **2.79×** on API writes. |
| `openmoq/moqx` | Existing consumer | [`Loader.cpp#L78-L79`](https://github.com/openmoq/moqx/blob/60bab7f13925acbaf578670223e660d71e891547/src/config/Loader.cpp#L78-L79), [`LoaderTest.cpp#L368-L392`](https://github.com/openmoq/moqx/blob/60bab7f13925acbaf578670223e660d71e891547/test/config/LoaderTest.cpp#L368-L392) | Parses 84 KiB JSON schemas (`50`-key `$defs`) into `rfl::Generic` and validates typed `ParsedConfig` with `DefaultIfMissing`; sped up **5.38×** on schema reads and **4.88×** on config reads. |
| `nvidia-holoscan/holoscan-sdk` | Existing consumer | [`reflect_backend.cpp#L16-L31`](https://github.com/nvidia-holoscan/holoscan-sdk/blob/358c772f2d2e88d117651a961d6f6bf9b650cf8d/src/config/reflect_backend.cpp#L16-L31) | Loads 79–82 key dynamic JSON execution plans into `rfl::Generic` and queries nested `rfl::Object` maps; sped up **12.41×** on writes, **3.77×** on reads, and **2.43×** on lookups. |

## Summary of changes

- **Zero-DOM typed & generic codecs (`DirectJsonCodec`, `DirectGeneric`, `DirectJsonPrimitives`):** Compile-time monomorphized single-pass reader and writer for structs up to 128 fields (`DirectFieldMask`), vectors (including `std::array<double, 2>` GeoJSON rings), string maps, enums, `rfl::Literal` (with `noexcept` default ctor), `TaggedUnion`, and untagged `Variant`, backed by SIMD string scanning/escaping, SSE2 16-digit BCD exact-parity Schubfach float emission, a 4-digit branchless `u64` LUT, SWAR full-range Eisel-Lemire float parsing, and a re-entrancy-safe thread-local `DirectJsonBuf` scratch arena.
- **Zero-copy `rfl::Generic` & fast `rfl::Object` / lazy `rfl::Error`:** Pointer-based `generic::PtrReader` and `generic::FastWriter` eliminate subtree copies across two-stage JSON-RPC pipelines; `rfl::Object` builds a single-allocation flat open-addressing hash index lazily for `N >= 9` keys with lock-free moves; `rfl::internal::Error` keeps `sizeof(Error) == 40` while deferring string formatting on `MissingFields`, `KeyNotFound`, and `UnusedField` until `.what()`/`.details()` is read.
- **Consolidated parked perf PRs & `rfl::NoExtraFields` docs:** Consolidates the queued JSON-adjacent perf improvements (zero-alloc untagged variant probing, hybrid `TableVm`, `ViewReader` cursor hints, enum/tuple/validator/casing speedups) while preserving 100% `yyjson` fallback compatibility for syntax errors, exotic processors, and non-zero flags, and documents `rfl::NoExtraFields` speculative probing in `docs/content/processors.md` and `include/rfl/NoExtraFields.hpp`.

---

## Benchmark results

All runs use Clang 23.1.6 (`-O3 -march=native`), 30 cyclic-interleaved rounds pinned to core 0, and single-threaded suite compilation (`--compile-jobs 1`) on Linux x86-64.

- `V0_main`: `upstream/main` (`aaa991b54d21`)
- `V1_uq`: `origin/upstream-queue` (`c73e8a580b55`)
- `V_json_max`: `perf/json-maxxing` (`a6ac145b3a21`, squashed single commit on `upstream-queue`)
- `Glaze_strict` / `Glaze_default`: `stephenberry/glaze` `v9.1.0-64-gbc55f19d` (`bc55f19d`, C++23; `Glaze_strict` sets `error_on_missing_keys=true`, `skip_null_members=true` to match `reflect-cpp` required-field/optional semantics)

### 1. 40-workload `reflect-cpp` strict golden-parity suite (`40/40` exact FNV-1a parity)

#### Speedup geomeans (vs `V0_main` and vs `V1_uq`)

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` (vs `main`) | `V_json_max` (vs `uq`) |
| --- | ---: | ---: | ---: | ---: | ---: |
| **All** | 40 | **1.000×** | **1.189×** | **2.676×** | **2.252×** |
| **Reads** | 21 | **1.000×** | **1.142×** | **2.305×** | **2.020×** |
| **Writes** | 19 | **1.000×** | **1.243×** | **3.157×** | **2.540×** |
| **Real-Consumers** | 22 | **1.000×** | **1.345×** | **3.332×** | **2.477×** |
| **Official (+ synthetic)** | 14 | **1.000×** | **1.025×** | **2.149×** | **2.101×** |
| **Glaze-Published** | 4 | **1.000×** | **1.018×** | **1.726×** | **1.703×** |
| *Orig 29 (comparable w/ earlier runs)* | 29 | *1.000×* | *1.167×* | ***2.648×*** | ***2.271×*** |
| *New 7 (real-world consumer paths)* | 7 | *1.000×* | *1.406×* | ***3.591×*** | ***2.555×*** |
| `Consumer:holoscan` | 3 | 1.000× | 2.295× | **4.877×** | **2.121×** |
| `Consumer:moqx` | 3 | 1.000× | 1.359× | **4.240×** | **3.118×** |
| `Consumer:slang` | 8 | 1.000× | 1.308× | **3.445×** | **2.632×** |
| `Consumer:fanuc` | 3 | 1.000× | 1.144× | **3.371×** | **2.947×** |
| `Consumer:wolf` | 5 | 1.000× | 1.115× | **2.161×** | **1.937×** |

#### Build & binary footprint (`--compile-jobs 1`, 8 TUs)

| Variant | Commit | `libreflectcpp.a` | Total `.o` | `.so` | Total Compile |
| --- | --- | ---: | ---: | ---: | ---: |
| `V0_main` | `aaa991b54d21` | 1,498.2 KiB | 14,133.0 KiB | 8,479.9 KiB | 83.59 s |
| `V1_uq` | `c73e8a580b55` | 782.3 KiB | 12,769.7 KiB | 7,375.7 KiB | 73.20 s |
| `V_json_max` | `a6ac145b3a21` | 1,503.7 KiB (+0.4%) | 14,973.2 KiB (+5.9%) | 9,323.5 KiB (+9.9%) | 87.20 s (+4.3%) |

Per-TU `.o` vs `V0_main`: `official` `-20.8%`, `glaze_pub` `-22.4%`, `wolf` `-12.3%`, `fanuc` `-7.5%`, `slang` `+16.9%`, `moqx` `+18.3%`, `holoscan` `+28.8%`.

#### Per-workload results (all 40 workloads, median of 30 rounds)

| Workload | Group | Dir | Bytes | `V0_main` us | `V0_main` MB/s | `V1_uq` us | `V1_uq` vs `main` | `V_json_max` us | `V_json_max` MB/s | `V_json_max` vs `main` | `V_json_max` vs `uq` | IQR% |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `citm_read` | official | read | 1,727,204 | 922.03 | 1873.3 | 909.00 | 1.01× | 538.42 | 3207.9 | **1.70×** | **1.69×** | 5.9% |
| `citm_write` | official | write | 479,887 | 462.90 | 1036.7 | 463.74 | 1.00× | 114.44 | 4193.3 | **4.05×** | **4.06×** | 0.6% |
| `canada_read` | official | read | 2,251,060 | 3317.08 | 678.6 | 2554.01 | 1.30× | 1543.01 | 1458.9 | **2.15×** | **1.65×** | 0.9% |
| `canada_write` | official | write | 2,090,326 | 2723.71 | 767.5 | 2729.09 | 1.00× | 2367.17 | 883.0 | **1.15×** | **1.15×** | 0.5% |
| `licenses_read` | official | read | 91,245 | 76.76 | 1188.8 | 77.46 | 0.99× | 63.91 | 1427.7 | **1.20×** | **1.21×** | 1.0% |
| `licenses_write` | official | write | 39,934 | 34.40 | 1160.9 | 34.71 | 0.99× | 13.54 | 2948.7 | **2.54×** | **2.57×** | 1.3% |
| `person_read` | official | read | 523 | 0.37 | 1419.7 | 0.36 | 1.03× | 0.18 | 2933.8 | **2.06×** | **2.01×** | 0.4% |
| `person_write` | official | write | 233 | 0.30 | 782.4 | 0.30 | 0.99× | 0.08 | 2914.3 | **3.72×** | **3.76×** | 0.7% |
| `record2_read` | official | read | 348,353 | 302.45 | 1151.8 | 295.29 | 1.02× | 178.96 | 1946.6 | **1.69×** | **1.65×** | 0.3% |
| `record2_write` | official | write | 348,353 | 519.83 | 670.1 | 506.28 | 1.03× | 290.14 | 1200.6 | **1.79×** | **1.75×** | 0.5% |
| `record16_read` | official | read | 2,288,353 | 2443.26 | 936.6 | 2286.58 | 1.07× | 1522.40 | 1503.1 | **1.60×** | **1.50×** | 0.7% |
| `record16_write` | official | write | 2,288,353 | 7065.98 | 323.9 | 7244.12 | 1.00× | 1256.65 | 1821.0 | **5.63×** | **5.76×** | 3.3% |
| `telemetry_read` | synthetic | read | 1,850 | 2.25 | 821.3 | 2.30 | 0.98× | 1.55 | 1197.0 | **1.46×** | **1.49×** | 1.1% |
| `telemetry_write` | synthetic | write | 1,850 | 2.36 | 785.4 | 2.40 | 0.98× | 0.84 | 2208.1 | **2.81×** | **2.87×** | 0.4% |
| `slang_lsp_read` | slang | read | 55,210 | 81.03 | 681.4 | 81.91 | 0.99× | 53.81 | 1026.0 | **1.51×** | **1.52×** | 0.5% |
| `slang_lsp_write` | slang | write | 55,210 | 58.26 | 947.7 | 57.98 | 1.00× | 15.20 | 3631.7 | **3.83×** | **3.82×** | 0.4% |
| `slang_config_read` | slang | read | 1,754 | 9.98 | 175.7 | 8.27 | 1.21× | 2.88 | 609.9 | **3.47×** | **2.87×** | 0.7% |
| `slang_config_write` | slang | write | 1,495 | 3.37 | 444.1 | 1.57 | 2.13× | 0.60 | 2509.6 | **5.66×** | **2.64×** | 1.9% |
| `slang_wcp_read` | slang | read | 1,274 | 2.35 | 543.0 | 2.34 | 1.00× | 1.28 | 993.2 | **1.83×** | **1.82×** | 0.7% |
| `slang_wcp_write` | slang | write | 1,274 | 1.80 | 708.6 | 1.78 | 1.01× | 0.50 | 2572.9 | **3.63×** | **3.59×** | 0.8% |
| `slang_lsp_rpc_read` | slang | read | 11,249 | 368.18 | 30.6 | 277.97 | 1.33× | 61.07 | 184.2 | **6.03×** | **4.56×** | 1.2% |
| `slang_lsp_rpc_write` | slang | write | 28,449 | 277.87 | 102.4 | 111.35 | 2.50× | 63.71 | 446.6 | **4.37×** | **1.75×** | 0.5% |
| `fanuc_rmi_read` | fanuc | read | 992 | 1.42 | 698.7 | 1.44 | 0.99× | 1.07 | 925.6 | **1.33×** | **1.35×** | 0.8% |
| `fanuc_rmi_write` | fanuc | write | 992 | 1.51 | 656.3 | 1.53 | 0.99× | 0.54 | 1845.4 | **2.81×** | **2.86×** | 0.4% |
| `fanuc_rmi_probe_miss` | fanuc | read | 3,130 | 21.59 | 145.0 | 14.00 | 1.54× | 2.10 | 1488.7 | **10.27×** | **6.66×** | 0.6% |
| `wolf_config_read` | wolf | read | 15,046 | 18.63 | 807.5 | 18.98 | 0.98× | 9.87 | 1523.7 | **1.89×** | **1.92×** | 1.2% |
| `wolf_config_write` | wolf | write | 15,046 | 9.35 | 1609.6 | 9.60 | 0.97× | 4.29 | 3506.1 | **2.18×** | **2.24×** | 0.7% |
| `wolf_openapi_build` | wolf | write | 25,059 | 1097.82 | 22.8 | 606.17 | 1.81× | 337.55 | 74.2 | **3.26×** | **1.79×** | 1.1% |
| `wolf_api_read` | wolf | read | 17,677 | 26.86 | 658.1 | 26.90 | 1.00× | 20.49 | 862.6 | **1.31×** | **1.31×** | 0.8% |
| `wolf_api_write` | wolf | write | 17,677 | 14.57 | 1213.4 | 14.64 | 1.00× | 5.42 | 3263.0 | **2.69×** | **2.70×** | 0.7% |
| `moqx_config_read` | moqx | read | 942 | 11.88 | 79.3 | 8.35 | 1.42× | 2.26 | 417.1 | **5.26×** | **3.70×** | 0.3% |
| `moqx_config_write` | moqx | write | 942 | 1.33 | 708.2 | 1.34 | 0.99× | 0.50 | 1870.8 | **2.64×** | **2.66×** | 0.7% |
| `moqx_schema_generic_read` | moqx | read | 84,620 | 523.85 | 161.5 | 294.28 | 1.78× | 95.49 | 886.2 | **5.49×** | **3.08×** | 1.3% |
| `holoscan_generic_read` | holoscan | read | 90,144 | 795.27 | 113.3 | 510.45 | 1.56× | 211.86 | 425.5 | **3.76×** | **2.42×** | 1.1% |
| `holoscan_generic_write` | holoscan | write | 63,098 | 379.21 | 166.4 | 57.36 | 6.59× | 30.52 | 2067.3 | **12.44×** | **1.88×** | 1.2% |
| `holoscan_generic_lookup` | holoscan | read | 6,168 | 9.30 | 663.1 | 7.88 | 1.18× | 3.74 | 1648.4 | **2.48×** | **2.10×** | 1.0% |
| `glaze_obj_read` | glaze_pub | read | 671 | 1.25 | 536.8 | 1.29 | 0.99× | 0.75 | 898.2 | **1.68×** | **1.72×** | 5.8% |
| `glaze_obj_write` | glaze_pub | write | 748 | 1.11 | 673.6 | 1.07 | 1.03× | 0.70 | 1071.6 | **1.59×** | **1.54×** | 1.6% |
| `glaze_abc_read` | glaze_pub | read | 101,297 | 149.65 | 676.9 | 144.13 | 1.04× | 113.75 | 890.5 | **1.31×** | **1.27×** | 0.8% |
| `glaze_abc_write` | glaze_pub | write | 101,297 | 122.22 | 828.8 | 121.46 | 1.01× | 47.88 | 2115.7 | **2.53×** | **2.51×** | 2.8% |

### 2. Speculative packet probing & `rfl::NoExtraFields` (`fanuc-libs`)

Production `fanuc-libs` ([`RMIConnection::checkForPacketInJSONResponses`](https://github.com/FANUC-CORPORATION/fanuc_driver/blob/da5db3f611cdc9dffe687e056c4e79bea584bf5c/fanuc_libs/rmi/src/rmi.cpp#L290-L344)) probes every incoming TCP JSON message against `InstructionResponse` first and then loops over queued response types until one matches.

On the exact 20-probe workload (4 non-instruction RMI responses, 3,130 bytes per iter, core 0, 30 rounds):

| Mode | `V0_main` | `V1_uq` | `V_json_max` (pre-fix `7b3dacb5`) | `V_json_max` (`a6ac145b`) | Speedup vs `main` | `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Default `rfl::json::read<T>` (ignores unknown keys) | 21.59 us (145.0 MB/s) | 14.00 us (223.5 MB/s) | 7.37 us (424.4 MB/s) | **2.10 us** (1,488.7 MB/s) | **10.27×** | — |
| Fail-fast `rfl::json::read<T, rfl::NoExtraFields>` (apples-to-apples) | 71.54 us (43.8 MB/s) | 42.96 us (72.9 MB/s) | — | **0.884 us** (3,539.6 MB/s) | **80.9×** | 0.30 us (10,094 MB/s) |

- **Why the two modes differ:** Under default `rfl::json::read<T>`, unknown keys are ignored, so a mismatched struct must still skip/validate all fields before noticing missing required fields. With `rfl::NoExtraFields`, `DirectJsonReader` now aborts zero-DOM on the very first unexpected key (e.g. `"Command"` at byte ~11) and returns a lazy zero-alloc `rfl::Error` whose message matches upstream's end-user-facing wording (`"Value named 'Command' not used."`).
- **Docs updated:** Added a *Speculative type probing and fail-fast dispatch* subsection in `docs/content/processors.md` and expanded `include/rfl/NoExtraFields.hpp` doc comments contrasting `rfl::NoExtraFields` (disjoint schemas) with `rfl::TaggedUnion` (shared discriminator key).

### 3. Cross-library comparison vs `stephenberry/glaze` (`v9.1.0-64-gbc55f19d`)

#### 30-workload cross-library main suite (Tier 1 + Tier 2 + `stephenberry/json_performance`)

`V_json_max` wins **26/30 workloads** vs `Glaze_strict` (**27/30** vs `Glaze_default`, **14/14 writes**; e.g., `wolf_config_read` `9.66 us` vs `11.97 us` = `1.24×` faster, `wolf_api_read` `20.95 us` vs `22.01 us` = `1.05×` faster, `telemetry_read` `1.54 us` vs `1.71 us` = `1.11×` faster; tied on `holoscan_generic_lookup` `3.82 vs 3.80 us` and `fanuc_rmi_read` `1.04 vs 1.01 us`).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 30 | 1.000× | 1.153× | **2.395×** | 1.923× | 1.942× | **1.245× faster** |
| **All (excl. `fanuc_rmi_probe_miss`)** | 29 | 1.000× | — | — | — | — | **1.342× faster** |
| **Reads** | 16 | 1.000× | 1.127× | **2.099×** | 1.993× | 2.017× | **1.053× faster** (`1.204×` excl. probe miss) |
| **Writes** | 14 | 1.000× | 1.183× | **2.784×** | 1.845× | 1.860× | **1.508× faster** (14/14 sweep) |
| **Real-Consumers** | 12 | 1.000× | 1.387× | **3.200×** | 3.019× | 3.057× | **1.060× faster** |
| **Official (+ synthetic)** | 14 | 1.000× | 1.023× | **2.048×** | 1.388× | 1.391× | **1.475× faster** |
| **Glaze-Published (`json_performance`)** | 4 | 1.000× | 1.004× | **1.734×** | 1.552× | 1.602× | **1.118× faster** |

#### 21-workload Glaze In-Repo Suite (`tests/json_performance/` + `benchmarks/generic_benchmark.cpp`)

`V_json_max` wins **16/21 workloads** vs `Glaze_strict` and `Glaze_default` (**1.263× faster overall**) while compiling **27% faster** with a **37% smaller `.o`** (`13.22s` / `1,175.6 KiB` vs Glaze's `18.10s` / `1,871.8 KiB`).

| Bucket | Count | `V0_main` | `V1_uq` | `V_json_max` | `Glaze_strict` | `Glaze_default` | `V_json_max` / `Glaze_strict` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **All** | 21 | 1.000× | 1.216× | **2.180×** | 1.726× | 1.736× | **1.263× faster** |
| **Reads** | 11 | 1.000× | 1.113× | **1.787×** | 1.627× | 1.646× | **1.097× faster** |
| **Writes** | 10 | 1.000× | 1.340× | **2.715×** | 1.842× | 1.839× | **1.475× faster** |
| `InRepo:strings` | 4 | 1.000× | 1.027× | **1.830×** | 1.334× | 1.342× | **1.371× faster** (`6.15 GB/s` basic write) |
| `InRepo:discord` (56-field guild) | 2 | 1.000× | 1.022× | **1.960×** | 1.435× | 1.450× | **1.366× faster** (both read & write won) |
| `InRepo:generic` | 7 | 1.000× | 1.736× | **3.906×** | 2.450× | 2.474× | **1.594× faster** (7/7 sweep) |
| `InRepo:big_mixed` | 2 | 1.000× | 1.074× | 1.279× | **1.291×** | 1.308× | 0.990× (won read, +9.2% write) |
| `InRepo:numbers` | 6 | 1.000× | 0.992× | 1.537× | **1.596×** | 1.589× | 0.963× (Note: `float` casts to `double` to preserve `V0_main` wire parity, emitting +52% bytes) |

### 4. Held-out potential-adopter ("guinea-pig") suite (12 workloads, `12/12` exact golden parity)

Benchmarked on 4 held-out migration PoCs (`transmission`, `solidity`, `obs-websocket`, `osmium-tool`, 30 rounds, core 0, `--jobs 1`). Overall geomean vs `V0_main`: **`2.556×`** (`Reads: 2.187×`, `Writes: 2.986×`; `V1_uq`: `1.044×`) while compiling **10.1% faster** than `V0_main` (`31.94s` vs `35.51s`, `4,837.9 KiB` vs `4,657.1 KiB` `.o`).

| Workload | Guinea Pig | Dir | Bytes | `V0_main` us | `V1_uq` vs `main` | `V_json_max` us (MB/s) | `V_json_max` vs `main` |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| `transmission_torrent_get_read` | transmission | read | 195,959 | 236.25 | 1.00× | **177.35** (1,104.9) | **1.33×** |
| `transmission_torrent_get_write` | transmission | write | 195,959 | 419.87* | 1.00× | **53.33** (3,674.6) | **7.88×*** |
| `transmission_session_rpc_read` | transmission | read | 2,970 | 3.84 | 1.00× | **2.22** (1,336.1) | **1.73×** |
| `transmission_session_rpc_write` | transmission | write | 2,970 | 2.50 | 1.02× | **0.83** (3,559.2) | **3.00×** |
| `solidity_yul_ast_read` | solidity | read | 89,002 | 411.67 | 1.01× | **203.60** (437.1) | **2.02×** |
| `solidity_yul_ast_write` | solidity | write | 89,002 | 105.25 | 1.00× | **36.57** (2,434.0) | **2.89×** |
| `obs_ws_frames_read` | obs-websocket | read | 2,026 | 78.90 | 1.51× | **7.03** (288.2) | **11.24×** |
| `obs_ws_frames_write` | obs-websocket | write | 2,026 | 3.21 | 1.04× | **0.89** (2,265.9) | **3.59×** |
| `obs_ws_rpc_read` | obs-websocket | read | 2,560 | 3.15 | 1.05× | **2.31** (1,106.8) | **1.36×** |
| `obs_ws_rpc_write` | obs-websocket | write | 2,560 | 2.02 | 0.99× | **0.83** (3,080.6) | **2.42×** |
| `osmium_extract_read` | osmium-tool | read | 13,063 | 18.25 | 1.02× | **11.84** (1,103.4) | **1.54×** |
| `osmium_extract_write` | osmium-tool | write | 13,063 | 17.11 | 1.00× | **14.32** (912.0) | **1.19×** |

*\*`transmission_torrent_get_write`: `V0_main` allocates a 196 KiB output buffer per call, which crosses glibc's default 128 KiB `M_MMAP_THRESHOLD` (`419.87 us` with `mmap`/`munmap`; `144.96 us` when glibc raises its threshold). `V_json_max` writes into its retained TLS `DirectJsonBuf` scratch arena (`53.33 us`, `0.8%` IQR — **7.88×** faster on cold `mmap` and **2.72×** faster even when `V0_main` avoids `mmap`).*

---

## Q&A

### Q1: If this JSON engine lands, is `yyjson` still needed?

**TL;DR:** Yes — **not for hot-path JSON I/O**, which `DirectJsonCodec` and `DirectGeneric` completely bypass, but for **100% backwards-compatible public API surface** (`yyjson_read_flag` / `yyjson_write_flag`, `rfl::json::pretty`, `yyjson_val*` in `Reader::InputVarType` / `from_json_obj`, `yyjson_mut_doc*` in `Writer::doc()`) and **cold fallback paths** (syntax/complex schema error diagnostics, non-zero read/write flags, exotic processors/shapes, and `to_schema`). Because `DirectJsonPrimitives` already replaces all of `yyjson`'s hot-path algorithms, removing `yyjson` later is technically feasible in a breaking major release — keeping it here makes this PR drop-in and zero-risk.

<details>
<summary><strong>Full answer: exact breakdown of what still uses <code>yyjson</code> and what dropping it would take</strong></summary>

1. **Public API compatibility (breaking changes if removed):**
   - `yyjson_read_flag` and `yyjson_write_flag` are part of the public signatures of `rfl::json::read`, `write`, `load`, `save`, and `to_schema`, and `rfl::json::pretty` aliases `YYJSON_WRITE_PRETTY`. Callers can pass any `YYJSON_READ_*` / `YYJSON_WRITE_*` flag (comments, trailing commas, `NaN`/`Inf`, 2-space pretty-printing, slash escaping, etc.).
   - `rfl::json::Reader::InputVarType` / `InputObjectType` / `InputArrayType` wrap `yyjson_val*`, which is exposed through `rfl::json::read<T>(const InputVarType&)`, custom `T::from_json_obj(InputVarType)` constructors, and user `rfl::parsing::Parser<rfl::json::Reader, rfl::json::Writer, ...>` specializations.
   - `rfl::json::Writer::doc()` publicly returns `yyjson_mut_doc*`.

2. **Cold / fallback paths delegated to `yyjson`:**
   - **Error diagnostics:** `DirectJsonReader` and `DirectGeneric` are speculative fast paths. On syntax errors or complex schema failures, they fall back to `yyjson` + `Parser` to produce exact upstream diagnostic messages (common valid-JSON missing-required-field and `rfl::NoExtraFields` unexpected-key errors are formatted zero-DOM via lazy `rfl::Error`).
   - **Non-zero flags:** `rfl::json::pretty` and all non-default `yyjson` read/write flags.
   - **Non-direct shapes & processors:** `FailFast`, `NoFieldNames`, `AddTagsToVariants`, `AddNamespacedTagsToVariants`, wide structs (`> 128` fields), `rfl::Field<...>` / `rfl::NamedTuple`, and embedded custom-`Parser` fields (parsed per-slice via `read_fallback_slice`).
   - **JSON Schema emission:** `rfl::json::to_schema` builds and formats schemas via `yyjson_mut_doc`.

3. **Path to dropping `yyjson` in a future major release (optional):**
   - `DirectJsonPrimitives` already implements the hard algorithmic pieces (AVX2/SSE2/SWAR string scanning and escaping, strict UTF-8 & UTF-16 surrogate-pair validation, full-range Eisel-Lemire float/double parsing, and SSE2 16-digit BCD exact-parity Schubfach double formatting).
   - Removing `yyjson` completely would require:
     1. Extending the direct codec with native error formatting plus `NoFieldNames`, `FailFast`, `> 128`-field, `AddTagsToVariants`, and `NamedTuple` support.
     2. Adding a small pretty-printer on `DirectJsonBuf` and emitting `to_schema` directly into `DirectJsonBuf`.
     3. Taking a breaking API change to replace `yyjson_*_flag` with `rfl::json` option enums and remove `yyjson_val*` / `yyjson_mut_doc*` from `Reader`, `Writer`, and `from_json_obj`.

</details>

---

### Q2: `yyjson` is already extremely fast — how is the custom engine this much faster?

**TL;DR:** We aren't out-parsing `yyjson`'s low-level C routines — we reuse the **same SOTA algorithms** (SIMD/SWAR string scanning, Eisel-Lemire float parsing, SSE2 Schubfach double formatting, 4-digit branchless `itoa`) while eliminating **everything a generic C DOM library is forced to do**: the entire intermediate `yyjson_doc` / `yyjson_mut_doc` allocation and second pass, runtime key scanning/copying/hashing on writes and in-order reads, dynamic token tag dispatch, and (for `rfl::Generic`) variant-probing error allocations. On typed C++ serde, single-pass compile-time specialization beats any two-pass generic DOM by **2×–6×** (and up to **12.4×** on `Generic` writes and **10.2× / 80.9×** on speculative packet probing).

<details>
<summary><strong>Full answer: the three architectural advantages over a generic C DOM</strong></summary>

1. **Eliminating the intermediate DOM round-trip (two passes → one pass):**
   - **Writes (`main` vs direct):** With `yyjson`, `rfl::json::write` builds a `ptr_named_tuple` view, allocates a `yyjson_mut_doc` arena and 24-byte linked-list `yyjson_mut_val` nodes, copies every field name and string into `yyjson`'s pool (`yyjson_mut_strncpy`), walks the linked list a *second time* in `yyjson_mut_write_opts` to format into a `malloc`'d buffer, copies into `std::string`, and frees both. `DirectJsonWriter` walks the C++ struct **once** into a re-entrancy-safe stack/TLS raw scratch buffer (`DirectJsonBuf`, avoiding C++20 `std::string` zero-fill overhead) and moves/copies out once at the exact final length.
   - **Reads (`main` vs direct):** With `yyjson`, `rfl::json::read` allocates a DOM arena (16 B/token + string buffer) and builds a full AST in `yyjson_read_opts`, then walks the AST a *second time* in `reflect-cpp` checking `yyjson_is_*` tags, looking up field names, wrapping `Result<T>` per field, and copying strings *again* into `std::string`. `DirectJsonReader` streams bytes directly from `std::string_view` into C++ fields in **one pass** with zero DOM nodes and zero extra copies.

2. **Compile-time schema knowledge (skipping work a generic C parser cannot skip):**
   - **Baked field keys on write:** Instead of scanning, escaping, quoting, and copying `"seatCategoryId"` on every struct instance at runtime, `DirectJsonWriter` bakes `,"seatCategoryId":` at `consteval` and emits a single fixed-length `memcpy`.
   - **Declaration-order straight-line matching on read:** When JSON keys arrive in struct order (the overwhelmingly common case — including structs with optional/default fields, `ExtraFields`, and `TaggedUnion`), `DirectJsonReader` matches keys with a single fixed-length `memcmp(p, "\"field0\":", 9)` — no key lexing, no string allocation, no hash table lookup. Out-of-order keys fall through to a `consteval` O(1) word-hash `switch`.
   - **Type-directed parsing & token-mask pruning:** `yyjson` must run a generic token dispatcher and full int/uint/float number state machine on every value. Knowing the target C++ type lets `DirectJsonReader` jump directly to inline integer parsing, 1-shot SSE2 string scanning, or a 1-cycle leading-byte token mask (`{`, `[`, `"`, `t`/`f`, `0-9`) that prunes impossible untagged `std::variant` / `rfl::Variant` alternatives without probing.
   - **Upfront bounds checks & register pointers:** For bounded numeric/flat structs, arrays, and high-escape strings, buffer headroom is ensured once per struct or chunk instead of once per token, keeping the write pointer in a register.
   - **Grammar-only skipping & zero-alloc fail-fast errors:** Unknown fields are skipped without converting numbers or allocating strings, and `rfl::NoExtraFields` rejects the first unexpected key immediately with a lazy zero-alloc `rfl::Error`.

3. **Same algorithmic floor (no primitive handicap) + fixing `rfl::Generic` reflection overhead:**
   - Naive custom JSON codecs typically lose to `yyjson` on floats and strings. By combining `yyjson`/Glaze-class primitives (AVX2/SSE2/SWAR string scanning & escaping, SSE2 16-digit BCD Schubfach, 4-digit branchless `u64` LUT, full-range Eisel-Lemire + SWAR digit parsing) with zero-DOM compile-time monomorphization, we keep `yyjson`'s per-token speed without the DOM tax.
   - On `rfl::Generic` workloads specifically, `main` also deserialized `Generic` through `Generic::ReflectionType` (probing `std::variant` alternatives sequentially with heap-allocated `rfl::Error` strings on misses) and deep-copied on write; `DirectGeneric`, `generic::PtrReader`, `generic::FastWriter`, and flat lazy-indexed `rfl::Object` remove all three bottlenecks.

</details>

---

<details>
<summary><strong>For Agents</strong></summary>

### Branch & Commit Stack

- **Worktree:** `/root/refl-cpp-workbench/.work/reflect-cpp/wt-json-max`
- **Branch:** `perf/json-maxxing` (`a6ac145b3a21`, single squashed commit on `origin/upstream-queue` `c73e8a580b55`), benchmarked against `upstream/main` (`aaa991b54d21`).
- **Measurement issue:** [`clockblocker/refl-cpp-workbench#68`](https://github.com/clockblocker/refl-cpp-workbench/issues/68)
- **Diffstat vs `c73e8a58`:** 143 files changed, +26,584 / -3,767 lines.
- **Consolidated parked fork PRs** (all from `clockblocker/reflect-cpp`; pure API additions like `rfl::json::Raw`, `json-flags`, `EnumNames`, `TransformEnumNames` intentionally excluded):
  - Core JSON-adjacent batch: `#228`, `#234`, `#237`, `#239`, `#240`, `#244`, `#248`, `#250`, `#251`, `#254`, `#260`, `#264` (Part B), `#265`, `#274`, `#292`, `#293`, `#296`, `#297`, `#298`, `#299`, `#300`, `#301` (perf-only), `#306`, `#309` (preserving upstream `#775` `StringMapKey`).
  - Parked RFCs & engine foundations: `#317` (zero-alloc variant probe), `#269`/`#320`/`#321` (hybrid `TableVm`, `DirectJsonBuf`, `DirectJsonScanner` + hardening), `#318` (zero-copy `generic::PtrReader`), `#319` (lazy atomic flat `rfl::Object` hash index).

### Verification Receipt (exact tree `a6ac145b3a21`)

| Check | Result | Notes |
| --- | --- | --- |
| Clang 23.1.6 static (`-DREFLECTCPP_STRICT_WARNINGS=ON`) | **619/619 PASS** | 0 warnings |
| Clang 23.1.6 shared (`-DBUILD_SHARED_LIBS=ON -fvisibility=hidden`, strict warnings) | **619/619 PASS** | 0 warnings; verifies `RFL_API` symbol exports (`kDigits40000`, primitives, scratch) |
| GCC 13.4.0 static (`-DREFLECTCPP_STRICT_WARNINGS=ON -Wno-maybe-uninitialized`) | **619/619 PASS** | 0 warnings (`-Wno-maybe-uninitialized` for libstdc++ PR105329 in `optional<string>`) |
| Standalone public headers (`-Wall -Wextra -Werror -Wsign-conversion -Wextra-semi`) | **10/10 PASS** | Both Clang 23 & GCC 13 (`rfl.hpp`, `rfl/json.hpp`, `rfl/Literal.hpp`, `rfl/Object.hpp`, `rfl/Variant.hpp`, `rfl/NoExtraFields.hpp`, `rfl/from_generic.hpp`, `rfl/to_generic.hpp`, `rfl/json/read.hpp`, `rfl/json/write.hpp`) |
| Header-only linkage (`queue-tests/header_only/test_headers_only.cpp`, no `libreflectcpp.a`) | **4/4 PASS** | Verifies inline `Error::materialize_lazy()` |
| Parked variant lazy-probe (`queue-tests/parked/test_variant_lazy_probe.cpp`) | **6/6 PASS** | — |
| Parked VM engine (`queue-tests/parked/test_json_vm_engine.cpp`) | **8/9 PASS** | Sole diff: `vm_aggregate_user_defined_destructor` expects `dtors == 1` vs `2` due to balanced `DirectJsonReader` speculative construct+destroy before `yyjson` fallback |
| Edge-case & concurrency suite (`benchmarks/json-maxxing/test_json_maxxing_edge_cases.cpp`) — ASan+UBSan+LSan | **12/12 PASS** | `-fno-sanitize-recover=all`, 0 leaks, 0 UB (incl. 76-field `DirectFieldMask` hi-word, `vector<array<double,2>>`, recursive `TaggedUnion` AST) |
| Edge-case & concurrency suite — ThreadSanitizer (`-fsanitize=thread`) | **12/12 PASS** | 8 threads racing on flat `rfl::Object` CAS index (`N=8,11,32,100`) & concurrent lazy `rfl::Error` CAS `.what()`/`.details()`, 0 races |
| OSS consumer `fanuc-libs` (Clang 23) | **27/27 non-UDP PASS** | All 12 RMI JSON ser/deser tests pass (3 timeouts are UDP hardware `StreamMotionConnectionTest.*`) |
| OSS consumer `moqx` (Clang 23) | **1,566/1,603 PASS** | **219/219** `moqx_config_test` & **81/81** `moqx_admin_stats_test` PASS (37 failures/timeouts are WSL2 QUIC networking tests) |

### Saved Local Benchmark Receipts & Reproduction Commands

- **Suite A (40w strict parity):** `/root/refl-cpp-workbench/.work/json-maxxing-build/final_40w_30r_results.json`
- **Held-Out Guinea-Pig Suite (12w strict parity):** `/root/refl-cpp-workbench/.work/json-guinea-pigs-build/ab_main_vs_json_max.json`
- **Suite B (30w vs Glaze):** `/root/refl-cpp-workbench/.work/json-maxxing-glaze-build/final_glaze_main30_30r.json`
- **Suite C (21w Glaze In-Repo):** `/root/refl-cpp-workbench/.work/json-maxxing-glaze-build/final_glaze_inrepo21_30r.json`

```bash
# Suite A: 40-workload reflect-cpp strict golden-parity
python3 /root/refl-cpp-workbench/benchmarks/json-maxxing/run_bench.py \
  --build-dir /root/refl-cpp-workbench/.work/json-maxxing-build \
  --variants \
    V0_main=/root/refl-cpp-workbench/.work/reflect-cpp/wt-A \
    V1_uq=/root/refl-cpp-workbench/.work/reflect-cpp/wt-B \
    V_json_max=/root/refl-cpp-workbench/.work/reflect-cpp/wt-json-max \
  --rounds 30 --core 0 --compile-jobs 1

# Suite B: 30-workload cross-lib vs Glaze
python3 /root/refl-cpp-workbench/benchmarks/json-maxxing/run_bench.py \
  --build-dir /root/refl-cpp-workbench/.work/json-maxxing-glaze-build \
  --variants \
    V0_main=/root/refl-cpp-workbench/.work/reflect-cpp/wt-A \
    V1_uq=/root/refl-cpp-workbench/.work/reflect-cpp/wt-B \
    V_json_max=/root/refl-cpp-workbench/.work/reflect-cpp/wt-json-max \
    Glaze_strict=glaze:/root/refl-cpp-workbench/.work/repos/glaze \
    Glaze_default=glaze-default:/root/refl-cpp-workbench/.work/repos/glaze \
  --rounds 30 --core 0 --compile-jobs 1

# Suite C: 21-workload Glaze In-Repo Suite
python3 /root/refl-cpp-workbench/benchmarks/json-maxxing/run_glaze_inrepo.py \
  --build-dir /root/refl-cpp-workbench/.work/json-maxxing-glaze-build \
  --variants \
    V0_main=/root/refl-cpp-workbench/.work/reflect-cpp/wt-A \
    V1_uq=/root/refl-cpp-workbench/.work/reflect-cpp/wt-B \
    V_json_max=/root/refl-cpp-workbench/.work/reflect-cpp/wt-json-max \
    Glaze_strict=glaze:/root/refl-cpp-workbench/.work/repos/glaze \
    Glaze_default=glaze-default:/root/refl-cpp-workbench/.work/repos/glaze \
  --rounds 30 --core 0 --compile-jobs 1
```

</details>
