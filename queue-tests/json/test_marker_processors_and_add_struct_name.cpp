#include <gtest/gtest.h>

#include <rfl.hpp>
#include <rfl/json.hpp>
#include <string>
#include <type_traits>

namespace test_marker_processors_and_add_struct_name {

struct Record {
  int first_field = 1;
  std::string second_field = "hello";
  bool operator==(const Record&) const = default;
};

struct EmptyRec {
  bool operator==(const EmptyRec&) const = default;
};

TEST(json, test_marker_processors_and_add_struct_name) {
  const Record rec{.first_field = 10, .second_field = "world"};
  const auto encoded = rfl::json::write<
      rfl::NoExtraFields, rfl::DefaultIfMissing, rfl::FailFast,
      rfl::UnderlyingEnums, rfl::StringifyMapKeys, rfl::AddStructName<"type">>(
      rec);
  EXPECT_EQ(encoded,
            R"({"type":"Record","first_field":10,"second_field":"world"})");

  const auto decoded = rfl::json::read<
      Record, rfl::NoExtraFields, rfl::DefaultIfMissing, rfl::FailFast,
      rfl::UnderlyingEnums, rfl::StringifyMapKeys, rfl::AddStructName<"type">>(
      encoded);
  ASSERT_TRUE(decoded.has_value()) << decoded.error().what();
  EXPECT_EQ(*decoded, rec);

  const auto empty_json =
      rfl::json::write<rfl::AddStructName<"kind">>(EmptyRec{});
  EXPECT_EQ(empty_json, R"({"kind":"EmptyRec"})");
  const auto empty_back =
      rfl::json::read<EmptyRec, rfl::AddStructName<"kind">>(empty_json);
  EXPECT_TRUE(empty_back.has_value());

  static_assert(!std::is_reference_v<
                rfl::view_t<Record, rfl::NoExtraFields, rfl::FailFast>>);
  static_assert(!std::is_reference_v<rfl::internal::processed_t<
                    Record, rfl::Processors<rfl::NoExtraFields, rfl::FailFast>>>);

  // Non-bool or false is_marker_processor must NOT be treated as a marker or hard-error.
  struct NonBoolMarker {
    static constexpr int is_marker_processor = 1;
    template <class, class NT>
    static auto process(NT&& nt) {
      return std::forward<NT>(nt);
    }
  };
  struct FalseMarker {
    static constexpr bool is_marker_processor = false;
    template <class, class NT>
    static auto process(NT&& nt) {
      return std::forward<NT>(nt);
    }
  };
  static_assert(!rfl::internal::is_marker_processor_v<NonBoolMarker>);
  static_assert(!rfl::internal::is_marker_processor_v<FalseMarker>);
  static_assert(rfl::internal::is_marker_processor_v<rfl::NoExtraFields>);

  // 5+ active processors exercise ProcessorPipe fold.
  using Pipe5 = rfl::Processors<NonBoolMarker, FalseMarker, NonBoolMarker,
                                FalseMarker, rfl::AddStructName<"k5">>;
  auto nt_in = rfl::to_named_tuple(rec);
  auto nt_out = Pipe5::process<Record>(std::move(nt_in));
  EXPECT_EQ(nt_out.template get<"k5">().str(), "Record");
  EXPECT_EQ(nt_out.template get<"first_field">(), 10);
}

}  // namespace test_marker_processors_and_add_struct_name
