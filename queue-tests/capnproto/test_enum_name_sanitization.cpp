#include <gtest/gtest.h>

#include <map>
#include <optional>
#include <rfl.hpp>
#include <rfl/capnproto.hpp>
#include <string>
#include <vector>

namespace test_capnproto_enum_sanitization {

using ActionLiteral = rfl::Literal<
    "app.file.open", "content-type", "text/plain; charset=utf-8", "2d",
    "0", "", "---", "a.b", "a_b", "aB", "Foo", "foo", "v0", "Homer", "foo_bar">;

struct ActionMessage {
  ActionLiteral action;
  std::optional<ActionLiteral> fallback;
  std::map<std::string, ActionLiteral> bindings;
};

struct BytestringListHolder {
  std::vector<rfl::Bytestring> chunks;
};

TEST(capnproto, test_literal_non_identifier_enum_sanitization) {
  const auto schema = rfl::capnproto::to_schema<ActionMessage>();
  const std::string& schema_str = schema.str();
  EXPECT_NE(schema_str.find("appFileOpen @0;"), std::string::npos);
  EXPECT_NE(schema_str.find("contentType @1;"), std::string::npos);
  EXPECT_NE(schema_str.find("v2d @3;"), std::string::npos);
  EXPECT_NE(schema_str.find("homer @13;"), std::string::npos);
  EXPECT_NE(schema_str.find("fooBar @14;"), std::string::npos);

  const std::vector<ActionLiteral> all_values = {
      ActionLiteral::from_name<"app.file.open">(),
      ActionLiteral::from_name<"content-type">(),
      ActionLiteral::from_name<"text/plain; charset=utf-8">(),
      ActionLiteral::from_name<"2d">(),
      ActionLiteral::from_name<"0">(),
      ActionLiteral::from_name<"">(),
      ActionLiteral::from_name<"---">(),
      ActionLiteral::from_name<"a.b">(),
      ActionLiteral::from_name<"a_b">(),
      ActionLiteral::from_name<"aB">(),
      ActionLiteral::from_name<"Foo">(),
      ActionLiteral::from_name<"foo">(),
      ActionLiteral::from_name<"v0">(),
      ActionLiteral::from_name<"Homer">(),
      ActionLiteral::from_name<"foo_bar">(),
  };

  for (const auto& val : all_values) {
    const ActionMessage msg{
        .action = val,
        .fallback = val,
        .bindings = {{"primary", val}, {"default", all_values.front()}},
    };
    const auto bytes = rfl::capnproto::write(msg);
    const auto parsed = rfl::capnproto::read<ActionMessage>(bytes);
    ASSERT_TRUE(parsed.has_value()) << parsed.error().what();
    EXPECT_EQ(parsed->action, val);
    ASSERT_TRUE(parsed->fallback.has_value());
    EXPECT_EQ(*parsed->fallback, val);
    EXPECT_EQ(parsed->bindings.at("primary"), val);
    EXPECT_EQ(parsed->bindings.at("default"), all_values.front());
  }
}

TEST(capnproto, test_bytestring_list_round_trip) {
  const BytestringListHolder input{
      .chunks = {rfl::Bytestring{},
                 rfl::Bytestring{std::byte{0x00}, std::byte{0x7f}},
                 rfl::Bytestring{std::byte{0x80}, std::byte{0xff},
                                 std::byte{0x00}}}};
  const auto bytes = rfl::capnproto::write(input);
  const auto parsed = rfl::capnproto::read<BytestringListHolder>(bytes);
  ASSERT_TRUE(parsed.has_value()) << parsed.error().what();
  EXPECT_EQ(parsed->chunks, input.chunks);
}

}  // namespace test_capnproto_enum_sanitization
