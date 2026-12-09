#include <gtest/gtest.h>
#include <yaml-cpp/yaml.h>

#include <memory>
#include <optional>
#include <rfl/Generic.hpp>
#include <rfl/yaml.hpp>
#include <string>
#include <vector>

namespace test_yaml_v2 {

struct NodeBox {
  int val = 0;
  std::optional<std::unique_ptr<NodeBox>> next;
};

struct SharedLeaf {
  int x;
  std::string y;
};

struct DagPair {
  SharedLeaf a;
  SharedLeaf b;
};

TEST(yaml_pr7g, cyclic_alias_and_dag_reuse) {
  const std::string cyclic_map = "a: &self\n  b: *self\n";
  const auto r1 = rfl::yaml::read<rfl::Generic>(cyclic_map);
  EXPECT_FALSE(r1.has_value());
  EXPECT_NE(r1.error().what().find("Recursive YAML alias"), std::string::npos);

  const std::string cyclic_seq = "&seq\n- *seq\n";
  const auto r2 = rfl::yaml::read<rfl::Generic>(cyclic_seq);
  EXPECT_FALSE(r2.has_value());
  EXPECT_NE(r2.error().what().find("Recursive YAML alias"), std::string::npos);

  const std::string dag_yaml =
      "a: &leaf\n  x: 42\n  y: ok\nb: *leaf\n";
  const auto r3 = rfl::yaml::read<DagPair>(dag_yaml);
  ASSERT_TRUE(r3.has_value()) << r3.error().what();
  EXPECT_EQ(r3->a.x, 42);
  EXPECT_EQ(r3->b.x, 42);
  EXPECT_EQ(r3->b.y, "ok");
}

TEST(yaml_pr7g, unmarked_synthetic_cycles_and_colliding_mark_pos) {
  const std::string empty;
  // Synthetic unmarked cycle (Mark().pos == -1).
  {
    YAML::Node root(YAML::NodeType::Map);
    YAML::Node child(YAML::NodeType::Map);
    root["child"] = child;
    child["back"] = root;
    const auto r = rfl::yaml::read<rfl::Generic>(
        rfl::yaml::Reader::InputVarType(root), empty);
    EXPECT_FALSE(r.has_value());
    EXPECT_NE(r.error().what().find("Recursive YAML alias"), std::string::npos);
    child["back"] = YAML::Node();
  }

  // Deep unmarked chain crossing inline cap (depth 75) ending in a cycle.
  {
    std::vector<YAML::Node> chain(75);
    for (size_t i = 0; i < chain.size(); ++i) {
      chain[i] = YAML::Node(YAML::NodeType::Map);
      chain[i]["v"] = static_cast<int>(i);
    }
    for (size_t i = 0; i + 1 < chain.size(); ++i) {
      chain[i]["next"] = chain[i + 1];
    }
    // Non-cyclic deep unmarked succeeds:
    const auto ok = rfl::yaml::read<rfl::Generic>(
        rfl::yaml::Reader::InputVarType(chain[0]), empty);
    ASSERT_TRUE(ok.has_value()) << ok.error().what();

    // Close cycle back to depth 0:
    chain.back()["next"] = chain[0];
    const auto cyc = rfl::yaml::read<rfl::Generic>(
        rfl::yaml::Reader::InputVarType(chain[0]), empty);
    EXPECT_FALSE(cyc.has_value());
    EXPECT_NE(cyc.error().what().find("Recursive YAML alias"),
              std::string::npos);
    // Break cycle before destruction so yaml-cpp doesn't leak shared_ptr cycle.
    chain.back()["next"] = YAML::Node();
  }

  // Grafted subtrees from distinct YAML::Load roots with identical Mark().pos.
  {
    YAML::Node a = YAML::Load("val: 1\n");
    YAML::Node b = YAML::Load("val: 2\n");
    ASSERT_EQ(a.Mark().pos, b.Mark().pos);
    a["next"] = b;
    const auto r =
        rfl::yaml::read<NodeBox>(rfl::yaml::Reader::InputVarType(a), empty);
    ASSERT_TRUE(r.has_value()) << r.error().what();
    EXPECT_EQ(r->val, 1);
    ASSERT_TRUE(r->next.has_value() && *r->next != nullptr);
    EXPECT_EQ((*r->next)->val, 2);

    // Graft cycle between distinct roots sharing Mark().pos:
    b["next"] = a;
    const auto r_cyc = rfl::yaml::read<rfl::Generic>(
        rfl::yaml::Reader::InputVarType(a), empty);
    EXPECT_FALSE(r_cyc.has_value());
    EXPECT_NE(r_cyc.error().what().find("Recursive YAML alias"),
              std::string::npos);
    b["next"] = YAML::Node();
  }
}

TEST(yaml_pr7g, deep_parsed_chain_spill_and_cleanup) {
  auto make_deep_yaml = [](int depth) {
    std::string y;
    for (int i = 0; i < depth; ++i) {
      y.append(static_cast<size_t>(i) * 2, ' ');
      y += "val: " + std::to_string(i) + "\n";
      if (i + 1 < depth) {
        y.append(static_cast<size_t>(i) * 2, ' ');
        y += "next:\n";
      }
    }
    return y;
  };

  // Depth 90 exceeds kInlineCap=64 -> spills to heap and cleans up on return.
  const auto y90 = make_deep_yaml(90);
  const auto r90 = rfl::yaml::read<NodeBox>(y90);
  ASSERT_TRUE(r90.has_value()) << r90.error().what();
  int count = 0;
  const NodeBox* cur = &(*r90);
  while (cur != nullptr) {
    EXPECT_EQ(cur->val, count);
    ++count;
    cur = (cur->next && *cur->next) ? cur->next->get() : nullptr;
  }
  EXPECT_EQ(count, 90);

  // Follow-up shallow parse and second deep parse must work identically.
  const auto r5 = rfl::yaml::read<NodeBox>(make_deep_yaml(5));
  ASSERT_TRUE(r5.has_value()) << r5.error().what();
  EXPECT_EQ(r5->val, 0);

  const auto r80 = rfl::yaml::read<NodeBox>(make_deep_yaml(80));
  ASSERT_TRUE(r80.has_value()) << r80.error().what();
}

TEST(yaml_pr7g, deep_parsed_alias_cycles_and_diamond_dags_across_tiers) {
  // 1. Parsed sequence alias cycles `&cyc [- *cyc]` at depth 15 (inline
  // bucketed tier) and depth 70 (heap-spilled tier).
  for (int depth : {15, 70}) {
    std::string y;
    for (int i = 0; i < depth; ++i) {
      y.append(static_cast<size_t>(i) * 2, ' ');
      y += "n:\n";
    }
    y.append(static_cast<size_t>(depth) * 2, ' ');
    y += "&cyc\n";
    y.append(static_cast<size_t>(depth) * 2, ' ');
    y += "- *cyc\n";
    const auto r = rfl::yaml::read<rfl::Generic>(y);
    ASSERT_FALSE(r.has_value()) << "depth=" << depth;
    EXPECT_NE(r.error().what().find("Recursive YAML alias"), std::string::npos);
  }

  // 2. Back-to-root map alias cycle `&root { ... back: *root }` at depths 15 &
  // 70 (cross-tier: root anchored in linear tier, alias resolved in bucketed /
  // heap-spilled tiers).
  for (int depth : {15, 70}) {
    std::string y = "&root\n";
    for (int i = 0; i < depth; ++i) {
      y.append(static_cast<size_t>(i) * 2, ' ');
      y += "n:\n";
    }
    y.append(static_cast<size_t>(depth) * 2, ' ');
    y += "back: *root\n";
    const auto r = rfl::yaml::read<rfl::Generic>(y);
    ASSERT_FALSE(r.has_value()) << "depth=" << depth;
    EXPECT_NE(r.error().what().find("Recursive YAML alias"), std::string::npos);
  }

  // 3. Cross-tier anchor at depth 5 -> alias cycle at depth 70.
  {
    std::string y;
    for (int i = 0; i < 5; ++i) {
      y.append(static_cast<size_t>(i) * 2, ' ');
      y += "n:\n";
    }
    y.append(10, ' ');
    y += "a: &mid\n";
    for (int i = 6; i < 70; ++i) {
      y.append(static_cast<size_t>(i) * 2, ' ');
      y += "n:\n";
    }
    y.append(140, ' ');
    y += "back: *mid\n";
    const auto r = rfl::yaml::read<rfl::Generic>(y);
    ASSERT_FALSE(r.has_value());
    EXPECT_NE(r.error().what().find("Recursive YAML alias"), std::string::npos);
  }

  // 4. Deep non-cyclic diamond DAG at depth 15 and depth 70 (unwind & re-enter
  // shared anchor must produce ZERO false positives).
  for (int depth : {15, 70}) {
    std::string y = "left:\n";
    for (int i = 1; i < depth; ++i) {
      y.append(static_cast<size_t>(i) * 2, ' ');
      y += "n:\n";
    }
    y.append(static_cast<size_t>(depth) * 2, ' ');
    y += "leaf: &shared { x: 7, y: dag }\n";
    y += "right:\n";
    for (int i = 1; i < depth; ++i) {
      y.append(static_cast<size_t>(i) * 2, ' ');
      y += "n:\n";
    }
    y.append(static_cast<size_t>(depth) * 2, ' ');
    y += "leaf: *shared\n";
    const auto r = rfl::yaml::read<rfl::Generic>(y);
    ASSERT_TRUE(r.has_value()) << "depth=" << depth << ": " << r.error().what();
  }

  // 5. Grafted distinct YAML::Load roots colliding on Mark().pos == 0 inside
  // the bucketed tier (depth 15): non-cycle succeeds, cycle caught.
  {
    const std::string empty;
    std::string prefix_yaml;
    for (int i = 0; i < 15; ++i) {
      prefix_yaml.append(static_cast<size_t>(i) * 2, ' ');
      prefix_yaml += "n:\n";
    }
    prefix_yaml.append(30, ' ');
    prefix_yaml += "v: 1\n";

    YAML::Node a = YAML::Load(prefix_yaml);
    YAML::Node b = YAML::Load("v: 2\n");
    ASSERT_EQ(a.Mark().pos, b.Mark().pos);

    YAML::Node cur = a;
    for (int i = 0; i < 15; ++i) {
      cur.reset(cur["n"]);
    }
    cur["graft"] = b;
    const auto ok = rfl::yaml::read<rfl::Generic>(
        rfl::yaml::Reader::InputVarType(a), empty);
    ASSERT_TRUE(ok.has_value()) << ok.error().what();

    b["back"] = a;
    const auto cyc = rfl::yaml::read<rfl::Generic>(
        rfl::yaml::Reader::InputVarType(a), empty);
    ASSERT_FALSE(cyc.has_value());
    EXPECT_NE(cyc.error().what().find("Recursive YAML alias"),
              std::string::npos);
    b["back"] = YAML::Node();
  }
}

}  // namespace test_yaml_v2
