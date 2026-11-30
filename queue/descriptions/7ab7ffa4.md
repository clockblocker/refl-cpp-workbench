**Problem:** Every `rfl::Tuple` expanded a quadratic `Positions<last, is...>` fold and five per-index lambdas—and gave trivially destructible views a non-trivial destructor—inflating compile time and `.o` size on wide structs.

```cpp
// Before: O(N^2) recursive operator+ fold + 5 per-index lambdas + non-trivial ~Tuple()
return (Positions<0>{} + ... + PositionWrapper<Types>{}).to_array();

// After: O(N) consteval offset array + lockstep pack folds + trivial ~Tuple()
~Tuple() requires(std::is_trivially_destructible_v<Types> && ...) = default;
```

- **Measured impact** (Clang 23 Release; [refl-cpp-workbench#33](https://github.com/clockblocker/refl-cpp-workbench/issues/33)):
  - `N=64` `Tuple`: **-75.7%** `.o` size, **5.2x–7.2x** faster compile.
  - Real OSS builds: `wolf` **-12.6%** wall, `sqlgen` **-4.6%** wall / **-3.7%** `.o`, `cuda-quantum` **-4.0%** wall / **-4.8%** RSS, `fanuc-libs` **-3.3%** wall / **-4.4%** RSS.
- Extends [upstream `#795`](https://github.com/munich-data-engineering/reflect-cpp/pull/795) across 2 tuple headers (`+167/-111` LOC) with LLP64-safe offsets, exception-safe copy rollback, and fixed `operator<=>`.
- Makes `rfl::Tuple<Trivial...>` (including `rfl::to_view()`) trivially destructible with zero API breaks.

**OSS consumers**

| Consumer | Location | Pain point solved |
| :--- | :--- | :--- |
| `munich-data-engineering/sqlgen` | [`sqlgen`](https://github.com/munich-data-engineering/sqlgen/tree/265b0a174b661c5905b874f97b064aecb4cded70) | Cuts SQL query tuple compile time and `.o` size. |
| `NVIDIA/cuda-quantum` | [`cuda-quantum`](https://github.com/NVIDIA/cuda-quantum/tree/90e4aa08bc016395e03f45ca1e22a437bc8bcadc) | Reduces YAML schema compile time and RSS. |
| `games-on-whales/wolf` | [`wolf`](https://github.com/games-on-whales/wolf/tree/ac2461f68feda41fdc7a7c8e812b9ab4b80520b7) | Speeds up wide config/API tuple builds. |
| `FANUC-CORPORATION/fanuc_driver` | [`fanuc_driver`](https://github.com/FANUC-CORPORATION/fanuc_driver/tree/da5db3f611cdc9dffe687e056c4e79bea584bf5c) | Cuts RMI packet tuple compile overhead. |
