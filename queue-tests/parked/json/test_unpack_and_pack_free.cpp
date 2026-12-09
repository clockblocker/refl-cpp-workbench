#include <gtest/gtest.h>

#include <array>
#include <atomic>
#include <cstddef>
#include <memory>
#include <optional>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <string>
#include <tuple>
#include <type_traits>
#include <utility>
#include <vector>

struct Track3Counted {
  inline static int copies = 0;
  inline static int moves = 0;
  int v = 0;
  Track3Counted() = default;
  explicit Track3Counted(int x) : v(x) {}
  Track3Counted(const Track3Counted& o) : v(o.v) { ++copies; }
  Track3Counted(Track3Counted&& o) noexcept : v(o.v) { ++moves; }
  Track3Counted& operator=(const Track3Counted& o) {
    v = o.v;
    ++copies;
    return *this;
  }
  Track3Counted& operator=(Track3Counted&& o) noexcept {
    v = o.v;
    ++moves;
    return *this;
  }
};

namespace rfl {
template <>
struct Reflector<Track3Counted> {
  using ReflType = int;
  static Track3Counted to(const ReflType& v) noexcept { return Track3Counted{v}; }
  static ReflType from(const Track3Counted& c) { return c.v; }
};
}  // namespace rfl

namespace test_track3 {

// ---------------------------------------------------------------------------
// 1. PR 3a (#277): Literal name deduction & tuple_element_t unpacking
// ---------------------------------------------------------------------------

struct EmptyStruct {};

struct SmallStruct {
  int a = 1;
  std::string b = "hi";
  bool operator==(const SmallStruct&) const = default;
};

struct FlattenedInner {
  int x = 10;
  std::string y = "inner";
  bool operator==(const FlattenedInner&) const = default;
};

struct FlattenedOuter {
  rfl::Flatten<FlattenedInner> inner;
  rfl::Rename<"renamed_z", double> z = 2.5;
  rfl::Description<"extra_desc", std::optional<int>> opt = 42;
};

struct WithConstAndDefault {
  const int fixed = 7;
  rfl::DefaultVal<std::string> name = "default_name";
  rfl::DefaultVal<int> count = 99;
};

#define T3_BLOCK8(P)                 \
  int f_##P##_0 = 1;                 \
  double f_##P##_1 = 2.5;            \
  bool f_##P##_2 = true;             \
  std::string f_##P##_3 = "s_" #P;   \
  std::optional<int> f_##P##_4 = 42; \
  int f_##P##_5 = 5;                 \
  double f_##P##_6 = 6.25;           \
  std::string f_##P##_7 = "t_" #P;

struct Wide64 {
  T3_BLOCK8(a)
  T3_BLOCK8(b)
  T3_BLOCK8(c)
  T3_BLOCK8(d)
  T3_BLOCK8(e)
  T3_BLOCK8(f)
  T3_BLOCK8(g)
  T3_BLOCK8(h)
  bool operator==(const Wide64&) const = default;
};

struct Wide64WithDefault {
  rfl::DefaultVal<int> head = 123;
  T3_BLOCK8(a)
  T3_BLOCK8(b)
  T3_BLOCK8(c)
  T3_BLOCK8(d)
  T3_BLOCK8(e)
  T3_BLOCK8(f)
  T3_BLOCK8(g)
  T3_BLOCK8(h)
};

struct WithExtraFields {
  int a = 1;
  std::string b = "two";
  rfl::ExtraFields<rfl::Generic> extras;
};

TEST(Track3_PR3a, LiteralDeductionAndUnpackingRoundtrip) {
  {
    const auto enc = rfl::json::write(EmptyStruct{});
    EXPECT_EQ(enc, "{}");
    ASSERT_TRUE(rfl::json::read<EmptyStruct>(enc).has_value());
  }
  {
    const SmallStruct s{42, "hello"};
    const auto enc = rfl::json::write(s);
    const auto dec = rfl::json::read<SmallStruct>(enc);
    ASSERT_TRUE(dec.has_value()) << dec.error().what();
    EXPECT_EQ(*dec, s);
  }
  {
    const FlattenedOuter o{{FlattenedInner{7, "abc"}}, 3.5, 99};
    const auto enc = rfl::json::write(o);
    const auto dec = rfl::json::read<FlattenedOuter>(enc);
    ASSERT_TRUE(dec.has_value()) << dec.error().what();
    EXPECT_EQ(dec->inner.value_, o.inner.value_);
    EXPECT_DOUBLE_EQ(dec->z(), o.z());
    EXPECT_EQ(dec->opt(), o.opt());
    const auto sch = rfl::json::to_schema<FlattenedOuter>();
    EXPECT_NE(sch.find("extra_desc"), std::string::npos);
    EXPECT_NE(sch.find("renamed_z"), std::string::npos);
  }
  {
    Wide64 w{};
    w.f_h_7 = "modified";
    const auto enc = rfl::json::write(w);
    const auto dec = rfl::json::read<Wide64>(enc);
    ASSERT_TRUE(dec.has_value()) << dec.error().what();
    EXPECT_EQ(*dec, w);
    const auto sch = rfl::json::to_schema<Wide64>();
    EXPECT_NE(sch.find("f_h_7"), std::string::npos);
  }
  {
    // ViewReaderWithDefault + DefaultVal schema default emission (build_schema_from_view)
    const auto dec = rfl::json::read<WithConstAndDefault>(R"({"fixed": 11})");
    ASSERT_TRUE(dec.has_value()) << dec.error().what();
    EXPECT_EQ(dec->fixed, 11);
    EXPECT_EQ(dec->name(), "default_name");
    EXPECT_EQ(dec->count(), 99);
    const auto sch = rfl::json::to_schema<WithConstAndDefault>();
    EXPECT_NE(sch.find("default_name"), std::string::npos);
  }
  {
    // ExtraFields + NoExtraFields
    const auto dec = rfl::json::read<WithExtraFields>(
        R"({"a": 5, "b": "ok", "dyn1": 100, "dyn2": "val"})");
    ASSERT_TRUE(dec.has_value()) << dec.error().what();
    EXPECT_EQ(dec->a, 5);
    EXPECT_EQ(dec->extras.size(), 2u);
    const auto bad = rfl::json::read<SmallStruct, rfl::NoExtraFields>(
        R"({"a": 1, "b": "x", "extra": 2})");
    EXPECT_FALSE(bad.has_value());
  }
}

// ---------------------------------------------------------------------------
// 2. PR 3b (#279 part 1): std::tuple pack-free & UB-free read/write
// ---------------------------------------------------------------------------

struct TrackedElem {
  using ReflectionType = std::string;
  inline static int live = 0;

  std::string val;

  explicit TrackedElem(std::string v) : val(std::move(v)) { ++live; }
  TrackedElem(const TrackedElem& o) : val(o.val) { ++live; }
  TrackedElem(TrackedElem&& o) noexcept : val(std::move(o.val)) { ++live; }
  TrackedElem& operator=(const TrackedElem&) = default;
  TrackedElem& operator=(TrackedElem&&) noexcept = default;
  ~TrackedElem() { --live; }

  const std::string& reflection() const { return val; }
  bool operator==(const TrackedElem& o) const { return val == o.val; }
};

struct MoveOnlyElem {
  std::unique_ptr<int> ptr;
};

struct ThrowingDefault {
  using ReflectionType = int;
  int v = 0;
  ThrowingDefault() { throw std::runtime_error("cannot default construct"); }
  explicit ThrowingDefault(int x) : v(x) {}
  int reflection() const { return v; }
};

TEST(Track3_PR3b, StdTupleEdgeCasesAndLifetimeSafety) {
  // Empty std::tuple<>
  {
    const std::tuple<> empty{};
    const auto enc = rfl::json::write(empty);
    EXPECT_EQ(enc, "[]");
    const auto dec = rfl::json::read<std::tuple<>>(enc);
    ASSERT_TRUE(dec.has_value()) << dec.error().what();
    const auto too_many = rfl::json::read<std::tuple<>>("[1]");
    EXPECT_FALSE(too_many.has_value());
  }
  // 1-element nested std::tuple<std::tuple<int>>
  {
    const std::tuple<std::tuple<int>> nested{std::tuple<int>{77}};
    const auto enc = rfl::json::write(nested);
    const auto dec = rfl::json::read<std::tuple<std::tuple<int>>>(enc);
    ASSERT_TRUE(dec.has_value()) << dec.error().what();
    EXPECT_EQ(std::get<0>(std::get<0>(*dec)), 77);
  }
  // Const elements + EmptyStruct + optional missing tail
  {
    using ConstTup =
        std::tuple<const int, const std::string, EmptyStruct, std::optional<int>>;
    const auto dec = rfl::json::read<ConstTup>(R"([12, "const_ok", {}])");
    ASSERT_TRUE(dec.has_value()) << dec.error().what();
    EXPECT_EQ(std::get<0>(*dec), 12);
    EXPECT_EQ(std::get<1>(*dec), "const_ok");
    EXPECT_FALSE(std::get<3>(*dec).has_value());
  }
  // Move-only elements in std::tuple
  {
    using MoveTup = std::tuple<std::unique_ptr<int>, rfl::Box<std::string>, MoveOnlyElem>;
    const auto dec = rfl::json::read<MoveTup>(R"([42, "boxed", {"ptr": 99}])");
    ASSERT_TRUE(dec.has_value()) << dec.error().what();
    ASSERT_NE(std::get<0>(*dec), nullptr);
    EXPECT_EQ(*std::get<0>(*dec), 42);
    EXPECT_EQ(*std::get<1>(*dec), "boxed");
    ASSERT_NE(std::get<2>(*dec).ptr, nullptr);
    EXPECT_EQ(*std::get<2>(*dec).ptr, 99);
  }
  // Partial read error & destructor cleanup verification (zero leaks / zero UB)
  {
    TrackedElem::live = 0;
    using PartialTup =
        std::tuple<TrackedElem, TrackedElem, rfl::Validator<int, rfl::Minimum<10>>, TrackedElem>;
    const auto bad = rfl::json::read<PartialTup>(R"(["a", "b", 1, "c"])");
    EXPECT_FALSE(bad.has_value());
    EXPECT_EQ(TrackedElem::live, 0);

    const auto missing = rfl::json::read<PartialTup>(R"(["a"])");
    EXPECT_FALSE(missing.has_value());
    EXPECT_EQ(TrackedElem::live, 0);

    const auto good = rfl::json::read<PartialTup>(R"(["a", "b", 20, "c"])");
    ASSERT_TRUE(good.has_value()) << good.error().what();
    EXPECT_EQ(TrackedElem::live, 3);
  }
  EXPECT_EQ(TrackedElem::live, 0);

  // Direct TupleReader + call_destructors_on_tuple_where_necessary on std::tuple
  // (verifies fallback std::tuple branch still works cleanly!)
  {
    TrackedElem::live = 0;
    using DirectTup = std::tuple<TrackedElem, int, std::optional<int>>;
    DirectTup t{TrackedElem{"init"}, 0, std::nullopt};
    const auto enc = rfl::json::write(t);
    const auto dec = rfl::json::read<DirectTup>(enc);
    ASSERT_TRUE(dec.has_value()) << dec.error().what();
    EXPECT_EQ(std::get<0>(*dec).val, "init");
  }
  EXPECT_EQ(TrackedElem::live, 0);

  // Wide std::tuple (16 elements) roundtrip + schema + schemaful Avro/Cap'n Proto/Boost
  {
    using WideStdTup = std::tuple<int, double, bool, std::string, int, double, bool, std::string,
                                  int, double, bool, std::string, int, double, bool, std::string>;
    struct WideStdTupHolder {
      WideStdTup tup;
    };
    const WideStdTup t{1, 1.5, true, "a", 2, 2.5, false, "b",
                       3, 3.5, true, "c", 4, 4.5, false, "d"};
    const auto j = rfl::json::write(t);
    const auto jd = rfl::json::read<WideStdTup>(j);
    ASSERT_TRUE(jd.has_value()) << jd.error().what();
    EXPECT_EQ(*jd, t);
    EXPECT_NE(rfl::json::to_schema<WideStdTup>().find("prefixItems"), std::string::npos);

    const WideStdTupHolder holder{t};
    const auto js = rfl::json::write(holder);
    const auto jsd = rfl::json::read<WideStdTupHolder>(js);
    ASSERT_TRUE(jsd.has_value()) << jsd.error().what();
    EXPECT_EQ(jsd->tup, t);
  }

  // Move/copy count regression guard: std::tuple must match rfl::Tuple exactly
  // (no extra move or doubled const copies from intermediate staging)
  {
    Track3Counted::copies = 0;
    Track3Counted::moves = 0;
    const auto rfl_t1 = rfl::json::read<rfl::Tuple<Track3Counted>>("[42]");
    ASSERT_TRUE(rfl_t1.has_value()) << rfl_t1.error().what();
    const int rfl_moves = Track3Counted::moves;

    Track3Counted::copies = 0;
    Track3Counted::moves = 0;
    const auto std_t1 = rfl::json::read<std::tuple<Track3Counted>>("[42]");
    ASSERT_TRUE(std_t1.has_value()) << std_t1.error().what();
    EXPECT_EQ(std::get<0>(*std_t1).v, 42);
    EXPECT_EQ(Track3Counted::copies, 0);
    EXPECT_EQ(Track3Counted::moves, rfl_moves);
#if defined(__clang__)
    EXPECT_LE(Track3Counted::moves, 3);
#endif

    Track3Counted::copies = 0;
    Track3Counted::moves = 0;
    const auto rfl_t2 = rfl::json::read<rfl::Tuple<const Track3Counted>>("[99]");
    ASSERT_TRUE(rfl_t2.has_value()) << rfl_t2.error().what();
    const int rfl_const_copies = Track3Counted::copies;

    Track3Counted::copies = 0;
    Track3Counted::moves = 0;
    const auto std_t2 = rfl::json::read<std::tuple<const Track3Counted>>("[99]");
    ASSERT_TRUE(std_t2.has_value()) << std_t2.error().what();
    EXPECT_EQ(std::get<0>(*std_t2).v, 99);
    EXPECT_EQ(Track3Counted::copies, rfl_const_copies);
#if defined(__clang__)
    EXPECT_EQ(Track3Counted::copies, 1);
#endif
  }
}

// ---------------------------------------------------------------------------
// 3. PR 3b (#279 part 1): NoFieldNames (plain, DefaultVal, DefaultIfMissing,
//    Wrapped/Peeled, FailFast, Const fields, Wide64, Error cleanup)
// ---------------------------------------------------------------------------

struct NfnWrapped {
  rfl::Description<"d0", int> a = 1;
  rfl::Rename<"r1", std::string> b = "two";
  rfl::Deprecated<"old", "d2", double> c = 3.5;
  std::optional<int> d = 4;
  int e = 5;
  std::string f = "six";
};

struct NfnTracked {
  TrackedElem first;
  rfl::Validator<int, rfl::Minimum<10>> second;
  TrackedElem third;
  int fourth;
  int fifth;
};

TEST(Track3_PR3b, NoFieldNamesAllPaths) {
  // Small (<= 4 fields) & Wide (64 fields) plain NoFieldNames
  {
    const SmallStruct s{9, "nfn"};
    const auto enc = rfl::json::write<rfl::NoFieldNames>(s);
    EXPECT_EQ(enc, R"([9,"nfn"])");
    const auto dec = rfl::json::read<SmallStruct, rfl::NoFieldNames>(enc);
    ASSERT_TRUE(dec.has_value()) << dec.error().what();
    EXPECT_EQ(*dec, s);
    // Too many fields
    const auto bad = rfl::json::read<SmallStruct, rfl::NoFieldNames>(R"([9,"nfn",3])");
    EXPECT_FALSE(bad.has_value());
  }
  {
    Wide64 w{};
    w.f_a_0 = 777;
    w.f_h_7 = "end_val";
    const auto enc = rfl::json::write<rfl::NoFieldNames>(w);
    const auto dec = rfl::json::read<Wide64, rfl::NoFieldNames>(enc);
    ASSERT_TRUE(dec.has_value()) << dec.error().what();
    EXPECT_EQ(*dec, w);
  }
  // NoFieldNames with DefaultVal & DefaultIfMissing (wide > 4 fields)
  {
    Wide64WithDefault w{};
    w.head = 555;
    w.f_h_0 = 888;
    const auto enc = rfl::json::write<rfl::NoFieldNames>(w);
    const auto dec = rfl::json::read<Wide64WithDefault, rfl::NoFieldNames>(enc);
    ASSERT_TRUE(dec.has_value()) << dec.error().what();
    EXPECT_EQ(dec->head(), 555);
    EXPECT_EQ(dec->f_h_0, 888);

    // Partial array with DefaultIfMissing preserves defaults for trailing fields
    const auto partial =
        rfl::json::read<Wide64WithDefault, rfl::NoFieldNames, rfl::DefaultIfMissing>(R"([321, 999])");
    ASSERT_TRUE(partial.has_value()) << partial.error().what();
    EXPECT_EQ(partial->head(), 321);
    EXPECT_EQ(partial->f_a_0, 999);
    EXPECT_EQ(partial->f_h_7, "t_h");
  }
  // NoFieldNames with const field + DefaultVal
  {
    const auto dec =
        rfl::json::read<WithConstAndDefault, rfl::NoFieldNames>(R"([42, "custom"])");
    ASSERT_TRUE(dec.has_value()) << dec.error().what();
    EXPECT_EQ(dec->fixed, 42);
    EXPECT_EQ(dec->name(), "custom");
    EXPECT_EQ(dec->count(), 99);
  }
  // NoFieldNames with peeled transparent wrappers (Description, Rename, Deprecated)
  {
    const NfnWrapped orig{11, "hello", 4.25, 88, 55, "world"};
    const auto enc = rfl::json::write<rfl::NoFieldNames>(orig);
    const auto dec = rfl::json::read<NfnWrapped, rfl::NoFieldNames>(enc);
    ASSERT_TRUE(dec.has_value()) << dec.error().what();
    EXPECT_EQ(dec->a(), 11);
    EXPECT_EQ(dec->b(), "hello");
    EXPECT_DOUBLE_EQ(dec->c(), 4.25);
    EXPECT_EQ(dec->d, 88);
    EXPECT_EQ(dec->e, 55);
    EXPECT_EQ(dec->f, "world");

    const auto dec_def =
        rfl::json::read<NfnWrapped, rfl::NoFieldNames, rfl::DefaultIfMissing>(
            R"([22, "def_ok"])");
    ASSERT_TRUE(dec_def.has_value()) << dec_def.error().what();
    EXPECT_EQ(dec_def->a(), 22);
    EXPECT_EQ(dec_def->b(), "def_ok");
    EXPECT_DOUBLE_EQ(dec_def->c(), 3.5);
    EXPECT_EQ(dec_def->f, "six");
  }
  // Error handling + FailFast + destructor cleanup
  {
    TrackedElem::live = 0;
    const auto bad =
        rfl::json::read<NfnTracked, rfl::NoFieldNames>(R"(["first", 1, "third", 4, 5])");
    EXPECT_FALSE(bad.has_value());
    EXPECT_EQ(TrackedElem::live, 0);

    const auto bad_ff = rfl::json::read<NfnTracked, rfl::NoFieldNames, rfl::FailFast>(
        R"(["first", 1, "third", "not_int", 5])");
    EXPECT_FALSE(bad_ff.has_value());
    EXPECT_EQ(TrackedElem::live, 0);
  }
  // EmptyStruct with NoFieldNames
  {
    const auto enc = rfl::json::write<rfl::NoFieldNames>(EmptyStruct{});
    EXPECT_EQ(enc, "[]");
    const auto dec = rfl::json::read<EmptyStruct, rfl::NoFieldNames>(enc);
    ASSERT_TRUE(dec.has_value()) << dec.error().what();
    EXPECT_FALSE((rfl::json::read<EmptyStruct, rfl::NoFieldNames>("[1]")).has_value());
  }
}

// ---------------------------------------------------------------------------
// 4. PR 3b (#279 part 1): atomic::is_atomic via apply_to_fields
// ---------------------------------------------------------------------------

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
static_assert(check_atomic_parity<Wide64, false>());
static_assert(check_atomic_parity<FlattenedOuter, false>());
// Public API compatibility: remove_atomic_t<PlainStruct> stays NamedTuple<...>!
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
static_assert(check_atomic_parity<rfl::NamedTuple<rfl::Field<"a", int>>, false>());
static_assert(
    check_atomic_parity<rfl::NamedTuple<rfl::Field<"a", std::atomic<int>>>, true>());
static_assert(
    check_atomic_parity<rfl::NamedTuple<rfl::Field<"a", const std::atomic<int>>>, false>());
static_assert(
    check_atomic_parity<rfl::NamedTuple<rfl::Field<"a", const AtomicLeaf>>, true>());
static_assert(
    check_atomic_parity<rfl::NamedTuple<rfl::Field<"a", std::atomic<int>[2]>>, false>());

TEST(Track3_PR3b, AtomicDetectionAndSmartPointerReads) {
  // Non-atomic Wide64 inside Box, Ref, unique_ptr, shared_ptr
  {
    Wide64 w{};
    w.f_a_0 = 99;
    const auto enc = rfl::json::write(w);
    const auto b = rfl::json::read<rfl::Box<Wide64>>(enc);
    const auto r = rfl::json::read<rfl::Ref<Wide64>>(enc);
    const auto u = rfl::json::read<std::unique_ptr<Wide64>>(enc);
    const auto sp = rfl::json::read<std::shared_ptr<Wide64>>(enc);
    ASSERT_TRUE(b.has_value());
    ASSERT_TRUE(r.has_value());
    ASSERT_TRUE(u.has_value());
    ASSERT_TRUE(sp.has_value());
    EXPECT_EQ(**b, w);
    EXPECT_EQ(**r, w);
    EXPECT_EQ(**u, w);
    EXPECT_EQ(**sp, w);
  }
  // NestedAtomic inside Box, Ref, unique_ptr, shared_ptr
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
  // FlattenedAtomic inside Ref
  {
    const std::string json_in = R"({"header":5,"count":88,"flag":true})";
    const auto r = rfl::json::read<rfl::Ref<FlattenedAtomic>>(json_in);
    ASSERT_TRUE(r.has_value()) << r.error().what();
    EXPECT_EQ((*r)->header, 5);
    EXPECT_EQ((*r)->leaf.value_.count.load(), 88);
    EXPECT_TRUE((*r)->leaf.value_.flag.test());
  }
  // ArrayAtomic inside Box
  {
    const std::string json_in = R"({"vals":[10,20,30]})";
    const auto b = rfl::json::read<rfl::Box<ArrayAtomic>>(json_in);
    ASSERT_TRUE(b.has_value()) << b.error().what();
    EXPECT_EQ((*b)->vals[0].load(), 10);
    EXPECT_EQ((*b)->vals[1].load(), 20);
    EXPECT_EQ((*b)->vals[2].load(), 30);
  }
  // NonAssignablePlain inside rfl::Box<WithNonAssignableAndAtomic> (field-by-field set)
  {
    const auto b = rfl::json::read<rfl::Box<WithNonAssignableAndAtomic>>(
        R"({"sub":{"x":42},"c":7})");
    ASSERT_TRUE(b.has_value()) << b.error().what();
    EXPECT_EQ((*b)->sub.x, 42);
    EXPECT_EQ((*b)->c.load(), 7);
  }
  // Empty struct and empty NamedTuple set()
  {
    EmptyStruct es{};
    rfl::atomic::is_atomic<EmptyStruct>::set(rfl::NamedTuple<>{}, &es);
    rfl::NamedTuple<> nte{};
    rfl::atomic::is_atomic<rfl::NamedTuple<>>::set(rfl::NamedTuple<>{}, &nte);
  }
}

// ---------------------------------------------------------------------------
// 5. PR 3c (#279 part 2): Schemaful readers positional dispatch (Avro, Cap'n Proto, Boost)
// ---------------------------------------------------------------------------

struct SchemafulFailFastRec {
  rfl::Validator<int, rfl::Minimum<0>> f0;
  TrackedElem f1;
  rfl::Validator<int, rfl::Minimum<0>> f2;
  TrackedElem f3;
  rfl::Validator<int, rfl::Minimum<0>> f4;
};

struct SchemafulRawInput {
  int f0;
  std::string f1;
  int f2;
  std::string f3;
  int f4;
};

template <class VR, class Arg>
concept CanReadPositional =
    requires(const VR& vr, Arg&& arg) { vr.read_positional(std::forward<Arg>(arg)); };

TEST(Track3_PR3c, ViewReaderPositionalSfinaeAndLegacyCompat) {
  // ViewReader::read_positional SFINAE constraint: non-callable rejected, convertible-to-InputVarType works
  {
    using ViewT = decltype(rfl::to_view(std::declval<SmallStruct&>()));
    using VR = rfl::parsing::ViewReader<rfl::json::Reader, rfl::json::Writer,
                                        ViewT, rfl::Processors<>>;
    struct ConvertibleToJsonVar {
      yyjson_val* val;
      operator rfl::json::Reader::InputVarType() const {
        return rfl::json::Reader::InputVarType{val};
      }
    };
    static_assert(!CanReadPositional<VR, int>);
    static_assert(CanReadPositional<VR, ConvertibleToJsonVar>);
  }

  // Legacy ViewReader::read(std::integral_constant<int, i>, var) still works for custom readers
  {
    SmallStruct target{};
    auto view = rfl::to_view(target);
    using ViewT = decltype(view);
    std::array<bool, ViewT::size()> found{false, false};
    std::array<bool, ViewT::size()> set{false, false};
    rfl::parsing::FieldErrors<rfl::Processors<>> errors;
    rfl::json::Reader jr;
    const auto vr = rfl::parsing::ViewReader<rfl::json::Reader, rfl::json::Writer,
                                             ViewT, rfl::Processors<>>(
        &jr, &view, &found, &set, &errors);
    auto* doc = yyjson_read("[123, \"legacy\"]", 15, 0);
    ASSERT_NE(doc, nullptr);
    auto* root = yyjson_doc_get_root(doc);
    vr.read(std::integral_constant<int, 0>{},
            rfl::json::Reader::InputVarType{yyjson_arr_get(root, 0)});
    vr.read(std::integral_constant<int, 1>{},
            rfl::json::Reader::InputVarType{yyjson_arr_get(root, 1)});
    yyjson_doc_free(doc);
    EXPECT_TRUE(found[0] && found[1]);
    EXPECT_TRUE(set[0] && set[1]);
    EXPECT_EQ(target.a, 123);
    EXPECT_EQ(target.b, "legacy");
  }
}

TEST(Track3_PR3a, ConstQualifiedTuplesAndEmptyStdTupleCopy) {
  // #292 regression: const std::tuple and const rfl::Tuple fields and direct
  // Parser/TupleParser/TupleReader/destructor calls must compile and work.
  {
    struct WithConstTuples {
      const std::tuple<int, std::string> s;
      const rfl::Tuple<int, std::string> r;
    };
    const auto parsed = rfl::json::read<WithConstTuples>(
        R"({"s":[7,"const-std"],"r":[9,"const-rfl"]})");
    ASSERT_TRUE(parsed.has_value()) << parsed.error().what();
    EXPECT_EQ(std::get<0>(parsed->s), 7);
    EXPECT_EQ(std::get<1>(parsed->s), "const-std");
    EXPECT_EQ(rfl::get<0>(parsed->r), 9);
    EXPECT_EQ(rfl::get<1>(parsed->r), "const-rfl");
    EXPECT_EQ(rfl::json::write(*parsed),
              R"({"s":[7,"const-std"],"r":[9,"const-rfl"]})");

    // Direct Parser<..., const std::tuple<...>> / const rfl::Tuple<...>
    using ConstStdParser =
        rfl::parsing::Parser<rfl::json::Reader, rfl::json::Writer,
                             const std::tuple<int, std::string>,
                             rfl::Processors<>>;
    using ConstRflParser =
        rfl::parsing::Parser<rfl::json::Reader, rfl::json::Writer,
                             const rfl::Tuple<int, std::string>,
                             rfl::Processors<>>;
    auto* doc = yyjson_read(R"([42,"direct"])", 13, 0);
    ASSERT_NE(doc, nullptr);
    const rfl::json::Reader jr;
    const auto r1 =
        ConstStdParser::read(jr, rfl::json::Reader::InputVarType{yyjson_doc_get_root(doc)});
    ASSERT_TRUE(r1.has_value()) << r1.error().what();
    EXPECT_EQ(std::get<0>(*r1), 42);
    EXPECT_EQ(std::get<1>(*r1), "direct");
    const auto r2 =
        ConstRflParser::read(jr, rfl::json::Reader::InputVarType{yyjson_doc_get_root(doc)});
    ASSERT_TRUE(r2.has_value()) << r2.error().what();
    EXPECT_EQ(rfl::get<0>(*r2), 42);
    EXPECT_EQ(rfl::get<1>(*r2), "direct");
    yyjson_doc_free(doc);

    std::map<std::string, rfl::parsing::schema::Type> defs;
    EXPECT_TRUE(rfl::holds_alternative<rfl::parsing::schema::Type::Tuple>(
        ConstStdParser::to_schema(&defs).variant_));
    EXPECT_TRUE(rfl::holds_alternative<rfl::parsing::schema::Type::Tuple>(
        ConstRflParser::to_schema(&defs).variant_));

    // Direct TupleReader & call_destructors_on_tuple_where_necessary on const tuple
    alignas(std::tuple<int, std::string>) unsigned char buf[sizeof(
        std::tuple<int, std::string>)]{};
    const auto* cptr = reinterpret_cast<const std::tuple<int, std::string>*>(&buf);
    const auto tr = rfl::parsing::TupleReader<
        rfl::json::Reader, rfl::json::Writer, const std::tuple<int, std::string>,
        false, false, rfl::Processors<>>(&jr, cptr);
    EXPECT_EQ(tr.num_set(), 0u);
    rfl::parsing::call_destructors_on_tuple_where_necessary(0, cptr);

    // Empty std::tuple<> in copy_flattened_tuple_to_named_tuple must compile
    // without -Wunused-parameter.
    const auto empty_nt =
        rfl::internal::copy_flattened_tuple_to_named_tuple<rfl::Literal<>>(
            std::tuple<>{});
    static_assert(decltype(empty_nt)::size() == 0);
  }
}

}  // namespace test_track3
