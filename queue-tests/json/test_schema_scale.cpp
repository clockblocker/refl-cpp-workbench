#include <gtest/gtest.h>

#include <yyjson.h>

#include <optional>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <rfl/parsing/schemaful/tuple_to_object.hpp>
#include <string>
#include <tuple>
#include <type_traits>
#include <utility>
#include <variant>
#include <vector>

namespace test_schema_scale {

static_assert(std::is_nothrow_move_constructible_v<rfl::parsing::schema::Type>);
static_assert(std::is_nothrow_move_assignable_v<rfl::parsing::schema::Type>);
static_assert(std::is_copy_constructible_v<rfl::parsing::schema::Type>);
static_assert(std::is_copy_assignable_v<rfl::parsing::schema::Type>);
static_assert(std::is_nothrow_constructible_v<
              rfl::parsing::schema::Type,
              rfl::parsing::schema::Type::VariantType&&>);

struct WideStruct64 {
  int f00;
  std::string f01;
  double f02;
  bool f03;
  std::optional<int> f04;
  rfl::DefaultVal<int> f05 = 5;
  rfl::Description<"desc_06", std::string> f06;
  rfl::Deprecated<"old_07", "desc_07", int> f07;
  int f08;
  std::string f09;
  double f10;
  bool f11;
  std::optional<std::string> f12;
  rfl::DefaultVal<int> f13 = 13;
  int f14;
  int f15;
  int f16;
  int f17;
  int f18;
  int f19;
  int f20;
  int f21;
  int f22;
  int f23;
  int f24;
  int f25;
  int f26;
  int f27;
  int f28;
  int f29;
  int f30;
  int f31;
  int f32;
  int f33;
  int f34;
  int f35;
  int f36;
  int f37;
  int f38;
  int f39;
  int f40;
  int f41;
  int f42;
  int f43;
  int f44;
  int f45;
  int f46;
  int f47;
  int f48;
  int f49;
  int f50;
  int f51;
  int f52;
  int f53;
  int f54;
  int f55;
  int f56;
  int f57;
  int f58;
  int f59;
  int f60;
  int f61;
  int f62;
  int f63;
  rfl::Skip<int> skipped = 0;
};

template <int Depth>
struct DepthNode {
  int level;
  rfl::Description<"next level", std::optional<DepthNode<Depth - 1>>> next;
};

template <>
struct DepthNode<0> {
  int leaf;
};

struct Alpha {
  int a;
};

struct Beta {
  std::string b;
};

struct Gamma {
  double c;
};

struct Composite {
  DepthNode<10> nested;
  rfl::TaggedUnion<"kind", Alpha, Beta, Gamma> tagged;
  std::variant<int, std::string, Alpha> var;
  std::tuple<int, std::string, double, bool, Alpha, Beta> tup;
};

std::string field_name_2d(const int _i) {
  return std::string{'f', static_cast<char>('0' + (_i / 10)),
                     static_cast<char>('0' + (_i % 10))};
}

TEST(json, test_object_reserve) {
  rfl::Object<int> obj;
  obj.reserve(64);
  EXPECT_TRUE(obj.empty());
  EXPECT_EQ(obj.size(), 0u);

  obj.insert(std::string("f00"), 0);
  const int* first_addr = &obj.begin()->second;
  for (int i = 1; i < 64; ++i) {
    obj.insert(std::make_pair(field_name_2d(i), i));
  }

  EXPECT_EQ(obj.size(), 64u);
  EXPECT_EQ(&obj.begin()->second, first_addr);

  // Reserving a smaller capacity must preserve all existing entries and order.
  obj.reserve(8);
  EXPECT_EQ(obj.size(), 64u);
  int expected = 0;
  for (const auto& [k, v] : obj) {
    EXPECT_EQ(k, field_name_2d(expected));
    EXPECT_EQ(v, expected);
    ++expected;
  }

  const auto first = obj.get("f00");
  ASSERT_TRUE(first.has_value()) << first.error().what();
  EXPECT_EQ(*first, 0);

  const auto last = obj.get("f63");
  ASSERT_TRUE(last.has_value()) << last.error().what();
  EXPECT_EQ(*last, 63);
}

TEST(json, test_schema_type_move_and_copy) {
  using SchemaType = rfl::parsing::schema::Type;
  SchemaType::Object obj;
  obj.types_.reserve(4);
  obj.types_.insert(std::string("a"), SchemaType{SchemaType::Int32{}});
  obj.types_.insert(std::string("b"), SchemaType{SchemaType::String{}});
  obj.types_.insert(std::string("c"), SchemaType{SchemaType::Boolean{}});
  const auto* const orig_first = &(*obj.types_.begin());

  SchemaType t1{std::move(obj)};
  SchemaType t2{std::move(t1)};
  SchemaType t3;
  t3 = std::move(t2);
  SchemaType t4 = t3;

  const auto* obj3 = rfl::get_if<SchemaType::Object>(&t3.variant_);
  const auto* obj4 = rfl::get_if<SchemaType::Object>(&t4.variant_);
  ASSERT_NE(obj3, nullptr);
  ASSERT_NE(obj4, nullptr);
  ASSERT_EQ(obj3->types_.size(), 3u);
  ASSERT_EQ(obj4->types_.size(), 3u);
  // Verify heap buffer transferred rather than copied across moves.
  EXPECT_EQ(&(*obj3->types_.begin()), orig_first);
  EXPECT_NE(&(*obj4->types_.begin()), orig_first);
  EXPECT_EQ(obj3->types_.begin()->first, "a");
  EXPECT_EQ((obj4->types_.begin() + 2)->first, "c");

  // Nested Type move-assignment: moving child owned inside root must not UAF.
  SchemaType::Object child_obj;
  child_obj.types_.insert(std::string("leaf"), SchemaType{SchemaType::String{}});
  SchemaType::Object root_obj;
  root_obj.types_.insert(std::string("child"), SchemaType{std::move(child_obj)});
  SchemaType root{std::move(root_obj)};
  auto& child_ref = rfl::get<SchemaType::Object>(root.variant_).types_.at("child");
  root = std::move(child_ref);
  const auto* moved_child = rfl::get_if<SchemaType::Object>(&root.variant_);
  ASSERT_NE(moved_child, nullptr);
  ASSERT_EQ(moved_child->types_.size(), 1u);
  EXPECT_EQ(moved_child->types_.begin()->first, "leaf");
}

TEST(json, test_duplicate_named_tuple_schema_preserves_replacement) {
  using DupTuple =
      rfl::NamedTuple<rfl::Field<"k", int>, rfl::Field<"k", bool>>;
  std::map<std::string, rfl::parsing::schema::Type> defs;
  const auto schema = rfl::parsing::Parser<
      rfl::json::Reader, rfl::json::Writer, DupTuple,
      rfl::Processors<>>::to_schema(&defs);
  const auto* obj =
      rfl::get_if<rfl::parsing::schema::Type::Object>(&schema.variant_);
  ASSERT_NE(obj, nullptr);
  ASSERT_EQ(obj->types_.size(), 1u);
  EXPECT_EQ(obj->types_.begin()->first, "k");
  EXPECT_TRUE(rfl::holds_alternative<rfl::parsing::schema::Type::Boolean>(
      obj->types_.begin()->second.variant_));

  // Directly constructed schema::Definition with duplicate keys must preserve
  // last-wins at first-seen property position (no duplicate JSON keys) and keep
  // required[] iteration parity for both _no_required values.
  using T = rfl::parsing::schema::Type;
  auto inspect_schema = [](const std::string& json_str,
                           std::vector<std::string>& prop_keys,
                           std::vector<std::string>& prop_types,
                           std::vector<std::string>& req_keys) {
    prop_keys.clear();
    prop_types.clear();
    req_keys.clear();
    yyjson_doc* doc = yyjson_read(json_str.data(), json_str.size(), 0);
    ASSERT_NE(doc, nullptr) << json_str;
    yyjson_val* root = yyjson_doc_get_root(doc);
    yyjson_val* props = yyjson_obj_get(root, "properties");
    ASSERT_NE(props, nullptr) << json_str;
    yyjson_obj_iter it;
    yyjson_obj_iter_init(props, &it);
    yyjson_val* k = nullptr;
    while ((k = yyjson_obj_iter_next(&it)) != nullptr) {
      yyjson_val* v = yyjson_obj_iter_get_val(k);
      prop_keys.emplace_back(yyjson_get_str(k), yyjson_get_len(k));
      yyjson_val* tv = yyjson_obj_get(v, "type");
      if (tv && yyjson_is_str(tv)) {
        prop_types.emplace_back(yyjson_get_str(tv), yyjson_get_len(tv));
      } else if (yyjson_obj_get(v, "anyOf") != nullptr) {
        prop_types.emplace_back("anyOf");
      } else {
        prop_types.emplace_back("other");
      }
    }
    yyjson_val* req = yyjson_obj_get(root, "required");
    if (req && yyjson_is_arr(req)) {
      yyjson_arr_iter ait;
      yyjson_arr_iter_init(req, &ait);
      yyjson_val* rv = nullptr;
      while ((rv = yyjson_arr_iter_next(&ait)) != nullptr) {
        req_keys.emplace_back(yyjson_get_str(rv), yyjson_get_len(rv));
      }
    }
    yyjson_doc_free(doc);
  };

  std::vector<std::string> pkeys, ptypes, rkeys;

  // Case 1 & 2: [k: Int32, a: String, k: Boolean] with _no_required true/false.
  {
    T::Object raw_obj;
    raw_obj.types_.insert(std::string("k"), T{T::Int32{}});
    raw_obj.types_.insert(std::string("a"), T{T::String{}});
    raw_obj.types_.insert(std::string("k"), T{T::Boolean{}});
    rfl::parsing::schema::Definition raw_def{
        .root_ = T{std::move(raw_obj)}, .definitions_ = {}};

    const auto json_no_req =
        rfl::json::to_schema_internal_schema(raw_def, 0, true);
    inspect_schema(json_no_req, pkeys, ptypes, rkeys);
    EXPECT_EQ(pkeys, (std::vector<std::string>{"k", "a"}));
    EXPECT_EQ(ptypes, (std::vector<std::string>{"boolean", "string"}));
    EXPECT_TRUE(rkeys.empty());

    const auto json_req =
        rfl::json::to_schema_internal_schema(raw_def, 0, false);
    inspect_schema(json_req, pkeys, ptypes, rkeys);
    EXPECT_EQ(pkeys, (std::vector<std::string>{"k", "a"}));
    EXPECT_EQ(ptypes, (std::vector<std::string>{"boolean", "string"}));
    EXPECT_EQ(rkeys, (std::vector<std::string>{"k", "a", "k"}));
  }

  // Case 3: required -> optional ([k: Int32, a: String, k: Optional<Boolean>]).
  {
    T::Object raw_obj;
    raw_obj.types_.insert(std::string("k"), T{T::Int32{}});
    raw_obj.types_.insert(std::string("a"), T{T::String{}});
    raw_obj.types_.insert(
        std::string("k"),
        T{T::Optional{rfl::Ref<T>::make(T{T::Boolean{}})}});
    rfl::parsing::schema::Definition raw_def{
        .root_ = T{std::move(raw_obj)}, .definitions_ = {}};
    const auto json_req =
        rfl::json::to_schema_internal_schema(raw_def, 0, false);
    inspect_schema(json_req, pkeys, ptypes, rkeys);
    EXPECT_EQ(pkeys, (std::vector<std::string>{"k", "a"}));
    EXPECT_EQ(ptypes, (std::vector<std::string>{"anyOf", "string"}));
    EXPECT_EQ(rkeys, (std::vector<std::string>{"k", "a"}));
  }

  // Case 4: optional -> required ([k: Optional<Int32>, a: String, k: Boolean]).
  {
    T::Object raw_obj;
    raw_obj.types_.insert(
        std::string("k"),
        T{T::Optional{rfl::Ref<T>::make(T{T::Int32{}})}});
    raw_obj.types_.insert(std::string("a"), T{T::String{}});
    raw_obj.types_.insert(std::string("k"), T{T::Boolean{}});
    rfl::parsing::schema::Definition raw_def{
        .root_ = T{std::move(raw_obj)}, .definitions_ = {}};
    const auto json_req =
        rfl::json::to_schema_internal_schema(raw_def, 0, false);
    inspect_schema(json_req, pkeys, ptypes, rkeys);
    EXPECT_EQ(pkeys, (std::vector<std::string>{"k", "a"}));
    EXPECT_EQ(ptypes, (std::vector<std::string>{"boolean", "string"}));
    EXPECT_EQ(rkeys, (std::vector<std::string>{"a", "k"}));
  }

  // Tuple with 1001 entries preserves modulo-1000 replacement semantics.
  T::Tuple big_tup;
  big_tup.types_.reserve(1001);
  for (size_t i = 0; i < 1000; ++i) {
    big_tup.types_.emplace_back(T::Int32{});
  }
  big_tup.types_.emplace_back(T::Boolean{});
  const auto big_obj = rfl::parsing::schemaful::tuple_to_object(big_tup);
  ASSERT_EQ(big_obj.types_.size(), 1000u);
  EXPECT_TRUE(rfl::holds_alternative<T::Boolean>(big_obj.types_.at("f000").variant_));
}

TEST(json, test_tuple_to_object_scale) {
  using SchemaType = rfl::parsing::schema::Type;
  SchemaType::Tuple tup;
  tup.types_.reserve(64);
  for (size_t i = 0; i < 64; ++i) {
    if (i % 2 == 0) {
      tup.types_.emplace_back(SchemaType::Int32{});
    } else {
      tup.types_.emplace_back(SchemaType::String{});
    }
  }

  const auto obj = rfl::parsing::schemaful::tuple_to_object(tup);
  ASSERT_EQ(obj.types_.size(), 64u);
  size_t idx = 0;
  for (const auto& [k, v] : obj.types_) {
    const std::string expected_key = {
        'f', static_cast<char>('0' + ((idx / 100) % 10)),
        static_cast<char>('0' + ((idx / 10) % 10)),
        static_cast<char>('0' + (idx % 10))};
    EXPECT_EQ(k, expected_key);
    if (idx % 2 == 0) {
      EXPECT_TRUE(rfl::holds_alternative<SchemaType::Int32>(v.variant_));
    } else {
      EXPECT_TRUE(rfl::holds_alternative<SchemaType::String>(v.variant_));
    }
    ++idx;
  }
}

TEST(json, test_wide_struct_json_schema) {
  const auto schema_str = rfl::json::to_schema<WideStruct64>();
  const auto parsed_res = rfl::json::read<rfl::Generic>(schema_str);
  ASSERT_TRUE(parsed_res.has_value()) << parsed_res.error().what();

  const auto root_obj = parsed_res->to_object();
  ASSERT_TRUE(root_obj.has_value()) << root_obj.error().what();

  const auto defs_val = root_obj->get("$defs");
  ASSERT_TRUE(defs_val.has_value()) << defs_val.error().what();
  const auto defs_obj = defs_val->to_object();
  ASSERT_TRUE(defs_obj.has_value()) << defs_obj.error().what();

  const auto wide_val = defs_obj->get("test_schema_scale__WideStruct64");
  ASSERT_TRUE(wide_val.has_value()) << wide_val.error().what();
  const auto wide_obj = wide_val->to_object();
  ASSERT_TRUE(wide_obj.has_value()) << wide_obj.error().what();

  const auto props_val = wide_obj->get("properties");
  ASSERT_TRUE(props_val.has_value()) << props_val.error().what();
  const auto props_obj = props_val->to_object();
  ASSERT_TRUE(props_obj.has_value()) << props_obj.error().what();

  // Exact 64 fields in declaration order; rfl::Skip field must be absent.
  ASSERT_EQ(props_obj->size(), 64u);
  int idx = 0;
  for (const auto& entry : *props_obj) {
    EXPECT_EQ(entry.first, field_name_2d(idx));
    ++idx;
  }

  // Verify annotations on DefaultVal, Description, and Deprecated fields.
  const auto f05_obj = props_obj->at("f05").to_object();
  ASSERT_TRUE(f05_obj.has_value()) << f05_obj.error().what();
  const auto f05_default = f05_obj->get("default");
  ASSERT_TRUE(f05_default.has_value()) << f05_default.error().what();
  const auto f05_default_int = f05_default->to_int();
  ASSERT_TRUE(f05_default_int.has_value()) << f05_default_int.error().what();
  EXPECT_EQ(*f05_default_int, 5);

  const auto f06_obj = props_obj->at("f06").to_object();
  ASSERT_TRUE(f06_obj.has_value()) << f06_obj.error().what();
  const auto f06_desc = f06_obj->get("description");
  ASSERT_TRUE(f06_desc.has_value()) << f06_desc.error().what();
  const auto f06_desc_str = f06_desc->to_string();
  ASSERT_TRUE(f06_desc_str.has_value()) << f06_desc_str.error().what();
  EXPECT_EQ(*f06_desc_str, "desc_06");

  const auto f07_obj = props_obj->at("f07").to_object();
  ASSERT_TRUE(f07_obj.has_value()) << f07_obj.error().what();
  const auto f07_dep = f07_obj->get("deprecated");
  ASSERT_TRUE(f07_dep.has_value()) << f07_dep.error().what();
  const auto f07_dep_bool = f07_dep->to_bool();
  ASSERT_TRUE(f07_dep_bool.has_value()) << f07_dep_bool.error().what();
  EXPECT_TRUE(*f07_dep_bool);

  // 4 non-required fields: f04, f05, f12, f13 -> 60 required fields in order.
  const auto req_val = wide_obj->get("required");
  ASSERT_TRUE(req_val.has_value()) << req_val.error().what();
  const auto req_arr = req_val->to_array();
  ASSERT_TRUE(req_arr.has_value()) << req_arr.error().what();
  ASSERT_EQ(req_arr->size(), 60u);
  size_t req_idx = 0;
  for (int i = 0; i < 64; ++i) {
    if (i == 4 || i == 5 || i == 12 || i == 13) {
      continue;
    }
    const auto name_res = (*req_arr)[req_idx].to_string();
    ASSERT_TRUE(name_res.has_value()) << name_res.error().what();
    EXPECT_EQ(*name_res, field_name_2d(i));
    ++req_idx;
  }

  // DefaultIfMissing must emit empty required array while keeping all 64 props.
  const auto no_req_str =
      rfl::json::to_schema<WideStruct64, rfl::DefaultIfMissing>();
  const auto no_req_parsed = rfl::json::read<rfl::Generic>(no_req_str);
  ASSERT_TRUE(no_req_parsed.has_value()) << no_req_parsed.error().what();
  const auto no_req_root = no_req_parsed->to_object();
  ASSERT_TRUE(no_req_root.has_value()) << no_req_root.error().what();
  const auto no_req_defs = no_req_root->at("$defs").to_object();
  ASSERT_TRUE(no_req_defs.has_value()) << no_req_defs.error().what();
  const auto no_req_wide =
      no_req_defs->at("test_schema_scale__WideStruct64").to_object();
  ASSERT_TRUE(no_req_wide.has_value()) << no_req_wide.error().what();
  const auto empty_req = no_req_wide->at("required").to_array();
  ASSERT_TRUE(empty_req.has_value()) << empty_req.error().what();
  EXPECT_TRUE(empty_req->empty());

  // NoFieldNames must emit a 64-element prefixItems tuple schema.
  const auto tuple_str =
      rfl::json::to_schema<WideStruct64, rfl::NoFieldNames>();
  const auto tuple_parsed = rfl::json::read<rfl::Generic>(tuple_str);
  ASSERT_TRUE(tuple_parsed.has_value()) << tuple_parsed.error().what();
  const auto tuple_root = tuple_parsed->to_object();
  ASSERT_TRUE(tuple_root.has_value()) << tuple_root.error().what();
  const auto tuple_defs = tuple_root->at("$defs").to_object();
  ASSERT_TRUE(tuple_defs.has_value()) << tuple_defs.error().what();
  const auto tuple_wide =
      tuple_defs->at("test_schema_scale__WideStruct64").to_object();
  ASSERT_TRUE(tuple_wide.has_value()) << tuple_wide.error().what();
  const auto prefix_items = tuple_wide->at("prefixItems").to_array();
  ASSERT_TRUE(prefix_items.has_value()) << prefix_items.error().what();
  EXPECT_EQ(prefix_items->size(), 64u);
}

TEST(json, test_nested_variant_tagged_union_tuple_schema) {
  const auto schema_str = rfl::json::to_schema<Composite>();
  const auto parsed_res = rfl::json::read<rfl::Generic>(schema_str);
  ASSERT_TRUE(parsed_res.has_value()) << parsed_res.error().what();

  const auto root_obj = parsed_res->to_object();
  ASSERT_TRUE(root_obj.has_value()) << root_obj.error().what();

  const auto defs_val = root_obj->get("$defs");
  ASSERT_TRUE(defs_val.has_value()) << defs_val.error().what();
  const auto defs_obj = defs_val->to_object();
  ASSERT_TRUE(defs_obj.has_value()) << defs_obj.error().what();

  // 11 DepthNode<0..10> + Alpha, Beta + 3 tagged + Composite = 17 defs.
  EXPECT_EQ(defs_obj->size(), 17u);

  const auto comp_val = defs_obj->get("test_schema_scale__Composite");
  ASSERT_TRUE(comp_val.has_value()) << comp_val.error().what();
  const auto comp_obj = comp_val->to_object();
  ASSERT_TRUE(comp_obj.has_value()) << comp_obj.error().what();

  const auto props_obj = comp_obj->at("properties").to_object();
  ASSERT_TRUE(props_obj.has_value()) << props_obj.error().what();
  ASSERT_EQ(props_obj->size(), 4u);

  // TaggedUnion -> oneOf with 3 alternatives.
  const auto tagged_obj = props_obj->at("tagged").to_object();
  ASSERT_TRUE(tagged_obj.has_value()) << tagged_obj.error().what();
  const auto tagged_one_of =
      tagged_obj->get("oneOf").or_else(
          [&](const auto&) { return tagged_obj->get("anyOf"); });
  ASSERT_TRUE(tagged_one_of.has_value()) << tagged_one_of.error().what();
  const auto tagged_arr = tagged_one_of->to_array();
  ASSERT_TRUE(tagged_arr.has_value()) << tagged_arr.error().what();
  EXPECT_EQ(tagged_arr->size(), 3u);

  // std::variant -> anyOf with 3 alternatives.
  const auto var_obj = props_obj->at("var").to_object();
  ASSERT_TRUE(var_obj.has_value()) << var_obj.error().what();
  const auto var_any_of = var_obj->get("anyOf");
  ASSERT_TRUE(var_any_of.has_value()) << var_any_of.error().what();
  const auto var_arr = var_any_of->to_array();
  ASSERT_TRUE(var_arr.has_value()) << var_arr.error().what();
  EXPECT_EQ(var_arr->size(), 3u);

  // std::tuple -> prefixItems with 6 items and items == false.
  const auto tup_obj = props_obj->at("tup").to_object();
  ASSERT_TRUE(tup_obj.has_value()) << tup_obj.error().what();
  const auto tup_items = tup_obj->get("prefixItems");
  ASSERT_TRUE(tup_items.has_value()) << tup_items.error().what();
  const auto tup_arr = tup_items->to_array();
  ASSERT_TRUE(tup_arr.has_value()) << tup_arr.error().what();
  EXPECT_EQ(tup_arr->size(), 6u);

  const auto tup_extra = tup_obj->get("items");
  ASSERT_TRUE(tup_extra.has_value()) << tup_extra.error().what();
  const auto tup_extra_bool = tup_extra->to_bool();
  ASSERT_TRUE(tup_extra_bool.has_value()) << tup_extra_bool.error().what();
  EXPECT_FALSE(*tup_extra_bool);
}

}  // namespace test_schema_scale
