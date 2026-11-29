#include "generated_shapes.hpp"
#include "oracle_harness.hpp"

namespace wb_oracle {

void run_generated_small_a(OracleStats& stats) {
  std::size_t idx = 0;
  gen::for_each_generated_shape_small_a(
      [&]<class T, bool HasExtra, bool HasConst>(const char* name,
                                                 const T& sample) {
        (void)HasConst;
        const auto tier =
            (idx == 0 || idx == 12)
                ? MatrixTier::Full
                : (idx % 3 == 0 ? MatrixTier::Core : MatrixTier::Minimal);
        test_shape_matrix<T, HasExtra, /*DefaultConstructible=*/true,
                          /*CheckSchema=*/true>(stats, name, sample, tier);
        ++idx;
      });
}

}  // namespace wb_oracle
