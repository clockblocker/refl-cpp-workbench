#pragma once

#include "suite_internal.hpp"

#include <glaze/glaze.hpp>

#include <stdexcept>
#include <string>
#include <string_view>

// Controlled at compile time by run_bench.py:
//   -DGLAZE_BENCH_STRICT=1 -> Glaze_strict (error_on_missing_keys = true, matching rfl::json::read)
//   -DGLAZE_BENCH_STRICT=0 -> Glaze_default (Glaze's default glz::opts{})
#ifndef GLAZE_BENCH_STRICT
#define GLAZE_BENCH_STRICT 1
#endif

namespace json_maxxing::glaze_bench {

inline constexpr bool kStrictMode = (GLAZE_BENCH_STRICT != 0);

// Primary read options:
// - Glaze_strict: reject unknown keys AND missing non-nullable keys (matches rfl required-field validation)
// - Glaze_default: Glaze's default glz::opts{} (reject unknown keys, allow missing keys)
inline constexpr glz::opts kReadOpts{
    .error_on_unknown_keys = true,
    .skip_null_members = true,
    .error_on_missing_keys = kStrictMode,
};

// For structs that capture ExtraFields via glz::meta::unknown_read (TelemetryEnvelope)
inline constexpr glz::opts kReadAllowUnknownOpts{
    .error_on_unknown_keys = false,
    .skip_null_members = true,
    .error_on_missing_keys = kStrictMode,
};

// Always enforces missing-key rejection (needed by fanuc_rmi_probe_miss even in Glaze_default)
inline constexpr glz::opts kReadStrictOpts{
    .error_on_unknown_keys = true,
    .skip_null_members = true,
    .error_on_missing_keys = true,
};

// Write options: match reflect-cpp's omission of std::nullopt fields
inline constexpr glz::opts kWriteOpts{
    .skip_null_members = true,
};

static_assert(glz::opts{}.skip_null_members == true,
              "Expected Glaze default opts to omit null/optional members");

inline std::string format_glz_err(const glz::error_ctx& ec, std::string_view buf = {}) {
  if (!buf.empty()) {
    return glz::format_error(ec, buf);
  }
  return glz::format_error(ec);
}

template <auto Opts = kWriteOpts, class T>
inline std::string write_checked(const T& obj, const char* label) {
  auto res = glz::write<Opts>(obj);
  if (!res) {
    throw std::runtime_error(std::string(label) + " write failed: " + format_glz_err(res.error()));
  }
  return std::move(*res);
}

template <auto Opts = kWriteOpts, class T>
inline std::size_t bench_glz_write_len(const T& obj, std::string& reuse_buf) {
#if BENCH_WRITE_REUSE
  auto ec = glz::write<Opts>(obj, reuse_buf);
  return ec ? 0 : reuse_buf.size();
#else
  (void)reuse_buf;
  auto res = glz::write<Opts>(obj);
  return res ? res->size() : 0;
#endif
}

template <auto Opts = kReadOpts, class T>
inline T read_checked(const std::string& buf, const char* label) {
  T obj{};
  auto ec = glz::read<Opts>(obj, buf);
  if (ec) {
    throw std::runtime_error(std::string(label) + " read failed: " + format_glz_err(ec, buf));
  }
  return obj;
}

// Per-TU Glaze registration hooks called by suite_glaze_registry.cpp
void init_glaze_official(const SuitePaths& paths);
void init_glaze_fanuc(const SuitePaths& paths);
void init_glaze_holoscan(const SuitePaths& paths);
void init_glaze_moqx(const SuitePaths& paths);
void init_glaze_wolf(const SuitePaths& paths);
void init_glaze_pub(const SuitePaths& paths);

// Separate Glaze In-Repo Suite hooks (called by glaze/suite_glaze_inrepo_registry.cpp)
void init_glaze_inrepo_strings(const SuitePaths& paths);
void init_glaze_inrepo_big_mixed(const SuitePaths& paths);
void init_glaze_inrepo_discord(const SuitePaths& paths);
void init_glaze_inrepo_numbers(const SuitePaths& paths);
void init_glaze_inrepo_generic(const SuitePaths& paths);

}  // namespace json_maxxing::glaze_bench
