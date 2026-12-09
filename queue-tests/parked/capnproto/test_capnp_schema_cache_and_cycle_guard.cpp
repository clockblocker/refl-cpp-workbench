#include <gtest/gtest.h>

#include <map>
#include <optional>
#include <rfl.hpp>
#include <rfl/capnproto.hpp>
#include <rfl/capnproto/to_schema.hpp>
#include <string>
#include <vector>

namespace test_capnp_pr7b {

struct Leaf {
  int id;
  std::string name;
};

struct Envelope {
  std::string title;
  Leaf leaf;
  std::vector<Leaf> items;
  std::map<std::string, int> counts;
  std::optional<std::string> tag;
};

TEST(capnp_pr7b, schema_holder_dedup_and_cached_root_struct) {
  const auto& h1 = rfl::capnproto::get_schema_holder<Envelope>();
  const auto& h2 = rfl::capnproto::schema_holder<Envelope>;
  EXPECT_EQ(&h1, &h2);
  ASSERT_TRUE(h1.schema_.has_value());

  const auto& name1 = rfl::internal::capnproto::cached_root_name<Envelope>();
  const auto& name2 = rfl::internal::capnproto::cached_root_name<Envelope>();
  EXPECT_EQ(&name1, &name2);
  EXPECT_EQ(rfl::capnproto::get_root_name<Envelope>(), name1);

  const Envelope orig{
      .title = "hello",
      .leaf = Leaf{1, "one"},
      .items = {Leaf{2, "two"}, Leaf{3, "three"}},
      .counts = {{"a", 10}, {"b", 20}},
      .tag = "v1",
  };

  // Implicit schema (packed + unpacked)
  const auto packed = rfl::capnproto::write(orig);
  const auto dec_packed = rfl::capnproto::read<Envelope>(packed);
  ASSERT_TRUE(dec_packed.has_value()) << dec_packed.error().what();
  EXPECT_EQ(dec_packed->title, orig.title);
  EXPECT_EQ(dec_packed->counts, orig.counts);

  const auto unpacked = rfl::capnproto::write_unpacked(orig);
  const auto dec_unpacked = rfl::capnproto::read_unpacked<Envelope>(unpacked);
  ASSERT_TRUE(dec_unpacked.has_value()) << dec_unpacked.error().what();
  EXPECT_EQ(dec_unpacked->leaf.name, "one");

  // Explicit schema from to_schema (uses cached StructSchema)
  const auto explicit_schema = rfl::capnproto::to_schema<Envelope>();
  const auto packed2 = rfl::capnproto::write(orig, explicit_schema);
  const auto dec2 = rfl::capnproto::read<Envelope>(packed2, explicit_schema);
  ASSERT_TRUE(dec2.has_value()) << dec2.error().what();
  EXPECT_EQ(dec2->items.size(), 2u);

  // Explicit schema from raw from_string (exercises getNested fallback path)
  const auto raw_schema =
      rfl::capnproto::Schema<Envelope>::from_string(explicit_schema.str());
  ASSERT_TRUE(raw_schema.has_value()) << raw_schema.error().what();
  const auto packed3 = rfl::capnproto::write(orig, *raw_schema);
  const auto dec3 = rfl::capnproto::read<Envelope>(packed3, *raw_schema);
  ASSERT_TRUE(dec3.has_value()) << dec3.error().what();
  EXPECT_EQ(dec3->tag, orig.tag);

  // Temporary _root_name passed to from_string_with_root must never dangle
  // (exercises owned cached_root_name_ under ASan stack-use-after-scope).
  {
    auto res = rfl::capnproto::Schema<Envelope>::from_string_with_root(
        explicit_schema.str(), rfl::capnproto::get_root_name<Envelope>());
    ASSERT_TRUE(res.has_value()) << res.error().what();
    const std::string lookup = rfl::capnproto::get_root_name<Envelope>();
    auto st = res->resolve_root_struct(lookup);
    EXPECT_EQ(st.getProto().getDisplayName().size() > 0, true);
    const auto packed4 = rfl::capnproto::write(orig, *res);
    const auto dec4 = rfl::capnproto::read<Envelope>(packed4, *res);
    ASSERT_TRUE(dec4.has_value()) << dec4.error().what();
    EXPECT_EQ(dec4->title, orig.title);
  }

  // Malformed schema in from_string catches kj::Exception cleanly.
  const auto bad =
      rfl::capnproto::Schema<Envelope>::from_string("not valid capnp @@@");
  EXPECT_FALSE(bad.has_value());
}

TEST(capnp_pr7b, to_schema_cycle_guard_and_dag_reuse) {
  using SType = rfl::parsing::schema::Type;
  rfl::parsing::schema::Definition def;

  // Cyclic non-named definition: AliasA -> TypedArray(Ref(AliasA))
  def.definitions_["AliasA"] = SType{SType::TypedArray{
      .type_ = rfl::Ref<SType>::make(SType{SType::Reference{"AliasA"}})}};

  // Mutual cycle: M1 -> Optional(Ref(M2)), M2 -> TypedArray(Ref(M1))
  def.definitions_["M1"] = SType{SType::Optional{
      .type_ = rfl::Ref<SType>::make(SType{SType::Reference{"M2"}})}};
  def.definitions_["M2"] = SType{SType::TypedArray{
      .type_ = rfl::Ref<SType>::make(SType{SType::Reference{"M1"}})}};

  // Non-cyclic DAG reuse of non-named alias: IntAlias -> Int32
  def.definitions_["IntAlias"] = SType{SType::Int32{}};

  SType::Object root_obj;
  root_obj.types_.insert(std::string("cyc"), SType{SType::Reference{"AliasA"}});
  root_obj.types_.insert(std::string("mut"), SType{SType::Reference{"M1"}});
  root_obj.types_.insert(std::string("x"), SType{SType::Reference{"IntAlias"}});
  root_obj.types_.insert(std::string("y"), SType{SType::Reference{"IntAlias"}});
  def.definitions_["Root"] = SType{std::move(root_obj)};
  def.root_ = SType{SType::Reference{"Root"}};

  const auto schema_text = rfl::capnproto::to_string_representation(def);
  EXPECT_NE(schema_text.find("struct Root"), std::string::npos);
  EXPECT_NE(schema_text.find("x @3 :Int32;"), std::string::npos) << schema_text;
  EXPECT_NE(schema_text.find("y @4 :Int32;"), std::string::npos) << schema_text;
  EXPECT_NE(schema_text.find("AliasA"), std::string::npos);
  EXPECT_NE(schema_text.find("M1"), std::string::npos);
}

}  // namespace test_capnp_pr7b
