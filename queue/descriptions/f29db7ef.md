**Problem:** Building, checking `is_empty`, or serializing nested `rfl::Generic` trees triggered cascading deep copies of every child `Generic::Object` and `Generic::Array` at each nesting level ($O(N \cdot D)$ allocations and copies).

```text
Before: Generic::reflection() returned a deep copy on every write/is_empty step -> O(N*D)
After:  out-of-line move ctors/assignment in Generic.cpp + direct zero-copy ParserGeneric::write
        + O(1) Generic::is_null() in parsing::is_empty
Measured (Clang 23 -O3): depth-32 rfl::to_generic write 28.75x faster (D=200: 156x, 20,303 -> 2 allocs)
```

- Keeps move constructors/assignments out-of-line in `src/rfl/Generic.cpp` and constrains `Generic::operator=(T&&)` cleanly to prevent overload ambiguity ([refl-cpp-workbench#33](https://github.com/clockblocker/refl-cpp-workbench/issues/33)).
- Non-breaking (`rfl::generic::Reader::InputVarType` stays unchanged) and standalone against `origin/main`.

**OSS consumers**

| Consumer | Location | Pain point solved |
| :--- | :--- | :--- |
| `hudson-trading/slang-server` | [`include/lsp/JsonRpc.h#L23-L43`](https://github.com/hudson-trading/slang-server/blob/1b413a4655877a55b3f8a450c23e4ba6c2bf4267/include/lsp/JsonRpc.h#L23-L43) | Avoids recursive deep copies when routing nested JSON-RPC `rfl::Generic` payloads. |
| `openmoq/moqx` | [`test/config/ConfigSerializerTest.cpp#L26-L128`](https://github.com/openmoq/moqx/blob/60bab7f13925acbaf578670223e660d71e891547/test/config/ConfigSerializerTest.cpp#L26-L128) | Eliminates nested `Generic` tree copy amplification during config serialization. |
| `games-on-whales/wolf` | [`src/moonlight-server/api/api.hpp#L55-L56`](https://github.com/games-on-whales/wolf/blob/ac2461f68feda41fdc7a7c8e812b9ab4b80520b7/src/moonlight-server/api/api.hpp#L55-L56) | Cuts deep-copy overhead on `rfl::Generic` HTTP API request/response payloads. |
