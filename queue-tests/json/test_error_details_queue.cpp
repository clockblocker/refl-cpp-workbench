#include <gtest/gtest.h>

#include <rfl.hpp>
#include <rfl/json.hpp>
#include <string>
#include <vector>

namespace test_error_details_queue {

using Path = std::vector<rfl::ErrorDetail::PathSegment>;

struct Circle {
  rfl::Validator<int, rfl::Minimum<0>> radius;
};

struct Square {
  double width;
};

TEST(json, test_error_details_of_field_variant_and_discriminator_failures) {
  using ShapeVariant =
      rfl::Variant<rfl::Field<"circle", Circle>, rfl::Field<"square", Square>>;

  // FieldVariantReader must preserve nested field path segments.
  const auto fv_res =
      rfl::json::read<ShapeVariant>(R"({"circle":{"radius":-5}})");
  ASSERT_FALSE(fv_res);
  ASSERT_EQ(fv_res.error().details().size(), 1u);
  EXPECT_EQ(fv_res.error().details()[0].path, (Path{"circle", "radius"}));

  // ParserTaggedUnion unknown discriminator must report discriminator path.
  const auto tu_unknown =
      rfl::json::read<rfl::TaggedUnion<"shape", Circle, Square>>(
          R"({"shape":"Triangle","radius":1})");
  ASSERT_FALSE(tu_unknown);
  ASSERT_EQ(tu_unknown.error().details().size(), 1u);
  EXPECT_EQ(tu_unknown.error().details()[0].path, (Path{"shape"}));

  // ParserTaggedUnion missing discriminator must report discriminator path.
  const auto tu_missing =
      rfl::json::read<rfl::TaggedUnion<"shape", Circle, Square>>(
          R"({"radius":1})");
  ASSERT_FALSE(tu_missing);
  ASSERT_EQ(tu_missing.error().details().size(), 1u);
  EXPECT_EQ(tu_missing.error().details()[0].path, (Path{"shape"}));
}

}  // namespace test_error_details_queue
