**Problem:** Constructing, checking `is_empty`, or serializing nested `rfl::Generic` trees called `Generic::reflection()` by value at every level, triggering cascading deep copies ($O(N \cdot D)$ allocations and copies).

```cpp
// Before: O(N*D) — deep-copies the full subtree at every nesting level
Parser<R, W, Generic::ReflectionType, P>::write(w, node.reflection(), parent);

// After: O(1) node.is_null() + zero-copy const-ref write + rvalue move ctors
ParserGeneric<R, W, P>::write(w, node, parent); // visits node.variant() by const&
```

- **Measured impact** (Clang 23; [refl-cpp-workbench#33](https://github.com/clockblocker/refl-cpp-workbench/issues/33)):
  - Depth-32 `rfl::to_generic` write (`-O3`): **28.75x** faster.
  - Depth-200 `json::write(Generic)` (`-O2`): **156x** faster (`20,303 -> 2` allocs).
  - Depth-200 `json::read<Generic>` (`-O2`): **19x** faster (`22,306 -> 2,005` allocs).
- Adds out-of-line move constructors/assignment in `src/rfl/Generic.cpp`, constrains `operator=(T&&)` cleanly, and moves `w.root()` in `rfl::generic::write`.
- Non-breaking (`rfl::generic::Reader::InputVarType` and schema generation unchanged) and standalone against `origin/main`.

**OSS consumers**

| Consumer | Location | Pain point solved |
| :--- | :--- | :--- |
| `hudson-trading/slang-server` | [`JsonRpc.h#L23-L43`](https://github.com/hudson-trading/slang-server/blob/1b413a4655877a55b3f8a450c23e4ba6c2bf4267/include/lsp/JsonRpc.h#L23-L43) | Avoids recursive deep copies on JSON-RPC `Generic` payloads. |
| `openmoq/moqx` | [`ConfigSerializerTest.cpp#L26-L128`](https://github.com/openmoq/moqx/blob/60bab7f13925acbaf578670223e660d71e891547/test/config/ConfigSerializerTest.cpp#L26-L128) | Eliminates nested `Generic` copy amplification in config serialization. |
| `games-on-whales/wolf` | [`api.hpp#L55-L56`](https://github.com/games-on-whales/wolf/blob/ac2461f68feda41fdc7a7c8e812b9ab4b80520b7/src/moonlight-server/api/api.hpp#L55-L56) | Cuts deep-copy overhead on `Generic` HTTP API payloads. |
