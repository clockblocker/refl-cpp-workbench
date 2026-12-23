# 3-Tier External JSON Conformance & OSS Torture Guard Suite

External RFC 8259, `yyjson 0.12.0` (`_flag == 0`) differential parity, guard-page, IEEE-754, OSS/JSON-RPC 2.0, and Waves 1–4 regression guard suite for [`clockblocker/reflect-cpp#335`](https://github.com/clockblocker/reflect-cpp/pull/335) and its additive Stack `+1..+3` PRs (tracked in `clockblocker/refl-cpp-workbench#103`).

All differential oracle checks invoke `rfl::json::internal::read_yyjson_fallback<T, Ps...>(_json, 0)` and `rfl::json::internal::write_dom_str_fallback<T, Ps...>(_obj, 0)` directly — **never** `YYJSON_READ_ALLOW_BOM` (fixing oracle contamination bug `H1`).

## Architecture

| Tier | Entrypoint / Files | Budget | Coverage |
|---|---|---|---|
| **Tier 0** | `test_json_conformance_tier0.cpp` + `probes/*.cpp` | `< 50 ms`, ASan+UBSan clean | All 35 `nst/JSONTestSuite` `i_*` cases (6 accept / 29 reject), `simdjson`/`daw_json_link` malformed-inside-skipped-field matrix, `glaze` 26-case UTF-8 + Autobahn 15B tails + `simdjson` dense-escape `0..70` offset sweeps, POSIX `mmap` `PROT_NONE` guard-page `nnt` slices, ~120 hard floats + all 7,125 binary64/binary32 `2^e ± 1 ULP` shorter-interval writes + `LR-2` exact double check + `fr_FR.UTF-8` locale invariance, JSON-RPC 2.0 §7 + OSS torture structs (`clangd`, `lldb-dap`, `CMake`, `Silkworm`, `Godot`), wide 64/65/128/129-field structs, 1-byte `streambuf`, and explicit Waves 1–4 regressions (`B1`–`B7`, `H1`, `LR-1`, `W2-R1`–`W2-R5`, `R1`–`R4`, `LR-3`, `W3C-6`, `W3C-7`, `W3C-9`, `W3-A1`, `W4-1`). |
| **Tier 1** | `test_json_conformance_tier1.cpp` + `fixtures/yyjson_mit/` (611 MIT files, ~467 KB) | `< 200 ms` | Vendored `ibireme/yyjson` MIT corpus (`test_parsing` 319, `test_yyjson` 212, `test_roundtrip` 48, `test_transform` 22, `test_encoding` 10; **strictly excluding `test_checker/`**). Runs every file through `rfl::Generic` and 10 typed direct targets (`struct` w/ & w/o `ExtraFields`, `NoExtraFields`, `map`, `vector`, `variant`, `string`, `double`, `int64_t`, `uint64_t`) asserting exact `yyjson 0.12.0` (`_flag == 0`) parity. |
| **Tier 2** | `run_tier2_extended.py` + `test_json_conformance_tier2.cpp` | Nightly / extended | Offline ~410k `yyjson` `test_special_real` boundary doubles + on-demand `.work/conformance-cache/` datasets: `nigeltao/parse-number-fxx-test-data` (5.9M+ rows), `ibireme/yyjson/test/data/num/*.txt`, and `nlohmann` `all_unicode{,_ascii}.json` (all 1,112,064 Unicode scalar values). |

## Quick Start

```bash
# Tier 0 (inline conformance + guard-page + Waves 1-4 + compile probes) with ASan+UBSan
python3 benchmarks/json-maxxing/conformance/run_conformance.py \
    --reflect-cpp /path/to/reflect-cpp \
    --tier 0 --sanitizers --compiler clang++ --jobs 1 \
    --out /tmp/tier0_report.json

# Tier 1 (all 611 vendored MIT yyjson fixtures)
python3 benchmarks/json-maxxing/conformance/run_conformance.py \
    --reflect-cpp /path/to/reflect-cpp \
    --tier 1 --sanitizers --compiler clang++ --jobs 1 \
    --out /tmp/tier1_report.json

# Tier 0 + Tier 1 + Tier 2 (offline special_real + any cached datasets)
python3 benchmarks/json-maxxing/conformance/run_conformance.py \
    --reflect-cpp /path/to/reflect-cpp \
    --tier all --no-fetch --compiler g++ --jobs 1

# Tier 2 full nightly fetch + run (caches into .work/conformance-cache/)
python3 benchmarks/json-maxxing/conformance/run_tier2_extended.py \
    --reflect-cpp /path/to/reflect-cpp \
    --compiler clang++ --jobs 1 \
    --out /tmp/tier2_report.json
```

## Compile-Gated Regressions & Standalone Probes

Compile-time regressions (`LR-1` forward-declared `rfl::Skip<ImFont*>`, `W2-R4` Clang `operator<<` local struct, `W3C-6` `<rfl/json/internal/stream_io.hpp>` include order, `W3-A1` `std::map<std::string, const std::unique_ptr<int>>`, and `NEW-1` `rfl::DefaultVal`/`rfl::Box` wrapping a struct with `rfl::ExtraFields<T>`) live in `probes/` and are compiled and executed individually by `run_conformance.py` during Tier 0 so runtime checks still complete cleanly on pre-fix snapshots while surfacing compile-time failures explicitly in the JSON summary. You can also enable the inline macros inside Tier 0 directly via `--enable-compile-gated-tests` (or `-DRFL_CONFORMANCE_TEST_SKIP_INCOMPLETE`).

## Vendored Fixtures License

`fixtures/yyjson_mit/` contains **611** JSON test files copied from [`ibireme/yyjson`](https://github.com/ibireme/yyjson) (`test_parsing`, `test_yyjson`, `test_roundtrip`, `test_transform`, `test_encoding`) along with `fixtures/yyjson_mit/LICENSE` (MIT). `test_checker/` (json.org license) is strictly excluded and enforced by `T1-META`.

## Known Upstream `yyjson 0.12.0` Note (`LR-2`)

Vendored `yyjson 0.12.0` (`src/yyjson.c:3636-3641`) lacks upstream `ibireme/yyjson` PR `#314` (`>768`-digit decimal midpoint rounding fix), producing a 1-ULP difference vs exact IEEE-754 `std::from_chars` on `"1000000000000000090253369016319" + std::string(737, '9') + ".9e-737"`. Tier 0 asserts that `rfl::json::read<double>` produces the exact IEEE-754 double (`0x46293e5939a08cea`, `1e+30`) and logs the upstream `yyjson 0.12.0` 1-ULP diff until vendored `yyjson` is updated.
