// reflect-cpp-independent C++20 control translation unit used to measure
// host compiler noise floor during strictly interleaved compile benchmarks.
#include <algorithm>
#include <numeric>
#include <string>
#include <vector>

namespace wb_control {

int compute_control_checksum(const std::vector<std::string>& items) {
  std::vector<int> lengths;
  lengths.reserve(items.size());
  for (const auto& s : items) {
    lengths.push_back(static_cast<int>(s.size()));
  }
  std::sort(lengths.begin(), lengths.end());
  return std::accumulate(lengths.begin(), lengths.end(), 0);
}

}  // namespace wb_control
