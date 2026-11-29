#include <array>
#include <chrono>
#include <cstdint>
#include <iostream>
#include <map>
#include <memory>
#include <optional>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <string>
#include <variant>
#include <vector>

#include "oracle_harness.hpp"
#include "oracle_types.hpp"

namespace wb_oracle::handcrafted {

// 1. 0-field empty aggregate (must fall back: direct_flattened_field_count_v == 0)
struct EmptyStruct {};

// 2. C arrays (primitives, non-trivial std::string, const elements)
struct WithCArrays {
  int nums[3] = {10, 20, 30};
  std::string words[2] = {"alpha", "beta"};
  const int fixed_arr[2] = {7, 8};
  int tail = 99;
};

// 3. Inheritance (empty base + base with members)
struct EmptyBase {};
struct BaseWithMembers {
  int base_x = 11;
  std::string base_name = "base_val";
};
struct DerivedEmptyBase : EmptyBase {
  int derived_y = 22;
  std::string derived_tag = "dtag";
};
struct DerivedBaseMembers : EmptyBase, BaseWithMembers {};

// 4. Deep nested aggregates (3 levels) + containers + TaggedUnion + rfl::Variant
struct LeafNode {
  int leaf_id = 1;
  std::string leaf_name = "leaf";
  std::optional<double> leaf_weight = 1.25;
};
struct MidNode {
  std::string mid_key = "mid";
  LeafNode child = LeafNode{2, "c", 3.5};
  std::vector<LeafNode> children = {LeafNode{3, "a", std::nullopt}};
};
struct Circle {
  double circle_radius = 2.5;
};
struct Rect {
  double rect_width = 3.0;
  double rect_height = 4.0;
};
using ShapeTU = rfl::TaggedUnion<"shape_kind", Circle, Rect>;
using ShapeVar = rfl::Variant<Circle, Rect>;

struct DeepNestedWithUnions {
  std::string root_title = "scene";
  MidNode main_node = {};
  ShapeTU primary_shape = Circle{5.0};
  ShapeVar alt_shape = Rect{6.0, 7.0};
  std::variant<int, std::string, LeafNode> std_var = LeafNode{9, "v", 0.5};
  std::map<std::string, LeafNode> named_leaves = {{"first", LeafNode{4, "m", 2.0}}};
};

// 5. Flatten edge cases: 2-level nested Flatten, const Flatten, Flatten<Empty>, Flatten+ExtraFields+DefaultVal
struct FlatInnerA {
  int inner_a = 10;
  rfl::DefaultVal<std::string> inner_def = "def_a";
};
struct FlatInnerB {
  rfl::Flatten<FlatInnerA> deep_flat = {};
  rfl::Rename<"renamed_b", int> raw_b = 20;
};
struct FlattenDeep {
  rfl::Flatten<FlatInnerB> level1 = {};
  rfl::Flatten<EmptyStruct> flat_empty = {};
  std::string outer_tail = "tail";
};
struct FlattenConst {
  const rfl::Flatten<FlatInnerA> const_flat = FlatInnerA{33, "cf"};
  int after_val = 44;
};
struct FlattenWithExtra {
  rfl::Flatten<FlatPart> flat_part = FlatPart{55, "fwe"};
  rfl::ExtraFields<std::string> extra_str = {};
  int fixed_count = 3;
};

// 6. ExtraFields at first, middle, and last positions + typed ExtraFields<int>
struct ExtraFirst {
  rfl::ExtraFields<int> extras = {};
  int alpha_field = 1;
  std::string beta_field = "b";
};
struct ExtraMiddle {
  int first_field = 1;
  rfl::ExtraFields<rfl::Generic> mid_extras = {};
  std::string last_field = "z";
};
struct ExtraLast {
  int k_one = 1;
  int k_two = 2;
  rfl::ExtraFields<std::string> tail_extras = {};
};

}  // namespace wb_oracle::handcrafted

template <>
struct rfl::Metadata<wb_oracle::handcrafted::Circle> {
  static constexpr std::string_view description = "Circle geometry";
  static constexpr std::array<rfl::FieldMeta, 1> fields = {{
      {.name = "circle_radius", .description = "Radius in meters"},
  }};
};

int main() {
  using namespace wb_oracle;
  using namespace wb_oracle::handcrafted;

  LiveCounter::reset();
  OracleStats stats;

  // --- A. Hand-crafted edge-case shapes (21 distinct types across 2 TUs) ---
  // Full 22-processor matrix on key feature-representative shapes; Core (8 processors)
  // on the remaining specialized shapes so every feature + processor combination is covered.
  test_shape_matrix<EmptyStruct>(stats, "EmptyStruct", EmptyStruct{}, MatrixTier::Core);
  test_shape_matrix<WithCArrays>(stats, "WithCArrays", WithCArrays{}, MatrixTier::Core);
  test_shape_matrix<DerivedEmptyBase>(stats, "DerivedEmptyBase",
                                      DerivedEmptyBase{}, MatrixTier::Core);
  test_shape_matrix<DerivedBaseMembers>(stats, "DerivedBaseMembers",
                                        DerivedBaseMembers{}, MatrixTier::Core);
  test_shape_matrix<DeepNestedWithUnions>(stats, "DeepNestedWithUnions",
                                          DeepNestedWithUnions{}, MatrixTier::Full);
  test_shape_matrix<FlattenDeep>(stats, "FlattenDeep", FlattenDeep{}, MatrixTier::Full);
  test_shape_matrix<FlattenConst>(stats, "FlattenConst", FlattenConst{}, MatrixTier::Core);
  test_shape_matrix<FlattenWithExtra, /*HasExtra=*/true>(
      stats, "FlattenWithExtra", FlattenWithExtra{}, MatrixTier::Core);
  test_shape_matrix<ExtraFirst, /*HasExtra=*/true>(stats, "ExtraFirst",
                                                   ExtraFirst{}, MatrixTier::Core);
  test_shape_matrix<ExtraMiddle, /*HasExtra=*/true>(stats, "ExtraMiddle",
                                                    ExtraMiddle{}, MatrixTier::Core);
  test_shape_matrix<ExtraLast, /*HasExtra=*/true>(stats, "ExtraLast",
                                                  ExtraLast{}, MatrixTier::Full);

  // Handcrafted part B (TrackedNDC, Const, MoveOnly, Enums, Wrappers, Metadata, Tricky names, throwing parse)
  run_handcrafted_b(stats);

  // --- B. All 65 deterministically generated randomized shapes (1..64 fields) ---
  run_generated_small_a(stats);
  run_generated_small_b(stats);
  run_generated_w24(stats);
  run_generated_w32_a(stats);
  run_generated_w32_b(stats);
  run_generated_w48(stats);
  run_generated_w64_plain(stats);
  run_generated_w64_rich(stats);
  run_generated_w64_flatten(stats);
  run_generated_w64_extra(stats);
  run_generated_w64_moveonly(stats);
  run_generated_seeded(stats);

  // Final global Tracked lifetime invariant check
  if (LiveCounter::live.load() != 0 ||
      LiveCounter::constructed.load() != LiveCounter::destroyed.load() ||
      LiveCounter::double_destroys.load() != 0) {
    stats.record_divergence(
        "GLOBAL", "ALL", "lifetime_final", "end",
        "live=" + std::to_string(LiveCounter::live.load()) +
            " constructed=" + std::to_string(LiveCounter::constructed.load()) +
            " destroyed=" + std::to_string(LiveCounter::destroyed.load()) +
            " double_destroys=" +
            std::to_string(LiveCounter::double_destroys.load()));
  }

  // Print structured summary report
  std::cout << "=== wb_diff_oracle Summary ===\n";
  std::cout << "shapes_tested:        " << stats.shapes_tested << "\n";
  std::cout << "combos_tested:        " << stats.combos_tested << "\n";
  std::cout << "combos_table_active:  " << stats.combos_table_active << "\n";
  std::cout << "combos_fallback:      " << stats.combos_fallback << "\n";
  std::cout << "write_checks:         " << stats.write_checks << "\n";
  std::cout << "schema_checks:        " << stats.schema_checks << "\n";
  std::cout << "read_checks:          " << stats.read_checks << "\n";
  std::cout << "lifetime_checks:      " << stats.lifetime_checks << "\n";
  std::cout << "tracked_constructed:  " << LiveCounter::constructed.load() << "\n";
  std::cout << "tracked_destroyed:    " << LiveCounter::destroyed.load() << "\n";
  std::cout << "tracked_live_end:     " << LiveCounter::live.load() << "\n";
  std::cout << "tracked_double_dtor:  " << LiveCounter::double_destroys.load() << "\n";
  std::cout << "error_msg_diffs:      " << stats.error_msg_diffs << "\n";
  std::cout << "divergences_total:    " << stats.divergences.size() << "\n";

  if (!stats.error_msg_diff_samples.empty()) {
    std::cout << "\n--- Sample Error Message Wording Diffs (both failed) ---\n";
    for (const auto& s : stats.error_msg_diff_samples) {
      std::cout << "  [ERR_DIFF] " << s << "\n";
    }
  }

  if (!stats.divergences.empty()) {
    std::cout << "\n--- Divergences Found ---\n";
    for (std::size_t i = 0; i < stats.divergences.size(); ++i) {
      const auto& d = stats.divergences[i];
      std::cout << "  [" << i << "] shape=" << d.shape
                << " procs=" << d.processors << " phase=" << d.phase
                << " mut=" << d.mutation << " :: " << d.detail << "\n";
    }
  }

  return stats.divergences.empty() ? 0 : 1;
}
