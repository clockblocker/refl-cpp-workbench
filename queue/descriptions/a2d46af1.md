**Problem:** Checking whether an aggregate struct contains an `rfl::DefaultVal` field previously instantiated `named_tuple_t<T>`, computed every field name string, and built a full `NamedTuple` type—even though the trait only inspects field types and never uses field names.

```text
Before (per reflected aggregate T):
  HasDefaultVal<T> -> named_tuple_t<T> -> field_names_t<T> + NamedTuple<Field<...>...>

After (direct structured-binding type walk):
  HasDefaultVal<T> -> apply_to_fields(T&, HasDefaultValVisitor{}) -> folds over field types only
```

- Adds an internal `apply_to_fields` helper (C++20 & C++26) passing structured-binding references directly to a visitor without materializing a tuple or `NamedTuple`.
- Drops `#include "../NamedTuple.hpp"` from `has_default_val_v.hpp` via forward declaration and fixes a raw-pointer false positive; zero public API impact.
