// Suggested target path: queue-tests/bson/test_bson_reader_and_writer_safety.cpp
#include <gtest/gtest.h>

#include <cstdint>
#include <rfl.hpp>
#include <rfl/bson.hpp>
#include <stdexcept>
#include <string>
#include <vector>

namespace test_bson_reader_and_writer_safety {

struct Circle {
  double radius;
};

struct Rectangle {
  double width;
  double height;
};

using Shape = rfl::TaggedUnion<"kind", Circle, Rectangle>;

struct Scene {
  Shape primary;
  std::vector<Shape> items;
};

struct ThrowingElem {
  int val;
};

}  // namespace test_bson_reader_and_writer_safety

namespace rfl {
template <>
struct Reflector<test_bson_reader_and_writer_safety::ThrowingElem> {
  using ReflType = int;
  static test_bson_reader_and_writer_safety::ThrowingElem to(const int _v) {
    return {.val = _v};
  }
  static int from(
      const test_bson_reader_and_writer_safety::ThrowingElem& _elem) {
    if (_elem.val < 0) {
      throw std::runtime_error("negative element");
    }
    return _elem.val;
  }
};
}  // namespace rfl

namespace test_bson_reader_and_writer_safety {

TEST(bson, test_tagged_union_and_get_field_no_stack_use_after_return) {
  const Scene input{
      .primary = Rectangle{.width = 10.0, .height = 20.0},
      .items = {Circle{.radius = 3.5}, Rectangle{.width = 4.0, .height = 5.0}},
  };
  const auto bytes = rfl::bson::write(input);
  const auto parsed = rfl::bson::read<Scene>(bytes);
  ASSERT_TRUE(parsed.has_value()) << parsed.error().what();
  ASSERT_TRUE(rfl::holds_alternative<Rectangle>(parsed->primary.variant()));
  EXPECT_DOUBLE_EQ(rfl::get<Rectangle>(parsed->primary.variant()).width, 10.0);
  ASSERT_EQ(parsed->items.size(), 2u);
  ASSERT_TRUE(rfl::holds_alternative<Circle>(parsed->items[0].variant()));
  EXPECT_DOUBLE_EQ(rfl::get<Circle>(parsed->items[0].variant()).radius, 3.5);
  ASSERT_TRUE(rfl::holds_alternative<Rectangle>(parsed->items[1].variant()));
  EXPECT_DOUBLE_EQ(rfl::get<Rectangle>(parsed->items[1].variant()).height, 5.0);
}

TEST(bson, test_reader_get_field_chaining_owns_value_safely) {
  struct Inner {
    std::string label;
    int count;
  };
  struct Outer {
    Inner inner;
    std::vector<std::string> tags;
  };
  const Outer src{.inner = {.label = "deep_value", .count = 77},
                  .tags = {"alpha", "beta", "gamma"}};
  const auto bytes = rfl::bson::write(src);

  bson_value_t root{};
  root.value_type = BSON_TYPE_DOCUMENT;
  root.value.v_doc.data =
      const_cast<uint8_t*>(reinterpret_cast<const uint8_t*>(bytes.data()));
  root.value.v_doc.data_len = static_cast<uint32_t>(bytes.size());

  const rfl::bson::Reader reader;
  const auto root_obj =
      reader.to_object(rfl::bson::Reader::InputVarType{&root});
  ASSERT_TRUE(root_obj.has_value());

  // Chain get_field_from_object -> to_object -> get_field_from_object
  const auto label_res =
      reader.get_field_from_object("inner", *root_obj)
          .and_then([&](const auto& _v) { return reader.to_object(_v); })
          .and_then([&](const auto& _o) {
            return reader.get_field_from_object("label", _o);
          })
          .and_then([&](const auto& _v) {
            return reader.to_basic_type<std::string>(_v);
          });
  ASSERT_TRUE(label_res.has_value()) << label_res.error().what();
  EXPECT_EQ(*label_res, "deep_value");

  // Chain get_field_from_object -> to_array -> get_field_from_array
  const auto tag_res =
      reader.get_field_from_object("tags", *root_obj)
          .and_then([&](const auto& _v) { return reader.to_array(_v); })
          .and_then([&](const auto& _a) {
            return reader.get_field_from_array(1, _a);
          })
          .and_then([&](const auto& _v) {
            return reader.to_basic_type<std::string>(_v);
          });
  ASSERT_TRUE(tag_res.has_value()) << tag_res.error().what();
  EXPECT_EQ(*tag_res, "beta");
}

TEST(bson, test_root_array_roundtrip_and_no_array_builder_leak) {
  // Empty root array
  {
    const std::vector<int> empty_vec;
    const auto bytes = rfl::bson::write(empty_vec);
    const auto parsed = rfl::bson::read<std::vector<int>>(bytes);
    ASSERT_TRUE(parsed.has_value()) << parsed.error().what();
    EXPECT_TRUE(parsed->empty());
  }

  // Small root array (fits in inline bson_t <= 120 bytes)
  {
    const std::vector<int> small_vec = {1, 2, 3, 4, 5};
    const auto bytes = rfl::bson::write(small_vec);
    const auto parsed = rfl::bson::read<std::vector<int>>(bytes);
    ASSERT_TRUE(parsed.has_value()) << parsed.error().what();
    EXPECT_EQ(*parsed, small_vec);
  }

  // Large root array (> 120 bytes, heap-backed bson_t)
  {
    std::vector<std::string> big_vec;
    big_vec.reserve(150);
    for (int i = 0; i < 150; ++i) {
      big_vec.push_back("element_value_" + std::to_string(i));
    }
    const auto bytes = rfl::bson::write(big_vec);
    const auto parsed = rfl::bson::read<std::vector<std::string>>(bytes);
    ASSERT_TRUE(parsed.has_value()) << parsed.error().what();
    EXPECT_EQ(*parsed, big_vec);
  }

  // Nested root array
  {
    const std::vector<std::vector<int>> nested = {{1, 2}, {3, 4, 5}, {}};
    const auto bytes = rfl::bson::write(nested);
    const auto parsed = rfl::bson::read<std::vector<std::vector<int>>>(bytes);
    ASSERT_TRUE(parsed.has_value()) << parsed.error().what();
    EXPECT_EQ(*parsed, nested);
  }
}

TEST(bson, test_array_builder_cleanup_on_mid_write_exception) {
  // Exception thrown mid-root-array must destroy bson_array_builder_t (LSan).
  {
    const std::vector<ThrowingElem> bad_root = {{1}, {2}, {-1}, {4}};
    const auto res = rfl::bson::to_buffer(bad_root);
    EXPECT_FALSE(res.has_value());
    EXPECT_NE(res.error().what().find("negative element"), std::string::npos);
  }

  // Exception thrown mid-nested-array inside root array.
  {
    const std::vector<std::vector<ThrowingElem>> bad_nested = {
        {{1}, {2}}, {{3}, {-1}}};
    const auto res = rfl::bson::to_buffer(bad_nested);
    EXPECT_FALSE(res.has_value());
  }

  // Exception thrown mid-array inside root object.
  {
    struct Holder {
      std::vector<ThrowingElem> elems;
    };
    const Holder bad_obj{.elems = {{1}, {-5}}};
    const auto res = rfl::bson::to_buffer(bad_obj);
    EXPECT_FALSE(res.has_value());
  }
}

}  // namespace test_bson_reader_and_writer_safety
