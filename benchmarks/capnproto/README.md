# Cap'n Proto Benchmark: `rfl::capnproto` vs Native Generated Cap'n Proto

Standalone benchmark comparing `reflect-cpp`'s Cap'n Proto backend (`rfl::capnproto`) against native generated Cap'n Proto C++ (`capnp compile -oc++`) on a realistic multi-megabyte hierarchical record & numeric-series workload (`LogisticsBatch` + `FlatReadingsBatch`).

## Data Model

- **`LogisticsBatch`**:
  - `FacilityHeader`: metadata strings, shift bounds, and `std::map<std::string, std::string>` labels.
  - `catalog`: interned dictionary (`std::vector<CatalogEntry>`) referenced by integer index.
  - `lanes`: grouped per-lane streams (`std::vector<LaneBatch>`), each holding:
    - `records`: high-volume `std::vector<ParcelEvent>` with 64-bit IDs, parent links, timestamps/dwells, enums, doubles, booleans, optional strings (`std::optional<std::string>`), 3-way `std::variant` payloads, and nested `std::vector<KeyVal>` tags.
    - `readings`: dense numeric `std::vector<BeltReading>` series.
- **`FlatReadingsBatch`**:
  - Pure numeric struct list (`std::vector<BeltReading>`) to isolate `capnp::DynamicStruct` field-dispatch overhead from optionals, variants, and nested strings.

## Scales

| Scale | Lanes | Records | Lane Readings | Flat Readings |
| :--- | ---: | ---: | ---: | ---: |
| `small` | 4 | 2,000 | 4,000 | 20,000 |
| `medium` | 8 | 25,000 | 50,000 | 150,000 |
| `large` | 16 | 150,000 | 300,000 | 500,000 |
| `xl` | 16 | 350,000 | 700,000 | 1,000,000 |

`large` and `xl` produce multi-megabyte payloads even after `gzip -1` compression. `xl` also exceeds Cap'n Proto's default 64 MiB `ReaderOptions::traversalLimitInWords`, exposing how `rfl::capnproto::read` behaves when `ReaderOptions` cannot be customized.

## Build & Run

```bash
cmake -S benchmarks/capnproto -B .work/builds/capnproto-bench -G Ninja \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER=clang++ \
  -DWORKBENCH_REFLECTCPP_DIR=.work/reflect-cpp/wt-A \
  -DCMAKE_PREFIX_PATH=.work/builds/tmp-algo-vcpkg/installed/x64-linux

cmake --build .work/builds/capnproto-bench -j

# Correctness & cross-codec digest verification
.work/builds/capnproto-bench/wb_capnproto_bench --verify --scale small

# Full benchmark across all scales (with machine-readable JSON)
.work/builds/capnproto-bench/wb_capnproto_bench --bench --scale all --json
```
