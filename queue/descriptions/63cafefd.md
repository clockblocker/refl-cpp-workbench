**Problem:** `rfl::capnproto::read` and `Reader` left `kj::Exception` uncaught across `PackedMessageReader`, `getRoot`, `read_array`, `read_object`, `read_union`, and `use_custom_constructor`—and marked `read(ContiguousByteContainer, Schema)` `noexcept`—so truncated, corrupt, or over-limit buffers threw uncaught exceptions or triggered `std::terminate()` instead of returning `rfl::Error`.

```cpp
const std::vector<char> truncated = {0x01, 0x02, 0x03};

// Before: uncaught kj::Exception (or std::terminate() on the noexcept container+schema overload)
// After:  returns rfl::Error with the KJ exception description
const rfl::Result<Person> res = rfl::capnproto::read<Person>(truncated);
```

- Catches `kj::Exception` (using `e.getDescription().cStr()`), `std::exception`, and `...` across `Reader.hpp` and `read.hpp`, removes the broken `noexcept` specifier, guards null byte pointers with non-zero sizes, and returns cached schema errors via `rfl::Error` instead of throwing.
- Preserves `Schema<const T>` and `read<const T>` compatibility across both C++20 `rfl::Result` and C++23 `std::expected` via `CompatibleSchema<S, T>` (`rfl::internal::capnproto`).
- Zero measurable regression on packed reads/writes ([refl-cpp-workbench#44](https://github.com/clockblocker/refl-cpp-workbench/issues/44)); verified leak-free under ASan + UBSan + LSan. Builds on `2d48c5bd`.
