**Problem:** `define_literal_t` (used by `TaggedUnion::PossibleTags`), `define_variant_t`, `define_tagged_union_t`, and `remove_fields_t` peeled type lists one element at a time in $O(K^2)$ template depth, spiking compiler memory and compile time on wide builder types.

```text
Before: O(K^2) linear recursive peeling across define_*_t and remove_fields_t
After:  O(1) fast paths for already-flat inputs + O(log K)-depth balanced merge trees
        and explicit static_assert on non-NamedTuple inputs to remove_fields_t
Measured (Clang 23 / GCC 13): 32-element builders -63.7% GCC / -16.6% Clang peak RSS;
        contributes to ct_flatten_builders_case_64 -38.5% wall / -36.9% RSS
```

- Confined strictly to `include/rfl/internal/` across 6 files with zero runtime code, zero public API/ABI changes, and zero parent dependencies ([refl-cpp-workbench#33](https://github.com/clockblocker/refl-cpp-workbench/issues/33)).

**OSS consumers**

| Consumer | Location | Pain point solved |
| :--- | :--- | :--- |
| `munich-data-engineering/sqlgen` | [`munich-data-engineering/sqlgen`](https://github.com/munich-data-engineering/sqlgen/tree/265b0a174b661c5905b874f97b064aecb4cded70) | Cuts peak compile memory on wide `remove_fields_t` / `define_named_tuple_t` query types. |
| `NVIDIA/cuda-quantum` | [`NVIDIA/cuda-quantum`](https://github.com/NVIDIA/cuda-quantum/tree/90e4aa08bc016395e03f45ca1e22a437bc8bcadc) | Cuts `TaggedUnion::PossibleTags` (`define_literal_t`) template depth on target schemas. |
