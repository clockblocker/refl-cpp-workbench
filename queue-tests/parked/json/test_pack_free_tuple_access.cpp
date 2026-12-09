#include <gtest/gtest.h>

#include <cstddef>
#include <optional>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <string>
#include <tuple>
#include <type_traits>
#include <utility>
#include <vector>

namespace test_pack_free_tuple_access {

namespace {

struct InnerFlat {
  int a = 1;
  std::string b = "flat";
};

struct FlattenedRecord {
  rfl::Flatten<InnerFlat> inner;
  double c = 3.5;
};

struct WithExtraFields {
  int id = 0;
  std::string name;
  rfl::ExtraFields<std::string> extra;
};

struct WithDefaults {
  int id = 10;
  rfl::DefaultVal<std::string> label = std::string("default_label");
  std::optional<double> score;
};

struct NonTrivialTracked {
  inline static int alive = 0;
  std::string payload;

  NonTrivialTracked() : payload("init") { ++alive; }
  explicit NonTrivialTracked(std::string _p) : payload(std::move(_p)) {
    ++alive;
  }
  NonTrivialTracked(const NonTrivialTracked& _o) : payload(_o.payload) {
    ++alive;
  }
  NonTrivialTracked(NonTrivialTracked&& _o) noexcept
      : payload(std::move(_o.payload)) {
    ++alive;
  }
  NonTrivialTracked& operator=(const NonTrivialTracked&) = default;
  NonTrivialTracked& operator=(NonTrivialTracked&&) noexcept = default;
  ~NonTrivialTracked() { --alive; }
};

struct PartialFailRecord {
  NonTrivialTracked first;
  int must_be_int = 0;
  NonTrivialTracked third;
};

#define PFTA_BLOCK_8(P)                 \
  int f_##P##_0 = 1;                    \
  double f_##P##_1 = 2.5;               \
  bool f_##P##_2 = true;                \
  std::string f_##P##_3 = "s_" #P;      \
  std::optional<int> f_##P##_4 = 7;     \
  int f_##P##_5 = 3;                    \
  double f_##P##_6 = 4.25;              \
  std::string f_##P##_7 = "t_" #P;

struct Wide64 {
  PFTA_BLOCK_8(a)
  PFTA_BLOCK_8(b)
  PFTA_BLOCK_8(c)
  PFTA_BLOCK_8(d)
  PFTA_BLOCK_8(e)
  PFTA_BLOCK_8(f)
  PFTA_BLOCK_8(g)
  PFTA_BLOCK_8(h)
};

#undef PFTA_BLOCK_8

struct EmptyStruct {};

}  // namespace

TEST(PackFreeTupleAccess, tuple_apply_concat_make_from_tuple_and_public_get) {
  auto empty = rfl::Tuple<>();
  EXPECT_EQ(rfl::apply([]() { return 42; }, empty), 42);
  auto empty_made = rfl::make_from_tuple<EmptyStruct>(empty);
  static_cast<void>(empty_made);

  auto t1 = rfl::make_tuple(10, std::string("hi"));
  auto t2 = rfl::make_tuple(2.5, true);

  // Public rfl::get, std::get, and Tuple::get remain intact.
  EXPECT_EQ(rfl::get<0>(t1), 10);
  EXPECT_EQ(std::get<1>(t1), "hi");
  EXPECT_EQ(t2.get<0>(), 2.5);
  EXPECT_TRUE(t2.get<1>());

  const auto& ct1 = t1;
  EXPECT_EQ(std::get<0>(ct1), 10);
  EXPECT_EQ(rfl::get<1>(ct1), "hi");

  // Mutable apply mutates elements in place.
  rfl::apply([](int& x, std::string& s) {
    x += 5;
    s += "!";
  }, t1);
  EXPECT_EQ(rfl::get<0>(t1), 15);
  EXPECT_EQ(rfl::get<1>(t1), "hi!");

  // Move concat + move apply.
  auto cat = rfl::tuple_cat(std::move(t1), std::move(t2));
  const auto sum = rfl::apply(
      [](int x, std::string&& s, double d, bool b) {
        return static_cast<double>(x) + static_cast<double>(s.size()) + d +
               (b ? 1.0 : 0.0);
      },
      std::move(cat));
  EXPECT_DOUBLE_EQ(sum, 21.5);
}

TEST(PackFreeTupleAccess, named_tuple_apply_value_category_and_ops) {
  auto nt = rfl::make_named_tuple(rfl::make_field<"x">(1),
                                  rfl::make_field<"y">(std::string("abc")),
                                  rfl::make_field<"z">(2.5));

  // NamedTuple::apply must deliver const lvalue references to each Field.
  std::size_t visited = 0;
  std::string names;
  nt.apply([&](auto&& field) {
    static_assert(std::is_lvalue_reference_v<decltype(field)>);
    static_assert(std::is_const_v<std::remove_reference_t<decltype(field)>>);
    ++visited;
    names += std::string(field.name());
  });
  EXPECT_EQ(visited, 3u);
  EXPECT_EQ(names, "xyz");

  // Public rfl::get<I> / rfl::get<"name"> still work via Getter.
  EXPECT_EQ(rfl::get<0>(nt), 1);
  EXPECT_EQ(rfl::get<"y">(nt), "abc");
  rfl::get<0>(nt) = 99;
  EXPECT_EQ(nt.get<0>(), 99);

  // replace() and reordered NamedTuple conversion (retrieve_fields).
  const auto replaced = nt.replace(rfl::make_field<"y">(std::string("xyz")));
  EXPECT_EQ(rfl::get<"y">(replaced), "xyz");
  EXPECT_EQ(rfl::get<"x">(replaced), 99);

  using Reordered = rfl::NamedTuple<rfl::Field<"z", double>,
                                    rfl::Field<"x", int>,
                                    rfl::Field<"y", std::string>>;
  const Reordered reordered(replaced);
  EXPECT_DOUBLE_EQ(rfl::get<"z">(reordered), 2.5);
  EXPECT_EQ(rfl::get<"x">(reordered), 99);
  EXPECT_EQ(rfl::get<"y">(reordered), "xyz");
}

TEST(PackFreeTupleAccess, to_view_flatten_extra_fields_and_roundtrips) {
  FlattenedRecord flat{.inner = InnerFlat{.a = 7, .b = "hello"}, .c = 9.25};
  const auto flat_json = rfl::json::write(flat);
  const auto flat_back = rfl::json::read<FlattenedRecord>(flat_json).value();
  EXPECT_EQ(flat_back.inner.value().a, 7);
  EXPECT_EQ(flat_back.inner.value().b, "hello");
  EXPECT_DOUBLE_EQ(flat_back.c, 9.25);

  const auto flat_nt = rfl::to_named_tuple(flat);
  const auto flat_from_nt = rfl::from_named_tuple<FlattenedRecord>(flat_nt);
  EXPECT_EQ(flat_from_nt.inner.value().a, 7);
  EXPECT_EQ(flat_from_nt.inner.value().b, "hello");

  // ExtraFields + NoFieldNames + DefaultIfMissing + schema.
  const auto extra_in = R"({"id":3,"name":"n","k1":"v1","k2":"v2"})";
  const auto extra_val = rfl::json::read<WithExtraFields>(extra_in).value();
  EXPECT_EQ(extra_val.id, 3);
  EXPECT_EQ(extra_val.name, "n");
  EXPECT_EQ(extra_val.extra.size(), 2u);

  const auto def_val =
      rfl::json::read<WithDefaults, rfl::DefaultIfMissing>(R"({"id":5})")
          .value();
  EXPECT_EQ(def_val.id, 5);
  EXPECT_EQ(def_val.label.value(), "default_label");
  EXPECT_FALSE(def_val.score.has_value());

  const auto stripped_json =
      rfl::json::write<rfl::NoFieldNames>(WithDefaults{});
  const auto stripped_back =
      rfl::json::read<WithDefaults, rfl::NoFieldNames>(stripped_json).value();
  EXPECT_EQ(stripped_back.id, 10);
  EXPECT_EQ(stripped_back.label.value(), "default_label");

  const auto stripped_def =
      rfl::json::read<WithDefaults, rfl::NoFieldNames, rfl::DefaultIfMissing>(
          stripped_json)
          .value();
  EXPECT_EQ(stripped_def.id, 10);

  const auto schema = rfl::json::to_schema<WithDefaults>();
  EXPECT_NE(schema.find("default_label"), std::string::npos);
}

TEST(PackFreeTupleAccess, tuple_parser_reader_and_partial_destructor_cleanup) {
  // rfl::Tuple and std::tuple parsing + writing + missing optional elements.
  using RflTup = rfl::Tuple<int, std::string, std::optional<double>>;
  const auto rfl_json = rfl::json::write(RflTup(1, "two", 3.5));
  const auto rfl_back = rfl::json::read<RflTup>(rfl_json).value();
  EXPECT_EQ(rfl::get<0>(rfl_back), 1);
  EXPECT_EQ(rfl::get<1>(rfl_back), "two");
  EXPECT_DOUBLE_EQ(rfl::get<2>(rfl_back).value(), 3.5);

  const auto rfl_partial = rfl::json::read<RflTup>(R"([4,"four"])").value();
  EXPECT_EQ(rfl::get<0>(rfl_partial), 4);
  EXPECT_EQ(rfl::get<1>(rfl_partial), "four");
  EXPECT_FALSE(rfl::get<2>(rfl_partial).has_value());

  using StdTup = std::tuple<int, std::string, std::optional<int>>;
  const auto std_back = rfl::json::read<StdTup>(R"([9,"nine"])").value();
  EXPECT_EQ(std::get<0>(std_back), 9);
  EXPECT_EQ(std::get<1>(std_back), "nine");
  EXPECT_FALSE(std::get<2>(std_back).has_value());

  // Failed parse must destroy already-constructed non-trivial fields.
  NonTrivialTracked::alive = 0;
  {
    const auto bad = rfl::json::read<PartialFailRecord>(
        R"({"first":{"payload":"ok"},"must_be_int":"nope","third":{"payload":"z"}})");
    EXPECT_FALSE(bad.has_value());
  }
  EXPECT_EQ(NonTrivialTracked::alive, 0);

  // Failed rfl::Tuple parse must destroy already-constructed prefix elements.
  {
    const auto bad_tup = rfl::json::read<rfl::Tuple<NonTrivialTracked, int>>(
        R"([{"payload":"ok"},"nope"])");
    EXPECT_FALSE(bad_tup.has_value());
  }
  EXPECT_EQ(NonTrivialTracked::alive, 0);
}

TEST(PackFreeTupleAccess, wide_64_roundtrip_view_apply_and_schema) {
  Wide64 rec{};
  rec.f_h_7 = "updated";
  const auto json = rfl::json::write(rec);
  auto decoded = rfl::json::read<Wide64>(json).value();
  EXPECT_EQ(decoded.f_h_7, "updated");

  const auto view = rfl::to_view(decoded);
  std::size_t count = 0;
  view.apply([&](const auto&) { ++count; });
  EXPECT_EQ(count, 64u);

  const auto schema = rfl::json::to_schema<Wide64>();
  EXPECT_NE(schema.find("f_h_7"), std::string::npos);
}

}  // namespace test_pack_free_tuple_access
