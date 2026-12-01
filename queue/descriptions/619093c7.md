**Problem:** `rfl::json` only exposed one yyjson option (`rfl::json::pretty`), forcing callers who need JSONC comments, trailing commas, two-space indentation, or trailing newlines to leak raw `YYJSON_*` macros into application code.

```cpp
// Before
auto cfg = rfl::json::read<Config>(text, YYJSON_READ_ALLOW_COMMENTS | YYJSON_READ_ALLOW_TRAILING_COMMAS);
auto out = rfl::json::write(cfg.value(), rfl::json::pretty | YYJSON_WRITE_PRETTY_TWO_SPACES);

// After
auto cfg = rfl::json::read<Config>(text, rfl::json::jsonc);
auto out = rfl::json::write(cfg.value(), rfl::json::pretty_two_spaces | rfl::json::newline_at_end);
```

- Adds combinable `inline constexpr` read options (comments, trailing commas, JSONC, JSON5, BOM, Inf/NaN, stop-when-done) and write options (2-space indent, trailing newline, escaping, Inf/NaN as null), guarded by `YYJSON_VERSION_HEX` for older yyjson packages.

**OSS consumers**

| Consumer | Location | Pain point solved |
| :--- | :--- | :--- |
| `hudson-trading/slang-server` | [`gen_config_main.cpp#L43`](https://github.com/hudson-trading/slang-server/blob/1b413a4655877a55b3f8a450c23e4ba6c2bf4267/src/gen_config_main.cpp#L43), [`Config.cpp#L21`](https://github.com/hudson-trading/slang-server/blob/1b413a4655877a55b3f8a450c23e4ba6c2bf4267/src/Config.cpp#L21) | Passes raw `YYJSON_*` macros at 10 sites across 6 files, mixing `rfl::json::pretty` with `YYJSON_WRITE_PRETTY_TWO_SPACES`. |
