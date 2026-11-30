**Problem:** The `define_*_t` type builders (literal, named-tuple, variant, and tagged-union) and `remove_fields_t` peeled type lists one element at a time in $O(K^2)$ to $O(K \cdot N^2)$ template depth, spiking compile time and RSS on wide types.

```text
Before: 1-by-1 recursive peeling (O(K^2) in define_*_t, O(K*N^2) in remove_fields_t)
After:  O(1) flat fast paths + 4-way balanced merge trees + consteval KeepFieldsPlan
```

- **Measured wins** (32-element builders & 64-field stress — [refl-cpp-workbench#33](https://github.com/clockblocker/refl-cpp-workbench/issues/33)):
  - GCC 13: **-63.7%** compile time (`2.51 → 0.91 s`), **-58.0%** peak RSS (`422 → 177 MB`)
  - Clang 23: **-16.6%** peak RSS (`149 → 124 MB`), **-7.1%** compile time
  - Contributes to 64-field flatten/builder **-38.5%** wall / **-36.9%** RSS on Clang 23
- Internal-only across 6 headers (zero runtime code or API/ABI changes); guards non-`NamedTuple` inputs to `remove_fields_t` with an immediate `static_assert`.

**OSS consumers**

| Consumer | Location | Pain point solved |
| :--- | :--- | :--- |
| `munich-data-engineering/sqlgen` | [`sqlgen`](https://github.com/munich-data-engineering/sqlgen/tree/265b0a174b661c5905b874f97b064aecb4cded70) | Cuts peak RSS on wide query builder types. |
| `NVIDIA/cuda-quantum` | [`cuda-quantum`](https://github.com/NVIDIA/cuda-quantum/tree/90e4aa08bc016395e03f45ca1e22a437bc8bcadc) | Cuts `TaggedUnion::PossibleTags` template depth. |
