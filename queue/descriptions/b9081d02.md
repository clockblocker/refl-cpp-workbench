**Problem:** `rfl::cli::read` parses flags from a C++ struct, but callers still hand-write `--help` text—so flag names, short aliases, and required arguments drift out of sync.

```cpp
enum class LogLevel { debug, info, warn };
struct Config {
  rfl::Positional<rfl::Description<"Input path", std::string>> input_file;
  rfl::Short<"p", rfl::Description<"Listen port", int>> port;
  rfl::Description<"Minimum log level", std::optional<LogLevel>> log_level;
};

const std::string help = rfl::cli::usage<Config>("app", true).value();
```

```text
Usage: app <input-file> -p|--port=<value> [--log-level=<debug|info|warn>]

Arguments:
  <input-file>                   Input path. Required.
  -p, --port=<value>             Listen port. Required.
  --log-level=<debug|info|warn>  Minimum log level
```

- Shares the exact option table and processors as `rfl::cli::read` (kebab-case, renames, flatten, nested paths stay in sync) in an isolated `<rfl/cli/usage.hpp>` header.
- Returns `rfl::Result<std::string>` (`detailed = false` for usage line; `true` for aligned descriptions); welcomed by the maintainer on [#692](https://github.com/munich-data-engineering/reflect-cpp/issues/692#issuecomment-5013198984).
