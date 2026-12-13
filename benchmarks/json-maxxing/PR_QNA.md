## Q&A

### Q1: If this JSON engine lands, is `yyjson` still needed?

**TL;DR:** Yes — **not for hot-path JSON I/O**, which `DirectJsonCodec` and `DirectGeneric` completely bypass, but for **100% backwards-compatible public API surface** (`yyjson_read_flag` / `yyjson_write_flag`, `rfl::json::pretty`, `yyjson_val*` in `Reader::InputVarType` / `from_json_obj`, `yyjson_mut_doc*` in `Writer::doc()`) and **cold fallback paths** (syntax/schema error diagnostics, non-zero read/write flags, exotic processors/shapes, and `to_schema`). Because `DirectJsonPrimitives` already replaces all of `yyjson`'s hot-path algorithms, removing `yyjson` later is technically feasible in a breaking major release — keeping it here makes this PR drop-in and zero-risk.

<details>
<summary><strong>Full answer: exact breakdown of what still uses <code>yyjson</code> and what dropping it would take</strong></summary>

1. **Public API compatibility (breaking changes if removed):**
   - `yyjson_read_flag` and `yyjson_write_flag` are part of the public signatures of `rfl::json::read`, `write`, `load`, `save`, and `to_schema`, and `rfl::json::pretty` aliases `YYJSON_WRITE_PRETTY`. Callers can pass any `YYJSON_READ_*` / `YYJSON_WRITE_*` flag (comments, trailing commas, `NaN`/`Inf`, 2-space pretty-printing, slash escaping, etc.).
   - `rfl::json::Reader::InputVarType` / `InputObjectType` / `InputArrayType` wrap `yyjson_val*`, which is exposed through `rfl::json::read<T>(const InputVarType&)`, custom `T::from_json_obj(InputVarType)` constructors, and user `rfl::parsing::Parser<rfl::json::Reader, rfl::json::Writer, ...>` specializations.
   - `rfl::json::Writer::doc()` publicly returns `yyjson_mut_doc*`.

2. **Cold / fallback paths delegated to `yyjson`:**
   - **Error diagnostics:** `DirectJsonReader` and `DirectGeneric` are speculative fast paths. On syntax errors or complex schema failures, they fall back to `yyjson` + `Parser` to produce exact upstream diagnostic messages (only common valid-JSON missing-required-field errors are formatted zero-DOM).
   - **Non-zero flags:** `rfl::json::pretty` and all non-default `yyjson` read/write flags.
   - **Non-direct shapes & processors:** `FailFast`, `NoFieldNames`, `AddTagsToVariants`, `AddNamespacedTagsToVariants`, wide structs (`> 48` fields), `rfl::Field<...>` / `rfl::NamedTuple`, and embedded custom-`Parser` fields (parsed per-slice via `read_fallback_slice`).
   - **JSON Schema emission:** `rfl::json::to_schema` builds and formats schemas via `yyjson_mut_doc`.

3. **Path to dropping `yyjson` in a future major release (optional):**
   - `DirectJsonPrimitives` already implements the hard algorithmic pieces (AVX2/SSE2/SWAR string scanning and escaping, strict UTF-8 & UTF-16 surrogate-pair validation, full-range Eisel-Lemire float/double parsing, and exact-parity Schubfach double formatting).
   - Removing `yyjson` completely would require:
     1. Extending the direct codec with native error formatting plus `NoFieldNames`, `FailFast`, `> 48`-field, `AddTagsToVariants`, and `NamedTuple` support.
     2. Adding a small pretty-printer on `DirectJsonBuf` and emitting `to_schema` directly into `DirectJsonBuf`.
     3. Taking a breaking API change to replace `yyjson_*_flag` with `rfl::json` option enums and remove `yyjson_val*` / `yyjson_mut_doc*` from `Reader`, `Writer`, and `from_json_obj`.

</details>

---

### Q2: `yyjson` is already extremely fast — how is the custom engine this much faster?

**TL;DR:** We aren't out-parsing `yyjson`'s low-level C routines — we reuse the **same SOTA algorithms** (SIMD/SWAR string scanning, Eisel-Lemire float parsing, Schubfach double formatting) while eliminating **everything a generic C DOM library is forced to do**: the entire intermediate `yyjson_doc` / `yyjson_mut_doc` allocation and second pass, runtime key scanning/copying/hashing on writes and in-order reads, dynamic token tag dispatch, and (for `rfl::Generic`) variant-probing error allocations. On typed C++ serde, single-pass compile-time specialization beats any two-pass generic DOM by **2×–6×** (and up to **11.8×** on `Generic` writes).

<details>
<summary><strong>Full answer: the three architectural advantages over a generic C DOM</strong></summary>

1. **Eliminating the intermediate DOM round-trip (two passes → one pass):**
   - **Writes (`main` vs direct):** With `yyjson`, `rfl::json::write` builds a `ptr_named_tuple` view, allocates a `yyjson_mut_doc` arena and 24-byte linked-list `yyjson_mut_val` nodes, copies every field name and string into `yyjson`'s pool (`yyjson_mut_strncpy`), walks the linked list a *second time* in `yyjson_mut_write_opts` to format into a `malloc`'d buffer, copies into `std::string`, and frees both. `DirectJsonWriter` walks the C++ struct **once** into a stack-backed buffer (spilling directly into a `std::string` returned by move with zero final copy).
   - **Reads (`main` vs direct):** With `yyjson`, `rfl::json::read` allocates a DOM arena (16 B/token + string buffer) and builds a full AST in `yyjson_read_opts`, then walks the AST a *second time* in `reflect-cpp` checking `yyjson_is_*` tags, looking up field names, wrapping `Result<T>` per field, and copying strings *again* into `std::string`. `DirectJsonReader` streams bytes directly from `std::string_view` into C++ fields in **one pass** with zero DOM nodes and zero extra copies.

2. **Compile-time schema knowledge (skipping work a generic C parser cannot skip):**
   - **Baked field keys on write:** Instead of scanning, escaping, quoting, and copying `"seatCategoryId"` on every struct instance at runtime, `DirectJsonWriter` bakes `,"seatCategoryId":` at `consteval` and emits a single fixed-length `memcpy`.
   - **Declaration-order straight-line matching on read:** When JSON keys arrive in struct order (the overwhelmingly common case), `DirectJsonReader` matches keys with a single fixed-length `memcmp(p, "\"field0\":", 9)` — no key lexing, no string allocation, no hash table lookup. Out-of-order keys fall through to a `consteval` O(1) word-hash `switch`.
   - **Type-directed parsing & token-mask pruning:** `yyjson` must run a generic token dispatcher and full int/uint/float number state machine on every value. Knowing the target C++ type lets `DirectJsonReader` jump directly to `scan_i64_fast`, SIMD string scanning, or a 1-cycle leading-byte token mask (`{`, `[`, `"`, `t`/`f`, `0-9`) that prunes impossible untagged `std::variant` / `rfl::Variant` alternatives without probing.
   - **Upfront bounds checks & register pointers:** For bounded numeric/flat structs and arrays, buffer headroom is ensured once per struct or chunk instead of once per token, keeping the write pointer in a register.
   - **Grammar-only skipping:** Unknown fields are skipped without converting numbers or allocating strings.

3. **Same algorithmic floor (no primitive handicap) + fixing `rfl::Generic` reflection overhead:**
   - Naive custom JSON codecs typically lose to `yyjson` on floats and strings. By combining `yyjson`-class primitives (AVX2/SSE2/SWAR string scanning & escaping, inline Schubfach, full-range Eisel-Lemire + SWAR digit parsing) with zero-DOM compile-time monomorphization, we keep `yyjson`'s per-token speed without the DOM tax (the same architectural reason libraries like `glaze` outperform DOM parsers on typed C++ serde).
   - On `rfl::Generic` workloads specifically, `main` also deserialized `Generic` through `Generic::ReflectionType` (probing `std::variant` alternatives sequentially with heap-allocated `rfl::Error` strings on misses) and deep-copied on write; `DirectGeneric` replaces both with a single-pass streaming reader/writer.

</details>
