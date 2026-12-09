#include <gtest/gtest.h>

#include <rfl/Literal.hpp>
#include <rfl/visit.hpp>
#include <string>

namespace test_visit_tree_dedup {

struct DirectVisitor {
  template <int I>
  int visit(const int _bias) const {
    return I * 10 + _bias;
  }
};

TEST(generic, test_visit_tree_literal_and_direct_visitor) {
  using Color = rfl::Literal<"red", "green", "blue", "yellow", "purple">;
  const auto visitor = [](const auto _lit, const int _scale) -> std::string {
    return _lit.str() + ":" + std::to_string(_scale);
  };
  const int scale = 100;
  for (int i = 0; i < 5; ++i) {
    const auto lit = Color::from_value(static_cast<typename Color::ValueType>(i));
    ASSERT_TRUE(lit.has_value());
    EXPECT_EQ(rfl::visit(visitor, *lit, scale), lit->str() + ":100");
  }

  const DirectVisitor dv{};
  for (int i = 0; i < 8; ++i) {
    EXPECT_EQ((rfl::internal::VisitTree::visit<0, 8, DirectVisitor>(dv, i, 7)),
              i * 10 + 7);
  }
}

}  // namespace test_visit_tree_dedup
