#include <gtest/gtest.h>

#include <cstddef>
#include <cstdint>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <rfl/parsing/find_field_index.hpp>
#include <string>
#include <string_view>

namespace test_field_name_lookup {

struct SmallWithExtra {
  int a = 1;
  rfl::ExtraFields<int> extra;
};

struct SmallStrict {
  int a = 1;
  int b = 2;
};

struct MediumStrict {
  int f0 = 0;
  int f1 = 1;
  int f2 = 2;
  int f3 = 3;
  int f4 = 4;
  int f5 = 5;
};

struct WideWithExtra {
  int f0 = 0;
  int f1 = 1;
  int f2 = 2;
  int f3 = 3;
  int f4 = 4;
  int f5 = 5;
  int f6 = 6;
  int f7 = 7;
  int f8 = 8;
  int f9 = 9;
  rfl::ExtraFields<int> extra;
};

struct WideExtraInMiddle {
  int f0 = 0;
  int f1 = 1;
  rfl::ExtraFields<int> extra;
  int f3 = 3;
  int f4 = 4;
  int f5 = 5;
};

struct WideExtraAtStart {
  rfl::ExtraFields<int> extra;
  int f1 = 1;
  int f2 = 2;
  int f3 = 3;
  int f4 = 4;
  int f5 = 5;
};

struct WideStrict {
  int f0 = 0;
  int f1 = 1;
  int f2 = 2;
  int f3 = 3;
  int f4 = 4;
  int f5 = 5;
  int f6 = 6;
  int f7 = 7;
  int f8 = 8;
  int f9 = 9;
};

struct VariedKeyLengths {
  int a = 0;
  int ab = 0;
  int abc = 0;
  int abcd = 0;
  int abcdefg = 0;
  int abcdefgh = 0;
  int abcdefghi = 0;
  int abcdefghijklmnop = 0;
  int abcdefghijklmnopqrstuvwxyz = 0;
};

struct LongKeys64 {
  int k0 = 0;
  int k_62_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa = 0;
  int k_63_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa = 0;
  int k_64_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa = 0;
  int k_72_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa = 0;
};

struct Wide32 {
  int f00 = 0; int f01 = 0; int f02 = 0; int f03 = 0;
  int f04 = 0; int f05 = 0; int f06 = 0; int f07 = 0;
  int f08 = 0; int f09 = 0; int f10 = 0; int f11 = 0;
  int f12 = 0; int f13 = 0; int f14 = 0; int f15 = 0;
  int f16 = 0; int f17 = 0; int f18 = 0; int f19 = 0;
  int f20 = 0; int f21 = 0; int f22 = 0; int f23 = 0;
  int f24 = 0; int f25 = 0; int f26 = 0; int f27 = 0;
  int f28 = 0; int f29 = 0; int f30 = 0; int f31 = 0;
};

TEST(json, test_view_reader_duplicate_keys_small_and_wide) {
  // Small struct (<= 4 fields, inline linear fold path):
  // First occurrence wins for the struct field; duplicates do NOT fall through
  // to later fields and leave matched == false so NoExtraFields / ExtraFields
  // / default-ignore semantics match > 4 structs identically.
  const auto dup_default_small =
      rfl::json::read<SmallStrict>(R"({"a":10,"b":20,"a":30})").value();
  EXPECT_EQ(dup_default_small.a, 10);
  EXPECT_EQ(dup_default_small.b, 20);

  const auto dup_def_missing_small =
      rfl::json::read<SmallStrict, rfl::DefaultIfMissing>(R"({"a":10,"a":30})")
          .value();
  EXPECT_EQ(dup_def_missing_small.a, 10);
  EXPECT_EQ(dup_def_missing_small.b, 2);

  const auto dup_strict_small =
      rfl::json::read<SmallStrict, rfl::NoExtraFields>(
          R"({"a":10,"b":20,"a":30})");
  EXPECT_FALSE(dup_strict_small.has_value());

  const auto dup_def_small =
      rfl::json::read<SmallStrict, rfl::DefaultIfMissing, rfl::NoExtraFields>(
          R"({"a":10,"a":30})");
  EXPECT_FALSE(dup_def_small.has_value());

  const auto dup_extra_small =
      rfl::json::read<SmallWithExtra>(R"({"a":10,"a":30})").value();
  EXPECT_EQ(dup_extra_small.a, 10);
  EXPECT_EQ(dup_extra_small.extra.at("a"), 30);

  const auto dup_extra_def_small =
      rfl::json::read<SmallWithExtra, rfl::DefaultIfMissing>(
          R"({"a":10,"a":30})")
          .value();
  EXPECT_EQ(dup_extra_def_small.a, 10);
  EXPECT_EQ(dup_extra_def_small.extra.at("a"), 30);

  // Medium struct (5..8 fields, FieldNameLookup hash table + cursor hint)
  const auto ooo_medium =
      rfl::json::read<MediumStrict>(
          R"({"f5":50,"f0":1,"f2":20,"f1":10,"f4":40,"f3":30})")
          .value();
  EXPECT_EQ(ooo_medium.f0, 1);
  EXPECT_EQ(ooo_medium.f3, 30);
  EXPECT_EQ(ooo_medium.f5, 50);

  const auto dup_medium_default =
      rfl::json::read<MediumStrict>(
          R"({"f0":1,"f1":2,"f2":3,"f3":4,"f4":5,"f5":6,"f2":99})")
          .value();
  EXPECT_EQ(dup_medium_default.f2, 3);

  const auto dup_medium_strict =
      rfl::json::read<MediumStrict, rfl::NoExtraFields>(
          R"({"f0":1,"f1":2,"f2":3,"f3":4,"f4":5,"f5":6,"f2":99})");
  EXPECT_FALSE(dup_medium_strict.has_value());

  // Wide struct (> 8 fields, FieldNameLookup hash table + cursor hint)
  const auto dup_default_wide =
      rfl::json::read<WideStrict>(
          R"({"f0":0,"f1":1,"f2":2,"f3":3,"f4":4,"f5":5,"f6":6,"f7":7,"f8":8,"f9":9,"f5":55})")
          .value();
  EXPECT_EQ(dup_default_wide.f5, 5);

  const auto dup_strict_wide = rfl::json::read<WideStrict, rfl::NoExtraFields>(
      R"({"f0":0,"f1":1,"f2":2,"f3":3,"f4":4,"f5":5,"f6":6,"f7":7,"f8":8,"f9":9,"f5":55})");
  EXPECT_FALSE(dup_strict_wide.has_value());

  const auto dup_def_wide =
      rfl::json::read<WideStrict, rfl::DefaultIfMissing, rfl::NoExtraFields>(
          R"({"f5":5,"f5":55})");
  EXPECT_FALSE(dup_def_wide.has_value());

  const auto dup_extra_wide =
      rfl::json::read<WideWithExtra, rfl::DefaultIfMissing>(
          R"({"f5":5,"f5":55,"z":99})")
          .value();
  EXPECT_EQ(dup_extra_wide.f5, 5);
  EXPECT_EQ(dup_extra_wide.extra.at("f5"), 55);
  EXPECT_EQ(dup_extra_wide.extra.at("z"), 99);

  // Out-of-order and interleaved unknown keys exercising cursor hint fallback.
  const auto ooo_wide =
      rfl::json::read<WideStrict>(
          R"({"f9":90,"f0":1,"unknown":123,"f1":10,"f2":20,"f8":80,"f3":30,"f4":40,"f5":50,"f6":60,"f7":70})")
          .value();
  EXPECT_EQ(ooo_wide.f0, 1);
  EXPECT_EQ(ooo_wide.f1, 10);
  EXPECT_EQ(ooo_wide.f5, 50);
  EXPECT_EQ(ooo_wide.f9, 90);
}

TEST(json, test_extra_fields_positions_and_same_name_key) {
  // ExtraFields at end, including a JSON key literally named "extra".
  const auto end_extra =
      rfl::json::read<WideWithExtra>(
          R"({"f0":0,"f1":1,"f2":2,"f3":3,"f4":4,"f5":5,"f6":6,"f7":7,"f8":8,"f9":9,"extra":42,"other":77})")
          .value();
  EXPECT_EQ(end_extra.f9, 9);
  EXPECT_EQ(end_extra.extra.at("extra"), 42);
  EXPECT_EQ(end_extra.extra.at("other"), 77);

  // ExtraFields in the middle (cursor hint must step past pos_extra_fields()).
  const auto mid_in_order =
      rfl::json::read<WideExtraInMiddle>(
          R"({"f0":10,"f1":11,"f3":13,"f4":14,"f5":15,"extra":99,"dyn":100})")
          .value();
  EXPECT_EQ(mid_in_order.f0, 10);
  EXPECT_EQ(mid_in_order.f1, 11);
  EXPECT_EQ(mid_in_order.f3, 13);
  EXPECT_EQ(mid_in_order.f4, 14);
  EXPECT_EQ(mid_in_order.f5, 15);
  EXPECT_EQ(mid_in_order.extra.at("extra"), 99);
  EXPECT_EQ(mid_in_order.extra.at("dyn"), 100);

  const auto mid_default =
      rfl::json::read<WideExtraInMiddle, rfl::DefaultIfMissing>(
          R"({"f0":10,"extra":99,"f3":13,"x":1})")
          .value();
  EXPECT_EQ(mid_default.f0, 10);
  EXPECT_EQ(mid_default.f1, 1);
  EXPECT_EQ(mid_default.f3, 13);
  EXPECT_EQ(mid_default.extra.at("extra"), 99);
  EXPECT_EQ(mid_default.extra.at("x"), 1);

  // ExtraFields at index 0.
  const auto start_extra =
      rfl::json::read<WideExtraAtStart>(
          R"({"f1":1,"f2":2,"f3":3,"f4":4,"f5":5,"extra":7,"foo":8})")
          .value();
  EXPECT_EQ(start_extra.f1, 1);
  EXPECT_EQ(start_extra.f5, 5);
  EXPECT_EQ(start_extra.extra.at("extra"), 7);
  EXPECT_EQ(start_extra.extra.at("foo"), 8);

  const auto start_extra_default =
      rfl::json::read<WideExtraAtStart, rfl::DefaultIfMissing>(
          R"({"extra":7,"f1":11,"f5":55})")
          .value();
  EXPECT_EQ(start_extra_default.f1, 11);
  EXPECT_EQ(start_extra_default.f2, 2);
  EXPECT_EQ(start_extra_default.f5, 55);
  EXPECT_EQ(start_extra_default.extra.at("extra"), 7);
}

TEST(json, test_field_name_lookup_varied_key_lengths) {
  const auto in_order =
      rfl::json::read<VariedKeyLengths>(
          R"({"a":1,"ab":2,"abc":3,"abcd":4,"abcdefg":7,"abcdefgh":8,"abcdefghi":9,"abcdefghijklmnop":16,"abcdefghijklmnopqrstuvwxyz":26})")
          .value();
  EXPECT_EQ(in_order.a, 1);
  EXPECT_EQ(in_order.ab, 2);
  EXPECT_EQ(in_order.abc, 3);
  EXPECT_EQ(in_order.abcd, 4);
  EXPECT_EQ(in_order.abcdefg, 7);
  EXPECT_EQ(in_order.abcdefgh, 8);
  EXPECT_EQ(in_order.abcdefghi, 9);
  EXPECT_EQ(in_order.abcdefghijklmnop, 16);
  EXPECT_EQ(in_order.abcdefghijklmnopqrstuvwxyz, 26);

  const auto reversed =
      rfl::json::read<VariedKeyLengths, rfl::DefaultIfMissing>(
          R"({"abcdefghijklmnopqrstuvwxyz":126,"abcdefghijklmnop":116,"abcdefghi":109,"abcdefgh":108,"abcdefg":107,"abcd":104,"abc":103,"ab":102,"a":101})")
          .value();
  EXPECT_EQ(reversed.a, 101);
  EXPECT_EQ(reversed.abcdefgh, 108);
  EXPECT_EQ(reversed.abcdefghijklmnopqrstuvwxyz, 126);

  // Keys >= 63 chars exercise the saturated bit 63 in len_mask.
  const auto long_keys =
      rfl::json::read<LongKeys64>(
          R"({"k_72_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa":72,)"
          R"("k_64_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa":64,)"
          R"("k_63_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa":63,)"
          R"("k_62_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa":62,)"
          R"("k0":1,)"
          R"("k_72_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb":999})")
          .value();
  EXPECT_EQ(long_keys.k0, 1);
  EXPECT_EQ(
      long_keys.k_62_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa,
      62);
  EXPECT_EQ(
      long_keys.k_63_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa,
      63);
  EXPECT_EQ(
      long_keys.k_64_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa,
      64);
  EXPECT_EQ(
      long_keys
          .k_72_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa,
      72);

  // Wide32 reverse order and unknown keys.
  std::string wide32_rev = "{";
  for (int i = 31; i >= 0; --i) {
    if (i < 31) wide32_rev += ",";
    wide32_rev += "\"f";
    if (i < 10) wide32_rev += "0";
    wide32_rev += std::to_string(i) + "\":" + std::to_string(i * 10);
  }
  wide32_rev += R"(,"missing_a":1,"missing_long_key_name":2})";
  const auto w32 = rfl::json::read<Wide32>(wide32_rev).value();
  EXPECT_EQ(w32.f00, 0);
  EXPECT_EQ(w32.f15, 150);
  EXPECT_EQ(w32.f31, 310);

  // Empty Literal<> specialization compiles cleanly without warnings.
  std::size_t hint = 0;
  EXPECT_EQ(rfl::parsing::FieldNameLookup<rfl::Literal<>>::find("a"), -1);
  EXPECT_EQ(rfl::parsing::FieldNameLookup<rfl::Literal<>>::find_direct("a"),
            -1);
  EXPECT_EQ(
      rfl::parsing::FieldNameLookup<rfl::Literal<>>::find_with_hint("a", hint),
      -1);
}

TEST(json, test_field_name_hash_constexpr_runtime_parity) {
  constexpr std::string_view samples[] = {
      "",
      "a",
      "ab",
      "abc",
      "abcd",
      "abcde",
      "abcdef",
      "abcdefg",
      "abcdefgh",
      "abcdefghi",
      "abcdefghijklmnop",
      "abcdefghijklmnopq",
      "abcdefghijklmnopqrstuvwxyz012345",
      "k_72_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  };
  constexpr std::array<std::uint32_t, 14> ct_hashes = {
      rfl::parsing::field_name_hash(samples[0]),
      rfl::parsing::field_name_hash(samples[1]),
      rfl::parsing::field_name_hash(samples[2]),
      rfl::parsing::field_name_hash(samples[3]),
      rfl::parsing::field_name_hash(samples[4]),
      rfl::parsing::field_name_hash(samples[5]),
      rfl::parsing::field_name_hash(samples[6]),
      rfl::parsing::field_name_hash(samples[7]),
      rfl::parsing::field_name_hash(samples[8]),
      rfl::parsing::field_name_hash(samples[9]),
      rfl::parsing::field_name_hash(samples[10]),
      rfl::parsing::field_name_hash(samples[11]),
      rfl::parsing::field_name_hash(samples[12]),
      rfl::parsing::field_name_hash(samples[13]),
  };

  for (std::size_t i = 0; i < ct_hashes.size(); ++i) {
    // Copy into a dynamic std::string so runtime path executes (not constant
    // folded).
    const std::string dyn(samples[i]);
    const std::uint32_t rt_hash =
        rfl::parsing::field_name_hash(std::string_view(dyn));
    EXPECT_EQ(rt_hash, ct_hashes[i]) << "Mismatch at length " << dyn.size();
  }

  // Direct FieldNameLookup unit checks for empty string, small (<= 4), and > 4.
  using SmallLookup =
      rfl::parsing::FieldNameLookup<rfl::Literal<"", "a", "abcd", "abcdefgh">>;
  EXPECT_EQ(SmallLookup::find(""), 0);
  EXPECT_EQ(SmallLookup::find("a"), 1);
  EXPECT_EQ(SmallLookup::find("abcd"), 2);
  EXPECT_EQ(SmallLookup::find("abcdefgh"), 3);
  EXPECT_EQ(SmallLookup::find("missing"), -1);

  using HashLookup = rfl::parsing::FieldNameLookup<
      rfl::Literal<"", "a", "ab", "abc", "abcd", "abcdefgh",
                   "abcdefghijklmnop", "abcdefghijklmnopq">>;
  std::size_t hint = 0;
  EXPECT_EQ(HashLookup::find_with_hint("", hint), 0);
  EXPECT_EQ(hint, 1u);
  EXPECT_EQ(HashLookup::find_with_hint("a", hint), 1);
  EXPECT_EQ(hint, 2u);
  EXPECT_EQ(HashLookup::find_with_hint("abcdefghijklmnopq", hint), 7);
  EXPECT_EQ(hint, 8u);
  EXPECT_EQ(HashLookup::find_with_hint("not_present", hint), -1);
  EXPECT_EQ(hint, 8u);
  EXPECT_EQ(HashLookup::find_direct("ab"), 2);
  EXPECT_EQ(HashLookup::find("abcd"), 4);
  EXPECT_EQ(HashLookup::find("abcdefgh"), 5);
  EXPECT_EQ(HashLookup::find("abcdefghijklmnop"), 6);
  EXPECT_EQ(HashLookup::find("zz"), -1);

  // _exclude_idx parity across size_ <= 4 and size_ > 4 when a Literal
  // contains duplicate names: skipping index 0 must find the later occurrence
  // in both the linear scan (<= 4) and hash table (> 4) paths.
  using DupExcludeSmall =
      rfl::parsing::FieldNameLookup<rfl::Literal<"extra", "a", "b", "extra">,
                                    0>;
  using DupExcludeWide = rfl::parsing::FieldNameLookup<
      rfl::Literal<"extra", "a", "b", "c", "extra">, 0>;
  EXPECT_EQ(DupExcludeSmall::find_direct("extra"), 3);
  EXPECT_EQ(DupExcludeWide::find_direct("extra"), 4);
  std::size_t small_hint = 0;
  std::size_t wide_hint = 0;
  EXPECT_EQ(DupExcludeSmall::find_with_hint("a", small_hint), 1);
  EXPECT_EQ(small_hint, 2u);
  EXPECT_EQ(DupExcludeWide::find_with_hint("a", wide_hint), 1);
  EXPECT_EQ(wide_hint, 2u);

  // std::string_view(nullptr, 0) must be UB-free across hash, equals, and
  // lookup paths.
  const std::string_view null_sv(nullptr, 0);
  EXPECT_EQ(rfl::parsing::field_name_hash(null_sv),
            rfl::parsing::field_name_hash(std::string_view("")));
  EXPECT_TRUE(rfl::parsing::field_name_equals(null_sv, std::string_view("")));
  EXPECT_TRUE(rfl::parsing::field_name_equals(std::string_view(""), null_sv));
  EXPECT_EQ(SmallLookup::find(null_sv), 0);
  EXPECT_EQ(HashLookup::find(null_sv), 0);

  // Genuine 32-bit field_name_hash collisions and wraparound probing.
  static_assert(rfl::parsing::field_name_hash("k_64865") ==
                rfl::parsing::field_name_hash("k_115960"));
  static_assert(rfl::parsing::field_name_hash("k_68774") ==
                rfl::parsing::field_name_hash("k_137425"));
  using CollisionLookup = rfl::parsing::FieldNameLookup<
      rfl::Literal<"k_64865", "k_115960", "k_68774", "k_137425", "k_0", "k_3",
                   "k_13", "k_17">>;
  EXPECT_EQ(CollisionLookup::find_direct("k_64865"), 0);
  EXPECT_EQ(CollisionLookup::find_direct("k_115960"), 1);
  EXPECT_EQ(CollisionLookup::find_direct("k_68774"), 2);
  EXPECT_EQ(CollisionLookup::find_direct("k_137425"), 3);
  EXPECT_EQ(CollisionLookup::find_direct("k_17"), 7);
  EXPECT_EQ(CollisionLookup::find_direct("k_missing"), -1);

  // Zero-overhead EBO cursor check: size_ <= 4 views pay no cursor size.
  using SmallView = decltype(rfl::to_view(std::declval<SmallStrict&>()));
  using WideView = decltype(rfl::to_view(std::declval<MediumStrict&>()));
  using SmallReader =
      rfl::parsing::ViewReader<rfl::json::Reader, rfl::json::Writer, SmallView,
                               rfl::Processors<>>;
  using WideReader =
      rfl::parsing::ViewReader<rfl::json::Reader, rfl::json::Writer, WideView,
                               rfl::Processors<>>;
  static_assert(sizeof(SmallReader) == 5 * sizeof(void*));
  static_assert(sizeof(WideReader) == 5 * sizeof(void*) + sizeof(std::size_t));
}

struct Size5ExtraStart {
  rfl::ExtraFields<int> extra;
  int a = 0;
  int b = 0;
  int c = 0;
  int d = 0;
};

struct Size5ExtraMid {
  int a = 0;
  int b = 0;
  rfl::ExtraFields<int> extra;
  int c = 0;
  int d = 0;
};

struct Size5ExtraEnd {
  int a = 0;
  int b = 0;
  int c = 0;
  int d = 0;
  rfl::ExtraFields<int> extra;
};

TEST(json, test_size5_extra_fields_boundary_positions) {
  const auto s =
      rfl::json::read<Size5ExtraStart>(
          R"({"a":1,"b":2,"c":3,"d":4,"extra":10,"z":20})")
          .value();
  EXPECT_EQ(s.a, 1);
  EXPECT_EQ(s.d, 4);
  EXPECT_EQ(s.extra.at("extra"), 10);
  EXPECT_EQ(s.extra.at("z"), 20);

  const auto m =
      rfl::json::read<Size5ExtraMid>(
          R"({"a":1,"b":2,"c":3,"d":4,"extra":11,"z":21})")
          .value();
  EXPECT_EQ(m.b, 2);
  EXPECT_EQ(m.c, 3);
  EXPECT_EQ(m.extra.at("extra"), 11);
  EXPECT_EQ(m.extra.at("z"), 21);

  const auto e =
      rfl::json::read<Size5ExtraEnd>(
          R"({"a":1,"b":2,"c":3,"d":4,"extra":12,"z":22})")
          .value();
  EXPECT_EQ(e.a, 1);
  EXPECT_EQ(e.d, 4);
  EXPECT_EQ(e.extra.at("extra"), 12);
  EXPECT_EQ(e.extra.at("z"), 22);
}

}  // namespace test_field_name_lookup
