**Problem:** After structured error paths landed in [#766](https://github.com/munich-data-engineering/reflect-cpp/pull/766), two variant parsers still dropped path segments: externally-tagged field variants discarded nested field paths when wrapping inner errors, and `rfl::TaggedUnion` omitted the discriminator name on missing, non-string, or unknown tags.

```cpp
// 1. Externally-tagged field variant: {"circle":{"radius":-5}}
// Before: err.details()[0].path == {}                    (nested path lost)
// After:  err.details()[0].path == {"circle", "radius"}

// 2. Tagged union with unknown or missing tag: {"shape":"Triangle","radius":1}
// Before: err.details()[0].path == {}                    (discriminator omitted)
// After:  err.details()[0].path == {"shape"}
```

- Routes `FieldVariantReader` errors through `wrap_error` so nested paths and multi-error lists stay intact.
- Attaches the discriminator name (or index `0` under `rfl::NoFieldNames`) in `ParserTaggedUnion` on tag errors while keeping `Error::what()` byte-for-byte identical.
