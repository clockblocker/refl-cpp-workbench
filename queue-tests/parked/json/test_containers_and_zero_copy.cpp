#include <gtest/gtest.h>

#include <cstdint>
#include <forward_list>
#include <map>
#include <memory>
#include <optional>
#include <rfl.hpp>
#include <rfl/Generic.hpp>
#include <rfl/json.hpp>
#include <set>
#include <string>
#include <tuple>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>
#include <version>

#if defined(__cpp_lib_expected) && __cpp_lib_expected >= 202202L && \
    __has_include(<expected>)
#include <expected>
#endif

namespace test_w2_t6_containers {

struct PairKey {
  int a;
  int b;
  bool operator==(const PairKey&) const = default;
  auto operator<=>(const PairKey&) const = default;
};

struct PairKeyHash {
  std::size_t operator()(const PairKey& k) const noexcept {
    return (static_cast<std::size_t>(k.a) << 16) ^ static_cast<std::size_t>(k.b);
  }
};

TEST(w2_t6_containers, unordered_and_ordered_set_map_vector_reader) {
  // unordered_set reserve() + read
  std::vector<int> vals;
  for (int i = 0; i < 200; ++i) vals.push_back(i * 3);
  const auto arr_json = rfl::json::write(vals);

  const auto us = rfl::json::read<std::unordered_set<int>>(arr_json);
  ASSERT_TRUE(us.has_value()) << us.error().what();
  EXPECT_EQ(us->size(), 200u);
  EXPECT_TRUE(us->contains(0));
  EXPECT_TRUE(us->contains(597));

  // ordered set emplace_hint() on sorted and unsorted input
  const auto os = rfl::json::read<std::set<int>>(arr_json);
  ASSERT_TRUE(os.has_value()) << os.error().what();
  EXPECT_EQ(os->size(), 200u);
  EXPECT_EQ(*os->begin(), 0);
  EXPECT_EQ(*os->rbegin(), 597);

  const auto os_unsorted = rfl::json::read<std::set<int>>("[5,1,9,3,5,2]");
  ASSERT_TRUE(os_unsorted.has_value());
  EXPECT_EQ(*os_unsorted, (std::set<int>{1, 2, 3, 5, 9}));

  // unordered_map with struct key (routed through VectorReader!)
  std::unordered_map<PairKey, std::string, PairKeyHash> um;
  for (int i = 0; i < 64; ++i) {
    um.emplace(PairKey{i, i + 1}, "v" + std::to_string(i));
  }
  const auto um_json = rfl::json::write(um);
  const auto um_back =
      rfl::json::read<std::unordered_map<PairKey, std::string, PairKeyHash>>(
          um_json);
  ASSERT_TRUE(um_back.has_value()) << um_back.error().what();
  EXPECT_EQ(*um_back, um);

  // ordered map with struct key (routed through VectorReader with emplace_hint!)
  std::map<PairKey, std::string> om;
  for (int i = 0; i < 64; ++i) {
    om.emplace(PairKey{i, i + 1}, "v" + std::to_string(i));
  }
  const auto om_json = rfl::json::write(om);
  const auto om_back = rfl::json::read<std::map<PairKey, std::string>>(om_json);
  ASSERT_TRUE(om_back.has_value()) << om_back.error().what();
  EXPECT_EQ(*om_back, om);
}

TEST(w2_t6_containers, numeric_map_keys_and_fail_fast) {
  std::map<int64_t, std::string> m64{
      {-9223372036854775807LL, "min"},
      {0, "zero"},
      {42, "answer"},
      {9223372036854775807LL, "max"},
  };
  const auto s64 = rfl::json::write(m64);
  const auto r64 = rfl::json::read<std::map<int64_t, std::string>>(s64);
  ASSERT_TRUE(r64.has_value()) << r64.error().what();
  EXPECT_EQ(*r64, m64);

  std::unordered_map<uint64_t, int> u64{
      {0ULL, 1},
      {18446744073709551615ULL, 2},
  };
  const auto su64 = rfl::json::write(u64);
  const auto ru64 = rfl::json::read<std::unordered_map<uint64_t, int>>(su64);
  ASSERT_TRUE(ru64.has_value()) << ru64.error().what();
  EXPECT_EQ(*ru64, u64);

  // Invalid numeric key must return error cleanly.
  const auto bad_key = rfl::json::read<std::map<int, int>>(R"({"abc":1})");
  EXPECT_FALSE(bad_key.has_value());

  const auto trailing_junk =
      rfl::json::read<std::map<int, int>>(R"({"12abc":1})");
  EXPECT_FALSE(trailing_junk.has_value());

  // FailFast on map: default collects all 3 errors, FailFast returns only 1.
  const std::string bad_map = R"({"a":"x","b":"y","c":"z"})";
  const auto all_errs = rfl::json::read<std::map<std::string, int>>(bad_map);
  ASSERT_FALSE(all_errs.has_value());
  EXPECT_EQ(all_errs.error().details().size(), 3u);

  const auto ff_err =
      rfl::json::read<std::map<std::string, int>, rfl::FailFast>(bad_map);
  ASSERT_FALSE(ff_err.has_value());
  EXPECT_EQ(ff_err.error().details().size(), 1u);
}

TEST(w2_t6_containers, forward_list_direct_streaming_and_error_index) {
  const auto fl =
      rfl::json::read<std::forward_list<std::string>>(R"(["one","two","three"])");
  ASSERT_TRUE(fl.has_value()) << fl.error().what();
  std::vector<std::string> got(fl->begin(), fl->end());
  EXPECT_EQ(got, (std::vector<std::string>{"one", "two", "three"}));

  const auto fl_empty = rfl::json::read<std::forward_list<int>>("[]");
  ASSERT_TRUE(fl_empty.has_value());
  EXPECT_TRUE(fl_empty->empty());

  const auto fl_err =
      rfl::json::read<std::forward_list<int>>(R"([10, 20, "bad", 40])");
  ASSERT_FALSE(fl_err.has_value());
  const auto details = fl_err.error().details();
  ASSERT_EQ(details.size(), 1u);
  ASSERT_EQ(details[0].path.size(), 1u);
  EXPECT_EQ(std::get<std::size_t>(details[0].path[0]), 2u);
}

struct PaddedPod {
  char a;
  int b;
  char c;
  double d;
  bool operator==(const PaddedPod&) const = default;
};

struct EmptyStruct {};

struct MoveTracker {
  static inline int moves = 0;
  static inline int copies = 0;
  int val = 0;
  MoveTracker() = default;
  MoveTracker(int v) : val(v) {}
  MoveTracker(const MoveTracker& o) : val(o.val) { ++copies; }
  MoveTracker(MoveTracker&& o) noexcept : val(o.val) { ++moves; }
  MoveTracker& operator=(const MoveTracker& o) {
    val = o.val;
    ++copies;
    return *this;
  }
  MoveTracker& operator=(MoveTracker&& o) noexcept {
    val = o.val;
    ++moves;
    return *this;
  }
  using ReflectionType = int;
  int reflection() const { return val; }
};

struct WithDefaultMoveTracker {
  MoveTracker x = MoveTracker(1);
};

TEST(w2_t6_containers, stack_buf_and_view_reader_with_default) {
  const PaddedPod pod{.a = 7, .b = 42, .c = 9, .d = 3.25};
  const auto s = rfl::json::write(pod);
  const auto back = rfl::json::read<PaddedPod>(s);
  ASSERT_TRUE(back.has_value());
  EXPECT_EQ(*back, pod);

  const auto empty = rfl::json::read<EmptyStruct>("{}");
  EXPECT_TRUE(empty.has_value());

  const auto t_empty = rfl::json::read<rfl::Tuple<>>("[]");
  EXPECT_TRUE(t_empty.has_value());
  const auto t_empty_bad = rfl::json::read<rfl::Tuple<>>("[1]");
  EXPECT_FALSE(t_empty_bad.has_value());

  const auto tup =
      rfl::json::read<rfl::Tuple<int, std::string, std::optional<int>>>(
          R"([1,"hi"])");
  ASSERT_TRUE(tup.has_value());
  EXPECT_EQ(rfl::get<0>(*tup), 1);
  EXPECT_EQ(rfl::get<1>(*tup), "hi");
  EXPECT_FALSE(rfl::get<2>(*tup).has_value());

  // ViewReaderWithDefault must move-assign directly without temporary move ctor.
  MoveTracker::copies = 0;
  MoveTracker::moves = 0;
  const auto wdm =
      rfl::json::read<WithDefaultMoveTracker, rfl::DefaultIfMissing>(
          R"({"x":99})");
  ASSERT_TRUE(wdm.has_value());
  EXPECT_EQ(wdm->x.val, 99);
  EXPECT_EQ(MoveTracker::copies, 0);
}

TEST(w2_t6_containers, generic_writer_reserve_roundtrip) {
  struct Payload {
    std::vector<int> nums;
    std::map<std::string, int> dict;
  };
  Payload p;
  for (int i = 0; i < 128; ++i) {
    p.nums.push_back(i);
    p.dict["k" + std::to_string(i)] = i * 2;
  }
  const auto g = rfl::to_generic(p);
  const auto back = rfl::from_generic<Payload>(g);
  ASSERT_TRUE(back.has_value()) << back.error().what();
  EXPECT_EQ(back->nums, p.nums);
  EXPECT_EQ(back->dict, p.dict);
}

#if defined(__cpp_lib_expected) && __cpp_lib_expected >= 202202L
struct CopyCountedPayload {
  static inline int copies = 0;
  std::string text;
  CopyCountedPayload() = default;
  explicit CopyCountedPayload(std::string t) : text(std::move(t)) {}
  CopyCountedPayload(const CopyCountedPayload& o) : text(o.text) { ++copies; }
  CopyCountedPayload(CopyCountedPayload&&) noexcept = default;
  CopyCountedPayload& operator=(const CopyCountedPayload& o) {
    text = o.text;
    ++copies;
    return *this;
  }
  CopyCountedPayload& operator=(CopyCountedPayload&&) noexcept = default;
};

TEST(w2_t6_containers, expected_write_zero_copy_and_move_only) {
  CopyCountedPayload::copies = 0;
  const std::expected<CopyCountedPayload, CopyCountedPayload> ok(
      std::in_place, std::string("hello"));
  EXPECT_EQ(rfl::json::write(ok), R"({"text":"hello"})");
  EXPECT_EQ(CopyCountedPayload::copies, 0);

  const std::expected<CopyCountedPayload, CopyCountedPayload> err(
      std::unexpect, std::string("failed"));
  EXPECT_EQ(rfl::json::write(err), R"({"error":{"text":"failed"}})");
  EXPECT_EQ(CopyCountedPayload::copies, 0);

  // Move-only ValueType works on write!
  const std::expected<std::unique_ptr<int>, std::string> mo(
      std::make_unique<int>(77));
  EXPECT_EQ(rfl::json::write(mo), "77");
  const auto tagged = rfl::json::write<rfl::AddTagsToVariants>(mo);
  EXPECT_NE(tagged.find("77"), std::string::npos);

  const std::expected<std::unique_ptr<int>, std::string> mo_err =
      std::unexpected(std::string("oops"));
  EXPECT_EQ(rfl::json::write(mo_err), R"({"error":"oops"})");
  const auto tagged_err = rfl::json::write<rfl::AddTagsToVariants>(mo_err);
  EXPECT_NE(tagged_err.find(R"("error":"oops")"), std::string::npos);

  // P0 regression: empty optional / nullptr under AddTagsToVariants and
  // AddNamespacedTagsToVariants MUST emit their variant tag and round-trip!
  const std::expected<std::optional<int>, std::string> opt_null(std::nullopt);
  const auto opt_tagged = rfl::json::write<rfl::AddTagsToVariants>(opt_null);
  EXPECT_EQ(opt_tagged, R"({"optional<int>":null})");
  const auto opt_back =
      rfl::json::read<std::expected<std::optional<int>, std::string>,
                      rfl::AddTagsToVariants>(opt_tagged);
  ASSERT_TRUE(opt_back.has_value()) << opt_back.error().what();
  ASSERT_TRUE(opt_back->has_value());
  EXPECT_FALSE(opt_back->value().has_value());

  const std::expected<std::unique_ptr<int>, std::string> uptr_null(nullptr);
  const auto uptr_tagged = rfl::json::write<rfl::AddTagsToVariants>(uptr_null);
  EXPECT_NE(uptr_tagged, "{}");
  EXPECT_NE(uptr_tagged.find(":null}"), std::string::npos);
  const auto uptr_back =
      rfl::json::read<std::expected<std::unique_ptr<int>, std::string>,
                      rfl::AddTagsToVariants>(uptr_tagged);
  ASSERT_TRUE(uptr_back.has_value()) << uptr_back.error().what();
  ASSERT_TRUE(uptr_back->has_value());
  EXPECT_EQ(uptr_back->value(), nullptr);

  const std::expected<std::shared_ptr<int>, std::string> sptr_null(nullptr);
  const auto sptr_nstag =
      rfl::json::write<rfl::AddNamespacedTagsToVariants>(sptr_null);
  EXPECT_NE(sptr_nstag, "{}");
  EXPECT_NE(sptr_nstag.find(":null}"), std::string::npos);
  const auto sptr_back =
      rfl::json::read<std::expected<std::shared_ptr<int>, std::string>,
                      rfl::AddNamespacedTagsToVariants>(sptr_nstag);
  ASSERT_TRUE(sptr_back.has_value()) << sptr_back.error().what();
  ASSERT_TRUE(sptr_back->has_value());
  EXPECT_EQ(sptr_back->value(), nullptr);
}
#endif

struct OnlySkippedStruct {
  rfl::Skip<int> x;
};

struct BoundsSchemaStruct {
  int32_t i32;
  uint16_t u16;
  std::string name;
};

TEST(w2_t6_containers, map_wide_char_keys_and_sign_whitespace_tolerance) {
  // P1 regression: char8_t/char16_t/char32_t/wchar_t map keys must compile and round-trip.
  std::map<char16_t, int> m16{{u'A', 1}, {u'Z', 26}};
  const auto j16 = rfl::json::write(m16);
  const auto b16 = rfl::json::read<std::map<char16_t, int>>(j16);
  ASSERT_TRUE(b16.has_value()) << b16.error().what();
  EXPECT_EQ(*b16, m16);
  EXPECT_FALSE(
      (rfl::json::read<std::map<char16_t, int>>(R"({"70000":1})")).has_value());

  std::map<wchar_t, int> mw{{L'A', 10}, {L'B', 20}};
  const auto jw = rfl::json::write(mw);
  const auto bw = rfl::json::read<std::map<wchar_t, int>>(jw);
  ASSERT_TRUE(bw.has_value()) << bw.error().what();
  EXPECT_EQ(*bw, mw);

  std::map<char32_t, int> m32{{U'x', 99}};
  const auto b32 =
      rfl::json::read<std::map<char32_t, int>>(rfl::json::write(m32));
  ASSERT_TRUE(b32.has_value()) << b32.error().what();
  EXPECT_EQ(*b32, m32);

  // P1 regression: leading whitespace and optional '+' accepted; trailing junk / "+-" rejected.
  const auto mi = rfl::json::read<std::map<int, int>>(
      R"({"+5":1," 6":2,"7 ":3," +8 ":4})");
  ASSERT_TRUE(mi.has_value()) << mi.error().what();
  EXPECT_EQ(mi->at(5), 1);
  EXPECT_EQ(mi->at(6), 2);
  EXPECT_EQ(mi->at(7), 3);
  EXPECT_EQ(mi->at(8), 4);

  const auto md =
      rfl::json::read<std::map<double, int>>(R"({"+1.5":10," 2.5 ":20})");
  ASSERT_TRUE(md.has_value()) << md.error().what();
  EXPECT_EQ(md->at(1.5), 10);
  EXPECT_EQ(md->at(2.5), 20);

  EXPECT_FALSE(
      (rfl::json::read<std::map<int, int>>(R"({"+-5":1})")).has_value());
  EXPECT_FALSE(
      (rfl::json::read<std::map<int, int>>(R"({"12abc":1})")).has_value());
  EXPECT_FALSE(
      (rfl::json::read<std::map<double, int>>(R"({"1.5abc":1})")).has_value());
  EXPECT_FALSE(
      (rfl::json::read<std::map<int, int>>(R"({"   ":1})")).has_value());

  // #305 regression: float overflow must be rejected consistently across Linux
  // (std::from_chars) and macOS (std::stof fallback); long double must compile
  // and round-trip cleanly.
  EXPECT_FALSE(
      (rfl::json::read<std::map<float, int>>(R"({"1e100":1})")).has_value());
  const auto mf = rfl::json::read<std::map<float, int>>(R"({"1.5":7})");
  ASSERT_TRUE(mf.has_value()) << mf.error().what();
  EXPECT_EQ(mf->at(1.5f), 7);
  const auto mld =
      rfl::json::read<std::map<long double, int>>(R"({"2.25":9})");
  ASSERT_TRUE(mld.has_value()) << mld.error().what();
  EXPECT_EQ(mld->at(2.25L), 9);
}

#if defined(__cpp_lib_expected) && __cpp_lib_expected >= 202202L && \
    __has_include(<expected>)
TEST(w2_t6_containers, expected_pointer_value_with_add_tags_to_variants) {
  // #306 regression: std::expected<int*, std::string> under AddTagsToVariants
  // must emit tag "int" (not "int*") so read() round-trips cleanly.
  int x = 42;
  std::expected<int*, std::string> e = &x;
  const auto json_str =
      rfl::json::write<rfl::AddTagsToVariants, rfl::AllowRawPtrs>(e);
  EXPECT_EQ(json_str, R"({"int":42})");

  std::expected<int*, std::string> err = std::unexpected(std::string("boom"));
  const auto err_json =
      rfl::json::write<rfl::AddTagsToVariants, rfl::AllowRawPtrs>(err);
  EXPECT_NE(err_json.find(R"("error":"boom")"), std::string::npos);
}
#endif

TEST(w2_t6_containers, empty_and_only_skipped_with_add_struct_name) {
  // P1 regression: Empty + AddStructName must check raw_view.size() == 0,
  // never reading uninitialized buf[1].
  const auto j_empty =
      rfl::json::write<rfl::AddStructName<"type">>(EmptyStruct{});
  EXPECT_EQ(j_empty, R"({"type":"EmptyStruct"})");
  const auto b_empty =
      rfl::json::read<EmptyStruct, rfl::AddStructName<"type">>(j_empty);
  ASSERT_TRUE(b_empty.has_value()) << b_empty.error().what();

  const auto j_skip =
      rfl::json::write<rfl::AddStructName<"type">>(OnlySkippedStruct{});
  const auto b_skip =
      rfl::json::read<OnlySkippedStruct, rfl::AddStructName<"type">>(j_skip);
  ASSERT_TRUE(b_skip.has_value()) << b_skip.error().what();
  EXPECT_EQ(b_skip->x.value(), 0);
}

TEST(w2_t6_containers, leaf_scalar_dedup_preserves_integer_bounds_schema) {
  // PR 6e regression: stripping ProcessorsType on leaf scalars MUST preserve
  // rfl::IntegerBounds in to_schema<S, rfl::IntegerBounds>().
  const auto plain = rfl::json::to_schema<BoundsSchemaStruct>();
  const auto bounded =
      rfl::json::to_schema<BoundsSchemaStruct, rfl::IntegerBounds>();
  EXPECT_EQ(plain.find("minimum"), std::string::npos);
  EXPECT_NE(bounded.find("\"minimum\":-2147483648"), std::string::npos);
  EXPECT_NE(bounded.find("\"maximum\":65535"), std::string::npos);
}

}  // namespace test_w2_t6_containers
