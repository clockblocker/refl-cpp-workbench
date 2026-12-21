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

struct InnerWithExtra {
  int id = 0;
  rfl::ExtraFields<int> extra;
};

struct FlattenedWithExtra {
  std::string tag;
  rfl::Flatten<InnerWithExtra> inner;
};

struct WrappedPointers {
  rfl::Box<InnerWithExtra> boxed;
  rfl::Ref<InnerWithExtra> reffed;
  std::unique_ptr<InnerWithExtra> uptr;
  std::shared_ptr<InnerWithExtra> sptr;
  rfl::DefaultVal<InnerWithExtra> def;
};

struct AggWithReflectionType {
  using ReflectionType = int;
  int raw = 0;
  int reflection() const { return raw; }
};

struct AggWithReflector {
  int raw = 0;
};

struct AtomicAndExtra {
  std::atomic<int> a{0};
  rfl::ExtraFields<int> extra;
};

struct AtomicAndRefl {
  std::atomic<int> a{0};
  AggWithReflectionType r;
};

struct AtomicAndReflector {
  std::atomic<int> a{0};
  AggWithReflector r;
};

struct ConstArrayAtomic {
  const std::array<std::atomic<int>, 2> vals;
};

}  // namespace test_atomic_is_atomic

namespace rfl {
template <>
struct Reflector<test_atomic_is_atomic::AggWithReflector> {
  struct ReflType {
    int v = 0;
  };
  static test_atomic_is_atomic::AggWithReflector to(
      const ReflType& _r) noexcept {
    return test_atomic_is_atomic::AggWithReflector{.raw = _r.v};
  }
  static ReflType from(
      const test_atomic_is_atomic::AggWithReflector& _a) noexcept {
    return ReflType{.v = _a.raw};
  }
};
}  // namespace rfl

namespace test_atomic_is_atomic {

static_assert(!rfl::atomic::is_atomic_v<rfl::ExtraFields<int>>);
static_assert(!rfl::atomic::is_atomic<rfl::ExtraFields<int>>::value);
static_assert(!rfl::atomic::is_atomic_v<InnerWithExtra>);
static_assert(!rfl::atomic::is_atomic_v<FlattenedWithExtra>);
static_assert(!rfl::atomic::is_atomic_v<AggWithReflectionType>);
static_assert(!rfl::atomic::is_atomic<AggWithReflectionType>::value);
static_assert(!rfl::atomic::is_atomic_v<AggWithReflector>);
static_assert(!rfl::atomic::is_atomic<AggWithReflector>::value);
static_assert(rfl::atomic::is_atomic_v<AtomicAndExtra>);
static_assert(rfl::atomic::is_atomic_v<AtomicAndRefl>);
static_assert(rfl::atomic::is_atomic_v<AtomicAndReflector>);
static_assert(rfl::atomic::is_atomic_v<ConstArrayAtomic>);
static_assert(rfl::atomic::is_atomic_v<const std::array<std::atomic<int>, 2>>);

TEST(json, test_atomic_extra_fields_and_reflector_wrappers) {
  const std::string input =
      R"({"boxed":{"id":1,"a":10},"reffed":{"id":2,"b":20},"uptr":{"id":3,"c":30},"sptr":{"id":4,"d":40}})";
  const auto res = rfl::json::read<WrappedPointers>(input);
  ASSERT_TRUE(res.has_value()) << res.error().what();
  EXPECT_EQ(res->boxed->id, 1);
  EXPECT_EQ(res->boxed->extra.at("a"), 10);
  EXPECT_EQ(res->reffed->id, 2);
  EXPECT_EQ(res->reffed->extra.at("b"), 20);
  ASSERT_NE(res->uptr, nullptr);
  EXPECT_EQ(res->uptr->id, 3);
  EXPECT_EQ(res->uptr->extra.at("c"), 30);
  ASSERT_NE(res->sptr, nullptr);
  EXPECT_EQ(res->sptr->id, 4);
  EXPECT_EQ(res->sptr->extra.at("d"), 40);
  EXPECT_EQ(res->def.value().id, 0);

  const auto box_rt = rfl::json::read<rfl::Box<AggWithReflectionType>>("42");
  ASSERT_TRUE(box_rt.has_value()) << box_rt.error().what();
  EXPECT_EQ((*box_rt)->raw, 42);

  const auto box_rf =
      rfl::json::read<rfl::Box<AggWithReflector>>(R"({"v":99})");
  ASSERT_TRUE(box_rf.has_value()) << box_rf.error().what();
  EXPECT_EQ((*box_rf)->raw, 99);

  const auto box_ae =
      rfl::json::read<rfl::Box<AtomicAndExtra>>(R"({"a":7,"k1":11,"k2":22})");
  ASSERT_TRUE(box_ae.has_value()) << box_ae.error().what();
  EXPECT_EQ((*box_ae)->a.load(), 7);
  EXPECT_EQ((*box_ae)->extra.at("k1"), 11);
  EXPECT_EQ((*box_ae)->extra.at("k2"), 22);

  const auto box_ar =
      rfl::json::read<rfl::Box<AtomicAndRefl>>(R"({"a":5,"r":42})");
  ASSERT_TRUE(box_ar.has_value()) << box_ar.error().what();
  EXPECT_EQ((*box_ar)->a.load(), 5);
  EXPECT_EQ((*box_ar)->r.raw, 42);

  const auto box_arf =
      rfl::json::read<rfl::Box<AtomicAndReflector>>(R"({"a":9,"r":{"v":77}})");
  ASSERT_TRUE(box_arf.has_value()) << box_arf.error().what();
  EXPECT_EQ((*box_arf)->a.load(), 9);
  EXPECT_EQ((*box_arf)->r.raw, 77);
}

}  // namespace test_atomic_is_atomic
