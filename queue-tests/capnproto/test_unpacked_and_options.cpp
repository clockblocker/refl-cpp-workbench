#include <gtest/gtest.h>

#include <cstddef>
#include <cstdint>
#include <map>
#include <optional>
#include <rfl.hpp>
#include <rfl/capnproto.hpp>
#include <span>
#include <sstream>
#include <string>
#include <vector>

namespace test_unpacked_and_options {

struct Item {
  int32_t id;
  std::string name;
  double score;

  bool operator==(const Item&) const = default;
};

struct Envelope {
  std::string title;
  std::vector<Item> items;
  std::vector<int64_t> numbers;
  std::map<std::string, std::string> labels;
  std::optional<std::string> note;

  bool operator==(const Envelope&) const = default;
};

struct MediumPayload {
  std::vector<int64_t> words;

  bool operator==(const MediumPayload&) const = default;
};

struct ExternalRecord {
  int32_t count;
  std::string tag;

  bool operator==(const ExternalRecord&) const = default;
};

TEST(capnproto_unpacked_and_options, unpacked_round_trip_all_overloads) {
  const Envelope input{
      .title = "hello-unpacked",
      .items = {{1, "alpha", 1.5}, {2, "beta", -2.25}, {3, "gamma", 0.0}},
      .numbers = {-100, 0, 100, 100000000000LL},
      .labels = {{"env", "prod"}, {"region", "us-east"}},
      .note = std::string("optional-note"),
  };
  const auto schema = rfl::capnproto::to_schema<Envelope>();

  const auto words = rfl::capnproto::write_unpacked(input);
  ASSERT_GT(words.size(), 0u);

  const auto words_with_schema = rfl::capnproto::write_unpacked(input, schema);
  ASSERT_EQ(words_with_schema.size(), words.size());

  // 1. Read from kj::Array<capnp::word> (implicit kj::ArrayPtr conversion)
  {
    const auto res = rfl::capnproto::read_unpacked<Envelope>(words);
    ASSERT_TRUE(res) << res.error().what();
    EXPECT_EQ(*res, input);

    const auto res_schema =
        rfl::capnproto::read_unpacked<Envelope>(words_with_schema, schema);
    ASSERT_TRUE(res_schema) << res_schema.error().what();
    EXPECT_EQ(*res_schema, input);
  }

  // 2. Read from explicit kj::ArrayPtr<const capnp::word>
  {
    const kj::ArrayPtr<const capnp::word> ptr = words.asPtr();
    const auto res = rfl::capnproto::read_unpacked<Envelope>(ptr);
    ASSERT_TRUE(res) << res.error().what();
    EXPECT_EQ(*res, input);

    const auto res_schema =
        rfl::capnproto::read_unpacked<Envelope>(ptr, schema);
    ASSERT_TRUE(res_schema) << res_schema.error().what();
    EXPECT_EQ(*res_schema, input);
  }

  // 3. Read from std::span<const capnp::word> (ContiguousWordContainer)
  {
    const std::span<const capnp::word> span(words.begin(), words.size());
    const auto res = rfl::capnproto::read_unpacked<Envelope>(span);
    ASSERT_TRUE(res) << res.error().what();
    EXPECT_EQ(*res, input);

    const auto res_schema =
        rfl::capnproto::read_unpacked<Envelope>(span, schema);
    ASSERT_TRUE(res_schema) << res_schema.error().what();
    EXPECT_EQ(*res_schema, input);
  }

  // 4. Read from raw (const capnp::word*, size_t)
  {
    const auto res =
        rfl::capnproto::read_unpacked<Envelope>(words.begin(), words.size());
    ASSERT_TRUE(res) << res.error().what();
    EXPECT_EQ(*res, input);

    const auto res_schema = rfl::capnproto::read_unpacked<Envelope>(
        words.begin(), words.size(), schema);
    ASSERT_TRUE(res_schema) << res_schema.error().what();
    EXPECT_EQ(*res_schema, input);
  }
}

TEST(capnproto_unpacked_and_options,
     reader_options_traversal_limit_enforced_and_raised) {
  // Modest ~128 KiB payload (16,384 int64_t = 16,384 words) keeps CI memory
  // lightweight while cleanly exercising limit rejection vs. raising.
  MediumPayload payload;
  payload.words.resize(16'384);
  for (size_t i = 0; i < payload.words.size(); ++i) {
    payload.words[i] = static_cast<int64_t>(i * 3 + 1);
  }

  const auto schema = rfl::capnproto::to_schema<MediumPayload>();
  const auto packed = rfl::capnproto::write(payload);
  const auto unpacked = rfl::capnproto::write_unpacked(payload);
  const std::span<const capnp::word> word_span(unpacked.begin(),
                                               unpacked.size());

  capnp::ReaderOptions low_limit;
  low_limit.traversalLimitInWords = 1024;

  capnp::ReaderOptions raised_limit;
  raised_limit.traversalLimitInWords = 1'000'000;

  // Packed container (with & without schema)
  EXPECT_FALSE(
      rfl::capnproto::read<MediumPayload>(packed, low_limit).has_value());
  EXPECT_FALSE(rfl::capnproto::read<MediumPayload>(packed, schema, low_limit)
                   .has_value());
  {
    const auto ok = rfl::capnproto::read<MediumPayload>(packed, raised_limit);
    ASSERT_TRUE(ok) << ok.error().what();
    EXPECT_EQ(*ok, payload);
  }
  {
    const auto ok =
        rfl::capnproto::read<MediumPayload>(packed, schema, raised_limit);
    ASSERT_TRUE(ok) << ok.error().what();
    EXPECT_EQ(*ok, payload);
  }

  // Packed pointer + size (char*, uint8_t*, std::byte*, with & without schema)
  EXPECT_FALSE(rfl::capnproto::read<MediumPayload>(packed.data(), packed.size(),
                                                   low_limit)
                   .has_value());
  EXPECT_FALSE(rfl::capnproto::read<MediumPayload>(
                   reinterpret_cast<const uint8_t*>(packed.data()),
                   packed.size(), schema, low_limit)
                   .has_value());
  {
    const auto ok = rfl::capnproto::read<MediumPayload>(
        reinterpret_cast<const std::byte*>(packed.data()), packed.size(),
        raised_limit);
    ASSERT_TRUE(ok) << ok.error().what();
    EXPECT_EQ(*ok, payload);
  }

  // Packed std::istream& (with & without schema)
  {
    std::istringstream ss(std::string(packed.data(), packed.size()));
    EXPECT_FALSE(
        rfl::capnproto::read<MediumPayload>(ss, low_limit).has_value());
  }
  {
    std::istringstream ss(std::string(packed.data(), packed.size()));
    EXPECT_FALSE(
        rfl::capnproto::read<MediumPayload>(ss, schema, low_limit).has_value());
  }
  {
    std::istringstream ss(std::string(packed.data(), packed.size()));
    const auto ok = rfl::capnproto::read<MediumPayload>(ss, raised_limit);
    ASSERT_TRUE(ok) << ok.error().what();
    EXPECT_EQ(*ok, payload);
  }
  {
    std::istringstream ss(std::string(packed.data(), packed.size()));
    const auto ok =
        rfl::capnproto::read<MediumPayload>(ss, schema, raised_limit);
    ASSERT_TRUE(ok) << ok.error().what();
    EXPECT_EQ(*ok, payload);
  }

  // Unpacked kj::Array, std::span, and raw pointer + size (with & without
  // schema)
  EXPECT_FALSE(
      rfl::capnproto::read_unpacked<MediumPayload>(unpacked, low_limit)
          .has_value());
  EXPECT_FALSE(
      rfl::capnproto::read_unpacked<MediumPayload>(unpacked, schema, low_limit)
          .has_value());
  EXPECT_FALSE(
      rfl::capnproto::read_unpacked<MediumPayload>(word_span, low_limit)
          .has_value());
  EXPECT_FALSE(rfl::capnproto::read_unpacked<MediumPayload>(
                   unpacked.begin(), unpacked.size(), low_limit)
                   .has_value());
  EXPECT_FALSE(rfl::capnproto::read_unpacked<MediumPayload>(
                   unpacked.begin(), unpacked.size(), schema, low_limit)
                   .has_value());

  {
    const auto ok =
        rfl::capnproto::read_unpacked<MediumPayload>(unpacked, raised_limit);
    ASSERT_TRUE(ok) << ok.error().what();
    EXPECT_EQ(*ok, payload);
  }
  {
    const auto ok = rfl::capnproto::read_unpacked<MediumPayload>(
        word_span, schema, raised_limit);
    ASSERT_TRUE(ok) << ok.error().what();
    EXPECT_EQ(*ok, payload);
  }
  {
    const auto ok = rfl::capnproto::read_unpacked<MediumPayload>(
        unpacked.begin(), unpacked.size(), raised_limit);
    ASSERT_TRUE(ok) << ok.error().what();
    EXPECT_EQ(*ok, payload);
  }
}

TEST(capnproto_unpacked_and_options,
     nested_struct_traversal_limit_returns_error) {
  Envelope input{
      .title = "nested-limit",
      .items = {},
      .numbers = {},
      .labels = {{"a", "one"}, {"b", "two"}},
      .note = std::string("check"),
  };
  for (int32_t i = 0; i < 300; ++i) {
    input.items.push_back(Item{i, "payload_entry_" + std::to_string(i), 1.0});
    input.numbers.push_back(i);
  }

  const auto packed = rfl::capnproto::write(input);
  const auto unpacked = rfl::capnproto::write_unpacked(input);

  capnp::ReaderOptions tight;
  tight.traversalLimitInWords = 16;

  EXPECT_FALSE(rfl::capnproto::read<Envelope>(packed, tight).has_value());
  EXPECT_FALSE(
      rfl::capnproto::read_unpacked<Envelope>(unpacked, tight).has_value());

  capnp::ReaderOptions generous;
  generous.traversalLimitInWords = 1'000'000;

  const auto ok_packed = rfl::capnproto::read<Envelope>(packed, generous);
  ASSERT_TRUE(ok_packed) << ok_packed.error().what();
  EXPECT_EQ(*ok_packed, input);

  const auto ok_unpacked =
      rfl::capnproto::read_unpacked<Envelope>(unpacked, generous);
  ASSERT_TRUE(ok_unpacked) << ok_unpacked.error().what();
  EXPECT_EQ(*ok_unpacked, input);
}

TEST(capnproto_unpacked_and_options, corrupt_and_truncated_unpacked_error) {
  // Empty unpacked word span and raw pointer
  const std::span<const capnp::word> empty_words;
  EXPECT_FALSE(
      rfl::capnproto::read_unpacked<ExternalRecord>(empty_words).has_value());
  EXPECT_FALSE(rfl::capnproto::read_unpacked<ExternalRecord>(
                   static_cast<const capnp::word*>(nullptr), 0)
                   .has_value());
  EXPECT_FALSE(rfl::capnproto::read_unpacked<ExternalRecord>(
                   static_cast<const capnp::word*>(nullptr), 4)
                   .has_value());

  // Truncated unpacked word span
  const auto valid_unpacked = rfl::capnproto::write_unpacked(
      ExternalRecord{.count = 7, .tag = "hello"});
  ASSERT_GT(valid_unpacked.size(), 2u);
  const std::span<const capnp::word> truncated_words(valid_unpacked.begin(), 1);
  EXPECT_FALSE(rfl::capnproto::read_unpacked<ExternalRecord>(truncated_words)
                   .has_value());
}

TEST(capnproto_unpacked_and_options, const_schema_and_const_read_write) {
  const ExternalRecord input{.count = 55, .tag = "const-compat"};
  const auto const_schema = rfl::capnproto::to_schema<const ExternalRecord>();
  capnp::ReaderOptions opts;
  opts.traversalLimitInWords = 100'000;

  // write(s, to_schema<const S>()) & read<const S>
  const auto packed = rfl::capnproto::write(input, const_schema);
  {
    const auto r1 = rfl::capnproto::read<const ExternalRecord>(packed);
    ASSERT_TRUE(r1) << r1.error().what();
    EXPECT_EQ(*r1, input);

    const auto r2 =
        rfl::capnproto::read<const ExternalRecord>(packed, const_schema, opts);
    ASSERT_TRUE(r2) << r2.error().what();
    EXPECT_EQ(*r2, input);

    std::istringstream ss(std::string(packed.data(), packed.size()));
    const auto r3 =
        rfl::capnproto::read<const ExternalRecord>(ss, const_schema, opts);
    ASSERT_TRUE(r3) << r3.error().what();
    EXPECT_EQ(*r3, input);
  }

  // write_unpacked(s, to_schema<const S>()) & read_unpacked<const S>
  const auto unpacked = rfl::capnproto::write_unpacked(input, const_schema);
  {
    const auto r1 = rfl::capnproto::read_unpacked<const ExternalRecord>(unpacked);
    ASSERT_TRUE(r1) << r1.error().what();
    EXPECT_EQ(*r1, input);

    const auto r2 = rfl::capnproto::read_unpacked<const ExternalRecord>(
        unpacked, const_schema, opts);
    ASSERT_TRUE(r2) << r2.error().what();
    EXPECT_EQ(*r2, input);

    const auto r3 = rfl::capnproto::read_unpacked<const ExternalRecord>(
        unpacked.begin(), unpacked.size(), const_schema, opts);
    ASSERT_TRUE(r3) << r3.error().what();
    EXPECT_EQ(*r3, input);
  }
}

TEST(capnproto_unpacked_and_options, external_schema_and_processors) {
  const auto root_name = rfl::capnproto::get_root_name<ExternalRecord>();
  const std::string schema_str =
      "@0xdbb9ad1f14bf0b36;\n\n"
      "struct " +
      root_name +
      " {\n"
      "  count @0 :Int32;\n"
      "  tag @1 :Text;\n"
      "}\n";
  const auto ext_schema =
      rfl::capnproto::Schema<ExternalRecord>::from_string(schema_str);
  ASSERT_TRUE(ext_schema) << ext_schema.error().what();

  const ExternalRecord input{.count = 99, .tag = "ext"};
  const auto words = rfl::capnproto::write_unpacked(input, *ext_schema);
  const auto restored =
      rfl::capnproto::read_unpacked<ExternalRecord>(words, *ext_schema);
  ASSERT_TRUE(restored) << restored.error().what();
  EXPECT_EQ(*restored, input);

  // Processors (AddStructName) with both packed ReaderOptions and unpacked
  // write_unpacked/read_unpacked.
  const auto packed_proc =
      rfl::capnproto::write<rfl::AddStructName<"kind">>(input);
  const auto res_packed_proc =
      rfl::capnproto::read<ExternalRecord, rfl::AddStructName<"kind">>(
          packed_proc, capnp::ReaderOptions{});
  ASSERT_TRUE(res_packed_proc) << res_packed_proc.error().what();
  EXPECT_EQ(*res_packed_proc, input);

  const auto unpacked_proc =
      rfl::capnproto::write_unpacked<rfl::AddStructName<"kind">>(input);
  const auto res_unpacked_proc =
      rfl::capnproto::read_unpacked<ExternalRecord, rfl::AddStructName<"kind">>(
          unpacked_proc);
  ASSERT_TRUE(res_unpacked_proc) << res_unpacked_proc.error().what();
  EXPECT_EQ(*res_unpacked_proc, input);
}

}  // namespace test_unpacked_and_options
