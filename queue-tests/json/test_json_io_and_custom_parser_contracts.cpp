#include <gtest/gtest.h>

#include <atomic>
#include <chrono>
#include <cmath>
#include <cstddef>
#include <filesystem>
#include <fstream>
#include <limits>
#include <map>
#include <optional>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace test_json_io_and_custom_parser_contracts {

// ---------------------------------------------------------------------------
// 1. User-defined Parser<json::Reader, json::Writer, CustomPair, Processors>
//    Guards against TableStructParser / extern template / fast-path bypasses!
// ---------------------------------------------------------------------------

struct CustomPair {
  int left = 0;
  int right = 0;
  bool operator==(const CustomPair&) const = default;
};

struct CustomPairStats {
  inline static int read_calls = 0;
  inline static int write_calls = 0;
  inline static int schema_calls = 0;

  static void reset() {
    read_calls = 0;
    write_calls = 0;
    schema_calls = 0;
  }
};

}  // namespace test_json_io_and_custom_parser_contracts

namespace rfl::parsing {

template <class ProcessorsType>
  requires AreReaderAndWriter<
      json::Reader, json::Writer,
      test_json_io_and_custom_parser_contracts::CustomPair>
struct Parser<json::Reader, json::Writer,
              test_json_io_and_custom_parser_contracts::CustomPair,
              ProcessorsType> {
  using Target = test_json_io_and_custom_parser_contracts::CustomPair;
  using InputVarType = typename json::Reader::InputVarType;
  using ParentType = Parent<json::Writer>;

  static Result<Target> read(const json::Reader& _r,
                             const InputVarType& _var) noexcept {
    ++test_json_io_and_custom_parser_contracts::CustomPairStats::read_calls;
    return _r.template to_basic_type<std::string>(_var).and_then(
        [](const std::string& _s) -> Result<Target> {
          const auto colon = _s.find(':');
          if (colon == std::string::npos || colon == 0 ||
              colon + 1 >= _s.size()) {
            return error("CustomPair expected 'left:right' string.");
          }
          try {
            const int l = std::stoi(_s.substr(0, colon));
            const int r = std::stoi(_s.substr(colon + 1));
            return Target{.left = l, .right = r};
          } catch (const std::exception& e) {
            return error(std::string("CustomPair invalid int: ") + e.what());
          }
        });
  }

  template <class P>
  static void write(const json::Writer& _w, const Target& _val,
                    const P& _parent) {
    ++test_json_io_and_custom_parser_contracts::CustomPairStats::write_calls;
    const std::string encoded =
        std::to_string(_val.left) + ":" + std::to_string(_val.right);
    ParentType::add_value(_w, encoded, _parent);
  }

  static schema::Type to_schema(std::map<std::string, schema::Type>*) {
    ++test_json_io_and_custom_parser_contracts::CustomPairStats::schema_calls;
    return schema::Type{schema::Type::String{}};
  }
};

}  // namespace rfl::parsing

namespace test_json_io_and_custom_parser_contracts {

// ---------------------------------------------------------------------------
// 2. Opaque-safe custom constructors (`from_json_obj` using only public APIs)
// ---------------------------------------------------------------------------

struct CustomScalarTag {
  std::string prefix;
  int code = 0;

  static rfl::Result<CustomScalarTag> from_json_obj(
      const rfl::json::Reader::InputVarType _var) {
    const rfl::json::Reader reader;
    return reader.to_basic_type<std::string>(_var).and_then(
        [](const std::string& _s) -> rfl::Result<CustomScalarTag> {
          if (_s == "THROW") {
            throw std::runtime_error("custom ctor threw");
          }
          const auto sep = _s.find('#');
          if (sep == std::string::npos || sep == 0 || sep + 1 >= _s.size()) {
            return rfl::error("Expected '<prefix>#<code>'");
          }
          return CustomScalarTag{.prefix = _s.substr(0, sep),
                                 .code = std::stoi(_s.substr(sep + 1))};
        });
  }

  bool operator==(const CustomScalarTag&) const = default;
};

static_assert(rfl::json::Reader::has_custom_constructor<CustomScalarTag>);

struct NormalizedRecord {
  std::string key;
  int count;

  static rfl::Result<NormalizedRecord> from_json_obj(
      const rfl::json::Reader::InputVarType _var) {
    return rfl::json::read<rfl::named_tuple_t<NormalizedRecord>>(_var).transform(
        [](auto&& _nt) {
          auto rec = rfl::from_named_tuple<NormalizedRecord>(std::move(_nt));
          rec.key = "norm_" + rec.key;
          rec.count *= 10;
          return rec;
        });
  }

  bool operator==(const NormalizedRecord&) const = default;
};

static_assert(rfl::json::Reader::has_custom_constructor<NormalizedRecord>);

struct CustomConstructorEnvelope {
  CustomScalarTag tag;
  NormalizedRecord record;
  std::optional<CustomScalarTag> opt_tag;
  std::vector<CustomScalarTag> tags;
  bool operator==(const CustomConstructorEnvelope&) const = default;
};

// ---------------------------------------------------------------------------
// 3. Fixtures for Stream / File I/O, Flag constants, and Raw edge cases
// ---------------------------------------------------------------------------

struct IoPayload {
  std::string title;
  std::string path;
  int count;
  std::vector<int> values;
  bool operator==(const IoPayload&) const = default;
};

struct FloatPair {
  double a;
  double b;
};

struct TempFileGuard {
  std::filesystem::path path;
  explicit TempFileGuard(const std::string& _stem) {
    static std::atomic<uint64_t> counter{0};
    const auto now =
        std::chrono::steady_clock::now().time_since_epoch().count();
    path = std::filesystem::temp_directory_path() /
           ("rfl_qt_" + _stem + "_" + std::to_string(now) + "_" +
            std::to_string(++counter) + ".json");
  }
  ~TempFileGuard() {
    std::error_code ec;
    std::filesystem::remove(path, ec);
  }
};

TEST(json, test_stream_and_file_io_roundtrip_and_errors) {
  const IoPayload payload{
      .title = "hello",
      .path = "a/b/c",
      .count = 7,
      .values = {1, 2, 3},
  };

  // ostringstream write + return reference chaining + istringstream read.
  std::ostringstream oss;
  std::ostream& chained = rfl::json::write(payload, oss);
  EXPECT_EQ(&chained, &oss);
  EXPECT_EQ(oss.str(),
            R"({"title":"hello","path":"a/b/c","count":7,"values":[1,2,3]})");

  std::istringstream iss(oss.str());
  const auto from_stream = rfl::json::read<IoPayload>(iss);
  ASSERT_TRUE(from_stream.has_value()) << from_stream.error().what();
  EXPECT_EQ(*from_stream, payload);

  // Stream read with comments & trailing commas flags.
  std::istringstream comment_stream(
      "{\n  // comment\n  \"title\": \"hello\",\n  \"path\": \"a/b/c\",\n"
      "  \"count\": 7,\n  \"values\": [1, 2, 3,],\n}");
  const auto from_comment_stream = rfl::json::read<IoPayload>(
      comment_stream,
      rfl::json::allow_comments | rfl::json::allow_trailing_commas);
  ASSERT_TRUE(from_comment_stream.has_value())
      << from_comment_stream.error().what();
  EXPECT_EQ(*from_comment_stream, payload);

  // save() and load() with temp file and pretty formatting.
  TempFileGuard tmp("io_roundtrip");
  const auto save_res =
      rfl::json::save(tmp.path.string(), payload, rfl::json::pretty_two_spaces);
  ASSERT_TRUE(save_res.has_value()) << save_res.error().what();

  {
    std::ifstream ifs(tmp.path);
    const std::string content((std::istreambuf_iterator<char>(ifs)),
                              std::istreambuf_iterator<char>());
    EXPECT_NE(content.find("\n  \"title\": \"hello\""), std::string::npos);
  }

  const auto loaded = rfl::json::load<IoPayload>(tmp.path.string());
  ASSERT_TRUE(loaded.has_value()) << loaded.error().what();
  EXPECT_EQ(*loaded, payload);

  // Loading a non-existent file returns an rfl::Error.
  TempFileGuard missing("does_not_exist");
  const auto missing_res = rfl::json::load<IoPayload>(missing.path.string());
  EXPECT_FALSE(missing_res.has_value());
}

TEST(json, test_all_public_json_flag_constants_operationally) {
  // pretty (4 spaces) & pretty_two_spaces (2 spaces)
  struct Simple {
    int x;
  };
  EXPECT_EQ(rfl::json::write(Simple{1}, rfl::json::pretty),
            "{\n    \"x\": 1\n}");
  EXPECT_EQ(rfl::json::write(Simple{1}, rfl::json::pretty_two_spaces),
            "{\n  \"x\": 1\n}");

  // escape_unicode
  struct TextHolder {
    std::string text;
    bool operator==(const TextHolder&) const = default;
  };
  const TextHolder uni{.text = "caf\xC3\xA9"};
  const auto escaped_uni = rfl::json::write(uni, rfl::json::escape_unicode);
  EXPECT_EQ(escaped_uni, R"({"text":"caf\u00E9"})");
  const auto back_uni = rfl::json::read<TextHolder>(escaped_uni);
  ASSERT_TRUE(back_uni.has_value());
  EXPECT_EQ(*back_uni, uni);

  // escape_slashes
  const TextHolder slashed{.text = "https://example.com/a/b"};
  const auto escaped_slash =
      rfl::json::write(slashed, rfl::json::escape_slashes);
  EXPECT_EQ(escaped_slash, R"({"text":"https:\/\/example.com\/a\/b"})");
  const auto back_slash = rfl::json::read<TextHolder>(escaped_slash);
  ASSERT_TRUE(back_slash.has_value());
  EXPECT_EQ(*back_slash, slashed);

  // inf_and_nan_as_null, write_allow_inf_and_nan, read_allow_inf_and_nan
  const FloatPair fp{.a = std::numeric_limits<double>::infinity(),
                     .b = std::numeric_limits<double>::quiet_NaN()};
  EXPECT_EQ(rfl::json::write(fp, rfl::json::inf_and_nan_as_null),
            R"({"a":null,"b":null})");
  const auto inf_str = rfl::json::write(fp, rfl::json::write_allow_inf_and_nan);
  EXPECT_EQ(inf_str, R"({"a":Infinity,"b":NaN})");
  EXPECT_FALSE(rfl::json::read<FloatPair>(inf_str).has_value());
  const auto inf_back =
      rfl::json::read<FloatPair>(inf_str, rfl::json::read_allow_inf_and_nan);
  ASSERT_TRUE(inf_back.has_value());
  EXPECT_TRUE(std::isinf(inf_back->a) && inf_back->a > 0);
  EXPECT_TRUE(std::isnan(inf_back->b));

  // stop_when_done
  const std::string trailing = R"({"x":42} trailing_garbage)";
  EXPECT_FALSE(rfl::json::read<Simple>(trailing).has_value());
  const auto stopped =
      rfl::json::read<Simple>(trailing, rfl::json::stop_when_done);
  ASSERT_TRUE(stopped.has_value());
  EXPECT_EQ(stopped->x, 42);

  // allow_trailing_commas
  const std::string trailing_comma = R"({"x":42,})";
  EXPECT_FALSE(rfl::json::read<Simple>(trailing_comma).has_value());
  const auto tc_res =
      rfl::json::read<Simple>(trailing_comma, rfl::json::allow_trailing_commas);
  ASSERT_TRUE(tc_res.has_value());
  EXPECT_EQ(tc_res->x, 42);

  // allow_comments
  const std::string commented = "/* header */ {\"x\": 42 // inline\n}";
  EXPECT_FALSE(rfl::json::read<Simple>(commented).has_value());
  const auto cm_res =
      rfl::json::read<Simple>(commented, rfl::json::allow_comments);
  ASSERT_TRUE(cm_res.has_value());
  EXPECT_EQ(cm_res->x, 42);
}

TEST(json, test_custom_from_json_obj_without_private_internals) {
  // Root scalar custom constructor.
  const auto root_tag = rfl::json::read<CustomScalarTag>(R"("svc#123")");
  ASSERT_TRUE(root_tag.has_value()) << root_tag.error().what();
  EXPECT_EQ(*root_tag, (CustomScalarTag{.prefix = "svc", .code = 123}));

  // Error returned from from_json_obj and exception thrown by from_json_obj.
  const auto bad_tag = rfl::json::read<CustomScalarTag>(R"("missing_sep")");
  ASSERT_FALSE(bad_tag.has_value());
  EXPECT_NE(bad_tag.error().what().find("Expected '<prefix>#<code>'"),
            std::string::npos);

  const auto throwing_tag = rfl::json::read<CustomScalarTag>(R"("THROW")");
  ASSERT_FALSE(throwing_tag.has_value());
  EXPECT_NE(throwing_tag.error().what().find("custom ctor threw"),
            std::string::npos);

  // Root object-based custom constructor.
  const auto rec =
      rfl::json::read<NormalizedRecord>(R"({"key":"alpha","count":5})");
  ASSERT_TRUE(rec.has_value()) << rec.error().what();
  EXPECT_EQ(*rec, (NormalizedRecord{.key = "norm_alpha", .count = 50}));

  // Nested inside struct, optional, and vector.
  const auto env = rfl::json::read<CustomConstructorEnvelope>(
      R"({"tag":"a#1","record":{"key":"k","count":2},"opt_tag":"b#3","tags":["c#4","d#5"]})");
  ASSERT_TRUE(env.has_value()) << env.error().what();
  EXPECT_EQ(env->tag, (CustomScalarTag{.prefix = "a", .code = 1}));
  EXPECT_EQ(env->record, (NormalizedRecord{.key = "norm_k", .count = 20}));
  ASSERT_TRUE(env->opt_tag.has_value());
  EXPECT_EQ(*env->opt_tag, (CustomScalarTag{.prefix = "b", .code = 3}));
  ASSERT_EQ(env->tags.size(), 2u);
  EXPECT_EQ(env->tags[1], (CustomScalarTag{.prefix = "d", .code = 5}));
}

TEST(json, test_custom_parser_specialization_never_bypassed) {
  struct SmallHolder {
    CustomPair first_pair;
    std::optional<CustomPair> maybe_pair;
  };

  struct MediumHolder {
    int f0 = 0;
    std::string f1;
    CustomPair pair_a;
    rfl::Description<"described pair", CustomPair> pair_b;
    rfl::DefaultVal<CustomPair> pair_c = CustomPair{8, 9};
    std::vector<CustomPair> pair_list;
    std::map<std::string, CustomPair> pair_map;
  };

  // Root read/write/schema.
  CustomPairStats::reset();
  const CustomPair root_val{.left = 3, .right = 4};
  EXPECT_EQ(rfl::json::write(root_val), R"("3:4")");
  EXPECT_EQ(CustomPairStats::write_calls, 1);

  const auto root_parsed = rfl::json::read<CustomPair>(R"("3:4")");
  ASSERT_TRUE(root_parsed.has_value());
  EXPECT_EQ(*root_parsed, root_val);
  EXPECT_EQ(CustomPairStats::read_calls, 1);

  const auto root_schema = rfl::json::to_schema<CustomPair>();
  EXPECT_EQ(CustomPairStats::schema_calls, 1);
  EXPECT_NE(root_schema.find(R"("type":"string")"), std::string::npos);

  // Small struct (<= 4 fields) with SnakeCaseToCamelCase & NoExtraFields.
  CustomPairStats::reset();
  const SmallHolder sh{.first_pair = CustomPair{10, 20},
                       .maybe_pair = CustomPair{30, 40}};
  const auto sh_json = rfl::json::write<rfl::SnakeCaseToCamelCase>(sh);
  EXPECT_EQ(sh_json, R"({"firstPair":"10:20","maybePair":"30:40"})");
  EXPECT_EQ(CustomPairStats::write_calls, 2);

  const auto sh_back =
      rfl::json::read<SmallHolder, rfl::SnakeCaseToCamelCase,
                      rfl::NoExtraFields>(sh_json);
  ASSERT_TRUE(sh_back.has_value()) << sh_back.error().what();
  EXPECT_EQ(sh_back->first_pair, sh.first_pair);
  EXPECT_EQ(sh_back->maybe_pair, sh.maybe_pair);
  EXPECT_EQ(CustomPairStats::read_calls, 2);

  // Medium struct (> 4 fields) with Description, DefaultVal, vector, map.
  CustomPairStats::reset();
  const MediumHolder mh{
      .f0 = 1,
      .f1 = "ok",
      .pair_a = CustomPair{1, 2},
      .pair_b = CustomPair{3, 4},
      .pair_c = CustomPair{5, 6},
      .pair_list = {CustomPair{7, 8}},
      .pair_map = {{"k", CustomPair{9, 10}}},
  };
  const auto mh_json = rfl::json::write(mh);
  EXPECT_EQ(
      mh_json,
      R"({"f0":1,"f1":"ok","pair_a":"1:2","pair_b":"3:4","pair_c":"5:6","pair_list":["7:8"],"pair_map":{"k":"9:10"}})");
  EXPECT_EQ(CustomPairStats::write_calls, 5);

  // Omitting DefaultVal field pair_c keeps default {8, 9}.
  CustomPairStats::reset();
  const auto mh_defaulted = rfl::json::read<MediumHolder>(
      R"({"f0":1,"f1":"ok","pair_a":"1:2","pair_b":"3:4","pair_list":["7:8"],"pair_map":{"k":"9:10"}})");
  ASSERT_TRUE(mh_defaulted.has_value()) << mh_defaulted.error().what();
  EXPECT_EQ(mh_defaulted->pair_a, (CustomPair{1, 2}));
  EXPECT_EQ(mh_defaulted->pair_b.value(), (CustomPair{3, 4}));
  EXPECT_EQ(mh_defaulted->pair_c.value(), (CustomPair{8, 9}));
  EXPECT_EQ(CustomPairStats::read_calls, 4);

  // DefaultIfMissing + FailFast error path preserves exact field path.
  const auto mh_err = rfl::json::read<MediumHolder, rfl::DefaultIfMissing,
                                      rfl::FailFast>(R"({"pair_b":"bad"})");
  ASSERT_FALSE(mh_err.has_value());
  ASSERT_EQ(mh_err.error().details().size(), 1u);
  EXPECT_EQ(mh_err.error().details()[0].path,
            (std::vector<rfl::ErrorDetail::PathSegment>{"pair_b"}));
  EXPECT_NE(mh_err.error().details()[0].message.find("CustomPair"),
            std::string::npos);

  // Schema generation for enclosing struct invokes custom Parser::to_schema.
  CustomPairStats::reset();
  const auto mh_schema = rfl::json::to_schema<MediumHolder>();
  EXPECT_GE(CustomPairStats::schema_calls, 1);
  EXPECT_NE(mh_schema.find(R"("pair_a":{"type":"string"})"), std::string::npos);
  EXPECT_NE(
      mh_schema.find(
          R"("pair_b":{"type":"string","description":"described pair"})"),
      std::string::npos);
}

TEST(json, test_raw_escaped_quotes_optional_vector_and_pretty_edge_cases) {
  struct RawHolder {
    rfl::json::Raw primary;
    std::optional<rfl::json::Raw> maybe;
    std::vector<rfl::json::Raw> items;
  };

  // Empty trusted string normalizes to null across root, optional, and vector.
  const auto empty_raw = rfl::json::Raw::from_trusted_string("");
  EXPECT_EQ(empty_raw.str(), "null");
  const RawHolder h_empty{
      .primary = empty_raw,
      .maybe = empty_raw,
      .items = {empty_raw, rfl::json::Raw::from_string("true").value(),
                rfl::json::Raw::from_string("false").value(),
                rfl::json::Raw::from_string("-42").value(),
                rfl::json::Raw::from_string("3.25").value()},
  };
  const auto h_empty_json = rfl::json::write(h_empty);
  EXPECT_EQ(h_empty_json,
            R"({"primary":null,"maybe":null,"items":[null,true,false,-42,3.25]})");

  // Escaped quotes, backslashes, newlines, tabs, and nested objects/arrays.
  const std::string tricky_str_json = R"("line1\n\"quoted\"\\slash\tend")";
  const std::string nested_obj_json =
      R"({"msg":"say \"hi\"","arr":[1,[2,{"deep":"a\\b"}],null,true]})";
  const RawHolder h_tricky{
      .primary = rfl::json::Raw::from_string(nested_obj_json).value(),
      .maybe = rfl::json::Raw::from_string(tricky_str_json).value(),
      .items = {rfl::json::Raw::from_string("[]").value(),
                rfl::json::Raw::from_string("{}").value(),
                rfl::json::Raw::from_string(tricky_str_json).value()},
  };

  const auto pretty = rfl::json::write(h_tricky, rfl::json::pretty_two_spaces);
  EXPECT_NE(pretty.find('\n'), std::string::npos);

  // Round-trip through std::istringstream / std::ostringstream.
  std::ostringstream oss;
  rfl::json::write(h_tricky, oss, rfl::json::pretty);
  std::istringstream iss(oss.str());
  const auto parsed = rfl::json::read<RawHolder>(iss);
  ASSERT_TRUE(parsed.has_value()) << parsed.error().what();
  EXPECT_EQ(parsed->primary, h_tricky.primary);
  ASSERT_TRUE(parsed->maybe.has_value());
  EXPECT_EQ(*parsed->maybe, *h_tricky.maybe);
  EXPECT_EQ(parsed->items, h_tricky.items);

  // Re-parse the escaped Raw string as a C++ std::string to verify escapes survived intact.
  const auto decoded = rfl::json::read<std::string>(parsed->maybe->str());
  ASSERT_TRUE(decoded.has_value());
  EXPECT_EQ(*decoded, "line1\n\"quoted\"\\slash\tend");
}

}  // namespace test_json_io_and_custom_parser_contracts
