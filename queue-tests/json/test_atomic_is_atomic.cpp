#include <gtest/gtest.h>

#include <array>
#include <atomic>
#include <memory>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <string>
#include <type_traits>

namespace test_atomic_is_atomic {

struct EmptyStruct {};

struct SmallStruct {
  int a = 0;
  std::string b;
  bool operator==(const SmallStruct&) const = default;
};

struct FlattenedOuter {
  int tag = 0;
  rfl::Flatten<SmallStruct> inner;
};

struct AtomicLeaf {
  std::atomic<int> count{0};
  std::atomic_flag flag = ATOMIC_FLAG_INIT;
};

struct NestedAtomic {
  std::string label;
  SmallStruct plain_sub;
  AtomicLeaf leaf;
};

struct FlattenedAtomic {
  int header = 0;
  rfl::Flatten<AtomicLeaf> leaf;
};

struct FieldAtomic {
  rfl::Field<"cnt", std::atomic<int>> cnt;
  rfl::Field<"name", std::string> name;
};

struct ArrayAtomic {
  std::array<std::atomic<int>, 3> vals;
};

struct WithConstAtomic {
  const std::atomic<int> a{0};
};

struct WithFieldConstAtomic {
  rfl::Field<"a", const std::atomic<int>> a{0};
};

struct NonAssignablePlain {
  int x = 1;
  NonAssignablePlain& operator=(const NonAssignablePlain&) = delete;
  NonAssignablePlain& operator=(NonAssignablePlain&&) = delete;
};

struct WithNonAssignableAndAtomic {
  NonAssignablePlain sub;
  std::atomic<int> c{0};
};

template <class T, bool Expected>
constexpr bool check_atomic_parity() {
  return rfl::atomic::is_atomic_v<T> == Expected &&
         rfl::atomic::is_atomic<std::remove_cvref_t<T>>::value == Expected;
}

static_assert(check_atomic_parity<EmptyStruct, false>());
static_assert(check_atomic_parity<SmallStruct, false>());
static_assert(check_atomic_parity<FlattenedOuter, false>());
static_assert(std::is_same_v<rfl::atomic::remove_atomic_t<SmallStruct>,
                             rfl::named_tuple_t<SmallStruct>>);
static_assert(check_atomic_parity<std::atomic<int>, true>());
static_assert(check_atomic_parity<std::atomic_flag, true>());
static_assert(check_atomic_parity<AtomicLeaf, true>());
static_assert(check_atomic_parity<const AtomicLeaf, true>());
static_assert(check_atomic_parity<NestedAtomic, true>());
static_assert(check_atomic_parity<FlattenedAtomic, true>());
static_assert(check_atomic_parity<FieldAtomic, true>());
static_assert(check_atomic_parity<ArrayAtomic, true>());
static_assert(check_atomic_parity<WithConstAtomic, true>());
static_assert(check_atomic_parity<WithFieldConstAtomic, true>());
static_assert(check_atomic_parity<WithNonAssignableAndAtomic, true>());
static_assert(check_atomic_parity<rfl::NamedTuple<>, false>());
static_assert(
    check_atomic_parity<rfl::NamedTuple<rfl::Field<"a", int>>, false>());
static_assert(
    check_atomic_parity<rfl::NamedTuple<rfl::Field<"a", std::atomic<int>>>,
                        true>());
static_assert(
    check_atomic_parity<
        rfl::NamedTuple<rfl::Field<"a", const std::atomic<int>>>, false>());
static_assert(
    check_atomic_parity<rfl::NamedTuple<rfl::Field<"a", const AtomicLeaf>>,
                        true>());

TEST(json, test_atomic_detection_and_smart_pointer_reads) {
  {
    const std::string json_in =
        R"({"label":"nested","plain_sub":{"a":7,"b":"ok"},"leaf":{"count":42,"flag":true}})";
    const auto b = rfl::json::read<rfl::Box<NestedAtomic>>(json_in);
    ASSERT_TRUE(b.has_value()) << b.error().what();
    EXPECT_EQ((*b)->label, "nested");
    EXPECT_EQ((*b)->plain_sub.a, 7);
    EXPECT_EQ((*b)->plain_sub.b, "ok");
    EXPECT_EQ((*b)->leaf.count.load(), 42);
    EXPECT_TRUE((*b)->leaf.flag.test());

    const auto sp = rfl::json::read<std::shared_ptr<NestedAtomic>>(json_in);
    ASSERT_TRUE(sp.has_value()) << sp.error().what();
    EXPECT_EQ((*sp)->leaf.count.load(), 42);
    EXPECT_TRUE((*sp)->leaf.flag.test());

    const auto up = rfl::json::read<std::unique_ptr<NestedAtomic>>(json_in);
    ASSERT_TRUE(up.has_value()) << up.error().what();
    EXPECT_EQ((*up)->leaf.count.load(), 42);
  }
  {
    const std::string json_in = R"({"header":5,"count":88,"flag":true})";
    const auto r = rfl::json::read<rfl::Ref<FlattenedAtomic>>(json_in);
    ASSERT_TRUE(r.has_value()) << r.error().what();
    EXPECT_EQ((*r)->header, 5);
    EXPECT_EQ((*r)->leaf.value_.count.load(), 88);
    EXPECT_TRUE((*r)->leaf.value_.flag.test());
  }
  {
    const std::string json_in = R"({"vals":[10,20,30]})";
    const auto b = rfl::json::read<rfl::Box<ArrayAtomic>>(json_in);
    ASSERT_TRUE(b.has_value()) << b.error().what();
    EXPECT_EQ((*b)->vals[0].load(), 10);
    EXPECT_EQ((*b)->vals[1].load(), 20);
    EXPECT_EQ((*b)->vals[2].load(), 30);
  }
  {
    const auto b = rfl::json::read<rfl::Box<WithNonAssignableAndAtomic>>(
        R"({"sub":{"x":42},"c":7})");
    ASSERT_TRUE(b.has_value()) << b.error().what();
    EXPECT_EQ((*b)->sub.x, 42);
    EXPECT_EQ((*b)->c.load(), 7);
  }
  {
    EmptyStruct es{};
    rfl::atomic::is_atomic<EmptyStruct>::set(rfl::NamedTuple<>{}, &es);
    rfl::NamedTuple<> nte{};
    rfl::atomic::is_atomic<rfl::NamedTuple<>>::set(rfl::NamedTuple<>{}, &nte);
  }
}

}  // namespace test_atomic_is_atomic
