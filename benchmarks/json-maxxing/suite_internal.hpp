#pragma once
#include "suite_api.h"

#include <cstdint>
#include <fstream>
#include <iomanip>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#ifndef BENCH_WRITE_REUSE
#define BENCH_WRITE_REUSE 0
#endif

#if BENCH_WRITE_REUSE
#define RFL_BENCH_WRITE_LEN(obj, buf)                                \
  ([&](const auto& _o, std::string& _b) -> std::size_t {             \
    if constexpr (requires { rfl::json::write(_o, _b); }) {          \
      rfl::json::write(_o, _b);                                      \
    } else {                                                         \
      _b = rfl::json::write(_o);                                     \
    }                                                                \
    return _b.size();                                                \
  }((obj), (buf)))
#else
#define RFL_BENCH_WRITE_LEN(obj, buf) ((void)(buf), rfl::json::write(obj).size())
#endif

namespace json_maxxing {

struct CaseEntry {
  std::string name;
  std::string category;
  std::string consumer;
  std::string direction;
  double bytes_per_iter = 0.0;
  std::string golden_hex;
  int ok = 1;
  uint64_t (*fn)(int iters) = nullptr;
};

void register_case(CaseEntry entry);

inline void add_case(const char* name, const char* category, const char* consumer,
                     const char* direction, double bytes_per_iter,
                     std::string golden_hex, uint64_t (*fn)(int)) {
  register_case(CaseEntry{
      .name = name,
      .category = category,
      .consumer = consumer,
      .direction = direction,
      .bytes_per_iter = bytes_per_iter,
      .golden_hex = std::move(golden_hex),
      .ok = 1,
      .fn = fn,
  });
}

inline std::string fnv1a_64_hex(std::string_view s) {
  std::uint64_t h = 14695981039346656037ULL;
  for (unsigned char c : s) {
    h ^= static_cast<std::uint64_t>(c);
    h *= 1099511628211ULL;
  }
  std::ostringstream oss;
  oss << std::hex << std::setfill('0') << std::setw(16) << h;
  return oss.str();
}

inline std::string read_file_all(const std::string& path) {
  std::ifstream ifs(path, std::ios::binary);
  if (!ifs) {
    throw std::runtime_error("cannot open file: " + path);
  }
  std::ostringstream oss;
  oss << ifs.rdbuf();
  return oss.str();
}

inline std::string join_path(const char* dir, const char* filename) {
  std::string d(dir ? dir : "");
  if (!d.empty() && d.back() != '/') {
    d.push_back('/');
  }
  d.append(filename);
  return d;
}

// Per-TU registration hooks called by suite_init()
void init_official(const SuitePaths& paths);
void init_slang(const SuitePaths& paths);
void init_fanuc(const SuitePaths& paths);
void init_wolf(const SuitePaths& paths);
void init_moqx(const SuitePaths& paths);
void init_holoscan(const SuitePaths& paths);
void init_glaze_pub(const SuitePaths& paths);

// Separate Glaze In-Repo Suite hooks (called by suite_inrepo_registry.cpp)
void init_inrepo_strings(const SuitePaths& paths);
void init_inrepo_big_mixed(const SuitePaths& paths);
void init_inrepo_discord(const SuitePaths& paths);
void init_inrepo_numbers(const SuitePaths& paths);
void init_inrepo_generic(const SuitePaths& paths);

}  // namespace json_maxxing
