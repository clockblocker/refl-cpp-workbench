#include <gtest/gtest.h>

#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <exception>
#include <memory>
#include <optional>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <rfl/parsing/FieldVariantReader.hpp>
#include <rfl/parsing/schemaful/VariantReader.hpp>
#include <stdexcept>
#include <string>
#include <type_traits>
#include <utility>
#include <variant>
#include <vector>

namespace test_w2_t5_pr5a {

struct alignas(16) OverAligned16 {
  std::uint64_t a = 0;
  std::uint64_t b = 0;
  bool operator==(const OverAligned16&) const = default;
};

struct Tracked {
  static inline int live = 0;
  static inline bool throw_on_copy = false;
  static inline bool throw_on_move = false;
  int value = 0;

  explicit Tracked(int v = 0) : value(v) { ++live; }
  Tracked(const Tracked& o) : value(o.value) {
    if (throw_on_copy) {
      throw std::runtime_error("Tracked copy threw");
    }
    ++live;
  }
  Tracked(Tracked&& o) noexcept(false) : value(o.value) {
    if (throw_on_move) {
      throw std::runtime_error("Tracked move threw");
    }
    o.value = -1;
    ++live;
  }
  Tracked& operator=(const Tracked& o) {
    if (throw_on_copy) {
      throw std::runtime_error("Tracked copy assign threw");
    }
    value = o.value;
    return *this;
  }
  Tracked& operator=(Tracked&& o) noexcept {
    value = o.value;
    o.value = -1;
    return *this;
  }
  ~Tracked() { --live; }
};

struct NothrowMoveTracked {
  static inline int live = 0;
  static inline bool throw_on_copy = false;
  int value = 0;

  explicit NothrowMoveTracked(int v = 0) : value(v) { ++live; }
  NothrowMoveTracked(const NothrowMoveTracked& o) : value(o.value) {
    if (throw_on_copy) {
      throw std::runtime_error("NothrowMoveTracked copy threw");
    }
    ++live;
  }
  NothrowMoveTracked(NothrowMoveTracked&& o) noexcept : value(o.value) {
    o.value = -1;
    ++live;
  }
  ~NothrowMoveTracked() { --live; }
};

template <int N>
struct Alt {
  int id = N;
  bool operator==(const Alt&) const = default;
};

TEST(PR5a, variant_abi_and_traits) {
  using SmallVar = rfl::Variant<char, int, double>;
  static_assert(alignof(SmallVar) == alignof(double));
  static_assert(sizeof(SmallVar) == 16);  // uint8_t index_ + 7 pad + 8 data_

  using AlignedVar = rfl::Variant<char, OverAligned16>;
  static_assert(alignof(AlignedVar) == 16);
  static_assert(sizeof(AlignedVar) == 32);

  // Nothrow construction/assignment contracts.
  using TMoveVar = rfl::Variant<int, Tracked>;
  static_assert(std::is_nothrow_move_constructible_v<TMoveVar>);
  static_assert(std::is_nothrow_move_assignable_v<TMoveVar>);
  static_assert(!std::is_nothrow_constructible_v<TMoveVar, Tracked&&>);
  static_assert(!std::is_nothrow_constructible_v<TMoveVar, const Tracked&>);
  static_assert(std::is_nothrow_assignable_v<TMoveVar&, Tracked&&>);
  static_assert(!std::is_nothrow_assignable_v<TMoveVar&, const Tracked&>);

  using NMoveVar = rfl::Variant<int, NothrowMoveTracked>;
  static_assert(
      std::is_nothrow_constructible_v<NMoveVar, NothrowMoveTracked&&>);
  static_assert(
      !std::is_nothrow_constructible_v<NMoveVar, const NothrowMoveTracked&>);

  // TaggedUnion constructor noexceptness: lvalue copy must NOT be noexcept!
  using TU = rfl::TaggedUnion<"t", int, NothrowMoveTracked>;
  static_assert(
      !std::is_nothrow_constructible_v<TU, const NothrowMoveTracked&>);
  static_assert(!std::is_nothrow_constructible_v<TU, NothrowMoveTracked&>);
  static_assert(std::is_nothrow_constructible_v<TU, NothrowMoveTracked&&>);
  SUCCEED();
}

TEST(PR5a, element_index_and_is_alternative_type_o1_and_duplicates) {
  static_assert(rfl::internal::element_index<int>() == -1);
  static_assert(!rfl::internal::variant::is_alternative_type_v<int>);

  static_assert(rfl::internal::element_index<int, int>() == 0);
  static_assert(rfl::internal::variant::is_alternative_type_v<int, int>);
  static_assert(rfl::internal::variant::is_alternative_type_v<const int&, int>);
  static_assert(!rfl::internal::variant::is_alternative_type_v<double, int>);

  // Duplicate types must return first matching index and report present.
  static_assert(
      rfl::internal::element_index<int, double, int, char, int>() == 1);
  static_assert(
      rfl::internal::element_index<const int&, double, const int, char, int>() ==
      1);
  static_assert(
      rfl::internal::variant::is_alternative_type_v<int, double, int, int>);
  static_assert(
      !rfl::internal::variant::is_alternative_type_v<float, double, int, int>);

  // Large pack check.
  static_assert(
      rfl::internal::element_index<
          Alt<15>, Alt<0>, Alt<1>, Alt<2>, Alt<3>, Alt<4>, Alt<5>, Alt<6>,
          Alt<7>, Alt<8>, Alt<9>, Alt<10>, Alt<11>, Alt<12>, Alt<13>, Alt<14>,
          Alt<15>>() == 15);
  static_assert(
      rfl::internal::element_index<
          Alt<99>, Alt<0>, Alt<1>, Alt<2>, Alt<3>, Alt<4>, Alt<5>, Alt<6>,
          Alt<7>, Alt<8>, Alt<9>, Alt<10>, Alt<11>, Alt<12>, Alt<13>, Alt<14>,
          Alt<15>>() == -1);
  SUCCEED();
}

TEST(PR5a, throwing_ctor_and_uninitialized_variant_safety) {
  Tracked::live = 0;
  Tracked::throw_on_copy = false;
  Tracked::throw_on_move = false;
  NothrowMoveTracked::live = 0;
  NothrowMoveTracked::throw_on_copy = false;

  {
    using Var = rfl::Variant<NothrowMoveTracked, Tracked>;
    Var v(NothrowMoveTracked(10));
    EXPECT_EQ(NothrowMoveTracked::live, 1);
    EXPECT_EQ(Tracked::live, 0);

    // Throwing copy construction of Variant(const T&).
    Tracked src(42);
    Tracked::throw_on_copy = true;
    EXPECT_THROW((void)Var(src), std::runtime_error);
    EXPECT_EQ(Tracked::live, 1);

    // Strong exception guarantee on operator=(const T&).
    EXPECT_THROW(v = src, std::runtime_error);
    EXPECT_EQ(v.index(), 0);
    ASSERT_NE(rfl::get_if<NothrowMoveTracked>(&v), nullptr);
    EXPECT_EQ(rfl::get_if<NothrowMoveTracked>(&v)->value, 10);
    EXPECT_EQ(NothrowMoveTracked::live, 1);
    EXPECT_EQ(Tracked::live, 1);

    // Throwing move construction of Variant(T&&).
    Tracked::throw_on_copy = false;
    Tracked::throw_on_move = true;
    EXPECT_THROW((void)Var(std::move(src)), std::runtime_error);
    EXPECT_EQ(Tracked::live, 1);

    // Throwing construction inside UninitializedVariant + Access::prepare/commit
    // must NOT invoke ~Variant() on unconstructed storage!
    {
      rfl::internal::variant::UninitializedVariant<Var> holder;
      unsigned char* const storage =
          rfl::internal::variant::Access::prepare(&holder.value);
      std::optional<Tracked> opt;
      Tracked::throw_on_move = false;
      opt.emplace(77);
      EXPECT_EQ(Tracked::live, 2);
      Tracked::throw_on_move = true;
      EXPECT_THROW(
          (holder.constructed = rfl::internal::variant::Access::commit(
               &holder.value, 1,
               rfl::parsing::construct_variant_from_optional(storage,
                                                             std::move(opt)))),
          std::runtime_error);
      EXPECT_FALSE(holder.constructed);
    }
    EXPECT_EQ(Tracked::live, 1);

    // Throwing copy ctor into TaggedUnion(lvalue) must throw, NOT terminate!
    Tracked::throw_on_move = false;
    NothrowMoveTracked::throw_on_copy = true;
    NothrowMoveTracked lval(88);
    using TU = rfl::TaggedUnion<"k", int, NothrowMoveTracked>;
    EXPECT_THROW((void)TU(lval), std::runtime_error);
    NothrowMoveTracked::throw_on_copy = false;
  }

  EXPECT_EQ(Tracked::live, 0);
  EXPECT_EQ(NothrowMoveTracked::live, 0);
}

struct MoveOnlyEvent {
  rfl::Box<int> payload;
};

struct OptEvent {
  std::optional<int> maybe;
};

TEST(PR5a, add_tags_to_variants_edge_cases_and_null_optional) {
  // Move-only + null optional alternative under AddTagsToVariants.
  using RflV = rfl::Variant<MoveOnlyEvent, std::optional<int>, int>;
  using StdV = std::variant<MoveOnlyEvent, std::optional<int>, int>;

  {
    std::vector<RflV> items;
    items.emplace_back(MoveOnlyEvent{rfl::make_box<int>(7)});
    items.emplace_back(std::optional<int>(std::nullopt));
    items.emplace_back(std::optional<int>(99));
    items.emplace_back(42);

    const auto written = rfl::json::write<rfl::AddTagsToVariants>(items);
    const auto parsed =
        rfl::json::read<std::vector<RflV>, rfl::AddTagsToVariants>(written);
    ASSERT_TRUE(parsed.has_value()) << written << " -> " << parsed.error().what();
    ASSERT_EQ(parsed->size(), 4u);
    EXPECT_EQ(rfl::get<MoveOnlyEvent>((*parsed)[0]).payload.get() != nullptr,
              true);
    EXPECT_EQ(*rfl::get<MoveOnlyEvent>((*parsed)[0]).payload, 7);
    EXPECT_FALSE(rfl::get<std::optional<int>>((*parsed)[1]).has_value());
    EXPECT_EQ(rfl::get<std::optional<int>>((*parsed)[2]), 99);
    EXPECT_EQ(rfl::get<int>((*parsed)[3]), 42);
  }

  {
    std::vector<StdV> items;
    items.emplace_back(MoveOnlyEvent{rfl::make_box<int>(11)});
    items.emplace_back(std::optional<int>(std::nullopt));
    items.emplace_back(std::optional<int>(55));
    items.emplace_back(13);

    const auto written = rfl::json::write<rfl::AddTagsToVariants>(items);
    const auto parsed =
        rfl::json::read<std::vector<StdV>, rfl::AddTagsToVariants>(written);
    ASSERT_TRUE(parsed.has_value()) << written << " -> " << parsed.error().what();
    ASSERT_EQ(parsed->size(), 4u);
    EXPECT_EQ(*std::get<MoveOnlyEvent>((*parsed)[0]).payload, 11);
    EXPECT_FALSE(std::get<std::optional<int>>((*parsed)[1]).has_value());
    EXPECT_EQ(std::get<std::optional<int>>((*parsed)[2]), 55);
    EXPECT_EQ(std::get<int>((*parsed)[3]), 13);
  }

  // Exact error messages on AddTagsToVariants failures (empty, unknown, multi).
  {
    const auto empty_err =
        rfl::json::read<RflV, rfl::AddTagsToVariants>(R"({})");
    ASSERT_FALSE(empty_err.has_value());
    EXPECT_EQ(empty_err.error().what(),
              "Could not parse: Expected the object to have exactly one field, "
              "but found none.");

    const auto multi_err =
        rfl::json::read<RflV, rfl::AddTagsToVariants>(R"({"int":1,"int":2})");
    ASSERT_FALSE(multi_err.has_value());
    EXPECT_EQ(multi_err.error().what(),
              "Could not parse rfl::Variant: Expected the object to have "
              "exactly one field, but found more than one.");

    const auto unk_err =
        rfl::json::read<StdV, rfl::AddTagsToVariants>(R"({"nope":1})");
    ASSERT_FALSE(unk_err.has_value());
    EXPECT_EQ(unk_err.error().what(),
              "Could not parse rfl::Variant, could not match field named "
              "'nope'.");
  }

  // Generic with AddNamespacedTagsToVariants still compiles & round-trips
  // (while AddTagsToVariants is rejected at compile time by static_assert).
  {
    const auto written =
        rfl::json::write<rfl::AddNamespacedTagsToVariants>(rfl::Generic(42));
    const auto back =
        rfl::json::read<rfl::Generic, rfl::AddNamespacedTagsToVariants>(written);
    ASSERT_TRUE(back.has_value()) << written << " -> " << back.error().what();
    EXPECT_EQ(back->to_int64().value(), 42);
  }
}

struct LiveA {
  static inline int live = 0;
  LiveA() { ++live; }
  LiveA(const LiveA&) { ++live; }
  LiveA(LiveA&&) noexcept { ++live; }
  ~LiveA() { --live; }
};

struct CopyOkThrowMove {
  int val = 0;
  bool armed = false;
  explicit CopyOkThrowMove(int v, bool arm = false) : val(v), armed(arm) {}
  CopyOkThrowMove(const CopyOkThrowMove& o) : val(o.val), armed(o.armed) {}
  CopyOkThrowMove(CopyOkThrowMove&& o) : val(o.val), armed(o.armed) {
    if (armed) {
      throw std::runtime_error("move threw");
    }
  }
};

TEST(PR5a, throwing_move_terminates_without_double_destroy) {
  // P0-1 regression: when copy/construction succeeds and the subsequent move
  // into storage throws after destroy_if_necessary(), move_construct_at is
  // noexcept so std::terminate() runs with LiveA::live == 0 (never unwinding
  // into ~Variant() double-destruction where LiveA::live would become -1).
  using ThrowVar = rfl::Variant<LiveA, CopyOkThrowMove>;

  const auto run_assign = [] {
    LiveA::live = 0;
    std::set_terminate([] { std::_Exit(LiveA::live == 0 ? 42 : 99); });
    try {
      ThrowVar v(LiveA{});
      CopyOkThrowMove src(7, true);
      v = src;
    } catch (...) {
      std::_Exit(1);
    }
    std::_Exit(2);
  };
  EXPECT_EXIT(run_assign(), ::testing::ExitedWithCode(42), "");

  const auto run_emplace_type = [] {
    LiveA::live = 0;
    std::set_terminate([] { std::_Exit(LiveA::live == 0 ? 42 : 99); });
    try {
      ThrowVar v(LiveA{});
      v.emplace<CopyOkThrowMove>(7, true);
    } catch (...) {
      std::_Exit(1);
    }
    std::_Exit(2);
  };
  EXPECT_EXIT(run_emplace_type(), ::testing::ExitedWithCode(42), "");

  const auto run_emplace_idx = [] {
    LiveA::live = 0;
    std::set_terminate([] { std::_Exit(LiveA::live == 0 ? 42 : 99); });
    try {
      ThrowVar v(LiveA{});
      v.emplace<1>(7, true);
    } catch (...) {
      std::_Exit(1);
    }
    std::_Exit(2);
  };
  EXPECT_EXIT(run_emplace_idx(), ::testing::ExitedWithCode(42), "");
}

}  // namespace test_w2_t5_pr5a
