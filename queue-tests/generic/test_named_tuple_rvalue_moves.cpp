#include <gtest/gtest.h>

#include <memory>
#include <rfl/NamedTuple.hpp>
#include <rfl/get.hpp>
#include <rfl/make_field.hpp>
#include <utility>

namespace test_named_tuple_rvalue_moves {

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

TEST(generic, test_named_tuple_rvalue_mutators_zero_copy_and_move_only) {
  CopyCounted::copies = 0;
  auto nt = rfl::make_field<"a">(CopyCounted(1)) *
            rfl::make_field<"b">(CopyCounted(2)) *
            rfl::make_field<"c">(CopyCounted(3)) *
            rfl::make_field<"d">(CopyCounted(4)) *
            rfl::make_field<"e">(CopyCounted(5));
  EXPECT_EQ(CopyCounted::copies, 0);
  EXPECT_EQ(rfl::get<"a">(nt).v, 1);
  EXPECT_EQ(rfl::get<"e">(nt).v, 5);

  auto nt_rep = std::move(nt).replace(rfl::make_field<"c">(CopyCounted(33)));
  EXPECT_EQ(CopyCounted::copies, 0);
  EXPECT_EQ(rfl::get<"c">(nt_rep).v, 33);

  auto nt_tr = std::move(nt_rep).transform([](auto&& _f) {
    _f.value_.v *= 10;
    return std::move(_f);
  });
  EXPECT_EQ(CopyCounted::copies, 0);
  EXPECT_EQ(rfl::get<"c">(nt_tr).v, 330);

  auto nt_at = std::move(nt_tr).and_then([](auto&& _f) {
    return rfl::NamedTuple(std::move(_f));
  });
  EXPECT_EQ(CopyCounted::copies, 0);
  EXPECT_EQ(rfl::get<"e">(nt_at).v, 50);

  auto mo1 = rfl::make_field<"p1">(std::make_unique<int>(11)) *
             rfl::make_field<"p2">(std::make_unique<int>(22)) *
             rfl::make_field<"p3">(std::make_unique<int>(33));
  auto mo2 = std::move(mo1) *
             rfl::NamedTuple(rfl::make_field<"p4">(std::make_unique<int>(44)));
  auto mo3 = std::move(mo2).replace(
      rfl::make_field<"p2">(std::make_unique<int>(222)));
  EXPECT_EQ(*rfl::get<"p1">(mo3), 11);
  EXPECT_EQ(*rfl::get<"p2">(mo3), 222);
  EXPECT_EQ(*rfl::get<"p3">(mo3), 33);
  EXPECT_EQ(*rfl::get<"p4">(mo3), 44);

  // Multi-arg replace with rfl::default_value (must work on GCC 13 and Clang).
  auto def_nt = rfl::make_field<"a">(42) * rfl::make_field<"b">(std::string("hi")) *
                rfl::make_field<"c">(7);
  auto def_rep = std::move(def_nt).replace(
      rfl::make_field<"a">(rfl::default_value),
      rfl::make_field<"b">(rfl::default_value));
  EXPECT_EQ(rfl::get<"a">(def_rep), 0);
  EXPECT_EQ(rfl::get<"b">(def_rep), "");
  EXPECT_EQ(rfl::get<"c">(def_rep), 7);
}

}  // namespace test_named_tuple_rvalue_moves
