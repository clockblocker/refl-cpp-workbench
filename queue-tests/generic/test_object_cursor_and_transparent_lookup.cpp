#include <gtest/gtest.h>

#include <rfl/Generic.hpp>
#include <rfl/Object.hpp>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace test_object_cursor_and_transparent_lookup {

struct DualKey {
  std::string s;
  operator std::string() const { return s; }
  operator std::string_view() const { return s; }
};

struct DivergentDualKey {
  operator std::string() const { return "alpha"; }
  operator std::string_view() const { return "beta"; }
};

struct RvalOnlyStringDualKey {
  operator std::string() && { return "alpha"; }
  operator std::string_view() const noexcept { return "beta"; }
};

struct MutLvalStringDualKey {
  operator std::string() & { return "alpha"; }
  operator std::string_view() const noexcept { return "beta"; }
};

struct ConstRefOnlyDualKey {
  std::string store = "alpha";
  operator const std::string&() const noexcept { return store; }
  operator std::string_view() const noexcept { return "beta"; }
};

struct RefAndValDualKey {
  std::string store = "alpha";
  operator const std::string&() const noexcept { return store; }
  operator std::string() const { return store; }
  operator std::string_view() const noexcept { return "beta"; }
};

struct RvalRefStringDualKey {
  std::string store = "alpha";
  operator std::string&&() && noexcept { return std::move(store); }
  operator std::string_view() const noexcept { return "beta"; }
};

struct OnlyStringKey {
  std::string s;
  operator std::string() const { return s; }
};

struct OnlyViewKey {
  std::string_view sv;
  operator std::string_view() const noexcept { return sv; }
};

struct ThrowingViewKey {
  operator std::string_view() const { throw std::runtime_error("view_throw"); }
};

TEST(generic, test_object_abi_layout_unchanged) {
  static_assert(sizeof(rfl::Object<int>) ==
                sizeof(std::vector<std::pair<std::string, int>>) +
                    sizeof(std::size_t));
  static_assert(
      !noexcept(std::declval<const rfl::Object<int>&>().get(
          std::declval<ThrowingViewKey>())));
  SUCCEED();
}

TEST(generic, test_object_moved_from_nested_move_and_cursor_wrap_safe) {
  rfl::Object<int> obj;
  obj["a"] = 1;
  obj["b"] = 2;
  obj["c"] = 3;

  // Advance cursor to middle position (i_ == 1, NOT wrapped to 0) before move.
  EXPECT_EQ(obj.at("a"), 1);

  rfl::Object<int> moved(std::move(obj));
  EXPECT_FALSE(obj.get("a").has_value());
  EXPECT_EQ(obj.count("a"), 0u);
  EXPECT_THROW(obj.at("a"), std::runtime_error);
  // Reuse moved-from object after lookups.
  obj["fresh"] = 99;
  EXPECT_EQ(obj.at("fresh"), 99);

  EXPECT_EQ(moved.at("b"), 2);
  EXPECT_EQ(moved.at("c"), 3);
  EXPECT_EQ(moved.at("a"), 1);

  rfl::Object<int> assigned;
  assigned = std::move(moved);
  EXPECT_FALSE(moved.get("a").has_value());
  EXPECT_EQ(assigned.at("b"), 2);

  // Self move-assignment must leave object usable.
  auto* self_ptr = &assigned;
  assigned = std::move(*self_ptr);
  EXPECT_EQ(assigned.at("c"), 3);

  // Nested Object move-assignment: moving child owned inside outer must not UAF.
  rfl::Generic::Object outer;
  rfl::Generic::Object inner;
  inner["k1"] = rfl::Generic(std::string(64, 'z'));
  inner["k2"] = rfl::Generic(int64_t{42});
  EXPECT_EQ(inner.at("k1").to_string().value(), std::string(64, 'z'));
  outer["child"] = rfl::Generic(std::move(inner));
  auto& child_ref = std::get<rfl::Generic::Object>(outer.at("child").variant());
  outer = std::move(child_ref);
  ASSERT_EQ(outer.size(), 2u);
  EXPECT_EQ(outer.at("k2").to_int64().value(), 42);
}

TEST(generic, test_object_string_view_and_overload_disambiguation) {
  rfl::Object<int> obj;
  obj[""] = 77;
  std::string_view sv_alpha = "alpha";
  std::string str_beta = "beta";
  const std::string nul_key("a\0b", 3);
  obj[sv_alpha] = 10;
  obj[str_beta] = 20;
  obj["delta"] = 40;
  obj[nul_key] = 50;

  const DualKey dk{"alpha"};
  const DivergentDualKey ddk{};
  const OnlyStringKey sk{"beta"};
  const OnlyViewKey vk{"delta"};
  const rfl::Object<int>& cobj = obj;

  // Non-null-terminated substring view.
  const std::string padded = "xxalphayy";
  const std::string_view sub_alpha(padded.data() + 2, 5);
  EXPECT_EQ(cobj.at(sub_alpha), 10);
  EXPECT_EQ(cobj.get(std::string_view(nul_key)).value(), 50);

  EXPECT_EQ(obj.count(sv_alpha), 1u);
  EXPECT_EQ(obj.at(sv_alpha), 10);
  EXPECT_EQ(cobj.get(sv_alpha).value(), 10);
  EXPECT_FALSE(cobj.get(std::string_view("nope")).has_value());

  EXPECT_EQ(obj.count(dk), 1u);
  EXPECT_EQ(obj.at(dk), 10);
  EXPECT_EQ(cobj.at(dk), 10);
  EXPECT_EQ(obj.get(dk).value(), 10);
  EXPECT_EQ(obj[dk], 10);

  // Divergent dual-convertible keys (const, rvalue-only, mutable-lvalue-only,
  // ref+val dual conversion, and rvalue-ref conversion) preserve base
  // const std::string& / std::string&& overload precedence.
  EXPECT_EQ(obj.at(ddk), 10);
  EXPECT_EQ(cobj.get(ddk).value(), 10);
  EXPECT_EQ(obj.at(RvalOnlyStringDualKey{}), 10);
  EXPECT_EQ(cobj.get(RvalOnlyStringDualKey{}).value(), 10);
  MutLvalStringDualKey mut_dk{};
  EXPECT_EQ(obj.at(mut_dk), 10);
  EXPECT_EQ(cobj.get(mut_dk).value(), 10);
  const ConstRefOnlyDualKey const_ref_dk{};
  EXPECT_EQ(obj[const_ref_dk], 10);
  EXPECT_EQ(obj.at(const_ref_dk), 10);
  const RefAndValDualKey ref_val_dk{};
  EXPECT_EQ(obj.at(ref_val_dk), 10);
  EXPECT_EQ(cobj.at(ref_val_dk), 10);
  EXPECT_EQ(cobj.get(ref_val_dk).value(), 10);
  EXPECT_EQ(obj.count(ref_val_dk), 1u);
  EXPECT_EQ(obj[RvalRefStringDualKey{}], 10);

  EXPECT_EQ(obj.count(sk), 1u);
  EXPECT_EQ(obj.at(sk), 20);
  EXPECT_EQ(cobj.at(sk), 20);
  EXPECT_EQ(obj.get(sk).value(), 20);
  EXPECT_EQ(obj[sk], 20);

  EXPECT_EQ(obj.at(vk), 40);
  EXPECT_EQ(cobj.get(vk).value(), 40);

  EXPECT_EQ(obj.count({}), 1u);
  EXPECT_EQ(obj.at({}), 77);
  EXPECT_EQ(cobj.at({}), 77);
  EXPECT_EQ(obj.get({}).value(), 77);
  EXPECT_EQ(obj[{}], 77);

  // Throwing string_view conversion must throw instead of calling std::terminate.
  EXPECT_THROW((void)cobj.get(ThrowingViewKey{}), std::runtime_error);
}

}  // namespace test_object_cursor_and_transparent_lookup
