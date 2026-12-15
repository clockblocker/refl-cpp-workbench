## Q&A

### Q1: If this JSON engine lands, is `yyjson` still needed?

**TL;DR:** **Not really** — it is kept here for **100% backwards-compatible public API surface** (`yyjson_read_flag` / `yyjson_write_flag`, `rfl::json::pretty`, `yyjson_val*` in `Reader::InputVarType` / `from_json_obj`, `yyjson_mut_doc*` in `Writer::doc()`) and **cold fallback paths** (syntax/complex-schema diagnostics, non-zero read/write flags, exotic processors/shapes, and `to_schema`), but it could be removed in a future breaking major release. Keeping it here makes [`clockblocker/reflect-cpp#335`](https://github.com/clockblocker/reflect-cpp/pull/335) (and its 3 small follow-up PRs [`#351`](https://github.com/clockblocker/reflect-cpp/pull/351)–[`#353`](https://github.com/clockblocker/reflect-cpp/pull/353)) drop-in and zero-risk while `DirectJsonReader`, `DirectJsonWriter`, and `DirectGeneric` completely bypass `yyjson` on the hot path.

<details>
<summary><strong>Full answer: exact breakdown of what still uses <code>yyjson</code> and what dropping it would take</strong></summary>

1. **Public API compatibility (breaking changes if removed):**
   - `yyjson_read_flag` and `yyjson_write_flag` are part of the public signatures of `rfl::json::read`, `write`, `load`, `save`, and `to_schema`, and `rfl::json::pretty` aliases `YYJSON_WRITE_PRETTY`. Callers can pass any `YYJSON_READ_*` / `YYJSON_WRITE_*` flag (comments, trailing commas, `NaN`/`Inf`, 2-space pretty-printing, slash escaping, etc.).
   - `rfl::json::Reader::InputVarType` / `InputObjectType` / `InputArrayType` wrap `yyjson_val*`, which is exposed through `rfl::json::read<T>(const InputVarType&)`, custom `T::from_json_obj(InputVarType)` constructors, and user `rfl::parsing::Parser<rfl::json::Reader, rfl::json::Writer, ...>` specializations.
   - `rfl::json::Writer::doc()` publicly returns `yyjson_mut_doc*`.

2. **Cold / fallback paths delegated to `yyjson`:**
   - **Error diagnostics:** `DirectJsonReader` and `DirectGeneric` are speculative fast paths. On syntax errors or complex schema failures, they fall back to `yyjson` + `Parser` to produce exact upstream diagnostic messages; valid-JSON missing-required-field errors and `rfl::NoExtraFields` unexpected-key errors are formatted zero-DOM via lazy `rfl::Error` in Stack +3 [`clockblocker/reflect-cpp#353`](https://github.com/clockblocker/reflect-cpp/pull/353) (plain `rfl::NoExtraFields` validates full syntax and collects all errors in one pass; adding `rfl::FailFast` aborts immediately on the first unexpected key without scanning the remaining payload on the default `flag == 0` direct JSON fast path for eligible root structs).
   - **Non-zero flags:** `rfl::json::pretty` and all non-default `yyjson` read/write flags.
   - **Non-direct shapes & processors:** `NoFieldNames`, `AddTagsToVariants`, `AddNamespacedTagsToVariants`, `AllowRawPtrs` (on reads; supported directly on writes), wide structs (`> 128` fields), `rfl::Field<...>` / `rfl::NamedTuple`, and embedded custom-`Parser` fields (parsed per-slice via `read_fallback_slice` or routed through `yyjson_mut_doc` on writes).
   - **JSON Schema emission:** `rfl::json::to_schema` builds and formats schemas via `yyjson_mut_doc`.

3. **Path to dropping `yyjson` in a future major release (optional):**
   - `rfl::internal::numconv` ([`clockblocker/reflect-cpp#350`](https://github.com/clockblocker/reflect-cpp/pull/350)) and `DirectJsonPrimitives` ([`clockblocker/reflect-cpp#335`](https://github.com/clockblocker/reflect-cpp/pull/335)) already implement the hard algorithmic pieces (AVX2/SSE2/NEON/SWAR string scanning and escaping, strict UTF-8 & UTF-16 surrogate-pair validation, full-range Eisel-Lemire float/double parsing, and exact-parity Schubfach double formatting).
   - Removing `yyjson` completely would require:
     1. Extending `DirectJsonReader` / `DirectJsonWriter` with native syntax/multi-error diagnostics plus `NoFieldNames`, `> 128`-field, `AddTagsToVariants`, and `NamedTuple` support.
     2. Adding a small pretty-printer on `DirectJsonBuf` and emitting `to_schema` directly into `DirectJsonBuf`.
     3. Taking a breaking API change to replace `yyjson_*_flag` with `rfl::json` option enums and remove `yyjson_val*` / `yyjson_mut_doc*` from `Reader`, `Writer`, and `from_json_obj`.

</details>

---

### Q2: `yyjson` is already extremely fast — how is the custom engine this much faster?

**TL;DR:** We aren't out-parsing `yyjson`'s low-level C routines — we reuse the **same SOTA algorithms** (SIMD/SWAR string scanning & escaping, Eisel-Lemire float parsing, compact scalar `kDigits200` Schubfach double formatting, 4-digit branchless `itoa`) while eliminating **everything a generic C DOM library is forced to do**: the entire intermediate `yyjson_doc` / `yyjson_mut_doc` allocation and second pass, runtime key scanning/copying/hashing on writes and in-order reads, dynamic token tag dispatch, and (for `rfl::Generic`) variant-probing error allocations. On typed C++ serde, single-pass compile-time specialization beats any two-pass generic DOM by **2×–6×** (and up to **11.89×** on `Generic` writes, **12.89×** on `obs-websocket` frames, and **11.29×** default / **81.3×** vs `main` `NoExtraFields` on FANUC packet probing).

<details>
<summary><strong>Full answer: the three architectural advantages over a generic C DOM</strong></summary>

1. **Eliminating the intermediate DOM round-trip (two passes → one pass):**
   - **Writes (`main` vs direct):** With `yyjson`, `rfl::json::write` builds a `ptr_named_tuple` view, allocates a `yyjson_mut_doc` arena and 24-byte linked-list `yyjson_mut_val` nodes, copies every field name and string into `yyjson`'s pool (`yyjson_mut_strncpy`), walks the linked list a *second time* in `yyjson_mut_write_opts` to format into a `malloc`'d buffer, copies into `std::string`, and frees both. `DirectJsonWriter` walks the C++ struct **once** into a single-frame `DirectJsonBuf`: `rfl::json::write(obj, out)` binds and writes **directly** into reused non-aliasing `out.data()` when `out.size() >= 4096` (with capped incremental growth, spilling out-of-capacity growth to raw TLS scratch and finalizing once via legal C++23 `resize_and_overwrite` / C++20 `assign` — avoiding both C++23 UB and libstdc++ 2× capacity doubling — or trimming steady-state writes via a 2-instruction iterator-range `erase`), while 1-arg `write(obj)` and small (`< 4096 B`), empty, or directly-aliased (`write(s, s)`) outputs stage in `alignas(64) stack_[4096]` or a re-entrancy-safe TLS scratch buffer (`+2048 B` offset to avoid 4K-aliasing on `memcpy`).
   - **Reads (`main` vs direct):** With `yyjson`, `rfl::json::read` allocates a DOM arena (16 B/token + string buffer) and builds a full AST in `yyjson_read_opts`, then walks the AST a *second time* in `reflect-cpp` checking `yyjson_is_*` tags, looking up field names, wrapping `Result<T>` per field, and copying strings *again* into `std::string`. `DirectJsonReader` streams bytes directly from `std::string_view` into C++ fields in **one pass** with zero DOM nodes and zero extra copies.

2. **Compile-time schema knowledge (skipping work a generic C parser cannot skip):**
   - **Baked field keys on write:** Instead of scanning, escaping, quoting, and copying `"seatCategoryId"` on every struct instance at runtime, `DirectJsonWriter` bakes `,"seatCategoryId":` at `consteval` and emits a single fixed-length `memcpy`.
   - **Declaration-order straight-line matching on read:** When JSON keys arrive in struct order (the overwhelmingly common case — including structs with optional/default fields, `ExtraFields`, and `TaggedUnion`), `DirectJsonReader` matches keys with a single fixed-length `memcmp(p, "\"field0\":", 9)` — no key lexing, no string allocation, no hash table lookup. Out-of-order keys fall through to a `consteval` open-addressed `.rodata` hash table (`kHashTable` in `DirectJsonKeyHash`).
   - **Type-directed parsing & token-mask pruning:** `yyjson` must run a generic token dispatcher and full int/uint/float number state machine on every value. Knowing the target C++ type lets `DirectJsonReader` jump directly to inline integer parsing, 1-shot SIMD/SWAR string scanning, or a 1-cycle leading-byte token mask (`{`, `[`, `"`, `t`/`f`, `0-9`) that prunes impossible untagged `std::variant` / `rfl::Variant` alternatives without probing.
   - **Upfront bounds checks & register pointers (Stack +2 [`#352`](https://github.com/clockblocker/reflect-cpp/pull/352)):** For bounded numeric/flat structs, arrays, and high-escape strings, buffer headroom is ensured once per struct or chunk instead of once per token, keeping the write pointer in a register.
   - **Grammar-only skipping & zero-alloc fail-fast errors (Stack +3 [`#353`](https://github.com/clockblocker/reflect-cpp/pull/353)):** Unknown fields are skipped without converting numbers or allocating strings. Plain `rfl::NoExtraFields` validates full syntax and accumulates unexpected/missing-field errors zero-DOM in one pass (`13.73 us`, `5.16×` vs `main`, `3.14×` vs `V1_uq`); pairing with `rfl::FailFast` aborts immediately on the first unexpected key without scanning the remaining payload on the default `flag == 0` direct JSON fast path for eligible root structs (`0.87 us`, `10.39×` vs `main` `FailFast`, `81.3×` vs `main` `NoExtraFields`).

3. **Same algorithmic floor (no primitive handicap) + fixing `rfl::Generic` reflection overhead:**
   - Naive custom JSON codecs typically lose to `yyjson` on floats and strings. By combining `yyjson`-class primitives (AVX2/SSE2/NEON/SWAR string scanning & escaping, single-site scalar `kDigits200` Schubfach with branchless decimal placement, 4-digit branchless `u64` LUT, full-range Eisel-Lemire + SWAR digit parsing) with zero-DOM compile-time monomorphization, we keep `yyjson`'s per-token speed without the DOM tax.
   - On `rfl::Generic` workloads specifically, `main` also deserialized `Generic` through `Generic::ReflectionType` (probing `std::variant` alternatives sequentially with heap-allocated `rfl::Error` strings on misses) and linearly scanned `rfl::Object` keys; Stack +1 `DirectGeneric` ([`#351`](https://github.com/clockblocker/reflect-cpp/pull/351)) plus Layer 2 PRs [`#339`](https://github.com/clockblocker/reflect-cpp/pull/339)–[`#342`](https://github.com/clockblocker/reflect-cpp/pull/342) eliminate all three bottlenecks.

</details>
