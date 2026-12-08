#include <gtest/gtest.h>

#include <cstdlib>
#include <map>
#include <optional>
#include <rfl/Object.hpp>
#include <rfl/env.hpp>
#include <string>
#include <vector>

namespace test_env_v2 {

struct EnvGuard {
  std::vector<std::string> keys;
  void set(const std::string& k, const std::string& v) {
    keys.push_back(k);
#ifdef _WIN32
    ::_putenv_s(k.c_str(), v.c_str());
#else
    ::setenv(k.c_str(), v.c_str(), 1);
#endif
  }
  ~EnvGuard() {
    for (const auto& k : keys) {
#ifdef _WIN32
      ::_putenv_s(k.c_str(), "");
#else
      ::unsetenv(k.c_str());
#endif
    }
  }
};

struct Flat8 {
  int f0;
  int f1;
  int f2;
  int f3;
  std::string s0;
  std::string s1;
  bool flag;
  double ratio;
};

struct WithOptionals {
  int req;
  std::optional<int> opt_missing1;
  std::optional<std::string> opt_missing2;
  std::optional<int> opt_present;
};

struct PrefixChild {
  int a;
};

struct PrefixBoundary {
  std::optional<PrefixChild> foo;
  int foobar;
};

struct Item {
  int id;
  std::string name;
};

struct NestedObj {
  rfl::Object<std::string> props;
};

TEST(env_pr7f, flat_struct_and_optionals_and_empty_values) {
  EnvGuard env;
  env.set("F0", "10");
  env.set("F1", "20");
  env.set("F2", "30");
  env.set("F3", "-40");
#ifdef _WIN32
  // Windows CRT _putenv_s(k, "") unsets variables rather than storing an empty
  // value, so use a short non-empty string on Windows.
  const std::string s0_expected = "x";
#else
  const std::string s0_expected = "";
#endif
  env.set("S0", s0_expected);
  env.set("S1", "hello_world_long_string_beyond_sso_threshold");
  env.set("FLAG", "true");
  env.set("RATIO", "3.25");

  const auto r = rfl::env::read<Flat8>();
  ASSERT_TRUE(r.has_value()) << r.error().what();
  EXPECT_EQ(r->f0, 10);
  EXPECT_EQ(r->f3, -40);
  EXPECT_EQ(r->s0, s0_expected);
  EXPECT_EQ(r->s1, "hello_world_long_string_beyond_sso_threshold");
  EXPECT_TRUE(r->flag);
  EXPECT_DOUBLE_EQ(r->ratio, 3.25);

  env.set("REQ", "7");
  env.set("OPT_PRESENT", "99");
  const auto ro = rfl::env::read<WithOptionals>();
  ASSERT_TRUE(ro.has_value()) << ro.error().what();
  EXPECT_EQ(ro->req, 7);
  EXPECT_FALSE(ro->opt_missing1.has_value());
  EXPECT_FALSE(ro->opt_missing2.has_value());
  ASSERT_TRUE(ro->opt_present.has_value());
  EXPECT_EQ(*ro->opt_present, 99);
}

TEST(env_pr7f, prefix_boundary_and_vectors) {
  EnvGuard env;
  // Intervening key FOOBAR must NOT cause FOO to appear non-empty.
  env.set("FOO0", "1");
  env.set("FOOBAR", "42");
  env.set("FOOa", "2");
  {
    const auto r = rfl::env::read<PrefixBoundary>();
    ASSERT_TRUE(r.has_value()) << r.error().what();
    EXPECT_FALSE(r->foo.has_value());
    EXPECT_EQ(r->foobar, 42);
  }
  // Now set FOO_A -> foo should become present.
  env.set("FOO_A", "123");
  {
    const auto r = rfl::env::read<PrefixBoundary>();
    ASSERT_TRUE(r.has_value()) << r.error().what();
    ASSERT_TRUE(r->foo.has_value());
    EXPECT_EQ(r->foo->a, 123);
  }

  // Test vector<int> across sizes 0, 1, 2, 16, 64.
  for (int n : {0, 1, 2, 16, 64}) {
    EnvGuard vec_env;
    for (int i = 0; i < n; ++i) {
      vec_env.set(std::to_string(i), std::to_string(i * 3));
    }
    const auto rv = rfl::env::read<std::vector<int>>();
    ASSERT_TRUE(rv.has_value()) << rv.error().what();
    ASSERT_EQ(rv->size(), static_cast<size_t>(n));
    for (int i = 0; i < n; ++i) {
      EXPECT_EQ((*rv)[static_cast<size_t>(i)], i * 3);
    }
  }

  // Test vector<Item> (struct elements trigger prefix scans immediately).
  {
    EnvGuard items_env;
    for (int i = 0; i < 20; ++i) {
      items_env.set(std::to_string(i) + "_ID", std::to_string(i));
      items_env.set(std::to_string(i) + "_NAME", "item_" + std::to_string(i));
    }
    const auto ri = rfl::env::read<std::vector<Item>>();
    ASSERT_TRUE(ri.has_value()) << ri.error().what();
    ASSERT_EQ(ri->size(), 20u);
    EXPECT_EQ((*ri)[19].id, 19);
    EXPECT_EQ((*ri)[19].name, "item_19");
  }
}

TEST(env_pr7f, dynamic_object_preserves_environ_order_and_reader_copy_move) {
  EnvGuard env;
  // Insert in explicitly non-alphabetical order under a clean prefix.
  env.set("PROPS_ZEBRA", "1");
  env.set("PROPS_ALPHA", "2");
  env.set("PROPS_MIDDLE", "3");
  env.set("PROPS_BETA", "4");

  // Capture exact environ order for PROPS_*
  std::vector<std::string> expected_order;
  for (char** cur = get_environ(); *cur != nullptr; ++cur) {
    std::string_view sv(*cur);
    if (sv.starts_with("PROPS_")) {
      const auto eq = sv.find('=');
      expected_order.emplace_back(sv.substr(6, eq - 6));
    }
  }
  ASSERT_EQ(expected_order.size(), 4u);

  const auto r = rfl::env::read<NestedObj>();
  ASSERT_TRUE(r.has_value()) << r.error().what();
  std::vector<std::string> actual_order;
  for (const auto& [k, v] : r->props) {
    actual_order.push_back(k);
  }
  EXPECT_EQ(actual_order, expected_order);
  EXPECT_EQ(r->props.at("ZEBRA"), "1");
  EXPECT_EQ(r->props.at("ALPHA"), "2");

  // Copy/move Reader after snapshot has been triggered (must not double-free).
  rfl::env::Reader r1;
  (void)r1.is_empty(rfl::env::InputEnvVarType{"MISSING_ONE_XYZ"});
  (void)r1.is_empty(rfl::env::InputEnvVarType{"MISSING_TWO_XYZ"});
  rfl::env::Reader r2 = r1;
  rfl::env::Reader r3 = std::move(r1);
  r2 = r3;
  r3 = std::move(r2);
  EXPECT_FALSE(r3.is_empty(rfl::env::InputEnvVarType{"PROPS_ALPHA"}));
}

}  // namespace test_env_v2
