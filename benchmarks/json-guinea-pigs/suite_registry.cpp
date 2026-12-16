#include "suite_internal.hpp"

#include <exception>
#include <string>
#include <utility>
#include <vector>

namespace json_guinea_pigs {
namespace {

std::vector<CaseEntry> g_cases;
std::string g_last_error;

}  // namespace

void register_case(CaseEntry entry) {
  g_cases.push_back(std::move(entry));
}

}  // namespace json_guinea_pigs

extern "C" {

int suite_init(const SuitePaths* paths) {
  using namespace json_guinea_pigs;
  g_cases.clear();
  g_last_error.clear();
  if (!paths) {
    g_last_error = "null SuitePaths";
    return 1;
  }
  try {
    init_transmission(*paths);
    init_solidity(*paths);
    init_obs_ws(*paths);
    init_osmium(*paths);
  } catch (const std::exception& e) {
    g_last_error = e.what();
    return 2;
  } catch (...) {
    g_last_error = "unknown C++ exception in suite_init";
    return 3;
  }
  return 0;
}

const char* suite_last_error(void) {
  return json_guinea_pigs::g_last_error.c_str();
}

int suite_count(void) {
  return static_cast<int>(json_guinea_pigs::g_cases.size());
}

SuiteCaseInfo suite_info(int idx) {
  const auto& c = json_guinea_pigs::g_cases.at(static_cast<std::size_t>(idx));
  return SuiteCaseInfo{
      .name = c.name.c_str(),
      .category = c.category.c_str(),
      .consumer = c.consumer.c_str(),
      .direction = c.direction.c_str(),
      .bytes_per_iter = c.bytes_per_iter,
      .golden_hex = c.golden_hex.c_str(),
      .ok = c.ok,
  };
}

uint64_t suite_run(int idx, int iters) {
  return json_guinea_pigs::g_cases.at(static_cast<std::size_t>(idx)).fn(iters);
}

}  // extern "C"
