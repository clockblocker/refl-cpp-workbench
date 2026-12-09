#include <gtest/gtest.h>

#include <array>
#include <cstddef>
#include <cstdint>
#include <map>
#include <memory>
#include <optional>
#include <rfl.hpp>
#include <rfl/Deprecated.hpp>
#include <rfl/json.hpp>
#include <string>
#include <string_view>
#include <tuple>
#include <vector>

namespace test_schema_emitter_contracts {

enum class DescribedStatus {
  Pending,
  InProgress,
  Done,
};

enum class CustomNamedEnum {
  AlphaOne,
  BetaTwo,
};

}  // namespace test_schema_emitter_contracts

template <>
struct rfl::config::enum_descriptions<
    test_schema_emitter_contracts::DescribedStatus> {
  static constexpr bool has_descriptions = true;

  static constexpr std::string_view get(
      test_schema_emitter_contracts::DescribedStatus _value) {
    switch (_value) {
      case test_schema_emitter_contracts::DescribedStatus::Pending:
        return "Waiting to start";
      case test_schema_emitter_contracts::DescribedStatus::InProgress:
        return "Currently running";
      case test_schema_emitter_contracts::DescribedStatus::Done:
        return "";
    }
    return "";
  }
};

template <>
struct rfl::EnumNames<test_schema_emitter_contracts::DescribedStatus> {
  static constexpr std::array<
      rfl::EnumOverride<test_schema_emitter_contracts::DescribedStatus>, 2>
      overrides = {{
          {test_schema_emitter_contracts::DescribedStatus::InProgress,
           "in-progress"},
          {test_schema_emitter_contracts::DescribedStatus::Done, "done"},
      }};
};

template <>
struct rfl::EnumNames<test_schema_emitter_contracts::CustomNamedEnum> {
  static constexpr rfl::EnumNameTransform transform =
      rfl::EnumNameTransform::camel_to_snake;
  static constexpr std::array<
      rfl::EnumOverride<test_schema_emitter_contracts::CustomNamedEnum>, 1>
      overrides = {{{test_schema_emitter_contracts::CustomNamedEnum::BetaTwo,
                     "beta_custom"}}};
};

namespace test_schema_emitter_contracts {

// Helper to parse JSON into rfl::Generic and look up object keys.
rfl::Generic parse_generic(const std::string& _json) {
  const auto res = rfl::json::read<rfl::Generic>(_json);
  EXPECT_TRUE(res.has_value())
      << "Failed to parse JSON: " << _json << "\nError: "
      << (res.has_value() ? "" : res.error().what());
  return res.value();
}

const rfl::Generic* find_key(const rfl::Generic::Object& _obj,
                             const std::string_view _key) {
  for (const auto& [k, v] : _obj) {
    if (k == _key) {
      return &v;
    }
  }
  return nullptr;
}

const rfl::Generic& require_key(const rfl::Generic::Object& _obj,
                                const std::string_view _key) {
  const auto* found = find_key(_obj, _key);
  EXPECT_NE(found, nullptr) << "Missing key: " << _key;
  static const rfl::Generic kNull;
  return found ? *found : kNull;
}

// ---------------------------------------------------------------------------
// 1. All primitive types + IntegerBounds + Vectorstring + Bytestring
// ---------------------------------------------------------------------------

struct AllPrimitives {
  bool b;
  int32_t i32;
  int64_t i64;
  uint32_t u32;
  uint64_t u64;
  float f;
  double d;
  std::string s;
  rfl::Bytestring bytes;
  rfl::Vectorstring vstr;
};

TEST(json, test_schema_emitter_primitives_and_integer_bounds) {
  const auto compact = rfl::json::to_schema<AllPrimitives>();
  const auto parsed = parse_generic(compact);
  const auto root = parsed.to_object().value();

  EXPECT_EQ(require_key(root, "$schema").to_string().value(),
            "https://json-schema.org/draft/2020-12/schema");
  EXPECT_EQ(find_key(root, "$comment"), nullptr);

  const auto defs = require_key(root, "$defs").to_object().value();
  const auto ref = require_key(root, "$ref").to_string().value();
  ASSERT_TRUE(ref.starts_with("#/$defs/"));
  const auto def_name = ref.substr(8);
  const auto obj = require_key(defs, def_name).to_object().value();
  EXPECT_EQ(require_key(obj, "type").to_string().value(), "object");

  const auto props = require_key(obj, "properties").to_object().value();
  EXPECT_EQ(require_key(props, "b"), parse_generic(R"({"type":"boolean"})"));
  EXPECT_EQ(require_key(props, "i32"), parse_generic(R"({"type":"integer"})"));
  EXPECT_EQ(require_key(props, "i64"), parse_generic(R"({"type":"integer"})"));
  EXPECT_EQ(require_key(props, "u32"), parse_generic(R"({"type":"integer"})"));
  EXPECT_EQ(require_key(props, "u64"), parse_generic(R"({"type":"integer"})"));
  EXPECT_EQ(require_key(props, "f"), parse_generic(R"({"type":"number"})"));
  EXPECT_EQ(require_key(props, "d"), parse_generic(R"({"type":"number"})"));
  EXPECT_EQ(require_key(props, "s"), parse_generic(R"({"type":"string"})"));
  EXPECT_EQ(require_key(props, "bytes"),
            parse_generic(R"({"type":"string","contentEncoding":"base64"})"));
  EXPECT_EQ(require_key(props, "vstr"), parse_generic(R"({"type":"string"})"));

  const auto required = require_key(obj, "required").to_array().value();
  EXPECT_EQ(required.size(), 10u);

  // IntegerBounds emits minimum/maximum on bounded integers, and wraps
  // validated bounded integers in allOf.
  struct BoundedHolder {
    int8_t small_s;
    uint16_t small_u;
    rfl::Validator<int32_t, rfl::Minimum<0>> non_neg;
  };
  const auto bounded_json =
      rfl::json::to_schema<BoundedHolder, rfl::IntegerBounds>();
  const auto bounded_root = parse_generic(bounded_json).to_object().value();
  const auto bounded_ref = require_key(bounded_root, "$ref").to_string().value();
  const auto bounded_defs =
      require_key(bounded_root, "$defs").to_object().value();
  const auto bounded_props =
      require_key(require_key(bounded_defs, bounded_ref.substr(8))
                      .to_object()
                      .value(),
                  "properties")
          .to_object()
          .value();

  EXPECT_EQ(
      require_key(bounded_props, "small_s"),
      parse_generic(R"({"type":"integer","minimum":-128,"maximum":127})"));
  EXPECT_EQ(require_key(bounded_props, "small_u"),
            parse_generic(R"({"type":"integer","minimum":0,"maximum":65535})"));
  EXPECT_EQ(
      require_key(bounded_props, "non_neg"),
      parse_generic(
          R"({"allOf":[{"type":"integer","minimum":-2147483648,"maximum":2147483647},{"minimum":0,"type":"integer"}]})"));
}

// ---------------------------------------------------------------------------
// 2. DefaultVal (scalar, optional, struct), Description & Deprecated nesting
// ---------------------------------------------------------------------------

struct DefaultInner {
  int port = 8080;
  std::string host = "localhost";
};

struct AnnotatedAndDefaults {
  int req_field = 0;
  std::optional<int> opt_field = std::nullopt;
  rfl::DefaultVal<int> scalar_default = 42;
  rfl::DefaultVal<bool> bool_default = true;
  rfl::DefaultVal<std::string> str_default = std::string("hi");
  rfl::DefaultVal<std::optional<int>> opt_null_default = std::nullopt;
  rfl::DefaultVal<std::optional<int>> opt_set_default = 7;
  rfl::DefaultVal<DefaultInner> struct_default = DefaultInner{};
  rfl::Description<"desc_only", int> desc_req = 1;
  rfl::Deprecated<"use_new", "dep_desc", std::string> dep_req = "old";
  rfl::Description<"outer_desc",
                   rfl::Deprecated<"inner_msg", "inner_desc", int>>
      desc_over_dep = 2;
  rfl::Deprecated<"outer_msg", "outer_dep_desc",
                  rfl::Description<"inner_desc", int>>
      dep_over_desc = 3;
  rfl::Description<"opt_desc", std::optional<int>> desc_opt = std::nullopt;
  rfl::Deprecated<"dep_opt_msg", "dep_opt_desc", std::optional<std::string>>
      dep_opt = std::nullopt;
  rfl::DefaultVal<rfl::Description<"def_desc", int>> default_of_desc = 99;
  rfl::Description<"desc_over_def", rfl::DefaultVal<int>> desc_over_default =
      100;
};

TEST(json, test_schema_emitter_defaults_descriptions_and_deprecated) {
  const auto json_str = rfl::json::to_schema<AnnotatedAndDefaults>();
  const auto root = parse_generic(json_str).to_object().value();
  const auto ref = require_key(root, "$ref").to_string().value();
  const auto defs = require_key(root, "$defs").to_object().value();
  const auto obj = require_key(defs, ref.substr(8)).to_object().value();
  const auto props = require_key(obj, "properties").to_object().value();

  EXPECT_EQ(require_key(props, "opt_field"),
            parse_generic(R"({"anyOf":[{"type":"integer"},{"type":"null"}]})"));
  EXPECT_EQ(require_key(props, "scalar_default"),
            parse_generic(R"({"type":"integer","default":42})"));
  EXPECT_EQ(require_key(props, "bool_default"),
            parse_generic(R"({"default":true,"type":"boolean"})"));
  EXPECT_EQ(require_key(props, "str_default"),
            parse_generic(R"({"type":"string","default":"hi"})"));
  EXPECT_EQ(
      require_key(props, "opt_null_default"),
      parse_generic(
          R"({"default":null,"anyOf":[{"type":"integer"},{"type":"null"}]})"));
  EXPECT_EQ(
      require_key(props, "opt_set_default"),
      parse_generic(
          R"({"default":7,"anyOf":[{"type":"integer"},{"type":"null"}]})"));

  // Struct default value preserves nested object default alongside $ref.
  const auto struct_def_prop =
      require_key(props, "struct_default").to_object().value();
  EXPECT_NE(find_key(struct_def_prop, "$ref"), nullptr);
  EXPECT_EQ(require_key(struct_def_prop, "default"),
            parse_generic(R"({"port":8080,"host":"localhost"})"));

  // Description & Deprecated solo and nested in both orders.
  EXPECT_EQ(require_key(props, "desc_req"),
            parse_generic(R"({"type":"integer","description":"desc_only"})"));
  EXPECT_EQ(
      require_key(props, "dep_req"),
      parse_generic(
          R"({"type":"string","description":"dep_desc","deprecated":true,"deprecationMessage":"use_new"})"));
  // Outer Description overrides description while keeping inner deprecated fields.
  EXPECT_EQ(
      require_key(props, "desc_over_dep"),
      parse_generic(
          R"({"type":"integer","description":"outer_desc","deprecated":true,"deprecationMessage":"inner_msg"})"));
  // Outer Deprecated overrides description and sets deprecated + message.
  EXPECT_EQ(
      require_key(props, "dep_over_desc"),
      parse_generic(
          R"({"type":"integer","description":"outer_dep_desc","deprecated":true,"deprecationMessage":"outer_msg"})"));
  EXPECT_EQ(
      require_key(props, "default_of_desc"),
      parse_generic(
          R"({"type":"integer","description":"def_desc","default":99})"));
  // Description outside DefaultVal omits `default` (exercises empty default_value_
  // branch in to_schema) while remaining non-required.
  EXPECT_EQ(require_key(props, "desc_over_default"),
            parse_generic(R"({"type":"integer","description":"desc_over_def"})"));

  // Only truly required fields appear in `required` (Description/Deprecated
  // wrapping Optional or DefaultVal must NOT make them required).
  const auto required = require_key(obj, "required").to_array().value();
  std::vector<std::string> req_names;
  for (const auto& item : required) {
    req_names.push_back(item.to_string().value());
  }
  EXPECT_EQ(req_names, (std::vector<std::string>{"req_field", "desc_req",
                                                 "dep_req", "desc_over_dep",
                                                 "dep_over_desc"}));

  // DefaultIfMissing omits all fields from `required`.
  const auto no_req_json =
      rfl::json::to_schema<AnnotatedAndDefaults, rfl::DefaultIfMissing>();
  const auto no_req_root = parse_generic(no_req_json).to_object().value();
  const auto no_req_defs = require_key(no_req_root, "$defs").to_object().value();
  const auto no_req_obj =
      require_key(no_req_defs,
                  require_key(no_req_root, "$ref").to_string().value().substr(8))
          .to_object()
          .value();
  EXPECT_TRUE(require_key(no_req_obj, "required").to_array().value().empty());
}

// ---------------------------------------------------------------------------
// 3. Literal, DescribedLiteral, EnumNames, Containers, Tuple, Object policies
// ---------------------------------------------------------------------------

struct ContainersAndEnums {
  rfl::Literal<"red", "green", "blue"> color;
  DescribedStatus status;
  CustomNamedEnum custom_enum;
  std::array<int, 3> fixed_arr;
  std::vector<std::string> dyn_arr;
  std::map<std::string, double> str_map;
  std::tuple<int, std::string, bool> tup;
};

struct WithExtraInts {
  std::string name;
  rfl::ExtraFields<int> extras;
};

struct EmptyObj {};

TEST(json, test_schema_emitter_literals_containers_and_object_policies) {
  const auto json_str = rfl::json::to_schema<ContainersAndEnums>();
  const auto root = parse_generic(json_str).to_object().value();
  const auto defs = require_key(root, "$defs").to_object().value();
  const auto obj =
      require_key(defs, require_key(root, "$ref").to_string().value().substr(8))
          .to_object()
          .value();
  const auto props = require_key(obj, "properties").to_object().value();

  EXPECT_EQ(
      require_key(props, "color"),
      parse_generic(R"({"type":"string","enum":["red","green","blue"]})"));

  // DescribedLiteral with EnumNames overrides and one empty description.
  EXPECT_EQ(
      require_key(props, "status"),
      parse_generic(
          R"({"oneOf":[{"description":"Waiting to start","const":"Pending"},{"description":"Currently running","const":"in-progress"},{"const":"done"}]})"));

  // EnumNames transform + override without descriptions -> StringEnum.
  EXPECT_EQ(
      require_key(props, "custom_enum"),
      parse_generic(
          R"({"type":"string","enum":["alpha_one","beta_custom"]})"));

  EXPECT_EQ(
      require_key(props, "fixed_arr"),
      parse_generic(
          R"({"type":"array","items":{"type":"integer"},"minItems":3,"maxItems":3})"));
  EXPECT_EQ(require_key(props, "dyn_arr"),
            parse_generic(R"({"type":"array","items":{"type":"string"}})"));
  EXPECT_EQ(
      require_key(props, "str_map"),
      parse_generic(
          R"({"type":"object","additionalProperties":{"type":"number"}})"));
  EXPECT_EQ(
      require_key(props, "tup"),
      parse_generic(
          R"({"type":"array","prefixItems":[{"type":"integer"},{"type":"string"},{"type":"boolean"}],"items":false})"));

  // Default object omits additionalProperties.
  EXPECT_EQ(find_key(obj, "additionalProperties"), nullptr);

  // NoExtraFields sets additionalProperties: false.
  const auto no_extra_root =
      parse_generic(rfl::json::to_schema<EmptyObj, rfl::NoExtraFields>())
          .to_object()
          .value();
  const auto no_extra_obj =
      require_key(require_key(no_extra_root, "$defs").to_object().value(),
                  require_key(no_extra_root, "$ref").to_string().value().substr(8))
          .to_object()
          .value();
  EXPECT_EQ(require_key(no_extra_obj, "additionalProperties").to_bool().value(),
            false);
  EXPECT_TRUE(require_key(no_extra_obj, "properties").to_object().value().empty());
  EXPECT_TRUE(require_key(no_extra_obj, "required").to_array().value().empty());

  // ExtraFields<int> sets additionalProperties: {"type":"integer"}.
  const auto extra_root =
      parse_generic(rfl::json::to_schema<WithExtraInts>()).to_object().value();
  const auto extra_obj =
      require_key(require_key(extra_root, "$defs").to_object().value(),
                  require_key(extra_root, "$ref").to_string().value().substr(8))
          .to_object()
          .value();
  EXPECT_EQ(require_key(extra_obj, "additionalProperties"),
            parse_generic(R"({"type":"integer"})"));
}

// ---------------------------------------------------------------------------
// 4. Recursive $ref, Variant (anyOf vs VariantsAsOneOf), TaggedUnion, Generic
// ---------------------------------------------------------------------------

struct TreeNode {
  std::string label;
  std::vector<rfl::Box<TreeNode>> children;
  std::unique_ptr<TreeNode> next;
};

struct Cat {
  std::string meow;
};

struct Dog {
  int barks;
};

struct UnionShowcase {
  rfl::Variant<int, std::string> plain_variant;
  std::optional<rfl::Variant<int, std::string>> opt_variant;
  rfl::TaggedUnion<"pet", Cat, Dog> tagged;
  rfl::Generic dynamic_val;
};

TEST(json, test_schema_emitter_recursive_variants_tagged_union_and_generic) {
  // Self-referencing recursive struct produces $ref + $defs cycle cleanly.
  const auto tree_root =
      parse_generic(rfl::json::to_schema<TreeNode>()).to_object().value();
  const auto tree_ref = require_key(tree_root, "$ref").to_string().value();
  const auto tree_defs = require_key(tree_root, "$defs").to_object().value();
  const auto tree_def =
      require_key(tree_defs, tree_ref.substr(8)).to_object().value();
  const auto tree_props = require_key(tree_def, "properties").to_object().value();

  const auto children_items =
      require_key(require_key(tree_props, "children").to_object().value(),
                  "items")
          .to_object()
          .value();
  EXPECT_EQ(require_key(children_items, "$ref").to_string().value(), tree_ref);

  const auto next_any_of =
      require_key(require_key(tree_props, "next").to_object().value(), "anyOf")
          .to_array()
          .value();
  ASSERT_EQ(next_any_of.size(), 2u);
  EXPECT_EQ(require_key(next_any_of[0].to_object().value(), "$ref")
                .to_string()
                .value(),
            tree_ref);
  EXPECT_EQ(next_any_of[1], parse_generic(R"({"type":"null"})"));

  // Default mode: Variant -> anyOf, opt_variant -> flattened anyOf,
  // TaggedUnion -> oneOf, Generic -> anyOf.
  const auto def_root =
      parse_generic(rfl::json::to_schema<UnionShowcase>()).to_object().value();
  const auto def_defs = require_key(def_root, "$defs").to_object().value();
  const auto def_props =
      require_key(require_key(def_defs,
                              require_key(def_root, "$ref")
                                  .to_string()
                                  .value()
                                  .substr(8))
                      .to_object()
                      .value(),
                  "properties")
          .to_object()
          .value();

  EXPECT_EQ(
      require_key(def_props, "plain_variant"),
      parse_generic(R"({"anyOf":[{"type":"integer"},{"type":"string"}]})"));
  EXPECT_EQ(
      require_key(def_props, "opt_variant"),
      parse_generic(
          R"({"anyOf":[{"type":"integer"},{"type":"string"},{"type":"null"}]})"));
  EXPECT_NE(
      find_key(require_key(def_props, "tagged").to_object().value(), "oneOf"),
      nullptr);

  // VariantsAsOneOf: Variant -> oneOf, TaggedUnion -> oneOf,
  // BUT rfl::Generic MUST stay anyOf!
  const auto one_of_root =
      parse_generic(rfl::json::to_schema<UnionShowcase, rfl::VariantsAsOneOf>())
          .to_object()
          .value();
  const auto one_of_defs = require_key(one_of_root, "$defs").to_object().value();
  const auto one_of_props =
      require_key(require_key(one_of_defs,
                              require_key(one_of_root, "$ref")
                                  .to_string()
                                  .value()
                                  .substr(8))
                      .to_object()
                      .value(),
                  "properties")
          .to_object()
          .value();

  EXPECT_EQ(
      require_key(one_of_props, "plain_variant"),
      parse_generic(R"({"oneOf":[{"type":"integer"},{"type":"string"}]})"));
  EXPECT_NE(
      find_key(require_key(one_of_props, "tagged").to_object().value(), "oneOf"),
      nullptr);

  const auto generic_ref =
      require_key(require_key(one_of_props, "dynamic_val").to_object().value(),
                  "$ref")
          .to_string()
          .value();
  const auto generic_def =
      require_key(one_of_defs, generic_ref.substr(8)).to_object().value();
  EXPECT_NE(find_key(generic_def, "anyOf"), nullptr);
  EXPECT_EQ(find_key(generic_def, "oneOf"), nullptr);
}

// ---------------------------------------------------------------------------
// 5. All ValidationType nodes, Bytestring + Size, $comment, pretty formatting
// ---------------------------------------------------------------------------

struct ValidatorShowcase {
  rfl::Validator<int, rfl::Minimum<0>> min_i;
  rfl::Validator<int, rfl::Maximum<100>> max_i;
  rfl::Validator<double, rfl::ExclusiveMinimum<0.5>> ex_min_d;
  rfl::Validator<double, rfl::ExclusiveMaximum<99.5>> ex_max_d;
  rfl::Validator<int, rfl::EqualTo<42>> eq_i;
  rfl::Validator<int, rfl::NotEqualTo<0>> neq_i;
  rfl::Pattern<R"(^[a-z]+$)", "LowerAlpha"> pat;
  rfl::Validator<int, rfl::AllOf<rfl::Minimum<1>, rfl::Maximum<10>>> all_of_i;
  rfl::Validator<int, rfl::AnyOf<rfl::Maximum<0>, rfl::Minimum<100>>> any_of_i;
  rfl::Validator<int, rfl::OneOf<rfl::Minimum<10>, rfl::Maximum<20>>> one_of_i;
  rfl::Validator<std::string, rfl::Size<rfl::Minimum<2>>> str_min;
  rfl::Validator<std::string, rfl::Size<rfl::Maximum<8>>> str_max;
  rfl::Validator<std::string, rfl::Size<rfl::EqualTo<4>>> str_eq;
  rfl::Validator<std::string,
                 rfl::Size<rfl::AllOf<rfl::Minimum<1>, rfl::Maximum<5>>>>
      str_range;
  rfl::Validator<std::vector<int>,
                 rfl::Size<rfl::AnyOf<rfl::EqualTo<2>, rfl::EqualTo<4>>>>
      vec_sizes;
  rfl::Validator<rfl::Bytestring, rfl::Size<rfl::Minimum<4>>> bytes_sized;
};

TEST(json, test_schema_emitter_validators_bytestring_comment_and_pretty) {
  const auto compact =
      rfl::json::to_schema<ValidatorShowcase>(0, "Validator schema contract");
  const auto root = parse_generic(compact).to_object().value();

  EXPECT_EQ(require_key(root, "$comment").to_string().value(),
            "Validator schema contract");

  const auto defs = require_key(root, "$defs").to_object().value();
  const auto obj =
      require_key(defs, require_key(root, "$ref").to_string().value().substr(8))
          .to_object()
          .value();
  const auto props = require_key(obj, "properties").to_object().value();

  EXPECT_EQ(require_key(props, "min_i"),
            parse_generic(R"({"minimum":0,"type":"integer"})"));
  EXPECT_EQ(require_key(props, "max_i"),
            parse_generic(R"({"maximum":100,"type":"integer"})"));
  EXPECT_EQ(require_key(props, "ex_min_d"),
            parse_generic(R"({"exclusiveMinimum":0.5,"type":"number"})"));
  EXPECT_EQ(require_key(props, "ex_max_d"),
            parse_generic(R"({"exclusiveMaximum":99.5,"type":"number"})"));
  EXPECT_EQ(
      require_key(props, "eq_i"),
      parse_generic(
          R"({"allOf":[{"maximum":42,"type":"integer"},{"minimum":42,"type":"integer"}]})"));
  EXPECT_EQ(
      require_key(props, "neq_i"),
      parse_generic(
          R"({"anyOf":[{"exclusiveMaximum":0,"type":"integer"},{"exclusiveMinimum":0,"type":"integer"}]})"));
  EXPECT_EQ(require_key(props, "pat"),
            parse_generic(R"({"type":"string","pattern":"^[a-z]+$"})"));
  EXPECT_EQ(
      require_key(props, "all_of_i"),
      parse_generic(
          R"({"allOf":[{"minimum":1,"type":"integer"},{"maximum":10,"type":"integer"}]})"));
  EXPECT_EQ(
      require_key(props, "any_of_i"),
      parse_generic(
          R"({"anyOf":[{"maximum":0,"type":"integer"},{"minimum":100,"type":"integer"}]})"));
  EXPECT_EQ(
      require_key(props, "one_of_i"),
      parse_generic(
          R"({"oneOf":[{"minimum":10,"type":"integer"},{"maximum":20,"type":"integer"}]})"));
  EXPECT_EQ(require_key(props, "str_min"),
            parse_generic(R"({"type":"string","minLength":2})"));
  EXPECT_EQ(require_key(props, "str_max"),
            parse_generic(R"({"type":"string","maxLength":8})"));
  EXPECT_EQ(require_key(props, "str_eq"),
            parse_generic(R"({"type":"string","minLength":4,"maxLength":4})"));
  EXPECT_EQ(
      require_key(props, "str_range"),
      parse_generic(
          R"({"allOf":[{"type":"string","minLength":1},{"type":"string","maxLength":5}]})"));
  EXPECT_EQ(
      require_key(props, "vec_sizes"),
      parse_generic(
          R"({"anyOf":[{"type":"array","items":{"type":"integer"},"minItems":2,"maxItems":2},{"type":"array","items":{"type":"integer"},"minItems":4,"maxItems":4}]})"));
  // Bytestring + Size must keep base64 contentEncoding and omit minLength.
  EXPECT_EQ(require_key(props, "bytes_sized"),
            parse_generic(R"({"type":"string","contentEncoding":"base64"})"));

  // Pretty-printed schema must be multi-line and semantically identical to compact.
  const auto pretty = rfl::json::to_schema<ValidatorShowcase>(
      rfl::json::pretty, "Validator schema contract");
  EXPECT_NE(pretty.find('\n'), std::string::npos);
  EXPECT_NE(pretty.find("    \"$schema\""), std::string::npos);
  EXPECT_EQ(parse_generic(pretty), parse_generic(compact));

  const auto pretty_two = rfl::json::to_schema<ValidatorShowcase>(
      rfl::json::pretty_two_spaces, "Validator schema contract");
  EXPECT_NE(pretty_two.find("\n  \"$schema\""), std::string::npos);
  EXPECT_EQ(parse_generic(pretty_two), parse_generic(compact));
}

}  // namespace test_schema_emitter_contracts
