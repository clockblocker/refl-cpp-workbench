**Problem:** When a custom type's `ReflectionType` is wrapped in `rfl::Description` or `rfl::Deprecated`, `_definitions[name]` stores that wrapper directly, causing three Avro and Cap'n Proto helper predicates to misclassify the type.

```cpp
struct DescribedRetries {
  using Inner = rfl::NamedTuple<rfl::Field<"retries", int>>;
  using ReflectionType = rfl::Description<"Nested retry settings", Inner>;
};
struct DescribedColor {
  using ReflectionType = rfl::Description<"Primary color", rfl::Literal<"red", "blue">>;
};

// Before: Avro emits anonymous "unnamed_0" records; Cap'n Proto emits invalid Map(Enum)
// After:  Avro emits named "DescribedRetries"; Cap'n Proto emits ScalarMap
```

- Recursively unwraps `Description` and `Deprecated` wrappers in Avro and Cap'n Proto named/literal predicates, matching the main schema converters.
- Adds missing `#include <type_traits>` to `include/rfl/capnproto/is_named_type.hpp` for standalone builds.
