**Problem:** `include/rfl/env/Reader.hpp` held the only two `std::getenv` calls in public headers and sources, emitting deprecation warnings on every Windows MSVC/`clang-cl` TU and breaking `/WX`/`-Werror` builds without `_CRT_SECURE_NO_WARNINGS`.

```text
// Before (Windows MSVC 19.44 / clang-cl 19.1.5, 40 TUs in tests/env):
//   80 public-header C4996 / -Wdeprecated-declarations warnings on std::getenv
//   warning C4996: 'getenv': This function or variable may be unsafe.

// After (#ifdef _MSC_VER):
//   0 public-header warnings — uses ::getenv_s (existence probe) and ::_dupenv_s (read)
```

- Uses zero-alloc `::getenv_s` for probes and `::_dupenv_s` (freed immediately) for reads under `_MSC_VER`, keeping non-MSVC on `std::getenv`.
- Guards null/empty names and matches existing CRT precedent (`_putenv_s` in `env/Writer.cpp`, `gmtime_s` in `Timestamp.hpp`) in a single header.
