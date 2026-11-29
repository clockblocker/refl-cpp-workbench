#pragma once

#include <string>

#if defined(_WIN32)
#  if defined(CUDAQ_CANARY_PLUGIN_BUILD)
#    define CUDAQ_CANARY_EXPORT __declspec(dllexport)
#  else
#    define CUDAQ_CANARY_EXPORT __declspec(dllimport)
#  endif
#else
#  define CUDAQ_CANARY_EXPORT __attribute__((visibility("default")))
#endif

namespace cudaq_canary {

// Sole exported symbol from libcudaq_canary_plugin.so under -fvisibility=hidden.
CUDAQ_CANARY_EXPORT int run_shared_boundary_checks(std::string* err_out);

}  // namespace cudaq_canary
