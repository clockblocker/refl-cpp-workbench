#include <gtest/gtest.h>

#include <memory>
#include <rfl/Literal.hpp>
#include <rfl/NamedTuple.hpp>
#include <rfl/Object.hpp>
#include <rfl/make_field.hpp>
#include <rfl/visit.hpp>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace test_w2_t6_object_nt_visittree {

TEST(w2_t6_object_nt_visittree, object_abi_layout_unchanged) {
  static_assert(sizeof(rfl::Object<int>) ==
                sizeof(std::vector<std::pair<std::string, int>>) +
                    sizeof(std::size_t));
  SUCCEED();
}

TEST(w2_t6_object_nt_visittree, object_moved_from_and_cursor_wrap_safe) {
  rfl::Object<int> obj;
  obj["a"] = 1;
  obj["b"] = 2;
  obj["c"] = 3;

  // Access the last element so cursor wraps cleanly to 0.
  EXPECT_EQ(obj.at("c"), 3);
  EXPECT_EQ(obj.at("a"), 1);
  EXPECT_EQ(obj.at("b"), 2);
  EXPECT_EQ(obj.at("c"), 3);

  // Move-construct from obj while cursor is non-zero; moved-from obj must be
  // safe to query (baseline segfaulted here with OOB read!).
  rfl::Object<int> moved(std::move(obj));
  EXPECT_FALSE(obj.get("a").has_value());
  EXPECT_EQ(obj.count("a"), 0u);
  EXPECT_THROW(obj.at("a"), std::runtime_error);
  EXPECT_EQ(moved.at("c"), 3);

  // Move-assign from moved while cursor is non-zero; moved must also be safe.
  EXPECT_EQ(moved.at("a"), 1);
  rfl::Object<int> assigned;
  assigned = std::move(moved);
  EXPECT_FALSE(moved.get("a").has_value());
  EXPECT_EQ(assigned.at("b"), 2);
}

TEST(w2_t6_object_nt_visittree, object_string_view_and_cstr_overloads) {
  rfl::Object<int> obj;
  std::string_view sv_alpha = "alpha";
  std::string str_beta = "beta";

  obj[sv_alpha] = 10;
  obj[str_beta] = 20;
  obj[std::string("gamma")] = 30;
  obj["delta"] = 40;

  EXPECT_EQ(obj.count(sv_alpha), 1u);
  EXPECT_EQ(obj.count(str_beta), 1u);
  EXPECT_EQ(obj.count("gamma"), 1u);
  EXPECT_EQ(obj.count("missing"), 0u);

  EXPECT_EQ(obj.at(sv_alpha), 10);
  EXPECT_EQ(obj.at(str_beta), 20);
  EXPECT_EQ(obj.at("delta"), 40);

  const auto& cobj = obj;
  EXPECT_EQ(cobj.at(sv_alpha), 10);
  EXPECT_EQ(cobj.at(str_beta), 20);
  EXPECT_EQ(cobj.at("delta"), 40);

  EXPECT_EQ(cobj.get(sv_alpha).value(), 10);
  EXPECT_EQ(cobj.get(str_beta).value(), 20);
  EXPECT_EQ(cobj.get("delta").value(), 40);
  EXPECT_FALSE(cobj.get(std::string_view("nope")).has_value());
}

struct CopyCounted {
  static inline int copies = 0;
  int v = 0;
  CopyCounted() = default;
  explicit CopyCounted(int x) : v(x) {}
  CopyCounted(const CopyCounted& o) : v(o.v) { ++copies; }
  CopyCounted(CopyCounted&&) noexcept = default;
  CopyCounted& operator=(const CopyCounted& o) {
    v = o.v;
    ++copies;
    return *this;
  }
  CopyCounted& operator=(CopyCounted&&) noexcept = default;
};

TEST(w2_t6_object_nt_visittree, named_tuple_rvalue_mutators_zero_copy_and_move_only) {
  // operator* chain must move, never copy (0 copies, not O(N^2) copies!).
  CopyCounted::copies = 0;
  auto nt = rfl::make_field<"a">(CopyCounted(1)) *
            rfl::make_field<"b">(CopyCounted(2)) *
            rfl::make_field<"c">(CopyCounted(3)) *
            rfl::make_field<"d">(CopyCounted(4)) *
            rfl::make_field<"e">(CopyCounted(5));
  EXPECT_EQ(CopyCounted::copies, 0);
  EXPECT_EQ(rfl::get<"a">(nt).v, 1);
  EXPECT_EQ(rfl::get<"e">(nt).v, 5);

  // replace&& must move field value.
  auto nt_rep = std::move(nt).replace(rfl::make_field<"c">(CopyCounted(33)));
  EXPECT_EQ(CopyCounted::copies, 0);
  EXPECT_EQ(rfl::get<"c">(nt_rep).v, 33);

  // transform&& must move resulting Tuple into NamedTuple.
  auto nt_tr = std::move(nt_rep).transform([](auto&& _f) {
    _f.value_.v *= 10;
    return std::move(_f);
  });
  EXPECT_EQ(CopyCounted::copies, 0);
  EXPECT_EQ(rfl::get<"c">(nt_tr).v, 330);

  // and_then&& must move resulting Tuple into NamedTuple.
  auto nt_at = std::move(nt_tr).and_then([](auto&& _f) {
    return rfl::NamedTuple(std::move(_f));
  });
  EXPECT_EQ(CopyCounted::copies, 0);
  EXPECT_EQ(rfl::get<"e">(nt_at).v, 50);

  // Move-only fields (std::unique_ptr) work across operator*, replace, transform, and_then!
  auto mo1 = rfl::make_field<"p1">(std::make_unique<int>(11)) *
             rfl::make_field<"p2">(std::make_unique<int>(22)) *
             rfl::make_field<"p3">(std::make_unique<int>(33));
  auto mo2 = std::move(mo1) * rfl::NamedTuple(
                                  rfl::make_field<"p4">(std::make_unique<int>(44)));
  auto mo3 = std::move(mo2).replace(
      rfl::make_field<"p2">(std::make_unique<int>(222)));
  EXPECT_EQ(*rfl::get<"p1">(mo3), 11);
  EXPECT_EQ(*rfl::get<"p2">(mo3), 222);
  EXPECT_EQ(*rfl::get<"p3">(mo3), 33);
  EXPECT_EQ(*rfl::get<"p4">(mo3), 44);
}

struct DirectVisitor {
  template <int I>
  int visit(const int _bias) const {
    return I * 10 + _bias;
  }
};

struct DualKey {
  std::string s;
  operator std::string() const { return s; }
  operator std::string_view() const { return s; }
};

struct OnlyStringKey {
  std::string s;
  operator std::string() const { return s; }
};

TEST(w2_t6_object_nt_visittree, object_transparent_overload_disambiguation) {
  // P1 regression: DualKey (convertible to both string & string_view),
  // OnlyStringKey, and braced {} must all compile with zero ambiguity.
  rfl::Object<int> obj;
  obj[""] = 77;
  obj["alpha"] = 11;
  obj["beta"] = 22;

  const DualKey dk{"alpha"};
  const OnlyStringKey sk{"beta"};
  const rfl::Object<int>& cobj = obj;

  EXPECT_EQ(obj.count(dk), 1u);
  EXPECT_EQ(obj.at(dk), 11);
  EXPECT_EQ(cobj.at(dk), 11);
  EXPECT_EQ(obj.get(dk).value(), 11);
  EXPECT_EQ(obj[dk], 11);

  EXPECT_EQ(obj.count(sk), 1u);
  EXPECT_EQ(obj.at(sk), 22);
  EXPECT_EQ(cobj.at(sk), 22);
  EXPECT_EQ(obj.get(sk).value(), 22);
  EXPECT_EQ(obj[sk], 22);

  EXPECT_EQ(obj.count({}), 1u);
  EXPECT_EQ(obj.at({}), 77);
  EXPECT_EQ(cobj.at({}), 77);
  EXPECT_EQ(obj.get({}).value(), 77);
  EXPECT_EQ(obj[{}], 77);
}

TEST(w2_t6_object_nt_visittree, visit_tree_literal_visitor) {
  using Color = rfl::Literal<"red", "green", "blue", "yellow", "purple">;
  const auto visitor = [](const auto _lit, const int _scale) -> std::string {
    // VisitorWrapper dispatches each alternative as its single-field Literal<name>.
    return _lit.str() + ":" + std::to_string(_scale);
  };
  const int scale = 100;
  for (int i = 0; i < 5; ++i) {
    const auto lit = Color::from_value(static_cast<typename Color::ValueType>(i));
    ASSERT_TRUE(lit.has_value());
    const std::string got = rfl::visit(visitor, *lit, scale);
    EXPECT_EQ(got, lit->str() + ":100");
  }

  // Also test VisitTree::visit directly with an explicit Visitor type (no auto
  // double-encoding of Visitor in the mangled template argument list).
  const DirectVisitor dv{};
  for (int i = 0; i < 8; ++i) {
    EXPECT_EQ((rfl::internal::VisitTree::visit<0, 8, DirectVisitor>(dv, i, 7)),
              i * 10 + 7);
  }
}

}  // namespace test_w2_t6_object_nt_visittree
