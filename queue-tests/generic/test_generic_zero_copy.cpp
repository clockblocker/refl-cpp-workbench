#include <gtest/gtest.h>

#include <cstdint>
#include <optional>
#include <rfl.hpp>
#include <rfl/Generic.hpp>
#include <rfl/json.hpp>
#include <rfl/parsing/is_empty.hpp>
#include <rfl/to_generic.hpp>
#include <string>
#include <utility>
#include <variant>
#include <vector>

namespace test_generic_zero_copy {

struct DeepNode {
  std::string label;
  int level;
  std::vector<int> tags;
  std::optional<rfl::Box<DeepNode>> next;
};

struct TaggedGenericHolder {
  rfl::Generic value;
};

struct TaggedOther {
  int id;
};

using TaggedVariant = std::variant<TaggedGenericHolder, TaggedOther>;

static DeepNode make_deep_node(const int _depth) {
  DeepNode node{.label = "level_" + std::to_string(_depth),
                .level = _depth,
                .tags = {_depth, _depth * 2},
                .next = std::nullopt};
  if (_depth > 0) {
    node.next = rfl::make_box<DeepNode>(make_deep_node(_depth - 1));
  }
  return node;
}

static rfl::Generic make_alternating_generic(const int _depth) {
  if (_depth == 0) {
    return rfl::Generic(std::string("leaf_payload_beyond_sso_threshold_12345"));
  }
  if (_depth % 2 == 0) {
    rfl::Generic::Object obj;
    obj.insert(std::string("depth"), rfl::Generic(static_cast<int64_t>(_depth)));
    obj.insert(std::string("flag"), rfl::Generic(_depth % 4 == 0));
    obj.insert(std::string("empty"), rfl::Generic());
    obj.insert(std::string("child"), make_alternating_generic(_depth - 1));
    return rfl::Generic(std::move(obj));
  }
  rfl::Generic::Array arr;
  arr.push_back(rfl::Generic(static_cast<double>(_depth) + 0.5));
  arr.push_back(make_alternating_generic(_depth - 1));
  return rfl::Generic(std::move(arr));
}

TEST(generic, test_generic_move_from_reflection_type_and_rvalues) {
  // Move-construct from ReflectionType holding a heap-allocated string.
  std::string long_str(128, 'x');
  const char* const orig_str_ptr = long_str.data();
  rfl::Generic::ReflectionType refl_str =
      std::variant<bool, int64_t, double, std::string, rfl::Generic::Object,
                   rfl::Generic::Array>(std::move(long_str));
  rfl::Generic g_str(std::move(refl_str));
  const auto* stored_str = std::get_if<std::string>(&g_str.variant());
  ASSERT_NE(stored_str, nullptr);
  EXPECT_EQ(stored_str->data(), orig_str_ptr);

  // Move-construct from ReflectionType holding an Array.
  rfl::Generic::Array arr;
  arr.push_back(rfl::Generic(int64_t{1}));
  arr.push_back(rfl::Generic(int64_t{2}));
  const rfl::Generic* const orig_arr_ptr = arr.data();
  rfl::Generic::ReflectionType refl_arr =
      std::variant<bool, int64_t, double, std::string, rfl::Generic::Object,
                   rfl::Generic::Array>(std::move(arr));
  rfl::Generic g_arr(std::move(refl_arr));
  const auto* stored_arr = std::get_if<rfl::Generic::Array>(&g_arr.variant());
  ASSERT_NE(stored_arr, nullptr);
  EXPECT_EQ(stored_arr->data(), orig_arr_ptr);

  // Move-assign from ReflectionType holding an Object.
  rfl::Generic::Object obj;
  obj.insert(std::string("k"), rfl::Generic(int64_t{99}));
  const auto* const orig_obj_first = &(*obj.begin());
  rfl::Generic::ReflectionType refl_obj =
      std::variant<bool, int64_t, double, std::string, rfl::Generic::Object,
                   rfl::Generic::Array>(std::move(obj));
  rfl::Generic g_obj;
  g_obj = std::move(refl_obj);
  const auto* stored_obj = std::get_if<rfl::Generic::Object>(&g_obj.variant());
  ASSERT_NE(stored_obj, nullptr);
  ASSERT_FALSE(stored_obj->empty());
  EXPECT_EQ(&(*stored_obj->begin()), orig_obj_first);

  // Move-assign empty ReflectionType sets null.
  rfl::Generic::ReflectionType empty_refl = std::nullopt;
  g_obj = std::move(empty_refl);
  EXPECT_TRUE(g_obj.is_null());

  // Copy-construct and copy-assign from const ReflectionType still work.
  const rfl::Generic::ReflectionType const_refl =
      std::variant<bool, int64_t, double, std::string, rfl::Generic::Object,
                   rfl::Generic::Array>(int64_t{7});
  const rfl::Generic copied_ctor(const_refl);
  const auto copied_int = copied_ctor.to_int64();
  ASSERT_TRUE(copied_int.has_value()) << copied_int.error().what();
  EXPECT_EQ(*copied_int, 7);

  rfl::Generic copied_assign;
  copied_assign = const_refl;
  EXPECT_EQ(copied_assign, copied_ctor);

  // Move-assign rvalue Array directly into Generic without copying buffer.
  rfl::Generic::Array arr2;
  arr2.push_back(rfl::Generic(true));
  const rfl::Generic* const orig_arr2_ptr = arr2.data();
  rfl::Generic g_assign_arr;
  g_assign_arr = std::move(arr2);
  const auto* stored_arr2 =
      std::get_if<rfl::Generic::Array>(&g_assign_arr.variant());
  ASSERT_NE(stored_arr2, nullptr);
  EXPECT_EQ(stored_arr2->data(), orig_arr2_ptr);
}

TEST(generic, test_parsing_is_empty_generic) {
  const rfl::Generic null_val;
  const rfl::Generic bool_false(false);
  const rfl::Generic bool_true(true);
  const rfl::Generic int_zero(int64_t{0});
  const rfl::Generic int_nonzero(int64_t{42});
  const rfl::Generic dbl_zero(0.0);
  const rfl::Generic dbl_nonzero(3.25);
  const rfl::Generic str_empty(std::string(""));
  const rfl::Generic str_nonempty(std::string("hello"));
  const rfl::Generic obj_empty(rfl::Generic::Object{});
  const rfl::Generic arr_empty(rfl::Generic::Array{});

  rfl::Generic::Object non_empty_obj;
  non_empty_obj.insert(std::string("a"), rfl::Generic(int64_t{1}));
  const rfl::Generic obj_nonempty(std::move(non_empty_obj));

  rfl::Generic::Array non_empty_arr;
  non_empty_arr.push_back(rfl::Generic(int64_t{1}));
  const rfl::Generic arr_nonempty(std::move(non_empty_arr));

  EXPECT_TRUE(rfl::parsing::is_empty(null_val));
  EXPECT_FALSE(rfl::parsing::is_empty(bool_false));
  EXPECT_FALSE(rfl::parsing::is_empty(bool_true));
  EXPECT_FALSE(rfl::parsing::is_empty(int_zero));
  EXPECT_FALSE(rfl::parsing::is_empty(int_nonzero));
  EXPECT_FALSE(rfl::parsing::is_empty(dbl_zero));
  EXPECT_FALSE(rfl::parsing::is_empty(dbl_nonzero));
  EXPECT_FALSE(rfl::parsing::is_empty(str_empty));
  EXPECT_FALSE(rfl::parsing::is_empty(str_nonempty));
  EXPECT_FALSE(rfl::parsing::is_empty(obj_empty));
  EXPECT_FALSE(rfl::parsing::is_empty(obj_nonempty));
  EXPECT_FALSE(rfl::parsing::is_empty(arr_empty));
  EXPECT_FALSE(rfl::parsing::is_empty(arr_nonempty));

  // Pointer and wrapper forwarding match Generic::is_null().
  const rfl::Generic* const null_ptr = nullptr;
  EXPECT_TRUE(rfl::parsing::is_empty(null_ptr));
  EXPECT_TRUE(rfl::parsing::is_empty(&null_val));
  EXPECT_FALSE(rfl::parsing::is_empty(&int_zero));

  const rfl::Rename<"field", rfl::Generic> renamed_null(rfl::Generic{});
  const rfl::Rename<"field", rfl::Generic> renamed_val(rfl::Generic(false));
  EXPECT_TRUE(rfl::parsing::is_empty(renamed_null));
  EXPECT_FALSE(rfl::parsing::is_empty(renamed_val));

  const std::optional<rfl::Generic> empty_opt = std::nullopt;
  const std::optional<rfl::Generic> engaged_null_opt = rfl::Generic{};
  EXPECT_TRUE(rfl::parsing::is_empty(empty_opt));
  EXPECT_FALSE(rfl::parsing::is_empty(engaged_null_opt));
}

TEST(generic, test_deep_nested_generic_round_trip) {
  // Depth-80 alternating object/array Generic tree.
  const rfl::Generic original = make_alternating_generic(80);
  const std::string json_str = rfl::json::write(original);

  const auto parsed = rfl::json::read<rfl::Generic>(json_str);
  ASSERT_TRUE(parsed.has_value()) << parsed.error().what();
  EXPECT_EQ(*parsed, original);
  EXPECT_EQ(rfl::json::write(*parsed), json_str);

  // Depth-80 typed recursive struct through to_generic / json.
  const DeepNode typed_tree = make_deep_node(80);
  const std::string typed_json = rfl::json::write(typed_tree);
  const rfl::Generic as_generic = rfl::to_generic(typed_tree);
  EXPECT_EQ(rfl::json::write(as_generic), typed_json);
}

TEST(generic, test_generic_with_namespaced_variant_tags_and_schema) {
  // Nested Generic inside AddNamespacedTagsToVariants (null and non-null).
  rfl::Generic::Object nested;
  nested.insert(std::string("x"), rfl::Generic(int64_t{5}));
  nested.insert(std::string("y"), rfl::Generic());
  const TaggedVariant non_null_var =
      TaggedGenericHolder{.value = rfl::Generic(std::move(nested))};
  const std::string tagged_json =
      rfl::json::write<rfl::AddNamespacedTagsToVariants>(non_null_var);
  const auto read_back =
      rfl::json::read<TaggedVariant, rfl::AddNamespacedTagsToVariants>(
          tagged_json);
  ASSERT_TRUE(read_back.has_value()) << read_back.error().what();
  EXPECT_EQ(
      rfl::json::write<rfl::AddNamespacedTagsToVariants>(*read_back),
      tagged_json);

  const TaggedVariant null_var = TaggedGenericHolder{.value = rfl::Generic()};
  const std::string null_tagged_json =
      rfl::json::write<rfl::AddNamespacedTagsToVariants>(null_var);
  EXPECT_EQ(
      null_tagged_json,
      R"({"test_generic_zero_copy::TaggedGenericHolder":{"value":null}})");
  const auto read_back_null =
      rfl::json::read<TaggedVariant, rfl::AddNamespacedTagsToVariants>(
          null_tagged_json);
  ASSERT_TRUE(read_back_null.has_value()) << read_back_null.error().what();
  EXPECT_EQ(
      rfl::json::write<rfl::AddNamespacedTagsToVariants>(*read_back_null),
      null_tagged_json);

  // Verify JSON write parity against Generic::reflection() across processors
  // (AddTagsToVariants is intentionally rejected for Generic because Object<Generic>
  // and vector<Generic> collide when namespaces are stripped; #494).
  const rfl::Generic sample = make_alternating_generic(6);
  EXPECT_EQ(rfl::json::write(sample), rfl::json::write(sample.reflection()));
  EXPECT_EQ(
      rfl::json::write<rfl::AddNamespacedTagsToVariants>(sample),
      rfl::json::write<rfl::AddNamespacedTagsToVariants>(sample.reflection()));

  // Verify schema generation remains valid for structs embedding rfl::Generic.
  const std::string schema_json = rfl::json::to_schema<TaggedGenericHolder>();
  EXPECT_NE(schema_json.find("TaggedGenericHolder"), std::string::npos);
  EXPECT_NE(schema_json.find("\"value\""), std::string::npos);
}

TEST(generic, test_generic_nested_source_assignment_safe) {
  using G = rfl::Generic;
  const std::string expected_str(128, 'x');

  // Move-assign nested string owned inside root's Array.
  G root_str(G::Array{G(std::string(128, 'x'))});
  auto& child_str = std::get<G::Array>(root_str.variant()).front();
  auto& text = std::get<std::string>(child_str.variant());
  const char* const orig_str_ptr = text.data();
  root_str = std::move(text);
  ASSERT_NE(std::get_if<std::string>(&root_str.variant()), nullptr);
  EXPECT_EQ(std::get<std::string>(root_str.variant()), expected_str);
  EXPECT_EQ(std::get<std::string>(root_str.variant()).data(), orig_str_ptr);

  // Copy-assign nested string owned inside root's Array.
  G root_copy(G::Array{G(std::string(128, 'y'))});
  const auto& child_copy =
      std::get<std::string>(std::get<G::Array>(root_copy.variant()).front().variant());
  root_copy = child_copy;
  EXPECT_EQ(std::get<std::string>(root_copy.variant()), std::string(128, 'y'));

  // Move-assign and copy-assign nested bool owned inside root's Array.
  G root_bool_move(G::Array{G(true)});
  auto& flag_move =
      std::get<bool>(std::get<G::Array>(root_bool_move.variant()).front().variant());
  root_bool_move = std::move(flag_move);
  ASSERT_NE(std::get_if<bool>(&root_bool_move.variant()), nullptr);
  EXPECT_TRUE(std::get<bool>(root_bool_move.variant()));

  G root_bool_copy(G::Array{G(false)});
  const auto& flag_copy =
      std::get<bool>(std::get<G::Array>(root_bool_copy.variant()).front().variant());
  root_bool_copy = flag_copy;
  ASSERT_NE(std::get_if<bool>(&root_bool_copy.variant()), nullptr);
  EXPECT_FALSE(std::get<bool>(root_bool_copy.variant()));

  // Move-assign nested Object owned inside root's Object.
  G::Object inner_obj;
  inner_obj["leaf"] = G(std::string(64, 'q'));
  G::Object outer_obj;
  outer_obj["nested"] = G(std::move(inner_obj));
  G root_obj(std::move(outer_obj));
  auto& nested_ref =
      std::get<G::Object>(std::get<G::Object>(root_obj.variant()).at("nested").variant());
  root_obj = std::move(nested_ref);
  ASSERT_NE(std::get_if<G::Object>(&root_obj.variant()), nullptr);
  EXPECT_EQ(std::get<G::Object>(root_obj.variant()).at("leaf").to_string().value(),
            std::string(64, 'q'));
}

}  // namespace test_generic_zero_copy
