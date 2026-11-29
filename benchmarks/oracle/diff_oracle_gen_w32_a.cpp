#include "generated_shapes.hpp"
#include "oracle_harness.hpp"

namespace wb_oracle {

void run_generated_w32_a(OracleStats& stats) {
  std::size_t idx = 0;
  gen::for_each_generated_shape_w32_a(
      [&]<class T, bool HasExtra, bool HasConst>(const char* name,
                                                 const T& sample) {
        (void)HasConst;
        const auto tier =
            (idx == 0) ? MatrixTier::WideLight : MatrixTier::Minimal;
        test_shape_matrix<T, HasExtra, /*DefaultConstructible=*/true,
                          /*CheckSchema=*/true>(stats, name, sample, tier);
        ++idx;
      });
}

}  // namespace wb_oracle
