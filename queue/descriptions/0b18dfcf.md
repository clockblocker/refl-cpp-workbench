**Problem:** Internal string helpers `replace_all` and `split` mutated a copy in place on every match—shifting the remaining buffer in $O(N^2)$ time (hit when indenting large nested error trees in `to_single_error_message`)—and entered an infinite loop until OOM whenever given an empty pattern or delimiter.

```cpp
// Before: O(N^2) tail shifts on every match; empty needle loops forever
while ((pos = str.find(_from, pos)) != std::string::npos) {
  str.replace(pos, _from.length(), _to);
  pos += _to.length();
}

// After: O(N) forward-cursor slices into a reserved buffer; empty needle guarded
if (_from.empty() || _from == _to) return _str;
// ... result.append(_str, pos, found - pos); result.append(_to);
```

- **Measured speedups** (Clang 23 `-O3`, 50 KB input; [refl-cpp-workbench#33](https://github.com/clockblocker/refl-cpp-workbench/issues/33)): `replace_all` **18.95x** faster and `split` **7.83x** faster; `join` also pre-reserves its exact output size without per-iteration temporaries.
- Confined to `src/rfl/internal/strings/strings.cpp` (`+41/-17` LOC) with zero public header, ABI, or compile-time impact.
- Preserves exact output for all non-empty inputs (standalone edge-case and scale tests live in [`refl-cpp-workbench/queue-tests/generic/test_strings.cpp`](https://github.com/clockblocker/refl-cpp-workbench/blob/main/queue-tests/generic/test_strings.cpp)).
