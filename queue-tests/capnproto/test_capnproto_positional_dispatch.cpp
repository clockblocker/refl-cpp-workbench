#include <gtest/gtest.h>

#include <rfl.hpp>
#include <rfl/capnproto.hpp>
#include <string>

namespace test_capnproto_positional_dispatch {

struct TrackedElem {
  std::string s;
  static inline int live = 0;
  TrackedElem() { ++live; }
  TrackedElem(const TrackedElem& o) : s(o.s) { ++live; }
  TrackedElem(TrackedElem&& o) noexcept : s(std::move(o.s)) { ++live; }
  TrackedElem& operator=(const TrackedElem&) = default;
  TrackedElem& operator=(TrackedElem&&) noexcept = default;
  ~TrackedElem() { --live; }
  using ReflectionType = std::string;
  const std::string& reflection() const { return s; }
  TrackedElem(const std::string& v) : s(v) { ++live; }
};

struct SchemafulRawInput {
  int f0;
  std::string f1;
  int f2;
  std::string f3;
  int f4;
};

struct SchemafulFailFastRec {
  rfl::Validator<int, rfl::Minimum<0>> f0;
  TrackedElem f1;
  rfl::Validator<int, rfl::Minimum<0>> f2;
  TrackedElem f3;
  rfl::Validator<int, rfl::Minimum<0>> f4;
};

struct Wide16 {
  int f0; std::string f1; int f2; std::string f3;
  int f4; std::string f5; int f6; std::string f7;
  int f8; std::string f9; int f10; std::string f11;
  int f12; std::string f13; int f14; std::string f15;
  bool operator==(const Wide16&) const = default;
};

TEST(capnproto_positional_dispatch, wide_roundtrip_failfast_and_destruction) {
  Wide16 w{1, "a", 2, "b", 3, "c", 4, "d", 5, "e", 6, "f", 7, "g", 8, "h"};
  const auto bytes = rfl::capnproto::write(w);
  const auto dec = rfl::capnproto::read<Wide16>(bytes);
  ASSERT_TRUE(dec.has_value()) << dec.error().what();
  EXPECT_EQ(*dec, w);

  const SchemafulRawInput bad_in{-1, "s1", -2, "s3", -3};
  TrackedElem::live = 0;
  {
    const auto b = rfl::capnproto::write(bad_in);
    const auto r_all = rfl::capnproto::read<SchemafulFailFastRec>(b);
    ASSERT_FALSE(r_all.has_value());
    EXPECT_NE(std::string(r_all.error().what()).find("Found 3 errors:"), std::string::npos);
    EXPECT_EQ(TrackedElem::live, 0);

    const auto r_ff = rfl::capnproto::read<SchemafulFailFastRec, rfl::FailFast>(b);
    ASSERT_FALSE(r_ff.has_value());
    EXPECT_NE(std::string(r_ff.error().what()).find("f0"), std::string::npos);
    EXPECT_EQ(TrackedElem::live, 0);
  }
  const SchemafulRawInput mid_bad_in{1, "constructed_f1", -2, "never_f3", -3};
  {
    const auto b = rfl::capnproto::write(mid_bad_in);
    const auto r_ff = rfl::capnproto::read<SchemafulFailFastRec, rfl::FailFast>(b);
    ASSERT_FALSE(r_ff.has_value());
    EXPECT_NE(std::string(r_ff.error().what()).find("f2"), std::string::npos);
    EXPECT_EQ(TrackedElem::live, 0);
  }
}

}  // namespace test_capnproto_positional_dispatch
