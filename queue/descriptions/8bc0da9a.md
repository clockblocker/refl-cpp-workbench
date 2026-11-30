**Problem:** Every `rfl::DefaultVal<T>` field in a schema-generating struct previously instantiated the full `rfl::to_generic<ProcessorsType>` and `rfl::generic::Writer` pipeline just to turn trivial scalar defaults into `rfl::Generic`.

```cpp
struct Config {
  rfl::DefaultVal<bool> enabled = true;
  rfl::DefaultVal<int> retries = 3;
  rfl::DefaultVal<std::optional<double>> timeout = 1.5;
  rfl::DefaultVal<std::string> host = "localhost";
};
// Before: instantiates rfl::to_generic<ProcessorsType> + generic::Writer per field
// After:  constructs rfl::Generic directly for scalars and std::optional<Scalar>
```

- Fast-paths `bool`, plain integers, floating-point types, `std::string`, and `std::optional` wrappers around them while matching `rfl::generic::Writer` semantics.
- Complex defaults (structs, vectors, maps, custom types) fall back to `rfl::to_generic` with identical output; zero public API change (builds on `#21`).
