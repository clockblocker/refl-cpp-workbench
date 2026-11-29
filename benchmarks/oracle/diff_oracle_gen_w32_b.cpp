#include "generated_shapes.hpp"
#include "oracle_harness.hpp"

namespace wb_oracle {

void run_generated_w32_b(OracleStats& stats) {
  gen::for_each_generated_shape_w32_b(
      [&]<class T, bool HasExtra, bool HasConst>(const char* name,
                                                 const T& sample) {
        (void)HasConst;
        test_shape_matrix<T, HasExtra, /*DefaultConstructible=*/true,
                          /*CheckSchema=*/true>(stats, name, sample,
                                                MatrixTier::Minimal);
      });
}

}  // namespace wb_oracle
