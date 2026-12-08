#include <gtest/gtest.h>

#include <memory>
#include <optional>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <rfl/json/Raw.hpp>
#include <string>
#include <type_traits>
#include <vector>

namespace test_from_generic_ptr_reader {

// 1. Verify public rfl::generic::Reader API is 100% unchanged.
static_assert(
    std::is_same_v<rfl::generic::Reader::InputVarType, rfl::Generic>);
static_assert(
    std::is_same_v<rfl::generic::Reader::InputArrayType, rfl::Generic::Array>);
static_assert(std::is_same_v<rfl::generic::Reader::InputObjectType,
                             rfl::Generic::Object>);

struct DeepNode {
  int level = 0;
  std::string label;
  std::unique_ptr<DeepNode> next;
};

// 2. External non-reflectable type with ONLY a public generic::Reader Parser
// specialization (does not know about internal PtrReader at all!).
class ExternalGenericOnly {
 public:
  explicit ExternalGenericOnly(std::string _v) : secret_(std::move(_v)) {}
  const std::string& secret() const { return secret_; }

 private:
  std::string secret_;
};

// 3. Format-agnostic custom Parser<R, W, AgnosticCustom, ProcessorsType>.
class AgnosticCustom {
 public:
  explicit AgnosticCustom(int _v) : val_(_v) {}
  int val() const { return val_; }

 private:
  int val_;
};

}  // namespace test_from_generic_ptr_reader

namespace rfl::parsing {

template <class ProcessorsType>
  requires AreReaderAndWriter<generic::Reader, generic::Writer,
                              test_from_generic_ptr_reader::ExternalGenericOnly>
struct Parser<generic::Reader, generic::Writer,
              test_from_generic_ptr_reader::ExternalGenericOnly,
              ProcessorsType> {
  using InputVarType = typename generic::Reader::InputVarType;

  static Result<test_from_generic_ptr_reader::ExternalGenericOnly> read(
      const generic::Reader&, const InputVarType& _var) noexcept {
    return _var.to_string().transform([](std::string _s) {
      return test_from_generic_ptr_reader::ExternalGenericOnly("ext:" + _s);
    });
  }

  template <class P>
  static void write(
      const generic::Writer& _w,
      const test_from_generic_ptr_reader::ExternalGenericOnly& _v,
      const P& _parent) {
    Parent<generic::Writer>::add_value(_w, _v.secret(), _parent);
  }
};

template <class R, class W, class ProcessorsType>
  requires AreReaderAndWriter<R, W,
                              test_from_generic_ptr_reader::AgnosticCustom>
struct Parser<R, W, test_from_generic_ptr_reader::AgnosticCustom,
              ProcessorsType> {
  using InputVarType = typename R::InputVarType;

  static Result<test_from_generic_ptr_reader::AgnosticCustom> read(
      const R& _r, const InputVarType& _var) noexcept {
    return _r.template to_basic_type<int>(_var).transform([](const int _v) {
      return test_from_generic_ptr_reader::AgnosticCustom(_v * 10);
    });
  }

  template <class P>
  static void write(const W& _w,
                    const test_from_generic_ptr_reader::AgnosticCustom& _v,
                    const P& _parent) {
    Parent<W>::add_value(_w, _v.val(), _parent);
  }
};

}  // namespace rfl::parsing

namespace test_from_generic_ptr_reader {

struct ContainerWithCustoms {
  ExternalGenericOnly ext;
  std::optional<ExternalGenericOnly> opt_ext;
  std::vector<ExternalGenericOnly> vec_ext;
  rfl::Description<"desc", ExternalGenericOnly> desc_ext;
  AgnosticCustom agnostic;
  rfl::json::Raw raw;
};

DeepNode make_deep(const int depth) {
  DeepNode root{.level = depth, .label = "lvl_" + std::to_string(depth), .next = nullptr};
  if (depth > 0) {
    root.next = std::make_unique<DeepNode>(make_deep(depth - 1));
  }
  return root;
}

TEST(from_generic_pr7d, deep_roundtrip_struct_and_generic) {
  const auto orig = make_deep(80);
  const auto g = rfl::to_generic(orig);

  const auto decoded = rfl::from_generic<DeepNode>(g);
  ASSERT_TRUE(decoded.has_value()) << decoded.error().what();
  const DeepNode* cur = &(*decoded);
  for (int d = 80; d >= 0; --d) {
    ASSERT_NE(cur, nullptr);
    EXPECT_EQ(cur->level, d);
    EXPECT_EQ(cur->label, "lvl_" + std::to_string(d));
    cur = cur->next.get();
  }
  EXPECT_EQ(cur, nullptr);

  const auto g_copy = rfl::from_generic<rfl::Generic>(g);
  ASSERT_TRUE(g_copy.has_value()) << g_copy.error().what();
  EXPECT_EQ(*g_copy, g);
}

TEST(from_generic_pr7d, external_generic_reader_parser_and_raw_backcompat) {
  rfl::Generic::Object obj;
  obj["ext"] = std::string("alpha");
  obj["opt_ext"] = std::string("beta");
  rfl::Generic::Array arr;
  arr.emplace_back(std::string("g1"));
  arr.emplace_back(std::string("g2"));
  obj["vec_ext"] = std::move(arr);
  obj["desc_ext"] = std::string("delta");
  obj["agnostic"] = 7;
  rfl::Generic::Object raw_obj;
  raw_obj["k"] = 123;
  obj["raw"] = std::move(raw_obj);

  const rfl::Generic root(std::move(obj));

  // Nested inside struct via from_generic (uses PtrReader + auto fallback)
  const auto parsed = rfl::from_generic<ContainerWithCustoms>(root);
  ASSERT_TRUE(parsed.has_value()) << parsed.error().what();
  EXPECT_EQ(parsed->ext.secret(), "ext:alpha");
  ASSERT_TRUE(parsed->opt_ext.has_value());
  EXPECT_EQ(parsed->opt_ext->secret(), "ext:beta");
  ASSERT_EQ(parsed->vec_ext.size(), 2u);
  EXPECT_EQ(parsed->vec_ext[0].secret(), "ext:g1");
  EXPECT_EQ(parsed->vec_ext[1].secret(), "ext:g2");
  EXPECT_EQ(parsed->desc_ext.get().secret(), "ext:delta");
  EXPECT_EQ(parsed->agnostic.val(), 70);
  EXPECT_EQ(parsed->raw.str(), R"({"k":123})");

  // At root directly
  const rfl::Generic root_ext(std::string("solo"));
  const auto parsed_root = rfl::from_generic<ExternalGenericOnly>(root_ext);
  ASSERT_TRUE(parsed_root.has_value()) << parsed_root.error().what();
  EXPECT_EQ(parsed_root->secret(), "ext:solo");

  // Direct public rfl::generic::Reader still works with value Generic
  const rfl::generic::Reader pub_reader;
  const auto direct_raw = rfl::parsing::Parser<
      rfl::generic::Reader, rfl::generic::Writer, rfl::json::Raw,
      rfl::Processors<>>::read(pub_reader, root_ext);
  ASSERT_TRUE(direct_raw.has_value()) << direct_raw.error().what();
  EXPECT_EQ(direct_raw->str(), R"("solo")");
}

TEST(from_generic_pr7d, ptr_reader_nullptr_safety) {
  const rfl::internal::generic::PtrReader r;
  EXPECT_TRUE(r.is_empty(nullptr));
  EXPECT_FALSE(r.to_basic_type<int>(nullptr).has_value());
  EXPECT_FALSE(r.to_array(nullptr).has_value());
  EXPECT_FALSE(r.to_object(nullptr).has_value());
  EXPECT_FALSE(r.get_field_from_array(0, nullptr).has_value());
  EXPECT_FALSE(r.get_field_from_object("x", nullptr).has_value());
  EXPECT_FALSE(r.use_custom_constructor<int>(nullptr).has_value());

  struct DummyReader {
    std::optional<rfl::Error> read(const rfl::Generic*) const {
      return std::nullopt;
    }
    void read(std::string_view, const rfl::Generic*) const {}
  };
  EXPECT_TRUE(r.read_array(DummyReader{}, nullptr).has_value());
  EXPECT_TRUE(r.read_object(DummyReader{}, nullptr).has_value());

  const auto null_raw = rfl::parsing::Parser<
      rfl::internal::generic::PtrReader, rfl::generic::Writer, rfl::json::Raw,
      rfl::Processors<>>::read(r, nullptr);
  EXPECT_FALSE(null_raw.has_value());

  const auto null_ext = rfl::parsing::Parser<
      rfl::internal::generic::PtrReader, rfl::generic::Writer,
      ExternalGenericOnly, rfl::Processors<>>::read(r, nullptr);
  EXPECT_FALSE(null_ext.has_value());
}

}  // namespace test_from_generic_ptr_reader
