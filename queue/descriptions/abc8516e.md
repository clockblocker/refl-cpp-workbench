**Problem:** Passing an opaque JSON subtree through a reflected struct forces two bad workarounds:
1. `rfl::Generic` — $O(\text{nodes})$ heap allocations, 2 reflection passes, and loss of `uint64_t > INT64_MAX` and formatting.
2. `std::string` — double-escapes the JSON on the wire (`"{\"k\":1}"`).

```cpp
struct RpcRequest {
  std::string method;
  rfl::json::Raw params;
};

auto req = rfl::json::read<RpcRequest>(R"({"method":"hover","params":{"line":10}})").value();
auto raw = req.params.str();             // R"({"line":10})"
auto out = rfl::json::write(req);        // emitted verbatim, not escaped
auto v   = rfl::json::Raw::from_string(R"({"ok":true})").value();
auto pre = rfl::json::Raw::from_trusted_string(rfl::json::write(obj));
```

- Captures subtrees directly from `yyjson` and writes them verbatim without building a `rfl::Generic` AST or editing any core parser header.
- Validates strict RFC 8259 JSON in `from_string()`, with explicit `from_trusted_string()` for pre-validated JSON.
- Bridges with `rfl::Generic`, `rfl::DefaultVal`, and JSON Schema, rejecting non-JSON formats at compile time.

**OSS consumers**

| Consumer | Location | Pain point solved |
| :--- | :--- | :--- |
| `hudson-trading/slang-server` | [`JsonRpc.h#L23-L43`](https://github.com/hudson-trading/slang-server/blob/1b413a4655877a55b3f8a450c23e4ba6c2bf4267/include/lsp/JsonRpc.h#L23-L43) | Double-reflects JSON-RPC `params` and `result` payloads through `rfl::Generic` before dispatch. |
| `games-on-whales/wolf` | [`serialised_config.hpp#L98`](https://github.com/games-on-whales/wolf/blob/ac2461f68feda41fdc7a7c8e812b9ab4b80520b7/src/moonlight-server/state/serialised_config.hpp#L98) | Stores raw Docker config JSON as an escaped `std::string` and re-parses schema output into `rfl::Generic`. |
