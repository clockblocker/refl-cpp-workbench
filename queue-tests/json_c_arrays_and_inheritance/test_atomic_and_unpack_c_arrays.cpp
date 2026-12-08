#include <gtest/gtest.h>

#include <atomic>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <string>
#include <tuple>
#include <type_traits>

namespace test_track3_c_arrays {

struct EmptyBase {};

struct Derived : EmptyBase {
  int base_x = 10;
  std::string name = "derived";
};

struct WithCArray {
  int nums[3] = {1, 2, 3};
  std::string label = "arr";
};

struct WithCArrayDefault {
  rfl::DefaultVal<int> tag = 7;
  int nums[3] = {4, 5, 6};
};

struct AtomicLeaf {
  std::atomic<int> v{0};
};

struct WithAtomicCArray {
  std::atomic<int> vals[3];
};

struct WithAtomic2DCArray {
  std::atomic<int> m[2][2];
};

struct WithCArrayOfAtomicStruct {
  AtomicLeaf arr[2];
};

template <class T, bool Expected>
constexpr bool check_atomic_parity() {
  return rfl::atomic::is_atomic_v<T> == Expected &&
         rfl::atomic::is_atomic<std::remove_cvref_t<T>>::value == Expected;
}

static_assert(check_atomic_parity<Derived, false>());
static_assert(check_atomic_parity<WithCArray, false>());
// Struct C-array members wrap into rfl::internal::Array in named_tuple_t<T>,
// which has no is_atomic specialization; top-level C-arrays match is_atomic<T[N]>.
static_assert(check_atomic_parity<WithAtomicCArray, false>());
static_assert(check_atomic_parity<WithAtomic2DCArray, false>());
static_assert(check_atomic_parity<WithCArrayOfAtomicStruct, false>());
static_assert(check_atomic_parity<std::atomic<int>[3], true>());
static_assert(check_atomic_parity<const std::atomic<int>[3], true>());
static_assert(check_atomic_parity<std::atomic<int>[2][2], true>());

TEST(Track3_CArraysAndInheritance, RoundtripAndNoFieldNamesAndTuple) {
  {
    const WithCArray w{{10, 20, 30}, "ok"};
    const auto enc = rfl::json::write(w);
    const auto dec = rfl::json::read<WithCArray>(enc);
    ASSERT_TRUE(dec.has_value()) << dec.error().what();
    EXPECT_EQ(dec->nums[0], 10);
    EXPECT_EQ(dec->nums[2], 30);
    EXPECT_EQ(dec->label, "ok");

    const auto enc_nfn = rfl::json::write<rfl::NoFieldNames>(w);
    const auto dec_nfn = rfl::json::read<WithCArray, rfl::NoFieldNames>(enc_nfn);
    ASSERT_TRUE(dec_nfn.has_value()) << dec_nfn.error().what();
    EXPECT_EQ(dec_nfn->nums[1], 20);
    EXPECT_EQ(dec_nfn->label, "ok");
  }
  {
    const auto dec =
        rfl::json::read<WithCArrayDefault, rfl::NoFieldNames, rfl::DefaultIfMissing>(
            R"([99])");
    ASSERT_TRUE(dec.has_value()) << dec.error().what();
    EXPECT_EQ(dec->tag(), 99);
    EXPECT_EQ(dec->nums[0], 4);
    EXPECT_EQ(dec->nums[2], 6);

    const auto dec2 =
        rfl::json::read<WithCArrayDefault, rfl::NoFieldNames>(R"([88, [7, 8, 9]])");
    ASSERT_TRUE(dec2.has_value()) << dec2.error().what();
    EXPECT_EQ(dec2->tag(), 88);
    EXPECT_EQ(dec2->nums[0], 7);
    EXPECT_EQ(dec2->nums[2], 9);
  }
  {
    const std::tuple<Derived, int> t{{{}, 42, "sub"}, 5};
    const auto enc = rfl::json::write(t);
    const auto dec = rfl::json::read<std::tuple<Derived, int>>(enc);
    ASSERT_TRUE(dec.has_value()) << dec.error().what();
    EXPECT_EQ(std::get<0>(*dec).base_x, 42);
    EXPECT_EQ(std::get<0>(*dec).name, "sub");
    EXPECT_EQ(std::get<1>(*dec), 5);
  }
  {
    const auto box_arr =
        rfl::json::read<rfl::Box<WithCArray>>(R"({"nums":[7,8,9],"label":"boxed"})");
    ASSERT_TRUE(box_arr.has_value()) << box_arr.error().what();
    EXPECT_EQ((*box_arr)->nums[0], 7);
    EXPECT_EQ((*box_arr)->nums[2], 9);
    EXPECT_EQ((*box_arr)->label, "boxed");
  }
}

}  // namespace test_track3_c_arrays
