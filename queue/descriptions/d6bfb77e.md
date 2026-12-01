**Problem:** Thin schema headers transitively pulled in `<functional>` (`Result.hpp`), `<sstream>` (validator headers), and unused `<map>` (`Size.hpp`), adding heavy standard-library parsing to TUs that never include a format parser.

```cpp
// Trigger: thin schema header (no <rfl/json.hpp>)
#include <rfl/Result.hpp>
#include <rfl/comparisons.hpp>
#include <rfl/PatternValidator.hpp>
#include <rfl/Size.hpp>
// Impact: ~40,000 fewer preprocessed lines (~350 ms cold compile time per TU)
```

- Trims those includes across 6 headers with zero public API changes, formatting validator errors via `std::to_string` / `std::snprintf`.
- `int8_t`/`uint8_t` comparison errors now print as decimal integers rather than raw ASCII characters (plain `char` stays a character).

**OSS consumers**

| Consumer | Location | Pain point solved |
| :--- | :--- | :--- |
| `hudson-trading/slang-server` | [`include/Config.h#L9-L16`](https://github.com/hudson-trading/slang-server/blob/1b413a4655877a55b3f8a450c23e4ba6c2bf4267/include/Config.h#L9-L16) | Isolates thin `rfl` headers across 13 TUs for faster builds. |
| `munich-data-engineering/sqlgen` | [`sqlgen/Result.hpp`](https://github.com/munich-data-engineering/sqlgen/blob/265b0a174b661c5905b874f97b064aecb4cded70/include/sqlgen/Result.hpp) | Re-exports thin `<rfl/Result.hpp>` to all user TUs. |
