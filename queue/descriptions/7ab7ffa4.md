**Problem:** Every `rfl::Tuple` instantiation expanded a quadratic `Positions<last, is...>` template fold and five per-index lambdas—and gave trivially destructible views a non-trivial destructor—inflating compile time and `.o` size on wide structs across every consumer.

```text
Before: recursive Positions<last, is...> template fold + 5 per-index lambdas per Tuple
After:  15-line LLP64-safe consteval offset array + fold expressions + trivial ~Tuple() when trivial
Measured (Clang 23 Release):
  - N=64 Tuple: -75.7% .o, 5.2x-7.2x faster compile
  - Real-OSS group A2ab attribution: wolf -12.6% wall, sqlgen -4.6% wall / -3.7% .o,
    cuda-quantum -4.0% wall / -4.8% RSS, fanuc-libs -3.3% wall / -4.4% RSS
```

- Extends [upstream `#795`](https://github.com/munich-data-engineering/reflect-cpp/pull/795) inside `Tuple.hpp` and `calculate_positions.hpp` (net `+56` LOC, zero new headers) with exception-safe copy rollback and fixed `operator<=>` ([refl-cpp-workbench#33](https://github.com/clockblocker/refl-cpp-workbench/issues/33)).
- Makes `rfl::Tuple<Trivial...>` (including `rfl::to_view()` pointer tuples) trivially destructible with zero API breaks.

**OSS consumers**

| Consumer | Location | Pain point solved |
| :--- | :--- | :--- |
| `munich-data-engineering/sqlgen` | [`munich-data-engineering/sqlgen`](https://github.com/munich-data-engineering/sqlgen/tree/265b0a174b661c5905b874f97b064aecb4cded70) | Cuts tuple-heavy SQL query compile time and `.o` size. |
| `NVIDIA/cuda-quantum` | [`NVIDIA/cuda-quantum`](https://github.com/NVIDIA/cuda-quantum/tree/90e4aa08bc016395e03f45ca1e22a437bc8bcadc) | Reduces YAML target-schema compile wall time and peak RSS. |
| `games-on-whales/wolf` | [`games-on-whales/wolf`](https://github.com/games-on-whales/wolf/tree/ac2461f68feda41fdc7a7c8e812b9ab4b80520b7) | Speeds up wide config and API tuple instantiations. |
| `FANUC-CORPORATION/fanuc_driver` | [`FANUC-CORPORATION/fanuc_driver`](https://github.com/FANUC-CORPORATION/fanuc_driver/tree/da5db3f611cdc9dffe687e056c4e79bea584bf5c) | Cuts RMI packet serialization tuple compile overhead. |
