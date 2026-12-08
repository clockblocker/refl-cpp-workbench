#pragma once
// Standalone minimal stub for games-on-whales/wolf state/serialised_config.hpp
// so Wolf's verbatim TOML schema compiles without Boost/GStreamer/range-v3.
#include <cstdlib>
#include <string>

using uint = unsigned int;

namespace utils {

inline std::string get_env(const char* name, const char* fallback = "") {
    if (const char* v = std::getenv(name)) {
        return std::string(v);
    }
    return std::string(fallback);
}

}  // namespace utils
