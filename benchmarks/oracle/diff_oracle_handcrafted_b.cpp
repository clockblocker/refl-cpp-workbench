#include <array>
#include <chrono>
#include <cstdint>
#include <map>
#include <memory>
#include <optional>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <string>
#include <variant>
#include <vector>

#include "oracle_harness.hpp"
#include "oracle_types.hpp"

namespace wb_oracle::handcrafted_b {

// 7. Non-default-constructible move-only TrackedNDC + throwing parse + const TrackedCopyable
struct NonDefaultTracked {
  TrackedNDC f0;
  int n0;
  TrackedNDC f1;
  std::string s1;
  std::optional<TrackedNDC> opt_t;
  TrackedNDC f2;
  const int c_val;
  TrackedNDC f3;
  TrackedNDC f4;
};

struct ConstTrackedStruct {
  const TrackedCopyable c_first;
  int mid_num = 5;
  const std::string c_str = "hello";
  TrackedDC m_last;
};

// 8. Unique pointers & move-only nested
struct MoveOnlyNested {
  std::unique_ptr<int> ptr_int;
  std::unique_ptr<SmallNested> ptr_nested;
  std::vector<std::shared_ptr<int>> ptr_vec;
  std::optional<std::unique_ptr<std::string>> opt_ptr_str;
};

// 9. Enums + Durations (tests UnderlyingEnums, EnumNamesOnly, DurationsAsCount)
enum class Priority { low = 10, medium = 20, high = 30 };
struct EnumAndDuration {
  Color primary_color = Color::green;
  Priority task_priority = Priority::high;
  std::chrono::seconds timeout_sec = std::chrono::seconds{45};
  std::optional<Priority> fallback_priority = Priority::low;
};

// 10. All wrappers combined + Validator + DefaultVal + Skip + Description + Deprecated
struct AllWrappersCombined {
  rfl::Rename<"wire_id", int> internal_id = 1;
  rfl::DefaultVal<int> retry_count = 3;
  rfl::DefaultVal<std::string> region_name = "us-east";
  rfl::Skip<int> skipped_both = 777;
  rfl::SkipSerialization<int> skipped_ser = 888;
  rfl::SkipDeserialization<int> skipped_deser = 999;
  PositiveInt bounded_score = PositiveInt{50};
  NonEmptyStr required_name = NonEmptyStr{"alice"};
  rfl::Description<"User bio text", std::string> bio_text = "dev";
  rfl::Deprecated<"Use new_tag", "Legacy tag field", std::string> old_tag = "v1";
};

// 11. Metadata with out-of-line function `fields()`, struct description, Rename, Flatten, CaseTransforms
struct MetaWithFnAndFlatten {
  rfl::Flatten<FlatPart> flat_part = FlatPart{7, "ft"};
  int user_age = 30;
  rfl::Rename<"custom_wire_email", std::string> email_addr = "a@b.c";
  std::string display_name = "Bob";
};

// 12. Tricky field names (xml_content, trailing underscore, consecutive underscores, single chars)
struct TrickyNamesNormal {
  std::string xml_content = "body";
  int x = 1;
  int a_b_c = 2;
  int HTTPServer = 3;
  int camelCaseField = 4;
};

// 13. Leading-underscore field names (specifically probes transform_case.hpp vs DirectFieldNames.hpp!)
struct LeadingUnderscoreNames {
  int _leading_one = 10;
  std::string __double_lead = "two";
  int trailing_ = 30;
  int a__b = 40;
};

// 14. DefaultVal with validator whose default value is valid vs invalid
struct DefaultValStruct {
  rfl::DefaultVal<int> a_val = 10;
  int req_val = 20;
  rfl::DefaultVal<std::vector<int>> def_vec = std::vector<int>{1, 2};
  std::optional<std::string> opt_str = std::nullopt;
};

// 15. Wide non-trivial struct with 12 TrackedDC fields (stresses binary search + partial destroy)
struct TwelveTrackedDC {
  TrackedDC t_00;
  int n_01 = 1;
  TrackedDC t_02;
  std::string s_03 = "s3";
  TrackedDC t_04;
  int n_05 = 5;
  TrackedDC t_06;
  std::optional<std::string> o_07 = "o7";
  TrackedDC t_08;
  int n_09 = 9;
  TrackedDC t_10;
  TrackedDC t_11;
};

}  // namespace wb_oracle::handcrafted_b

template <>
struct rfl::Metadata<wb_oracle::handcrafted_b::MetaWithFnAndFlatten> {
  static constexpr std::string_view description =
      "Struct with function-based Metadata + Flatten + Rename";
  static std::span<const rfl::FieldMeta> fields() {
    static constexpr std::array<rfl::FieldMeta, 4> kFields = {{
        {.name = "flat_id", .description = "Flattened ID"},
        {.name = "user_age", .description = "Age in years"},
        {.name = "custom_wire_email",
         .description = "Email address",
         .deprecation_message = "Use contact"},
        {.name = "display_name", .description = "Display name"},
    }};
    return kFields;
  }
};

namespace wb_oracle {

// Explicit throwing-parse partial-destruction stress check (both parsers)
static void run_throwing_parse_checks(OracleStats& stats) {
  using namespace handcrafted_b;
  const std::vector<std::pair<std::string, std::string>> throw_cases = {
      {"throw_at_f0",
       R"({"f0":"__THROW__","n0":1,"f1":"b","s1":"s","f2":"c","c_val":7,"f3":"d","f4":"e"})"},
      {"throw_at_f2_mid",
       R"({"f0":"a","n0":1,"f1":"b","s1":"s","f2":"__THROW__","c_val":7,"f3":"d","f4":"e"})"},
      {"throw_at_f4_last",
       R"({"f0":"a","n0":1,"f1":"b","s1":"s","f2":"c","c_val":7,"f3":"d","f4":"__THROW__"})"},
      {"throw_out_of_order",
       R"({"f4":"e","f3":"d","c_val":7,"f2":"__THROW__","s1":"s","f1":"b","n0":1,"f0":"a"})"},
  };

  for (const auto& [label, json] : throw_cases) {
    ++stats.read_checks;
    const int64_t base_live = LiveCounter::live.load();
    const int64_t base_dd = LiveCounter::double_destroys.load();
    bool t_ok = false, n_ok = false;
    {
      auto r1 = rw_read<rfl::json::Reader, rfl::json::Writer, NonDefaultTracked>(json);
      t_ok = r1.has_value();
    }
    ++stats.lifetime_checks;
    if (LiveCounter::live.load() != base_live ||
        LiveCounter::double_destroys.load() != base_dd) {
      stats.record_divergence("NonDefaultTracked", "<>", "lifetime_table_throw",
                              label, "Leak or double-destroy on throw");
    }
    {
      auto r2 = rw_read<ForceNTReader, ForceNTWriter, NonDefaultTracked>(json);
      n_ok = r2.has_value();
    }
    ++stats.lifetime_checks;
    if (LiveCounter::live.load() != base_live ||
        LiveCounter::double_destroys.load() != base_dd) {
      stats.record_divergence("NonDefaultTracked", "<>", "lifetime_nt_throw",
                              label, "Leak or double-destroy on throw");
    }
    if (t_ok || n_ok) {
      stats.record_divergence("NonDefaultTracked", "<>", "read_agree_throw",
                              label, "Expected both to fail on __THROW__");
    }
  }
}

void run_handcrafted_b(OracleStats& stats) {
  using namespace handcrafted_b;

  {
    NonDefaultTracked ndt{
        .f0 = TrackedNDC{"a"},
        .n0 = 10,
        .f1 = TrackedNDC{"b"},
        .s1 = "mid",
        .opt_t = TrackedNDC{"opt"},
        .f2 = TrackedNDC{"c"},
        .c_val = 42,
        .f3 = TrackedNDC{"d"},
        .f4 = TrackedNDC{"e"},
    };
    test_shape_matrix<NonDefaultTracked, /*HasExtra=*/false,
                      /*DefaultConstructible=*/false>(
        stats, "NonDefaultTracked", ndt, MatrixTier::Core);
    run_differential_case<NonDefaultTracked, rfl::FailFast>(
        stats, "NonDefaultTracked", "FailFast", ndt);
    run_differential_case<NonDefaultTracked, rfl::NoFieldNames>(
        stats, "NonDefaultTracked", "NoFieldNames", ndt, true);
  }

  {
    ConstTrackedStruct cts{
        .c_first = TrackedCopyable{"cf"},
        .mid_num = 9,
        .c_str = "const_s",
        .m_last = TrackedDC{"ml"},
    };
    test_shape_matrix<ConstTrackedStruct>(stats, "ConstTrackedStruct", cts,
                                          MatrixTier::Core);
  }

  {
    MoveOnlyNested mon;
    mon.ptr_int = std::make_unique<int>(123);
    mon.ptr_nested = std::make_unique<SmallNested>(SmallNested{7, "pn", 8});
    mon.ptr_vec.push_back(std::make_shared<int>(1));
    mon.ptr_vec.push_back(std::make_shared<int>(2));
    mon.opt_ptr_str = std::make_unique<std::string>("hello_ptr");
    test_shape_matrix<MoveOnlyNested>(stats, "MoveOnlyNested", mon, MatrixTier::Core);
  }

  {
    EnumAndDuration ead{};
    test_shape_matrix<EnumAndDuration>(stats, "EnumAndDuration", ead, MatrixTier::Full);
    run_differential_case<EnumAndDuration, rfl::DurationsAsCount>(
        stats, "EnumAndDuration", "DurationsAsCount", ead);
    run_differential_case<EnumAndDuration, rfl::DurationsAsCount,
                          rfl::UnderlyingEnums>(
        stats, "EnumAndDuration", "DurationsAsCount+UnderlyingEnums", ead);
  }

  test_shape_matrix<AllWrappersCombined>(stats, "AllWrappersCombined",
                                         AllWrappersCombined{}, MatrixTier::Full);
  test_shape_matrix<MetaWithFnAndFlatten>(stats, "MetaWithFnAndFlatten",
                                          MetaWithFnAndFlatten{}, MatrixTier::Full);
  test_shape_matrix<TrickyNamesNormal>(stats, "TrickyNamesNormal",
                                       TrickyNamesNormal{}, MatrixTier::Full);
  test_shape_matrix<LeadingUnderscoreNames>(stats, "LeadingUnderscoreNames",
                                            LeadingUnderscoreNames{}, MatrixTier::Core);
  test_shape_matrix<DefaultValStruct>(stats, "DefaultValStruct",
                                      DefaultValStruct{}, MatrixTier::Full);
  {
    TwelveTrackedDC t12{};
    test_shape_matrix<TwelveTrackedDC>(stats, "TwelveTrackedDC", t12, MatrixTier::Core);
    run_differential_case<TwelveTrackedDC, rfl::FailFast>(
        stats, "TwelveTrackedDC", "FailFast", t12);
    run_differential_case<TwelveTrackedDC, rfl::NoFieldNames, rfl::DefaultIfMissing>(
        stats, "TwelveTrackedDC", "NoFieldNames+DefaultIfMissing", t12, true);
  }

  run_throwing_parse_checks(stats);
}

}  // namespace wb_oracle
