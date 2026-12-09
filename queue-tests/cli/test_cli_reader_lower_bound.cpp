#include <gtest/gtest.h>

#include <map>
#include <optional>
#include <rfl.hpp>
#include <rfl/cli.hpp>
#include <string>
#include <string_view>
#include <vector>

namespace test_nested_prefixes_and_scale {

struct DeepBar {
  std::string baz;
  std::string qux;
};

struct FooGroup {
  DeepBar bar;
  std::string z;
};

struct PrefixCollisionConfig {
  std::string foo_bar;
  std::string foo_bar_baz;
  std::string foo_z;
  FooGroup foo;
  rfl::Rename<"foo/slash", std::string> foo_slash;
  rfl::Rename<"foo0", std::string> foo_zero;
  rfl::Rename<"foo_tail", std::string> foo_tail;
};

TEST(cli, test_prefix_collisions_dash_dot_slash_boundary) {
  // Keys span ASCII '-' (45) < '.' (46) < '/' (47) < '0' (48) < '_' (95):
  //   "foo-bar" < "foo-bar-baz" < "foo-z"
  //     < "foo.bar.baz" < "foo.bar.qux" < "foo.z"
  //     < "foo/slash" < "foo0" < "foo_tail"
  // Verifies lower_bound subtree skipping on "foo." lands strictly at "foo/"
  // without dropping "foo-bar*", "foo.z", or "foo/slash".
  const std::vector<std::string_view> args = {
      "--foo-bar=v1",
      "--foo-bar-baz=v2",
      "--foo-z=v3",
      "--foo.bar.baz=v4",
      "--foo.bar.qux=v5",
      "--foo.z=v6",
      "--foo/slash=v7",
      "--foo0=v8",
      "--foo_tail=v9",
  };
  const auto res = rfl::cli::read<PrefixCollisionConfig>(args);
  ASSERT_TRUE(res.has_value()) << res.error().what();
  const auto& cfg = res.value();
  EXPECT_EQ(cfg.foo_bar, "v1");
  EXPECT_EQ(cfg.foo_bar_baz, "v2");
  EXPECT_EQ(cfg.foo_z, "v3");
  EXPECT_EQ(cfg.foo.bar.baz, "v4");
  EXPECT_EQ(cfg.foo.bar.qux, "v5");
  EXPECT_EQ(cfg.foo.z, "v6");
  EXPECT_EQ(cfg.foo_slash.value(), "v7");
  EXPECT_EQ(cfg.foo_zero.value(), "v8");
  EXPECT_EQ(cfg.foo_tail.value(), "v9");
}

struct OptionalFooGroup {
  std::string bar;
};

struct OptionalPrefixConfig {
  std::string foo_bar;
  std::optional<OptionalFooGroup> foo;
  rfl::Rename<"foo/slash", std::optional<std::string>> foo_slash;
};

TEST(cli, test_optional_prefix_is_empty_boundary) {
  // "--foo-bar" and "--foo/slash" must NOT make optional "--foo" non-empty.
  const std::vector<std::string_view> without_foo = {
      "--foo-bar=hello",
      "--foo/slash=world",
  };
  const auto res1 = rfl::cli::read<OptionalPrefixConfig>(without_foo);
  ASSERT_TRUE(res1.has_value()) << res1.error().what();
  EXPECT_EQ(res1.value().foo_bar, "hello");
  EXPECT_FALSE(res1.value().foo.has_value());
  ASSERT_TRUE(res1.value().foo_slash.value().has_value());
  EXPECT_EQ(res1.value().foo_slash.value().value(), "world");

  // Providing "--foo.bar" populates the optional nested struct.
  const std::vector<std::string_view> with_foo = {
      "--foo-bar=hello",
      "--foo.bar=nested",
      "--foo/slash=world",
  };
  const auto res2 = rfl::cli::read<OptionalPrefixConfig>(with_foo);
  ASSERT_TRUE(res2.has_value()) << res2.error().what();
  EXPECT_EQ(res2.value().foo_bar, "hello");
  ASSERT_TRUE(res2.value().foo.has_value());
  EXPECT_EQ(res2.value().foo->bar, "nested");
  ASSERT_TRUE(res2.value().foo_slash.value().has_value());
  EXPECT_EQ(res2.value().foo_slash.value().value(), "world");
}

struct RecordingObjectReader {
  std::vector<std::pair<std::string, std::string>>* visits;

  void read(const std::string_view _name,
            const rfl::cli::CliVarType& _var) const {
    visits->emplace_back(std::string(_name), _var.path);
  }
};

TEST(cli, test_reader_read_object_exact_key_and_subtree_dedup) {
  // Exact key "foo" AND dotted descendants "foo.a", "foo.b" with intervening
  // "foo-bar" (since '-' < '.'), plus empty-segment keys ".hidden*" and "foo/c".
  const std::map<std::string, std::string> args = {
      {".hidden1", "x"},
      {".hidden2", "y"},
      {"alpha.k1", "1"},
      {"alpha.k2", "2"},
      {"alpha.k3", "3"},
      {"foo", "exact"},
      {"foo-bar", "dash"},
      {"foo-bar.a", "dash-a"},
      {"foo-bar.b", "dash-b"},
      {"foo.a", "dot-a"},
      {"foo.b", "dot-b"},
      {"foo.c.d", "dot-cd"},
      {"foo/c", "slash"},
      {"omega", "last"},
  };

  rfl::cli::Reader reader;
  std::vector<std::pair<std::string, std::string>> root_visits;
  const auto root_err = reader.read_object(
      RecordingObjectReader{&root_visits}, rfl::cli::CliObjectType{&args, ""});
  EXPECT_FALSE(root_err.has_value());

  const std::vector<std::pair<std::string, std::string>> expected_root = {
      {"alpha", "alpha"},
      {"foo", "foo"},
      {"foo-bar", "foo-bar"},
      {"foo/c", "foo/c"},
      {"omega", "omega"},
  };
  EXPECT_EQ(root_visits, expected_root);

  // Nested prefix "foo." with empty-segment and trailing-dot entries.
  const std::map<std::string, std::string> nested_args = {
      {"foo.", "empty-rest"},
      {"foo..skip1", "s1"},
      {"foo..skip2", "s2"},
      {"foo.bar", "1"},
      {"foo.bar-baz", "2"},
      {"foo.bar.sub1", "3"},
      {"foo.bar.sub2", "4"},
      {"foo.only.single", "5"},
      {"foo.tail", "6"},
      {"foo/outside", "7"},
  };
  std::vector<std::pair<std::string, std::string>> foo_visits;
  const auto foo_err = reader.read_object(
      RecordingObjectReader{&foo_visits},
      rfl::cli::CliObjectType{&nested_args, "foo."});
  EXPECT_FALSE(foo_err.has_value());

  const std::vector<std::pair<std::string, std::string>> expected_foo = {
      {"bar", "foo.bar"},
      {"bar-baz", "foo.bar-baz"},
      {"only", "foo.only"},
      {"tail", "foo.tail"},
  };
  EXPECT_EQ(foo_visits, expected_foo);
}

struct ExtraFieldsConfig {
  std::string name;
  rfl::ExtraFields<rfl::Generic> extra;
};

TEST(cli, test_extra_fields_and_no_extra_fields_with_nested_prefixes) {
  const std::vector<std::string_view> args = {
      "--name=svc",
      "--extra-flat=1",
      "--extra-group.a=2",
      "--extra-group.b=3",
  };
  const auto with_extra = rfl::cli::read<ExtraFieldsConfig>(args);
  ASSERT_TRUE(with_extra.has_value()) << with_extra.error().what();
  EXPECT_EQ(with_extra.value().name, "svc");
  EXPECT_EQ(with_extra.value().extra.size(), 2u);

  const auto rejected =
      rfl::cli::read<OptionalFooGroup, rfl::NoExtraFields>(
          {"--bar=ok", "--unknown.a=1", "--unknown.b=2"});
  EXPECT_FALSE(rejected.has_value());
}

}  // namespace test_nested_prefixes_and_scale
