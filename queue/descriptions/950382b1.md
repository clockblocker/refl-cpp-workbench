**Problem:** `reflect-cpp` only exposed `rfl::type_name_t<T>()`, which instantiates `rfl::Literal` and allocates a `std::string` via `.str()`. Callers needing a zero-allocation `constexpr` `std::string_view` type name either reach into `rfl::internal::` or reimplement compiler-specific parsing.

```cpp
#include <rfl/type_name.hpp>

struct SampleStruct { int a; double b; };

constexpr std::string_view v = rfl::type_name_v<SampleStruct>;
constexpr std::string_view f = rfl::type_name<SampleStruct>();
static_assert(f == v && f.find("SampleStruct") != std::string_view::npos);
```

- Adds thin `<rfl/type_name.hpp>` returning a zero-alloc `constexpr` `std::string_view` with no `rfl::Literal` instantiation; builds on `#1` ([#804](https://github.com/munich-data-engineering/reflect-cpp/pull/804)).

**OSS consumers**

| Consumer | Location | Pain point solved |
| :--- | :--- | :--- |
| `NVIDIA/cuda-quantum` | [`Target/Reflection.h#L27-L31`](https://github.com/NVIDIA/cuda-quantum/blob/81ef20d9d4a1e0912a6dbc68637ece017e8fd324/cudaq/lib/Target/Reflection.h#L27-L31) | Calls private `rfl::internal::get_type_name_str_view<T>()` with a workaround comment. |
| `munich-data-engineering/sqlgen` | [`internal/get_type_name.hpp#L13-L44`](https://github.com/munich-data-engineering/sqlgen/blob/265b0a174b661c5905b874f97b064aecb4cded70/include/sqlgen/internal/get_type_name.hpp#L13-L44) | Maintains its own copy of `get_type_name_str_view` for a public `string_view` name. |
| `games-on-whales/wolf` | [`api/api.cpp#L26`](https://github.com/games-on-whales/wolf/blob/ac2461f68feda41fdc7a7c8e812b9ab4b80520b7/src/moonlight-server/api/api.cpp#L26) | Calls `rfl::type_name_t<T>().str()` where a zero-allocation `string_view` suffices. |
