#include <gtest/gtest.h>

#include <memory>
#include <rfl.hpp>
#include <rfl/AllOf.hpp>
#include <rfl/AnyOf.hpp>
#include <rfl/OneOf.hpp>
#include <rfl/comparisons.hpp>
#include <rfl/json.hpp>
#include <string>
#include <vector>

namespace test_combinator_validators_nonrec {

struct Tracked {
  int val = 0;
  inline static int copies = 0;
  Tracked() = default;
  explicit Tracked(int v) : val(v) {}
  Tracked(const Tracked& o) : val(o.val) { ++copies; }
  Tracked(Tracked&& o) noexcept : val(o.val) {}
  Tracked& operator=(const Tracked& o) {
    val = o.val;
    ++copies;
    return *this;
  }
  Tracked& operator=(Tracked&& o) noexcept {
    val = o.val;
    return *this;
  }
};

struct NonMoveAssignable {
  const int val;
  explicit NonMoveAssignable(int v) : val(v) {}
  NonMoveAssignable(const NonMoveAssignable&) = default;
  NonMoveAssignable(NonMoveAssignable&&) noexcept = default;
  NonMoveAssignable& operator=(const NonMoveAssignable&) = delete;
  NonMoveAssignable& operator=(NonMoveAssignable&&) = delete;
};

template <int Tag, bool ShouldPass>
struct RecordStep {
  inline static std::vector<int>* log = nullptr;
  template <class T>
  static rfl::Result<T> validate(T v) {
    if (log) log->push_back(Tag);
    if constexpr (ShouldPass) {
      return v;
    } else {
      return rfl::error("fail_" + std::to_string(Tag));
    }
  }
};

struct AddOne {
  static rfl::Result<int> validate(int v) { return v + 1; }
};

struct MulTwo {
  static rfl::Result<int> validate(int v) { return v * 2; }
};

struct NonNullPtr {
  static rfl::Result<std::unique_ptr<int>> validate(std::unique_ptr<int> p) {
    if (!p) return rfl::error("null");
    return p;
  }
};

struct PositivePtr {
  static rfl::Result<std::unique_ptr<int>> validate(std::unique_ptr<int> p) {
    if (*p <= 0) return rfl::error("non-positive");
    return p;
  }
};

TEST(json, test_all_of_nonrec_order_short_circuit_and_zero_copy) {
  std::vector<int> log;
  RecordStep<1, true>::log = &log;
  RecordStep<2, false>::log = &log;
  RecordStep<3, true>::log = &log;

  auto r = rfl::AllOf<RecordStep<1, true>, RecordStep<2, false>,
                      RecordStep<3, true>>::validate(7);
  ASSERT_FALSE(r.has_value());
  EXPECT_EQ(r.error().what(), "fail_2");
  EXPECT_EQ(log, (std::vector<int>{1, 2}));

  // Chained value transformation order: (5 + 1) * 2 == 12
  auto tr = rfl::AllOf<AddOne, MulTwo>::validate(5);
  ASSERT_TRUE(tr.has_value());
  EXPECT_EQ(*tr, 12);

  // Zero-copy move semantics & move-only support
  Tracked::copies = 0;
  auto tc = rfl::AllOf<RecordStep<1, true>, RecordStep<3, true>>::validate(
      Tracked{9});
  ASSERT_TRUE(tc.has_value());
  EXPECT_EQ(tc->val, 9);
  EXPECT_EQ(Tracked::copies, 0);

  auto mp = rfl::AllOf<NonNullPtr, PositivePtr>::validate(
      std::make_unique<int>(42));
  ASSERT_TRUE(mp.has_value());
  EXPECT_EQ(**mp, 42);

  // Non-move-assignable T exercises placement Slot fallback
  auto nma = rfl::AllOf<RecordStep<1, true>, RecordStep<3, true>>::validate(
      NonMoveAssignable{11});
  ASSERT_TRUE(nma.has_value());
  EXPECT_EQ(nma->val, 11);
}

TEST(json, test_one_of_nonrec_exact_errors_and_overlap) {
  using O3 = rfl::OneOf<rfl::EqualTo<1>, rfl::EqualTo<2>, rfl::EqualTo<3>>;
  ASSERT_TRUE(O3::validate(2).has_value());

  auto none = O3::validate(99);
  ASSERT_FALSE(none.has_value());
  EXPECT_NE(none.error().what().find("Expected exactly 1 out of 3 validations to pass, but 0 of them did."),
            std::string::npos);
  EXPECT_NE(none.error().what().find("\n1) "), std::string::npos);
  EXPECT_NE(none.error().what().find("\n3) "), std::string::npos);

  using Overlap = rfl::OneOf<rfl::Minimum<0>, rfl::Maximum<10>>;
  auto both = Overlap::validate(5);
  ASSERT_FALSE(both.has_value());
  EXPECT_NE(both.error().what().find("Expected exactly 1 out of 2 validations to pass, but 2 of them did."),
            std::string::npos);

  auto single = rfl::OneOf<rfl::EqualTo<7>>::validate(7);
  ASSERT_TRUE(single.has_value());
}

TEST(json, test_any_of_nonrec_short_circuit_and_nma) {
  std::vector<int> log;
  RecordStep<1, false>::log = &log;
  RecordStep<2, true>::log = &log;
  RecordStep<3, true>::log = &log;

  auto r = rfl::AnyOf<RecordStep<1, false>, RecordStep<2, true>,
                      RecordStep<3, true>>::validate(10);
  ASSERT_TRUE(r.has_value());
  EXPECT_EQ(log, (std::vector<int>{1, 2}));

  // First-branch fast path
  log.clear();
  auto first = rfl::AnyOf<RecordStep<2, true>, RecordStep<3, true>>::validate(10);
  ASSERT_TRUE(first.has_value());
  EXPECT_EQ(log, (std::vector<int>{2}));

  // All fail
  auto fail = rfl::AnyOf<rfl::EqualTo<1>, rfl::EqualTo<2>>::validate(9);
  ASSERT_FALSE(fail.has_value());
  EXPECT_NE(fail.error().what().find("Expected at least one of the following validations to pass"),
            std::string::npos);

  // Non-move-assignable T
  auto nma = rfl::AnyOf<RecordStep<1, false>, RecordStep<2, true>>::validate(
      NonMoveAssignable{19});
  ASSERT_TRUE(nma.has_value());
  EXPECT_EQ(nma->val, 19);
}

}  // namespace test_combinator_validators_nonrec
