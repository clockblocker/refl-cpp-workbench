#include <gtest/gtest.h>

#include <rfl/Timestamp.hpp>
#include <rfl/json.hpp>
#include <rfl/parsing/AreReaderAndWriter.hpp>
#include <string>

namespace test_concept_caching {

struct SampleStruct {
  int a = 1;
  std::string b = "ok";
};

TEST(json, test_reader_writer_concept_caching_contracts) {
  static_assert(rfl::parsing::IsReader<rfl::json::Reader, int>);
  static_assert(rfl::parsing::IsReader<rfl::json::Reader, SampleStruct>);
  static_assert(rfl::parsing::IsWriter<rfl::json::Writer, int>);
  static_assert(rfl::parsing::IsWriter<rfl::json::Writer, SampleStruct>);
  static_assert(rfl::parsing::AreReaderAndWriter<
                rfl::json::Reader, rfl::json::Writer, SampleStruct>);
  static_assert(!rfl::parsing::IsReader<int, int>);
  static_assert(!rfl::parsing::IsWriter<int, int>);
  static_assert(!rfl::parsing::IsReader<rfl::json::Reader, void>);
  static_assert(!rfl::parsing::IsWriter<rfl::json::Writer, void>);

  using TS = rfl::Timestamp<"%Y-%m-%d">;
  const auto ts = TS::from_string("2026-12-08");
  ASSERT_TRUE(ts.has_value());
  EXPECT_EQ(ts->str(), "2026-12-08");
}

}  // namespace test_concept_caching
