#include <gtest/gtest.h>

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

struct OnlyStringKey {
  std::string s;
  operator std::string() const { return s; }
};

TEST(generic, test_object_abi_layout_unchanged) {
  static_assert(sizeof(rfl::Object<int>) ==
                sizeof(std::vector<std::pair<std::string, int>>) +
                    sizeof(std::size_t));
  SUCCEED();
}

TEST(generic, test_object_moved_from_and_cursor_wrap_safe) {
  rfl::Object<int> obj;
  obj["a"] = 1;
  obj["b"] = 2;
  obj["c"] = 3;

  EXPECT_EQ(obj.at("c"), 3);
  EXPECT_EQ(obj.at("a"), 1);
  EXPECT_EQ(obj.at("b"), 2);
  EXPECT_EQ(obj.at("c"), 3);

  rfl::Object<int> moved(std::move(obj));
  EXPECT_FALSE(obj.get("a").has_value());
  EXPECT_EQ(obj.count("a"), 0u);
  EXPECT_THROW(obj.at("a"), std::runtime_error);
  EXPECT_EQ(moved.at("c"), 3);

  EXPECT_EQ(moved.at("a"), 1);
  rfl::Object<int> assigned;
  assigned = std::move(moved);
  EXPECT_FALSE(moved.get("a").has_value());
  EXPECT_EQ(assigned.at("b"), 2);
}

TEST(generic, test_object_string_view_and_overload_disambiguation) {
  rfl::Object<int> obj;
  obj[""] = 77;
  std::string_view sv_alpha = "alpha";
  std::string str_beta = "beta";
  obj[sv_alpha] = 10;
  obj[str_beta] = 20;
  obj["delta"] = 40;

  const DualKey dk{"alpha"};
  const OnlyStringKey sk{"beta"};
  const rfl::Object<int>& cobj = obj;

  EXPECT_EQ(obj.count(sv_alpha), 1u);
  EXPECT_EQ(obj.at(sv_alpha), 10);
  EXPECT_EQ(cobj.get(sv_alpha).value(), 10);
  EXPECT_FALSE(cobj.get(std::string_view("nope")).has_value());

  EXPECT_EQ(obj.count(dk), 1u);
  EXPECT_EQ(obj.at(dk), 10);
  EXPECT_EQ(cobj.at(dk), 10);
  EXPECT_EQ(obj.get(dk).value(), 10);
  EXPECT_EQ(obj[dk], 10);

  EXPECT_EQ(obj.count(sk), 1u);
  EXPECT_EQ(obj.at(sk), 20);
  EXPECT_EQ(cobj.at(sk), 20);
  EXPECT_EQ(obj.get(sk).value(), 20);
  EXPECT_EQ(obj[sk], 20);

  EXPECT_EQ(obj.count({}), 1u);
  EXPECT_EQ(obj.at({}), 77);
  EXPECT_EQ(cobj.at({}), 77);
  EXPECT_EQ(obj.get({}).value(), 77);
  EXPECT_EQ(obj[{}], 77);
}

}  // namespace test_object_cursor_and_transparent_lookup
