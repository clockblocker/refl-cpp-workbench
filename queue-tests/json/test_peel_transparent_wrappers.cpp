#include <gtest/gtest.h>

#include <optional>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <string>
#include <type_traits>
#include <vector>

namespace test_peel_transparent_wrappers {

struct WrappedBasic {
  rfl::Description<"User identifier", int> id;
  rfl::Description<"Display name", std::string> name;
  rfl::Deprecated<"Use nickname", "Legacy alias", std::optional<std::string>>
      legacy_alias;
  rfl::Rename<"wire_count", rfl::Description<"Item count", int>> count;
  rfl::Short<"v", rfl::Description<"Verbose flag", bool>> verbose;
  rfl::Description<
      "Outer description",
      rfl::Deprecated<"Use new_rate", "Inner deprecated description",
                      rfl::Rename<"wire_rate", rfl::Short<"r", double>>>>
      rate;
};

TEST(json, test_peel_wrappers_roundtrip_and_schema_nesting) {
  const WrappedBasic orig{
      .id = 42,
      .name = "alice",
      .legacy_alias = std::string("ali"),
      .count = 7,
      .verbose = true,
      .rate = 1.5,
  };

  const auto json_str = rfl::json::write(orig);
  const auto parsed = rfl::json::read<WrappedBasic>(json_str);
  ASSERT_TRUE(parsed.has_value()) << parsed.error().what();
  EXPECT_EQ(parsed->id.get(), 42);
  EXPECT_EQ(parsed->name.get(), "alice");
  ASSERT_TRUE(parsed->legacy_alias.get().has_value());
  EXPECT_EQ(*parsed->legacy_alias.get(), "ali");
  EXPECT_EQ(parsed->count.get().get(), 7);
  EXPECT_EQ(parsed->verbose.get().get(), true);
  EXPECT_DOUBLE_EQ(parsed->rate.get().get().get().get(), 1.5);

  // Omitted optional deprecated field should stay nullopt and be omitted on write.
  const WrappedBasic without_opt{
      .id = 1,
      .name = "bob",
      .legacy_alias = std::nullopt,
      .count = 2,
      .verbose = false,
      .rate = 0.25,
  };
  const auto json_no_opt = rfl::json::write(without_opt);
  EXPECT_EQ(json_no_opt.find("legacy_alias"), std::string::npos);
  const auto parsed_no_opt = rfl::json::read<WrappedBasic>(json_no_opt);
  ASSERT_TRUE(parsed_no_opt.has_value()) << parsed_no_opt.error().what();
  EXPECT_FALSE(parsed_no_opt->legacy_alias.get().has_value());

  // Schema must preserve Description and Deprecated metadata + nesting order.
  const auto schema = rfl::json::to_schema<WrappedBasic>();
  EXPECT_NE(schema.find("User identifier"), std::string::npos);
  EXPECT_NE(schema.find("Display name"), std::string::npos);
  EXPECT_NE(schema.find("Legacy alias"), std::string::npos);
  EXPECT_NE(schema.find("Item count"), std::string::npos);
  EXPECT_NE(schema.find("Verbose flag"), std::string::npos);
  EXPECT_NE(schema.find("Outer description"), std::string::npos);
  EXPECT_NE(schema.find("wire_count"), std::string::npos);
  EXPECT_NE(schema.find(R"("rate")"), std::string::npos);

  // Verify exact schema::Type AST nesting for Description<Deprecated<...>>.
  const auto internal_schema =
      rfl::parsing::schema::make<rfl::json::Reader, rfl::json::Writer,
                                 WrappedBasic, rfl::Processors<>>();
  const auto& root_ref = rfl::get<rfl::parsing::schema::Type::Reference>(
      internal_schema.root_.variant_);
  const auto& root_obj = rfl::get<rfl::parsing::schema::Type::Object>(
      internal_schema.definitions_.at(root_ref.name_).variant_);
  const auto rate_type = root_obj.types_.get("rate");
  ASSERT_TRUE(rate_type.has_value());
  const auto* outer_desc =
      rfl::get_if<rfl::parsing::schema::Type::Description>(
          &rate_type->variant_);
  ASSERT_NE(outer_desc, nullptr);
  EXPECT_EQ(outer_desc->description_, "Outer description");
  const auto* inner_dep =
      rfl::get_if<rfl::parsing::schema::Type::Deprecated>(
          &outer_desc->type_->variant_);
  ASSERT_NE(inner_dep, nullptr);
  EXPECT_EQ(inner_dep->deprecation_message_, "Use new_rate");
  EXPECT_EQ(inner_dep->description_, "Inner deprecated description");
  EXPECT_NE(rfl::get_if<rfl::parsing::schema::Type::Double>(
                &inner_dep->type_->variant_),
            nullptr);
}

struct WrappedWithDefaultsAndConst {
  rfl::Description<"Mutable count", int> count = 10;
  const rfl::Description<"Const label", std::string> label =
      std::string("default_label");
  rfl::Deprecated<"Old", "Desc", std::vector<int>> items =
      std::vector<int>{1, 2, 3};
  rfl::Rename<"renamed_flag", bool> flag = true;
  rfl::Description<"Validated age",
                   rfl::Validator<int, rfl::Minimum<0>, rfl::Maximum<150>>>
      age = 25;
  rfl::DefaultVal<int> def_val = 99;
  rfl::Description<"Described default", rfl::DefaultVal<int>> desc_def_val =
      rfl::DefaultVal<int>(77);
  rfl::Rename<"renamed_def", rfl::DefaultVal<int>> ren_def_val =
      rfl::DefaultVal<int>(55);
  rfl::Description<"Skipped field", rfl::Skip<int>> skipped =
      rfl::Skip<int>(123);
};

TEST(json, test_peel_wrappers_default_if_missing_const_validator_and_guards) {
  // DefaultIfMissing exercises ViewReaderWithDefault (both mutable and const
  // wrapped members, plus Validator/DefaultVal/Skip boundaries).
  const auto partial = rfl::json::read<WrappedWithDefaultsAndConst,
                                       rfl::DefaultIfMissing>(
      R"({"count":42,"label":"override","renamed_flag":false,"age":30})");
  ASSERT_TRUE(partial.has_value()) << partial.error().what();
  EXPECT_EQ(partial->count.get(), 42);
  EXPECT_EQ(partial->label.get(), "override");
  EXPECT_EQ(partial->items.get(), (std::vector<int>{1, 2, 3}));
  EXPECT_EQ(partial->flag.get(), false);
  EXPECT_EQ(partial->age.get().value(), 30);
  EXPECT_EQ(partial->def_val.get(), 99);
  EXPECT_EQ(partial->desc_def_val.get().get(), 77);
  EXPECT_EQ(partial->ren_def_val.get().get(), 55);
  EXPECT_EQ(partial->skipped.get().get(), 123);

  // Validator inside Description must still reject out-of-range values with
  // the proper field name in the error.
  const auto invalid_age = rfl::json::read<WrappedWithDefaultsAndConst,
                                           rfl::DefaultIfMissing>(
      R"({"age":200})");
  ASSERT_FALSE(invalid_age.has_value());
  EXPECT_NE(invalid_age.error().what().find("age"), std::string::npos);

  // Write + schema must emit defaults and omit Skip fields.
  const auto written = rfl::json::write(*partial);
  EXPECT_EQ(written.find("skipped"), std::string::npos);
  EXPECT_NE(written.find(R"("renamed_flag":false)"), std::string::npos);
  const auto schema = rfl::json::to_schema<WrappedWithDefaultsAndConst>();
  EXPECT_NE(schema.find(R"("default":99)"), std::string::npos);
  EXPECT_NE(schema.find(R"("default":55)"), std::string::npos);
  EXPECT_NE(schema.find("Validated age"), std::string::npos);
  EXPECT_NE(schema.find(R"("minimum":0)"), std::string::npos);
}

TEST(json, test_peel_wrappers_no_field_names_and_named_tuple_value_slots) {
  // NoFieldNames exercises ViewReaderWithStrippedFieldNames &
  // ViewReaderWithDefaultAndStrippedFieldNames.
  const WrappedBasic orig{
      .id = 9,
      .name = "zoe",
      .legacy_alias = std::nullopt,
      .count = 3,
      .verbose = true,
      .rate = 2.5,
  };
  const auto arr_json = rfl::json::write<rfl::NoFieldNames>(orig);
  const auto arr_parsed =
      rfl::json::read<WrappedBasic, rfl::NoFieldNames>(arr_json);
  ASSERT_TRUE(arr_parsed.has_value()) << arr_parsed.error().what();
  EXPECT_EQ(arr_parsed->id.get(), 9);
  EXPECT_EQ(arr_parsed->name.get(), "zoe");
  EXPECT_EQ(arr_parsed->count.get().get(), 3);
  EXPECT_DOUBLE_EQ(arr_parsed->rate.get().get().get().get(), 2.5);

  // Direct rfl::NamedTuple holds wrapped fields by value (non-pointer slots).
  using NT = rfl::NamedTuple<
      rfl::Field<"a", rfl::Description<"Field A", int>>,
      rfl::Field<"b", rfl::Deprecated<"m", "Field B", std::string>>,
      rfl::Field<"c", rfl::Short<"c", int>>>;
  const NT nt{rfl::make_field<"a">(rfl::Description<"Field A", int>(11)),
              rfl::make_field<"b">(
                  rfl::Deprecated<"m", "Field B", std::string>("hi")),
              rfl::make_field<"c">(rfl::Short<"c", int>(22))};
  const auto nt_json = rfl::json::write(nt);
  const auto nt_parsed = rfl::json::read<NT>(nt_json);
  ASSERT_TRUE(nt_parsed.has_value()) << nt_parsed.error().what();
  EXPECT_EQ(rfl::get<"a">(*nt_parsed).get(), 11);
  EXPECT_EQ(rfl::get<"b">(*nt_parsed).get(), "hi");
  EXPECT_EQ(rfl::get<"c">(*nt_parsed).get(), 22);
}

using DescIntForCustomCtor = rfl::Description<"d", int>;

struct CustomCtorReader {
  template <class T>
  static constexpr bool has_custom_constructor =
      std::is_same_v<std::remove_cvref_t<T>, DescIntForCustomCtor>;
};

TEST(json, test_peel_wrappers_error_reporting_and_type_traits) {
  // Invalid field type must still report the exact field name.
  const auto bad = rfl::json::read<WrappedBasic>(
      R"({"id":"not_an_int","name":"x","wire_count":1,"verbose":true,"wire_rate":1.0})");
  ASSERT_FALSE(bad.has_value());
  EXPECT_NE(bad.error().what().find("id"), std::string::npos);

  // Verify trait boundaries statically.
  using DescInt = DescIntForCustomCtor;
  using DescDefInt = rfl::Description<"d", rfl::DefaultVal<int>>;
  using DescSkipInt = rfl::Description<"d", rfl::Skip<int>>;
  using DescPtrInt = rfl::Description<"d", int*>;
  using RenDefInt = rfl::Rename<"r", rfl::DefaultVal<int>>;

  static_assert(rfl::parsing::is_peeled_field_v<DescInt>);
  static_assert(std::is_same_v<rfl::parsing::peeled_type_t<DescInt>, int>);
  static_assert(!rfl::parsing::is_peeled_field_v<DescDefInt>);
  static_assert(!rfl::parsing::is_peeled_field_v<DescSkipInt>);
  static_assert(!rfl::parsing::is_peeled_field_v<DescPtrInt>);
  static_assert(!rfl::parsing::is_peeled_field_v<RenDefInt>);

  // Reader with has_custom_constructor<DescInt> == true must NOT peel DescInt.
  static_assert(!rfl::parsing::is_peeled_read_v<DescInt, CustomCtorReader>);
  static_assert(
      std::is_same_v<rfl::parsing::peeled_read_type_t<DescInt, CustomCtorReader>,
                     DescInt>);
  static_assert(
      rfl::parsing::is_peeled_read_v<rfl::Description<"other", int>,
                                     CustomCtorReader>);
}

struct SmallWrapped {
  rfl::Description<"Small A", int> a;
  rfl::Description<"Same", rfl::Description<"Same", std::optional<int>>> b;
};

struct ReflectedInner {
  int raw = 0;
};

struct WrappedWithReflectedInner {
  rfl::Description<"Reflected value", ReflectedInner> val;
};

}  // namespace test_peel_transparent_wrappers

namespace rfl {
template <>
struct Reflector<test_peel_transparent_wrappers::ReflectedInner> {
  struct ReflType {
    int encoded;
  };
  static test_peel_transparent_wrappers::ReflectedInner to(
      const ReflType& _v) noexcept {
    return {_v.encoded - 10};
  }
  static ReflType from(
      const test_peel_transparent_wrappers::ReflectedInner& _v) noexcept {
    return {_v.raw + 10};
  }
};
}  // namespace rfl

namespace test_peel_transparent_wrappers {

TEST(json, test_peel_wrappers_small_struct_no_optionals_and_reflector_inner) {
  // <= 4 fields exercises the small-struct inline dispatch path + NoOptionals.
  const SmallWrapped orig{.a = 3, .b = std::nullopt};
  const auto j = rfl::json::write<rfl::NoOptionals>(orig);
  EXPECT_NE(j.find(R"("b":null)"), std::string::npos);
  const auto parsed = rfl::json::read<SmallWrapped, rfl::NoOptionals>(j);
  ASSERT_TRUE(parsed.has_value()) << parsed.error().what();
  EXPECT_EQ(parsed->a.get(), 3);
  EXPECT_FALSE(parsed->b.get().get().has_value());

  // Error::details() path must still record exact field name on peeled failure.
  const auto bad = rfl::json::read<SmallWrapped>(R"({"a":"bad"})");
  ASSERT_FALSE(bad.has_value());
  ASSERT_FALSE(bad.error().details().empty());
  EXPECT_NE(bad.error().what().find("a"), std::string::npos);

  // Reflector on the inner type must still run after peeling Description.
  const WrappedWithReflectedInner w{.val = ReflectedInner{5}};
  const auto wj = rfl::json::write(w);
  EXPECT_EQ(wj, R"({"val":{"encoded":15}})");
  const auto wp = rfl::json::read<WrappedWithReflectedInner>(wj);
  ASSERT_TRUE(wp.has_value()) << wp.error().what();
  EXPECT_EQ(wp->val.get().raw, 5);
}

}  // namespace test_peel_transparent_wrappers
