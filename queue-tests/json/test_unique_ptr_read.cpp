#include <gtest/gtest.h>

#include <memory>
#include <rfl/json/read.hpp>
#include <string>
#include <utility>

namespace {

struct Payload {
  static inline int live = 0;
  static inline int calls = 0;

  explicit Payload(int n) : value(std::make_unique<int>(n)) { ++live; }
  Payload(Payload&& other) noexcept
      : value(std::move(other.value)), moves(other.moves + 1) {
    ++live;
  }
  ~Payload() { --live; }

  static rfl::Result<Payload> from_json_obj(rfl::json::InputVarType obj) {
    ++calls;
    const auto n = rfl::json::read<int>(obj);
    if (!n) return rfl::error(n.error());
    if (*n < 0) return rfl::error("negative payload");
    return Payload(*n);
  }

  std::unique_ptr<int> value;
  int moves = 0;
};

TEST(UniquePtrRead, MovesOnceFromElementResultIntoOwnedObject) {
  Payload::calls = 0;
  auto result = rfl::json::read<std::unique_ptr<Payload>>("42");
  ASSERT_TRUE(result && *result && (*result)->value);
  EXPECT_EQ(*(*result)->value, 42);
  // One move into the custom constructor's Result, one into the allocation.
  EXPECT_EQ((*result)->moves, 2);
  EXPECT_EQ(Payload::calls, 1);
  EXPECT_EQ(Payload::live, 1);
  result->reset();
  EXPECT_EQ(Payload::live, 0);
}

TEST(UniquePtrRead, NullAndInvalidJsonSkipCustomConstructor) {
  Payload::calls = 0;
  const auto empty = rfl::json::read<std::unique_ptr<Payload>>("null");
  ASSERT_TRUE(empty);
  EXPECT_EQ(*empty, nullptr);
  EXPECT_FALSE(rfl::json::read<std::unique_ptr<Payload>>("{"));
  EXPECT_EQ(Payload::calls, 0);
  EXPECT_EQ(Payload::live, 0);
}

TEST(UniquePtrRead, PropagatesElementErrors) {
  Payload::calls = 0;
  const auto rejected = rfl::json::read<std::unique_ptr<Payload>>("-1");
  ASSERT_FALSE(rejected);
  EXPECT_EQ(rejected.error().what(), "negative payload");

  const auto wrong = rfl::json::read<std::unique_ptr<Payload>>("[]");
  const auto expected = rfl::json::read<int>("[]");
  ASSERT_FALSE(wrong);
  ASSERT_FALSE(expected);
  EXPECT_EQ(wrong.error().what(), expected.error().what());
  EXPECT_EQ(Payload::calls, 2);
  EXPECT_EQ(Payload::live, 0);
}

struct CopyOnly {
  using ReflectionType = int;
  explicit CopyOnly(int n) : value(n) {}
  CopyOnly(const CopyOnly& other)
      : value(other.value), copies(other.copies + 1) {}

  int value;
  int copies = 0;
};

TEST(UniquePtrRead, CopyOnlyAndQualifiedPointees) {
  const auto copy = rfl::json::read<std::unique_ptr<CopyOnly>>("17");
  ASSERT_TRUE(copy && *copy);
  EXPECT_EQ((*copy)->value, 17);
  EXPECT_EQ((*copy)->copies, 2);

  const auto immutable = rfl::json::read<std::unique_ptr<const CopyOnly>>("18");
  ASSERT_TRUE(immutable && *immutable);
  EXPECT_EQ((*immutable)->value, 18);
  EXPECT_EQ((*immutable)->copies, 2);

  const auto cv = rfl::json::read<std::unique_ptr<const volatile int>>("19");
  ASSERT_TRUE(cv && *cv);
  EXPECT_EQ(**cv, 19);
}

struct Cached {
  std::string value;
};

}  // namespace

template <>
struct rfl::parsing::Parser<rfl::json::Reader, rfl::json::Writer, Cached,
                            rfl::Processors<>> {
  static const rfl::Result<Cached>& read(const rfl::json::Reader&,
                                         const rfl::json::InputVarType&) {
    static const rfl::Result<Cached> cached = Cached{"preserved"};
    return cached;
  }
};

TEST(UniquePtrRead, CopiesBorrowedCustomParserResult) {
  const auto a = rfl::json::read<std::unique_ptr<Cached>>("1");
  const auto b = rfl::json::read<std::unique_ptr<Cached>>("1");
  ASSERT_TRUE(a && *a && b && *b);
  EXPECT_EQ((*a)->value, "preserved");
  EXPECT_EQ((*b)->value, "preserved");
  EXPECT_NE(a->get(), b->get());
}
