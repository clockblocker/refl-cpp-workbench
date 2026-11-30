**Problem:** Four binary format backends had linear lookup or retained-memory bottlenecks: Cap'n Proto scanned union fields linearly, FlexBuffers/CBOR/UBJSON scanned object keys linearly per lookup, and `bson::Writer` retained every closed subdocument in an append-only `std::vector<rfl::Box<...>>` ($O(N)$ heap memory).

```cpp
// Before: O(A) Cap'n Proto scan, O(M) FlexBuffers/CBOR/UBJSON key loops, O(N) BSON Box vector
for (auto field : _union.val_.getSchema().getFields()) { if (_union.val_.has(field)) ... }

// After: O(1) which()+getIndex(), O(log M) binary search / find(), O(D) deque stack popped on end_object
KJ_IF_MAYBE(field, _union.val_.which()) { return std::make_pair(*field, size_t(field->getIndex())); }
```

- **Measured speedups** (Clang 23 `-O3`, `N=5` interleaved; [refl-cpp-workbench#33](https://github.com/clockblocker/refl-cpp-workbench/issues/33)):
  - FlexBuffers 256-key object lookup: **21.83x** faster.
  - BSON depth-24 write: **15.79x** faster (**16,670x** fewer heap allocations on 50k nested structs).
  - CBOR / UBJSON 256-key object lookup: **9.43x / 9.49x** faster.
  - Cap'n Proto 24-alt union read: **2.05x** faster.
- Compact `+47/-29` LOC diff across 6 isolated format files with zero core header touches and zero API breaks.
- Preserves FlexBuffers explicit-`null` vs missing-key errors and embedded-NUL rejection, adds `is_object()` `noexcept` guards in CBOR/UBJSON, and adds 5 unit test files.
