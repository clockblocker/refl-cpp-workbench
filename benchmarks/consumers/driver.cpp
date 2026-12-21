// The same fixtures run in check mode and under the timer.
#include "../json-guinea-pigs/suite_internal.hpp"
#include <chrono>
#include <iostream>

namespace json_guinea_pigs {
void init_preferences();
void init_sync(int scale);
std::vector<CaseEntry> cases;
void register_case(CaseEntry entry) { cases.emplace_back(std::move(entry)); }
}  // namespace json_guinea_pigs

int main(int argc, char** argv) try {
  using namespace json_guinea_pigs;
  using Clock = std::chrono::steady_clock;
  if (argc != 3) throw std::runtime_error("expected iterations and torrent count");
  const int count = std::stoi(argv[1]);
  const int scale = std::stoi(argv[2]);
  if (count < 1 || scale < 2) throw std::runtime_error("invalid workload size");
  init_obs_ws({});
  init_preferences();
  init_sync(scale);
  for (const auto& test : cases) {
    const auto expected = test.fn(1);
    auto start = Clock::now();
    const auto result = test.fn(count);
    auto ns = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - start);
    if (!expected || result != expected * count)
      throw std::runtime_error("unstable result for " + test.name);
    std::cout << test.name << ' ' << test.golden_hex << ' ' << expected << ' '
              << static_cast<size_t>(test.bytes_per_iter) << ' ' << ns.count() << '\n';
  }
} catch (const std::exception& e) {
  std::cerr << e.what() << '\n';
  return 1;
}
