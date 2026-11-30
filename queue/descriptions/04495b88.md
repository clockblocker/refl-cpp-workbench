**Problem:** Optional variants (`std::optional<rfl::Variant<...>>`, `std::optional<std::variant<...>>`) and `rfl::Generic` emitted double-nested `anyOf` blocks in JSON Schema, cluttering generated specs and editor/OpenAPI tooling.

```json
// Before (std::optional<std::variant<int, std::string>>):
{ "anyOf": [{ "anyOf": [{ "type": "integer" }, { "type": "string" }] }, { "type": "null" }] }

// After:
{ "anyOf": [{ "type": "integer" }, { "type": "string" }, { "type": "null" }] }
```

- Flattens an unannotated inner `anyOf` into the outer optional's `anyOf` (avoiding duplicate `null` branches on nested optionals) inside `src/rfl/json/to_schema.cpp`.
- Preserves annotated inner schemas (`rfl::Description`, `rfl::Deprecated`) intact without touching the shared schema IR.

**OSS consumers**

| Consumer | Location | Pain point solved |
| :--- | :--- | :--- |
| `openmoq/moqx` | [`config.schema.json#L510-L557`](https://github.com/openmoq/moqx/blob/60bab7f13925acbaf578670223e660d71e891547/config.schema.json#L510-L557) | Committed schema emits double-nested `anyOf` on `namespace_match` and `track_match`. |
| `hudson-trading/slang-server` | [`LspTypes.h#L3892-L3969`](https://github.com/hudson-trading/slang-server/blob/1b413a4655877a55b3f8a450c23e4ba6c2bf4267/include/lsp/LspTypes.h#L3892-L3969) | Dozens of `std::optional<rfl::Variant<...>>` LSP fields now produce flat `anyOf` schemas. |
