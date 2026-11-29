#include <string_view>

#include "canary_types.hpp"

namespace cudaq_canary {

// Directly exercises NVIDIA/cuda-quantum's call to
// rfl::internal::get_type_name_str_view<T>().
// Upstream commit 433795b44 (v0.26.1) implemented it as
// `return get_type_name<T>().string_view();`, returning a dangling string_view
// to a temporary StringLiteral, which fails constant evaluation in C++20 on
// both Clang and GCC.
constexpr std::string_view kTargetConfigName =
    rfl::internal::get_type_name_str_view<TargetConfig>();
static_assert(kTargetConfigName.find("TargetConfig") != std::string_view::npos);

}  // namespace cudaq_canary
