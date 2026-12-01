**Problem:** Deserializing structs with `> 4` fields expanded a linear fold expression comparing every field name in sequence, duplicating lookup code across every format, processor, and wrapper combination.

```text
Lookup strategy (> 4 fields, table keyed solely on field names):
  1. Sequential cursor hint -> O(1) fast path when keys arrive in declaration order
  2. Cold fallback          -> linear scan (<= 8) or constexpr-heapsorted binary search (> 8)

Measured vs main (3-run interleaved medians, combined with 7003ead7 & effb0f7c):
  Wide structs (32/64/128f): Clang Release -74.94% .o (4.44M->1.11M), -20.0% wall, -12.29% RSS
                             Clang Debug   -32.4% .o, -17.0% wall | GCC Release -31.4% .o, -7.7% wall
  Real OSS TUs: slang-server SlangServer.cpp -15.0% .o / -6.1% wall (Config.cpp -46.1% .o);
                moqx Loader.cpp -17.5% .o; fanuc-libs -27.1% .o / -9.9% wall; wolf -19.4% .o
  JSON runtime: Clang Record2 +10.15%, citm_read +4.54% | GCC Record2 +22.76%, Record16 +14.20%, BM_licenses -12.01%
```

- Shares one lookup table per field-name list across wrappers (like `rfl::Description`) and formats; leaves `<= 4`-field structs and positional reads unchanged.
- Uses an inline `constexpr` heapsort (portable to older `libc++`), preserves exact `ExtraFields`/`NoExtraFields`/duplicate-key semantics, and builds on `effb0f7c` (measurements in [refl-cpp-workbench#34](https://github.com/clockblocker/refl-cpp-workbench/issues/34)).
