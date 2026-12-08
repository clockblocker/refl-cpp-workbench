#include <gtest/gtest.h>

#include <array>
#include <map>
#include <optional>
#include <rfl.hpp>
#include <rfl/xml.hpp>
#include <string>
#include <variant>
#include <vector>

namespace test_xml_v2 {

struct ScalarStruct {
  int x;
  std::string name;
  std::string xml_content;
};

struct ScalarWithExtra {
  int x;
  rfl::ExtraFields<std::string> extra;
};

struct MixedStruct {
  std::vector<int> v;
  int x;
  std::string xml_content;
};

struct InterleavedStruct {
  std::vector<int> a;
  std::string mid;
  std::vector<int> b;
};

struct VariantVectorOrScalar {
  std::variant<std::vector<int>, std::string> field;
  std::string xml_content;
};

TEST(xml_pr7e, duplicate_scalar_preserves_no_extra_fields_and_extra_fields) {
  // Baseline control: valid non-duplicate XML MUST SUCCEED with NoExtraFields.
  const std::string valid_scalar =
      R"(<?xml version="1.0" encoding="UTF-8"?><ScalarStruct><x>1</x><name>ok</name></ScalarStruct>)";
  const auto valid_res =
      rfl::xml::read<ScalarStruct, rfl::NoExtraFields>(valid_scalar);
  ASSERT_TRUE(valid_res.has_value()) << valid_res.error().what();
  EXPECT_EQ(valid_res->x, 1);
  EXPECT_EQ(valid_res->name, "ok");

  const std::string valid_mixed =
      R"(<?xml version="1.0" encoding="UTF-8"?><MixedStruct><v>10</v><v>20</v><x>1</x></MixedStruct>)";
  const auto valid_mixed_res =
      rfl::xml::read<MixedStruct, rfl::NoExtraFields>(valid_mixed);
  ASSERT_TRUE(valid_mixed_res.has_value()) << valid_mixed_res.error().what();
  EXPECT_EQ(valid_mixed_res->v, (std::vector<int>{10, 20}));
  EXPECT_EQ(valid_mixed_res->x, 1);

  // Duplicate scalar tag MUST trigger NoExtraFields error specifically for 'x'!
  const std::string dup_xml =
      R"(<?xml version="1.0" encoding="UTF-8"?><ScalarStruct><x>1</x><x>2</x><name>ok</name></ScalarStruct>)";
  const auto res = rfl::xml::read<ScalarStruct, rfl::NoExtraFields>(dup_xml);
  ASSERT_FALSE(res.has_value())
      << "Duplicate scalar tag must not bypass rfl::NoExtraFields!";
  EXPECT_NE(res.error().what().find("Value named 'x' not used."),
            std::string::npos)
      << res.error().what();

  // Duplicate scalar tag AFTER a vector field (when LazyRunIndex IS active!)
  const std::string mixed_dup_xml =
      R"(<?xml version="1.0" encoding="UTF-8"?><MixedStruct><v>10</v><v>20</v><x>1</x><x>2</x></MixedStruct>)";
  const auto mixed_res =
      rfl::xml::read<MixedStruct, rfl::NoExtraFields>(mixed_dup_xml);
  ASSERT_FALSE(mixed_res.has_value())
      << "Duplicate scalar tag after vector must not bypass rfl::NoExtraFields!";
  EXPECT_NE(mixed_res.error().what().find("Value named 'x' not used."),
            std::string::npos)
      << mixed_res.error().what();

  // Interleaved duplicate scalar around a vector field
  const std::string inter_dup_xml =
      R"(<?xml version="1.0" encoding="UTF-8"?><MixedStruct><x>1</x><v>10</v><v>20</v><x>2</x></MixedStruct>)";
  const auto inter_res =
      rfl::xml::read<MixedStruct, rfl::NoExtraFields>(inter_dup_xml);
  ASSERT_FALSE(inter_res.has_value());
  EXPECT_NE(inter_res.error().what().find("Value named 'x' not used."),
            std::string::npos)
      << inter_res.error().what();

  // Duplicate scalar in variant<vector<int>, string> fallback with NoExtraFields
  const std::string var_dup_xml =
      R"(<?xml version="1.0" encoding="UTF-8"?><VariantVectorOrScalar><field>a</field><field>b</field></VariantVectorOrScalar>)";
  const auto var_dup_res =
      rfl::xml::read<VariantVectorOrScalar, rfl::NoExtraFields>(var_dup_xml);
  ASSERT_FALSE(var_dup_res.has_value());
  EXPECT_NE(var_dup_res.error().what().find("Value named 'field' not used."),
            std::string::npos)
      << var_dup_res.error().what();

  // Duplicate scalar captured in ExtraFields (same as baseline)
  const std::string extra_xml =
      R"(<?xml version="1.0" encoding="UTF-8"?><ScalarWithExtra><x>1</x><x>2</x></ScalarWithExtra>)";
  const auto extra_res = rfl::xml::read<ScalarWithExtra>(extra_xml);
  ASSERT_TRUE(extra_res.has_value()) << extra_res.error().what();
  EXPECT_EQ(extra_res->x, 1);
  EXPECT_EQ(extra_res->extra.get("x").value(), "2");
}

TEST(xml_pr7e, interleaved_vectors_and_comments_and_maps_of_vectors) {
  // Interleaved vectors with comments in between
  const std::string xml = R"(<?xml version="1.0" encoding="UTF-8"?>
<InterleavedStruct>
  <a>1</a>
  <!-- comment between same-named siblings -->
  <a>2</a>
  <mid>hello</mid>
  <b>10</b>
  <a>3</a>
  <b>20</b>
</InterleavedStruct>)";
  const auto parsed = rfl::xml::read<InterleavedStruct>(xml);
  ASSERT_TRUE(parsed.has_value()) << parsed.error().what();
  EXPECT_EQ(parsed->a, (std::vector<int>{1, 2, 3}));
  EXPECT_EQ(parsed->mid, "hello");
  EXPECT_EQ(parsed->b, (std::vector<int>{10, 20}));

  // Map of vectors (contiguous + interleaved + >24 runs spilling to heap)
  std::string big_xml = "<Root>";
  for (int k = 0; k < 40; ++k) {
    for (int i = 0; i < 10; ++i) {
      big_xml += "<k" + std::to_string(k) + ">" + std::to_string(k * 100 + i) +
                 "</k" + std::to_string(k) + ">";
    }
  }
  // Interleave an extra entry for k0 at the end
  big_xml += "<k0>9999</k0></Root>";

  using MapOfVec = std::map<std::string, std::vector<int>>;
  const auto m = rfl::xml::read<MapOfVec>(big_xml);
  ASSERT_TRUE(m.has_value()) << m.error().what();
  ASSERT_EQ(m->size(), 40u);
  ASSERT_EQ(m->at("k0").size(), 11u);
  EXPECT_EQ(m->at("k0").back(), 9999);
  EXPECT_EQ(m->at("k39").size(), 10u);
  EXPECT_EQ(m->at("k39").back(), 3909);
}

TEST(xml_pr7e, variant_vector_fallback_to_scalar_and_writer_roundtrip) {
  const std::string xml =
      "<VariantVectorOrScalar><field>hello</field></VariantVectorOrScalar>";
  const auto parsed = rfl::xml::read<VariantVectorOrScalar>(xml);
  ASSERT_TRUE(parsed.has_value()) << parsed.error().what();
  ASSERT_TRUE(std::holds_alternative<std::string>(parsed->field));
  EXPECT_EQ(std::get<std::string>(parsed->field), "hello");

  struct WriterPayload {
    std::string long_str;
    bool flag_t;
    bool flag_f;
    std::vector<std::string> items;
  };
  const WriterPayload wp{
      .long_str = std::string(100, 's'),
      .flag_t = true,
      .flag_f = false,
      .items = {std::string(80, 'a'), std::string(80, 'b')},
  };
  const auto written = rfl::xml::write(wp);
  const auto round = rfl::xml::read<WriterPayload>(written);
  ASSERT_TRUE(round.has_value()) << round.error().what();
  EXPECT_EQ(round->long_str, wp.long_str);
  EXPECT_EQ(round->flag_t, true);
  EXPECT_EQ(round->flag_f, false);
  EXPECT_EQ(round->items, wp.items);
}

TEST(xml_pr7e, variant_array_post_read_fallback_preserves_extra_fields) {
  // #312 regression: when std::variant<std::array<int, 3>, int> reads 2 <x>
  // siblings in read_array(), fails check_size(), and falls back to int,
  // duplicate sibling <x>2</x> must NOT stay marked consumed.
  struct S1 {
    std::variant<std::array<int, 3>, int> x;
    std::string xml_content;
  };
  struct S2 {
    std::variant<std::array<int, 3>, int> x;
    int y;
    std::string xml_content;
  };
  struct SExtra {
    std::variant<std::array<int, 3>, int> x;
    rfl::ExtraFields<std::string> extra;
  };

  // Trailing fast path (ctx.state == 1): NoExtraFields must reject <x>2</x>.
  const auto r1 = rfl::xml::read<S1, rfl::NoExtraFields>(
      "<S1><x>1</x><x>2</x></S1>");
  ASSERT_FALSE(r1.has_value());
  EXPECT_NE(r1.error().what().find("Value named 'x' not used"),
            std::string::npos);

  // Indexed contiguous path (ctx.state == 2): NoExtraFields must reject <x>2</x>.
  const auto r2 = rfl::xml::read<S2, rfl::NoExtraFields>(
      "<S2><x>1</x><x>2</x><y>9</y></S2>");
  ASSERT_FALSE(r2.has_value());
  EXPECT_NE(r2.error().what().find("Value named 'x' not used"),
            std::string::npos);

  // Indexed interleaved path (ctx.state == 2): NoExtraFields must reject <x>2</x>.
  const auto r3 = rfl::xml::read<S2, rfl::NoExtraFields>(
      "<S2><x>1</x><y>9</y><x>2</x></S2>");
  ASSERT_FALSE(r3.has_value());
  EXPECT_NE(r3.error().what().find("Value named 'x' not used"),
            std::string::npos);

  // ExtraFields must capture the second <x>2</x> instead of silently dropping it.
  const auto r4 =
      rfl::xml::read<SExtra>("<SExtra><x>1</x><x>2</x></SExtra>");
  ASSERT_TRUE(r4.has_value()) << r4.error().what();
  ASSERT_TRUE(std::holds_alternative<int>(r4->x));
  EXPECT_EQ(std::get<int>(r4->x), 1);
  ASSERT_TRUE(r4->extra.get("x").has_value());
  EXPECT_EQ(r4->extra.get("x").value(), "2");

  // When array size DOES match (3 elements), NoExtraFields succeeds cleanly.
  const auto r5 = rfl::xml::read<S1, rfl::NoExtraFields>(
      "<S1><x>1</x><x>2</x><x>3</x></S1>");
  ASSERT_TRUE(r5.has_value()) << r5.error().what();
  ASSERT_TRUE((std::holds_alternative<std::array<int, 3>>(r5->x)));
  EXPECT_EQ((std::get<std::array<int, 3>>(r5->x)), (std::array<int, 3>{1, 2, 3}));
}

}  // namespace test_xml_v2
