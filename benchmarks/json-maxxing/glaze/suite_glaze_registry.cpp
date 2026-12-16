#include "glaze_common.hpp"

#include <exception>
#include <string>
#include <vector>

namespace json_maxxing {
namespace {

std::vector<CaseEntry> g_cases;
std::string g_last_error;

}  // namespace

void register_case(CaseEntry entry) {
  g_cases.push_back(std::move(entry));
}

}  // namespace json_maxxing

extern "C" {

__attribute__((visibility("default")))
int suite_init(const SuitePaths* paths) {
  json_maxxing::g_cases.clear();
  json_maxxing::g_last_error.clear();
  if (!paths || !paths->citm_json || !paths->canada_json ||
      !paths->licenses_json || !paths->data_dir) {
    json_maxxing::g_last_error = "suite_init: null path in SuitePaths";
    return -1;
  }
  try {
    json_maxxing::glaze_bench::init_glaze_official(*paths);
    json_maxxing::glaze_bench::init_glaze_fanuc(*paths);
    json_maxxing::glaze_bench::init_glaze_wolf(*paths);
    json_maxxing::glaze_bench::init_glaze_moqx(*paths);
    json_maxxing::glaze_bench::init_glaze_holoscan(*paths);
    json_maxxing::glaze_bench::init_glaze_pub(*paths);
    return 0;
  } catch (const std::exception& e) {
    json_maxxing::g_last_error = e.what();
    return -2;
  } catch (...) {
    json_maxxing::g_last_error = "unknown C++ exception in suite_init";
    return -3;
  }
}

__attribute__((visibility("default")))
const char* suite_last_error(void) {
  return json_maxxing::g_last_error.c_str();
}

__attribute__((visibility("default")))
int suite_count(void) {
  return static_cast<int>(json_maxxing::g_cases.size());
}

__attribute__((visibility("default")))
SuiteCaseInfo suite_info(int idx) {
  const auto& c = json_maxxing::g_cases.at(static_cast<std::size_t>(idx));
  return SuiteCaseInfo{
      c.name.c_str(),
      c.category.c_str(),
      c.consumer.c_str(),
      c.direction.c_str(),
      c.bytes_per_iter,
      c.golden_hex.c_str(),
      c.ok,
  };
}

__attribute__((visibility("default")))
uint64_t suite_run(int idx, int iters) {
  return json_maxxing::g_cases.at(static_cast<std::size_t>(idx)).fn(iters);
}

}  // extern "C"
