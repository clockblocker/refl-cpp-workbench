#include "generated_shapes.hpp"
#include "oracle_harness.hpp"

namespace wb_oracle {

void run_generated_small_b(OracleStats& stats) {
  std::size_t idx = 18;
  gen::for_each_generated_shape_small_b(
      [&]<class T, bool HasExtra, bool HasConst>(const char* name,
                                                 const T& sample) {
        (void)HasConst;
        const auto tier =
            (idx == 18 || idx == 21 || idx == 30)
                ? MatrixTier::Full
                : (idx % 3 == 0 ? MatrixTier::Core : MatrixTier::Minimal);
        test_shape_matrix<T, HasExtra, /*DefaultConstructible=*/true,
                          /*CheckSchema=*/true>(stats, name, sample, tier);
        ++idx;
      });
}

}  // namespace wb_oracle
