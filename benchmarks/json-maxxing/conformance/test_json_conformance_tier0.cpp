// Tier 0 External JSON Conformance & OSS Torture Guard Suite (Issue #103)
//
// Inline C++20 conformance, guard-page, IEEE-754, OSS/JSON-RPC 2.0, and
// Waves 1-4 regression suite targeting exact parity with bundled yyjson 0.12.0
// (_flag == 0). Designed to run in < 50 ms and pass cleanly under ASan + UBSan.

#include "conformance_harness.hpp"

#include <rfl.hpp>
#include <rfl/json.hpp>

#include <array>
#include <bit>
#include <clocale>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <functional>
#include <istream>
#include <limits>
#include <map>
#include <memory>
#include <optional>
#include <span>
#include <sstream>
#include <stdexcept>
#include <streambuf>
#include <string>
#include <string_view>
#include <tuple>
#include <type_traits>
#include <unordered_map>
#include <utility>
#include <variant>
#include <vector>

#if defined(__unix__) || defined(__APPLE__)
#include <sys/mman.h>
#include <unistd.h>
#define RFL_CONFORMANCE_HAS_POSIX_MMAP 1
#else
#define RFL_CONFORMANCE_HAS_POSIX_MMAP 0
#endif

namespace rfl_conformance_tier0 {

using namespace rfl_conformance;

// ===========================================================================
// Shared helpers & differential comparison utilities
// ===========================================================================

inline void check_generic_parity(TestContext& _ctx,
                                 const std::string_view _json,
                                 const std::string& _label,
                                 const std::optional<bool> _expected_ok =
                                     std::nullopt) {
  const auto dir = rfl::json::read<rfl::Generic>(_json);
  const auto ora = read_oracle_yyjson_flag0<rfl::Generic>(_json);

  if (_expected_ok.has_value()) {
    CONF_CHECK(_ctx, ora.has_value() == *_expected_ok,
               _label + ": oracle accept=" + (ora ? "1" : "0") +
                   " expected=" + (*_expected_ok ? "1" : "0") +
                   " payload=" + preview_bytes(_json, 64));
  }
  CONF_CHECK(_ctx, dir.has_value() == ora.has_value(),
             _label + ": direct accept=" + (dir ? "1" : "0") +
                 " vs oracle accept=" + (ora ? "1" : "0") +
                 (dir ? "" : (" dir_err=" + dir.error().what())) +
                 (ora ? "" : (" ora_err=" + ora.error().what())) +
                 " payload=" + preview_bytes(_json, 64));
  if (dir && ora) {
    std::string diff;
    CONF_CHECK(_ctx, generic_equal_exact(*dir, *ora, diff),
               _label + ": generic value diff: " + diff);
    const std::string w_dir = rfl::json::write(*dir);
    const std::string w_ora = write_oracle_yyjson_flag0(*ora);
    CONF_CHECK(_ctx, w_dir == w_ora,
               _label + ": write parity mismatch: dir=\"" +
                   preview_bytes(w_dir, 64) + "\" vs ora=\"" +
                   preview_bytes(w_ora, 64) + "\"");
  }
}

template <class T, class... Ps>
void check_typed_parity(TestContext& _ctx, const std::string_view _json,
                        const std::string& _label) {
  const auto dir = rfl::json::read<T, Ps...>(_json);
  const auto ora = read_oracle_yyjson_flag0<T, Ps...>(_json);
  CONF_CHECK(_ctx, dir.has_value() == ora.has_value(),
             _label + ": accept mismatch (dir=" + (dir ? "1" : "0") +
                 ", ora=" + (ora ? "1" : "0") + ")" +
                 (dir ? "" : (" dir_err=" + dir.error().what())) +
                 (ora ? "" : (" ora_err=" + ora.error().what())));
  if (dir && ora) {
    const std::string w_dir = rfl::json::write<Ps...>(*dir);
    const std::string w_ora = write_oracle_yyjson_flag0<Ps...>(*ora);
    CONF_CHECK(_ctx, w_dir == w_ora,
               _label + ": typed write mismatch: dir=\"" +
                   preview_bytes(w_dir, 64) + "\" vs ora=\"" +
                   preview_bytes(w_ora, 64) + "\"");
  }
}

struct SimpleSkipTarget {
  int a = 0;
};

struct AltSkipTarget {
  std::string other;
};

struct NestedSkipTarget {
  SimpleSkipTarget inner;
  std::string tag;
};

struct TaggedSkipA {
  using Tag = rfl::Literal<"ArmA">;
  int a = 0;
};

struct TaggedSkipB {
  using Tag = rfl::Literal<"ArmB">;
  std::string s;
};

using TaggedSkipUnion = rfl::TaggedUnion<"kind", TaggedSkipA, TaggedSkipB>;

struct EscapedKeyStruct {
  std::string name;
  rfl::Rename<"caf\xc3\xa9", int> cafe = 0;
};

// ===========================================================================
// Module 1: All 35 nst/JSONTestSuite i_* cases vs yyjson 0.12.0 (_flag == 0)
// Truth table: 6 ACCEPT, 29 REJECT.
// ===========================================================================

void test_json_test_suite_35_i_cases(TestContext& _ctx) {
  struct ICase {
    const char* name;
    std::string payload;
    bool expected_accept;
  };

  auto sv_bytes = [](const char* p, std::size_t n) {
    return std::string(p, n);
  };

  const std::string huge_exp =
      "[0.4e006699999999999999999999999999999999999999999999999999999999999999"
      "99999999999999999999999999999999999999999999999999999969999999006]";
  const std::string nested_500 =
      std::string(500, '[') + std::string(500, ']');

  const std::vector<ICase> cases = {
      // 6 ACCEPT cases
      {"i_number_double_huge_neg_exp.json", "[123.456e-789]", true},
      {"i_number_real_underflow.json", "[123e-10000000]", true},
      {"i_number_too_big_pos_int.json", "[100000000000000000000]", true},
      {"i_number_too_big_neg_int.json", "[-123123123123123123123123123123]",
       true},
      {"i_number_very_big_negative_int.json",
       "[-237462374673276894279832749832423479823246327846]", true},
      {"i_structure_500_nested_arrays.json", nested_500, true},

      // 5 double overflow REJECT cases
      {"i_number_huge_exp.json", huge_exp, false},
      {"i_number_neg_int_huge_exp.json", "[-1e+9999]", false},
      {"i_number_pos_double_huge_exp.json", "[1.5e+9999]", false},
      {"i_number_real_neg_overflow.json", "[-123123e100000]", false},
      {"i_number_real_pos_overflow.json", "[123123e100000]", false},

      // 1 object key lone surrogate REJECT case
      {"i_object_key_lone_2nd_surrogate.json", R"({"\uDFAA":0})", false},

      // 9 string surrogate REJECT cases
      {"i_string_1st_surrogate_but_2nd_missing.json", R"(["\uDADA"])", false},
      {"i_string_1st_valid_surrogate_2nd_invalid.json", R"(["\uD888\u1234"])",
       false},
      {"i_string_incomplete_surrogate_and_escape_valid.json", R"(["\uD800\n"])",
       false},
      {"i_string_incomplete_surrogate_pair.json", R"(["\uDd1ea"])", false},
      {"i_string_incomplete_surrogates_escape_valid.json",
       R"(["\uD800\uD800\n"])", false},
      {"i_string_invalid_lonely_surrogate.json", R"(["\ud800"])", false},
      {"i_string_invalid_surrogate.json", R"(["\ud800abc"])", false},
      {"i_string_inverted_surrogates_U+1D11E.json", R"(["\uDd1e\uD834"])",
       false},
      {"i_string_lone_second_surrogate.json", R"(["\uDFAA"])", false},

      // 10 invalid/overlong/truncated/latin-1 UTF-8 REJECT cases
      {"i_string_UTF8_surrogate_U+D800.json", sv_bytes("[\"\xed\xa0\x80\"]", 7),
       false},
      {"i_string_UTF-8_invalid_sequence.json",
       sv_bytes("[\"\xe6\x97\xa5\xd1\x88\xfa\"]", 10), false},
      {"i_string_invalid_utf-8.json", sv_bytes("[\"\xff\"]", 5), false},
      {"i_string_iso_latin_1.json", sv_bytes("[\"\xe9\"]", 5), false},
      {"i_string_lone_utf8_continuation_byte.json", sv_bytes("[\"\x81\"]", 5),
       false},
      {"i_string_not_in_unicode_range.json",
       sv_bytes("[\"\xf4\xbf\xbf\xbf\"]", 8), false},
      {"i_string_overlong_sequence_2_bytes.json", sv_bytes("[\"\xc0\xaf\"]", 6),
       false},
      {"i_string_overlong_sequence_6_bytes.json",
       sv_bytes("[\"\xfc\x83\xbf\xbf\xbf\xbf\"]", 10), false},
      {"i_string_overlong_sequence_6_bytes_null.json",
       sv_bytes("[\"\xfc\x80\x80\x80\x80\x80\"]", 10), false},
      {"i_string_truncated-utf-8.json", sv_bytes("[\"\xe0\xff\"]", 6), false},

      // 3 UTF-16 REJECT cases (with embedded NUL bytes)
      {"i_string_UTF-16LE_with_BOM.json",
       sv_bytes("\xff\xfe[\x00\"\x00\xe9\x00\"\x00]\x00", 12), false},
      {"i_string_utf16BE_no_BOM.json",
       sv_bytes("\x00[\x00\"\x00\xe9\x00\"\x00]", 10), false},
      {"i_string_utf16LE_no_BOM.json",
       sv_bytes("[\x00\"\x00\xe9\x00\"\x00]\x00", 10), false},

      // 1 UTF-8 BOM REJECT case (exposes H1 if YYJSON_READ_ALLOW_BOM is used)
      {"i_structure_UTF-8_BOM_empty_object.json", sv_bytes("\xef\xbb\xbf{}", 5),
       false},
  };

  CONF_CHECK(_ctx, cases.size() == 35u, "expected 35 JSONTestSuite i_* cases");
  std::size_t n_accept = 0;
  std::size_t n_reject = 0;
  for (const auto& c : cases) {
    if (c.expected_accept) {
      ++n_accept;
    } else {
      ++n_reject;
    }
    check_generic_parity(_ctx, c.payload, c.name, c.expected_accept);
  }
  CONF_CHECK(_ctx, n_accept == 6u && n_reject == 29u,
             "expected 6 accept / 29 reject truth table");

  // Also cross-check numeric & string i_* cases through typed direct readers.
  for (std::size_t i = 0; i < 11; ++i) {
    check_typed_parity<std::vector<double>>(_ctx, cases[i].payload,
                                            std::string("vec_double:") +
                                                cases[i].name);
    check_typed_parity<std::vector<std::int64_t>>(_ctx, cases[i].payload,
                                                  std::string("vec_i64:") +
                                                      cases[i].name);
    check_typed_parity<std::vector<std::uint64_t>>(_ctx, cases[i].payload,
                                                   std::string("vec_u64:") +
                                                       cases[i].name);
  }
  check_typed_parity<std::map<std::string, int>>(
      _ctx, cases[11].payload, "map_i_object_key_lone_2nd_surrogate");
  for (std::size_t i = 12; i < 34; ++i) {
    check_typed_parity<std::vector<std::string>>(_ctx, cases[i].payload,
                                                 std::string("vec_str:") +
                                                     cases[i].name);
  }
  check_typed_parity<std::map<std::string, int>>(
      _ctx, cases[34].payload, "map_i_structure_UTF8_BOM_empty_object");
}

// ===========================================================================
// Module 2: simdjson / daw_json_link malformed-inside-skipped-field matrix
//           + escaped keys, embedded NUL, NFC/NFD, empty keys
// ===========================================================================

void test_malformed_inside_skipped_fields(TestContext& _ctx) {
  const std::vector<std::pair<const char*, std::string>> malformed_vals = {
      {"obj_double_colon", R"({"k":"v":1})"},
      {"arr_colon_inside", R"({"a":["v":1]})"},
      {"obj_missing_val", R"({"a":,"x":1})"},
      {"arr_double_comma", R"({"a":[1,,2]})"},
      {"obj_missing_comma", R"({"a":"x" true})"},
      {"mismatch_arr_obj", R"([{]})"},
      {"mismatch_obj_arr", R"({[}])"},
      {"arr_space_sep", R"([1 2])"},
      {"number_overflow_1e9999", "1e9999"},
      {"leading_zero", "01"},
      {"trailing_dot", "1."},
      {"truncated_true", "tru"},
      {"raw_ctrl_0x01", std::string("\"\x01\"", 3)},
      {"lone_surrogate", R"("\uD800")"},
      {"invalid_utf8_0xff", std::string("\"\xff\"", 3)},
      {"bare_nan", "NaN"},
      {"bare_infinity", "Infinity"},
      {"trailing_comma_arr", "[1,2,]"},
      {"trailing_comma_obj", R"({"x":1,})"},
      {"c_comment", "/*c*/1"},
      {"bad_hex_escape", R"("\u004g")"},
      {"bare_minus", "-"},
  };

  for (const auto& [name, bad_val] : malformed_vals) {
    // 1. Unknown field BEFORE mapped field
    const std::string before = R"({"skip":)" + bad_val + R"(,"a":1})";
    check_typed_parity<SimpleSkipTarget>(_ctx, before,
                                         std::string("before:") + name);
    CONF_CHECK(_ctx, !rfl::json::read<SimpleSkipTarget>(before).has_value(),
               std::string("before must reject: ") + name);

    // 2. Unknown field AFTER mapped field
    const std::string after = R"({"a":1,"skip":)" + bad_val + "}";
    check_typed_parity<SimpleSkipTarget>(_ctx, after,
                                         std::string("after:") + name);
    CONF_CHECK(_ctx, !rfl::json::read<SimpleSkipTarget>(after).has_value(),
               std::string("after must reject: ") + name);

    // 3. Inside nested struct
    const std::string nested =
        R"({"inner":)" + before + R"(,"tag":"ok"})";
    check_typed_parity<NestedSkipTarget>(_ctx, nested,
                                         std::string("nested:") + name);

    // 4. Inside array of structs
    const std::string in_arr = R"([{"a":1},)" + after + "]";
    check_typed_parity<std::vector<SimpleSkipTarget>>(
        _ctx, in_arr, std::string("array:") + name);

    // 5. Inside untagged variant & TaggedUnion
    check_typed_parity<std::variant<SimpleSkipTarget, AltSkipTarget>>(
        _ctx, before, std::string("variant:") + name);
    const std::string in_tu =
        R"({"kind":"ArmA","skip":)" + bad_val + R"(,"a":1})";
    check_typed_parity<TaggedSkipUnion>(_ctx, in_tu,
                                        std::string("tagged_union:") + name);
  }

  // Missing comma between skipped scalar and next key
  check_typed_parity<SimpleSkipTarget>(_ctx, R"({"skip":1 "a":1})",
                                       "missing_comma_after_skip");

  // Decoy delimiters inside VALID skipped strings MUST accept & match oracle.
  const std::vector<std::string> valid_decoys = {
      R"({"skip":{"c":"\"}\n[{]:,\\"},"a":1})",
      R"({"skip":"\\\\","a":2})",
      R"({"skip":"\\\"}\"]","a":3})",
      R"({"a":4,"skip":["{","}","[","]",":",",","\\\""]})",
  };
  for (std::size_t i = 0; i < valid_decoys.size(); ++i) {
    const auto r = rfl::json::read<SimpleSkipTarget>(valid_decoys[i]);
    CONF_CHECK(_ctx, r.has_value() && r->a == static_cast<int>(i + 1),
               "valid decoy rejected idx=" + std::to_string(i));
    check_typed_parity<SimpleSkipTarget>(_ctx, valid_decoys[i],
                                         "decoy_" + std::to_string(i));
  }

  // Escaped keys, embedded \u0000, trailing NUL, empty keys, Unicode Rename, NFC/NFD
  check_typed_parity<EscapedKeyStruct>(
      _ctx, R"({"\u006eame":"ok","caf\u00e9":7})", "escaped_struct_keys");
  check_typed_parity<EscapedKeyStruct>(
      _ctx, R"({"name":"1","\u006eame":"2","caf\u00e9":3})",
      "escaped_duplicate_struct_key");
  check_typed_parity<std::map<std::string, int>>(
      _ctx, R"({"foo\u0000bar":42})", "map_embedded_nul_key");
  check_generic_parity(_ctx, R"({"foo\u0000bar":42})",
                       "generic_embedded_nul_key");
  check_generic_parity(_ctx, R"(["\u0000","\\u0000"])",
                       "generic_embedded_nul_str");
  check_generic_parity(_ctx, std::string_view("123\0", 4), "trailing_nul_num",
                       false);
  check_generic_parity(_ctx, std::string_view("{\"a\":1}\0", 8),
                       "trailing_nul_obj", false);
  check_typed_parity<SimpleSkipTarget>(
      _ctx, std::string_view("{\"a\":1}\0", 8), "trailing_nul_struct");
  check_generic_parity(_ctx, R"({"":"","":""})", "empty_dup_keys", true);
  check_typed_parity<std::map<std::string, std::string>>(
      _ctx, "{\"\\u00e9\":\"NFC\",\"e\\u0301\":\"NFD\"}", "nfc_vs_nfd_escaped");
  {
    const std::string raw_nfc_nfd =
        "{\"\xc3\xa9\":\"NFC\",\"e\xcc\x81\":\"NFD\"}";
    const auto m = rfl::json::read<std::map<std::string, std::string>>(
        raw_nfc_nfd);
    CONF_CHECK(_ctx, m.has_value() && m->size() == 2u,
               "NFC and NFD must remain 2 distinct keys");
    check_typed_parity<std::map<std::string, std::string>>(_ctx, raw_nfc_nfd,
                                                           "nfc_vs_nfd_raw");
  }
  check_typed_parity<TaggedSkipUnion>(
      _ctx, R"({"\u006bind":"\u0041rmA","a":99})", "escaped_tagged_union_disc");
}

// ===========================================================================
// Module 3: Glaze 26-case UTF-8 matrix + Autobahn 15B tails + simdjson/daw
//           dense-escape 0..70 offset sweeps
// ===========================================================================

void test_utf8_and_dense_escape_sweeps(TestContext& _ctx) {
  struct BadUtf8 {
    const char* name;
    std::string bytes;
  };
  auto B = [](const char* p, std::size_t n) { return std::string(p, n); };

  // All 26 Glaze malformed UTF-8 cases
  const std::vector<BadUtf8> glaze_26 = {
      {"lone_80", B("\x80", 1)},
      {"lone_BF", B("\xBF", 1)},
      {"pair_80_BF", B("\x80\xBF", 2)},
      {"overlong_C0_80", B("\xC0\x80", 2)},
      {"overlong_C1_BF", B("\xC1\xBF", 2)},
      {"overlong_E0_80_80", B("\xE0\x80\x80", 3)},
      {"overlong_E0_9F_BF", B("\xE0\x9F\xBF", 3)},
      {"surrogate_ED_A0_80", B("\xED\xA0\x80", 3)},
      {"surrogate_ED_BF_BF", B("\xED\xBF\xBF", 3)},
      {"overlong_F0_80_80_80", B("\xF0\x80\x80\x80", 4)},
      {"overlong_F0_8F_BF_BF", B("\xF0\x8F\xBF\xBF", 4)},
      {"above_max_F4_90_80_80", B("\xF4\x90\x80\x80", 4)},
      {"five_byte_F8", B("\xF8\x80\x80\x80\x80", 5)},
      {"six_byte_FC", B("\xFC\x80\x80\x80\x80\x80", 6)},
      {"byte_FE", B("\xFE", 1)},
      {"byte_FF", B("\xFF", 1)},
      {"trunc_2B_C3", B("\xC3", 1)},
      {"trunc_3B_E2", B("\xE2", 1)},
      {"trunc_3B_E2_82", B("\xE2\x82", 2)},
      {"trunc_4B_F0", B("\xF0", 1)},
      {"trunc_4B_F0_9F", B("\xF0\x9F", 2)},
      {"trunc_4B_F0_9F_98", B("\xF0\x9F\x98", 3)},
      {"broken_C3_C3_A9", B("\xC3\xC3\xA9", 3)},
      {"broken_C3_41", B("\xC3\x41", 2)},
      {"broken_E2_82_41", B("\xE2\x82\x41", 3)},
      {"trailing_cont_C3_A9_80", B("\xC3\xA9\x80", 3)},
  };
  CONF_CHECK(_ctx, glaze_26.size() == 26u, "26 Glaze UTF-8 cases");

  // Sweep key SIMD/SWAR boundary offsets 0..70 across string values, keys,
  // skipped fields, and direct write validation.
  const std::array<std::size_t, 17> offsets = {
      0, 1, 2, 3, 7, 8, 14, 15, 16, 30, 31, 32, 47, 48, 63, 64, 70};

  for (const auto& c : glaze_26) {
    // Write-side rejection check (parity with yyjson)
    bool dir_threw = false;
    bool ora_threw = false;
    try {
      (void)rfl::json::write(c.bytes);
    } catch (...) {
      dir_threw = true;
    }
    try {
      (void)write_oracle_yyjson_flag0(c.bytes);
    } catch (...) {
      ora_threw = true;
    }
    CONF_CHECK(_ctx, dir_threw == ora_threw && dir_threw,
               std::string("write must reject bad UTF-8: ") + c.name);

    for (const std::size_t off : offsets) {
      const std::string pfx(off, 'a');
      const std::string str_json = "\"" + pfx + c.bytes + "\"";
      const auto rs = rfl::json::read<std::string>(str_json);
      const auto rg = rfl::json::read<rfl::Generic>(str_json);
      CONF_CHECK(_ctx, !rs.has_value() && !rg.has_value(),
                 std::string("read str/generic must reject ") + c.name +
                     " at off=" + std::to_string(off));
      if (off == 0 || off == 15 || off == 31 || off == 63) {
        const std::string key_json = "{\"" + pfx + c.bytes + "\":1}";
        const auto rm = rfl::json::read<std::map<std::string, int>>(key_json);
        CONF_CHECK(_ctx, !rm.has_value(),
                   std::string("map key must reject ") + c.name +
                       " at off=" + std::to_string(off));
        const std::string skip_json =
            R"({"skip":")" + pfx + c.bytes + R"(","a":1})";
        const auto rsk = rfl::json::read<SimpleSkipTarget>(skip_json);
        CONF_CHECK(_ctx, !rsk.has_value(),
                   std::string("skipped field must reject ") + c.name +
                       " at off=" + std::to_string(off));
      }
    }
  }

  // Autobahn 15-byte SIMD-tail truncations across full 0..70 sweep
  const std::array<unsigned char, 3> autobahn_tails = {0xED, 0xF1, 0xC2};
  for (std::size_t off = 0; off <= 70; ++off) {
    for (const unsigned char b : autobahn_tails) {
      std::string s = "\"";
      s.append(off, 'x');
      s.push_back(static_cast<char>(b));
      s.push_back('"');
      const auto r = rfl::json::read<std::string>(s);
      CONF_CHECK(_ctx, !r.has_value(),
                 "autobahn tail must reject off=" + std::to_string(off));
    }
  }

  // Valid boundary Unicode codepoints (DEL 0x7F, U+2028/2029, nonchars, U+10FFFF)
  const std::vector<std::pair<const char*, std::string>> valid_utf8 = {
      {"DEL_0x7F", B("\x7f", 1)},
      {"U+2028_LS", B("\xe2\x80\xa8", 3)},
      {"U+2029_PS", B("\xe2\x80\xa9", 3)},
      {"U+FDD0_nonchar", B("\xef\xb7\x90", 3)},
      {"U+FFFE_nonchar", B("\xef\xbf\xbe", 3)},
      {"U+FFFF_nonchar", B("\xef\xbf\xbf", 3)},
      {"U+10FFFE_nonchar", B("\xf4\x8f\xbf\xbe", 4)},
      {"U+10FFFF_max", B("\xf4\x8f\xbf\xbf", 4)},
  };
  for (const auto& [name, val] : valid_utf8) {
    for (const std::size_t off : {std::size_t{0}, std::size_t{15},
                                  std::size_t{31}, std::size_t{63}}) {
      const std::string full = std::string(off, 'z') + val + "!";
      const std::string w_dir = rfl::json::write(full);
      const std::string w_ora = write_oracle_yyjson_flag0(full);
      CONF_CHECK(_ctx, w_dir == w_ora,
                 std::string("valid utf8 write parity: ") + name);
      check_typed_parity<std::string>(_ctx, w_dir,
                                      std::string("valid_utf8_read:") + name);
      check_generic_parity(_ctx, w_dir,
                           std::string("valid_utf8_generic:") + name, true);
    }
  }

  // simdjson dense-escape 0..70 offset sweep (values, keys, Generic)
  const std::vector<std::string_view> dense_patterns = {
      R"(\")",          R"(\\)",           R"(\\\\\\)",
      R"(\\\")",        R"(\"\"\"\")",     R"(\n\r\t\b\f\/)",
      R"(\u00e9)",      R"(\ud83d\ude00)", R"(\u0000)",
      R"(\uDBFF\uDFFF)",
  };
  for (std::size_t off = 0; off <= 70; ++off) {
    const std::string pfx(off, 'x');
    for (std::size_t pi = 0; pi < dense_patterns.size(); ++pi) {
      const std::string val_json =
          "\"" + pfx + std::string(dense_patterns[pi]) + "tail\"";
      const auto r_dir = rfl::json::read<std::string>(val_json);
      const auto r_ora = read_oracle_yyjson_flag0<std::string>(val_json);
      CONF_CHECK(_ctx, r_dir.has_value() && r_ora.has_value() && *r_dir == *r_ora,
                 "dense_escape str mismatch off=" + std::to_string(off) +
                     " pat=" + std::to_string(pi));
      if (r_dir && r_ora) {
        const std::string w_dir = rfl::json::write(*r_dir);
        const std::string w_ora = write_oracle_yyjson_flag0(*r_ora);
        CONF_CHECK(_ctx, w_dir == w_ora,
                   "dense_escape write mismatch off=" + std::to_string(off) +
                       " pat=" + std::to_string(pi));
      }
      if (off % 7 == 0 || off == 15 || off == 16 || off == 31 || off == 32 ||
          off == 63 || off == 64 || off == 70) {
        check_generic_parity(_ctx, val_json,
                             "dense_generic_" + std::to_string(off) + "_" +
                                 std::to_string(pi),
                             true);
        const std::string map_json = "{" + val_json + ":42}";
        check_typed_parity<std::map<std::string, int>>(
            _ctx, map_json,
            "dense_key_" + std::to_string(off) + "_" + std::to_string(pi));
      }
    }
  }
}

// ===========================================================================
// Module 4: POSIX mmap PROT_NONE guard-page non-null-terminated (nnt) slices
// ===========================================================================

void test_mmap_guard_page_nnt(TestContext& _ctx) {
#if !RFL_CONFORMANCE_HAS_POSIX_MMAP
  _ctx.skip("POSIX mmap not available on this platform");
  return;
#else
  const long ps_raw = ::sysconf(_SC_PAGESIZE);
  const std::size_t page_size =
      ps_raw > 0 ? static_cast<std::size_t>(ps_raw) : std::size_t{4096};
  // Layout: [PROT_NONE guard][RW usable page][PROT_NONE guard]
  const std::size_t total_size = 3 * page_size;
  void* mem = ::mmap(nullptr, total_size, PROT_READ | PROT_WRITE,
                     MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
  if (mem == MAP_FAILED) {
    _ctx.fail("mmap failed");
    return;
  }
  struct UnmapGuard {
    void* p;
    std::size_t n;
    ~UnmapGuard() { ::munmap(p, n); }
  } guard{mem, total_size};

  auto* base = static_cast<char*>(mem);
  if (::mprotect(base, page_size, PROT_NONE) != 0 ||
      ::mprotect(base + 2 * page_size, page_size, PROT_NONE) != 0) {
    _ctx.fail("mprotect(PROT_NONE) failed");
    return;
  }
  char* rw_start = base + page_size;
  char* rw_end = rw_start + page_size;

  const std::vector<std::string> payloads = {
      // Valid scalars & whitespace
      "0",
      "-0",
      "1234567890123456789",
      "18446744073709551615",
      "1.23",
      "-0.0",
      "1e-308",
      "true",
      "false",
      "null",
      R"("")",
      R"("a")",
      R"("hello world 0123456789abcdef0123456789abcdef")",
      R"("escaped\"\\\/\n\t\u00e9\ud83d\ude00")",
      // Valid containers/objects/GeoJSON
      "{}",
      "[]",
      "[1,2,3,4,5,6,7,8,9,10]",
      R"({"a":1})",
      R"(   {"a":123,"skip":"decoy\"}\""}   )",
      R"([[-122.4194,37.7749],[0,-0],[-0.0,1.5e-4]])",
      R"({"k0":1,"k1":2,"escaped\u006b":3})",
      // Truncated / malformed tokens right at guard page
      "",
      " ",
      "\"",
      "\"abc",
      "\"abc\\",
      "\"abc\\u12",
      "\"abc\\uD800",
      "\"abc\\uD800\\uDC",
      "-",
      "0.",
      "1e",
      "1e+",
      "tru",
      "fals",
      "nul",
      "[",
      "[1,",
      "{",
      R"({"a")",
      R"({"a":)",
      R"({"a":1,)",
      R"({"skip":"unterminated)",
      R"({"skip":[1,2)",
      std::string("\"\xc3", 2),
      std::string("\"\xe2\x82", 3),
      std::string("\"\xf0\x9f\x98", 4),
  };

  const std::array<std::size_t, 12> right_pads = {
      0, 1, 2, 3, 4, 7, 8, 15, 16, 31, 32, 64};

  for (const auto& payload : payloads) {
    for (const std::size_t pad : right_pads) {
      if (payload.size() + pad > page_size) continue;
      // Fill surrounding bytes with non-NUL poison 0xA5 (guaranteed non-zero)
      char* dst = rw_end - pad - payload.size();
      if (pad > 0) std::memset(rw_end - pad, 0xA5, pad);
      if (!payload.empty()) {
        std::memcpy(dst, payload.data(), payload.size());
      }
      const std::string_view slice(dst, payload.size());

      // Exercise DirectGeneric, DirectJsonReader (struct, map, vector, GeoJSON)
      // and scalar fast paths right against the PROT_NONE page boundary.
      const auto g_dir = rfl::json::read<rfl::Generic>(slice);
      const auto g_ora = read_oracle_yyjson_flag0<rfl::Generic>(slice);
      CONF_CHECK(_ctx, g_dir.has_value() == g_ora.has_value(),
                 "nnt right-guard Generic mismatch pad=" + std::to_string(pad) +
                     " payload=" + preview_bytes(payload, 32));
      if (pad == 0 || pad == 1 || pad == 15 || pad == 16) {
        const auto s_dir = rfl::json::read<SimpleSkipTarget>(slice);
        const auto s_ora = read_oracle_yyjson_flag0<SimpleSkipTarget>(slice);
        CONF_CHECK(_ctx, s_dir.has_value() == s_ora.has_value(),
                   "nnt right-guard Struct mismatch pad=" +
                       std::to_string(pad));
        const auto d_dir = rfl::json::read<double>(slice);
        const auto d_ora = read_oracle_yyjson_flag0<double>(slice);
        CONF_CHECK(_ctx, d_dir.has_value() == d_ora.has_value(),
                   "nnt right-guard double mismatch pad=" +
                       std::to_string(pad));
        const auto m_dir = rfl::json::read<std::map<std::string, int>>(slice);
        const auto m_ora =
            read_oracle_yyjson_flag0<std::map<std::string, int>>(slice);
        CONF_CHECK(_ctx, m_dir.has_value() == m_ora.has_value(),
                   "nnt right-guard map mismatch pad=" + std::to_string(pad));
        const auto geo_dir =
            rfl::json::read<std::vector<std::array<double, 2>>>(slice);
        const auto geo_ora =
            read_oracle_yyjson_flag0<std::vector<std::array<double, 2>>>(slice);
        CONF_CHECK(_ctx, geo_dir.has_value() == geo_ora.has_value(),
                   "nnt right-guard geo mismatch pad=" + std::to_string(pad));
      }
    }

    // Also place flush against the LEFT PROT_NONE guard page (offset 0, 1, 7)
    for (const std::size_t lpad : {std::size_t{0}, std::size_t{1},
                                   std::size_t{7}}) {
      char* dst = rw_start + lpad;
      if (!payload.empty()) {
        std::memcpy(dst, payload.data(), payload.size());
      }
      dst[payload.size()] = static_cast<char>(0xA5);
      const std::string_view slice(dst, payload.size());
      const auto g_dir = rfl::json::read<rfl::Generic>(slice);
      const auto g_ora = read_oracle_yyjson_flag0<rfl::Generic>(slice);
      CONF_CHECK(_ctx, g_dir.has_value() == g_ora.has_value(),
                 "nnt left-guard Generic mismatch lpad=" +
                     std::to_string(lpad));
    }
  }
#endif
}

// ===========================================================================
// Module 5: IEEE-754 hard floats (~120), 7,125 shorter-interval write checks,
//           LR-2 exact double assertion, and fr_FR.UTF-8 locale invariance
// ===========================================================================

void test_ieee754_floats_and_locale(TestContext& _ctx) {
  // ~120 curated hard float tokens (subnormals, powers of 10, midpoint ties,
  // overflow/underflow, bare -0 vs -0.0, >=128-char decimals, [2^53, 2^64))
  std::vector<std::string> hard_floats = {
      // Zero / signed zero variants (B2)
      "0", "-0", "0.0", "-0.0", "0e0", "-0e0", "0e100", "-0e100", "0e-100",
      "-0e-100", "0.000000000000000000000", "-0.000000000000000000000",
      // Subnormal & min-normal boundaries (PHP hang, Ryu #173, denorm_min)
      "5e-324", "-5e-324", "4.9406564584124654e-324",
      "2.4703282292062327e-324", "2.4703282292062328e-324",
      "2.4703282292062327208828439643411068618252990130716238221279284125e-324",
      "2.2250738585072009e-308", "2.2250738585072011e-308",
      "2.2250738585072012e-308", "2.2250738585072013e-308",
      "2.2250738585072014e-308", "-2.2250738585072011e-308",
      "2.2250738585072013830902327173324040642192159804623318305533274169e-308",
      // Max finite / overflow boundaries
      "1.7976931348623157e308", "-1.7976931348623157e308",
      "0.017976931348623157e+310", "1.7976931348623158e308",
      "1.7976931348623159e308", "-1.7976931348623159e308",
      "1.7976931348623158079372897140530341507993413271003782693617377898e308",
      "1e309", "-1e309", "1e99999", "-1e99999",
      "1e9223372036854775807", "-1e9223372036854775807",
      // Extreme underflow / negative exponents
      "1e-324", "-1e-324", "1e-325", "-1e-325", "1e-400", "-1e-400",
      "1e-00011111111111", "-1e-00011111111111", "1e-21474836311",
      "-1e-21474836311", "1e-9223372036854775807",
      // Midpoint ties, Clinger/David Gay/Go #36657/rapidjson classics
      "0.99999999999999999", "0.99999999999999994", "1.0000000000000001",
      "1.0000000000000002", "0.184467440737095516159",
      "0.18446744073709551616", "18446744073709551615",
      "18446744073709551616", "18446744073709551617",
      "9007199254740991", "9007199254740992", "9007199254740993",
      "9007199254740992.0", "9007199254740993.0", "9007199254740992.5",
      "9007199254740993.5", "9007199254740994.5",
      "10905441441816093488350771421737158894885060608e-54",
      "1.448997445238699", "72057594037927932.0", "72057594037927936.0",
      "36028797018963968.0", "18014398509481984.5", "18014398509481985.5",
      "1.00000000000000011102230246251565404236316680908203125",
      "1.00000000000000011102230246251565404236316680908203126",
      "0.5", "0.1", "0.2", "0.3", "0.7", "0.01", "0.001", "0.0001",
      // Powers of 10 across full exponent range
      "1e-323", "1e-308", "1e-307", "1e-200", "1e-100", "1e-50", "1e-23",
      "1e-22", "1e-10", "1e-5", "1e-1", "1e0", "1e1", "1e5", "1e10", "1e22",
      "1e23", "1e50", "1e100", "1e200", "1e307", "1e308",
      "-1e-308", "-1e-22", "-1e22", "-1e308",
      // float32 overflow boundary (finite double -> float +inf) & zmij cases
      "3.4028234663852886e+38", "3.4028235677973366e+38", "2.0679402e+29",
      "-1.00000005e+15", "1.17549435e-38", "1.40129846e-45",
      // ryu LooksLikePow5 boundaries
      "7.291122019556397e+39", "1.4582244039112795e+40",
      "2.916448807822559e+40",
      // >= 128-char decimals (W3C-3 macOS tmp[128] regression!)
      "0." + std::string(150, '0') + "1",
      "0." + std::string(310, '0') + "1",
      "1." + std::string(200, '0') + "5",
      "1." + std::string(256, '9'),
      "9007199254740992." + std::string(140, '0') + "5",
      "2.2250738585072011" + std::string(160, '0') + "1e-308",
      "1.2345678901234567890123456789" + std::string(200, '0') + "1",
      // 768..800-digit decimals (outside LR-2 exact midpoint)
      "0." + std::string(768, '0') + "1e460",
      "1." + std::string(770, '0') + "1",
      "5." + std::string(800, '0') + "25",
  };
  CONF_CHECK(_ctx, hard_floats.size() >= 115u,
             "expected ~120 curated hard float cases");

  for (const auto& tok : hard_floats) {
    const auto d_dir = rfl::json::read<double>(tok);
    const auto d_ora = read_oracle_yyjson_flag0<double>(tok);
    CONF_CHECK(_ctx, d_dir.has_value() == d_ora.has_value(),
               "hard_float accept mismatch: " + preview_bytes(tok, 48));
    if (d_dir && d_ora) {
      const auto b_dir = std::bit_cast<std::uint64_t>(*d_dir);
      const auto b_ora = std::bit_cast<std::uint64_t>(*d_ora);
      CONF_CHECK(_ctx, b_dir == b_ora,
                 "hard_float double bits mismatch for " +
                     preview_bytes(tok, 48) + ": " + hex_u64(b_dir) + " vs " +
                     hex_u64(b_ora));
      const std::string w_dir = rfl::json::write(*d_dir);
      const std::string w_ora = write_oracle_yyjson_flag0(*d_ora);
      CONF_CHECK(_ctx, w_dir == w_ora,
                 "hard_float write mismatch for " + preview_bytes(tok, 48) +
                     ": " + w_dir + " vs " + w_ora);
    }

    // Float32 parity (including 3.4028235677973366e+38 finite->inf)
    const auto f_dir = rfl::json::read<float>(tok);
    const auto f_ora = read_oracle_yyjson_flag0<float>(tok);
    CONF_CHECK(_ctx, f_dir.has_value() == f_ora.has_value(),
               "hard_float f32 accept mismatch: " + preview_bytes(tok, 48));
    if (f_dir && f_ora) {
      const auto fb_dir = std::bit_cast<std::uint32_t>(*f_dir);
      const auto fb_ora = std::bit_cast<std::uint32_t>(*f_ora);
      CONF_CHECK(_ctx, fb_dir == fb_ora,
                 "hard_float f32 bits mismatch for " + preview_bytes(tok, 48) +
                     ": " + hex_u32(fb_dir) + " vs " + hex_u32(fb_ora));
    }

    // Generic parity
    check_generic_parity(_ctx, tok, "hard_float_generic:" +
                                        preview_bytes(tok, 32));
  }

  // Explicit LR-2 check: exact IEEE-754 double on >768-digit midpoint.
  // Vendored yyjson 0.12.0 lacks upstream ibireme/yyjson PR #314 (1-ULP diff).
  {
    const std::string lr2 =
        "1000000000000000090253369016319" + std::string(737, '9') + ".9e-737";
    constexpr std::uint64_t kLr2ExactBits = 0x46293e5939a08ceaULL;  // 1e+30
    const auto d_dir = rfl::json::read<double>(lr2);
    const auto d_ora = read_oracle_yyjson_flag0<double>(lr2);
    CONF_CHECK(_ctx, d_dir.has_value(), "LR-2 direct read must succeed");
    if (d_dir) {
      const auto bits = std::bit_cast<std::uint64_t>(*d_dir);
      CONF_CHECK(_ctx, bits == kLr2ExactBits,
                 "LR-2 direct must yield exact IEEE-754 double " +
                     hex_u64(kLr2ExactBits) + ", got " + hex_u64(bits));
      if (d_ora) {
        const auto ora_bits = std::bit_cast<std::uint64_t>(*d_ora);
        if (ora_bits != kLr2ExactBits) {
          _ctx.note("LR-2 documented upstream yyjson 0.12.0 PR #314 1-ULP diff: "
                    "direct=" + hex_u64(bits) +
                    " (exact IEEE-754), yyjson_0.12.0=" + hex_u64(ora_bits));
        }
      }
    }
  }

  // All 6,294 binary64 (e in [-1074, 1023], {prev, 2^e, next}) shorter-interval
  // write checks: byte-for-byte vs yyjson(0) AND bit-exact read round-trip!
  std::size_t f64_count = 0;
  for (int e = -1074; e <= 1023; ++e) {
    const double base = std::ldexp(1.0, e);
    const std::array<double, 3> vals = {
        std::nextafter(base, 0.0),
        base,
        std::nextafter(base, std::numeric_limits<double>::infinity()),
    };
    for (const double v : vals) {
      ++f64_count;
      const std::string w_dir = rfl::json::write(v);
      const std::string w_ora = write_oracle_yyjson_flag0(v);
      if (w_dir != w_ora) {
        _ctx.fail("f64 shorter-interval write mismatch e=" +
                  std::to_string(e) + " bits=" +
                  hex_u64(std::bit_cast<std::uint64_t>(v)) + " dir=" + w_dir +
                  " ora=" + w_ora);
        break;
      }
      const auto rt = rfl::json::read<double>(w_dir);
      if (!rt || std::bit_cast<std::uint64_t>(*rt) !=
                     std::bit_cast<std::uint64_t>(v)) {
        _ctx.fail("f64 shorter-interval round-trip mismatch e=" +
                  std::to_string(e) + " w=" + w_dir);
        break;
      }
    }
  }
  CONF_CHECK(_ctx, f64_count == 6294u, "expected 6,294 binary64 checks");

  // All 831 binary32 (e in [-149, 127], {prev, 2^e, next}) shorter-interval
  // write checks: byte-for-byte vs yyjson(0) AND round-trip via float!
  std::size_t f32_count = 0;
  for (int e = -149; e <= 127; ++e) {
    const float base = std::ldexp(1.0f, e);
    const std::array<float, 3> vals = {
        std::nextafter(base, 0.0f),
        base,
        std::nextafter(base, std::numeric_limits<float>::infinity()),
    };
    for (const float v : vals) {
      ++f32_count;
      const std::string w_dir = rfl::json::write(v);
      const std::string w_ora = write_oracle_yyjson_flag0(v);
      if (w_dir != w_ora) {
        _ctx.fail("f32 shorter-interval write mismatch e=" +
                  std::to_string(e) + " dir=" + w_dir + " ora=" + w_ora);
        break;
      }
      const auto rt = rfl::json::read<float>(w_dir);
      if (!rt || std::bit_cast<std::uint32_t>(*rt) !=
                     std::bit_cast<std::uint32_t>(v)) {
        _ctx.fail("f32 shorter-interval round-trip mismatch e=" +
                  std::to_string(e) + " w=" + w_dir);
        break;
      }
    }
  }
  CONF_CHECK(_ctx, f32_count == 831u, "expected 831 binary32 checks");
  CONF_CHECK(_ctx, f64_count + f32_count == 7125u,
             "expected 7,125 total shorter-interval checks");

  // ryu LooksLikePow5 bit patterns & zmij float boundaries
  const std::array<std::uint64_t, 3> pow5_bits = {
      0x4830F0CF064DD592ULL, 0x4840F0CF064DD592ULL, 0x4850F0CF064DD592ULL};
  for (const auto bits : pow5_bits) {
    const double v = std::bit_cast<double>(bits);
    CONF_CHECK(_ctx, rfl::json::write(v) == write_oracle_yyjson_flag0(v),
               "LooksLikePow5 write mismatch " + hex_u64(bits));
  }
  for (const float fv : {2.0679402e+29f, -1.00000005e+15f}) {
    CONF_CHECK(_ctx, rfl::json::write(fv) == write_oracle_yyjson_flag0(fv),
               "zmij float write mismatch");
  }

  // Decimal-comma locale invariance check (fr_FR.UTF-8 or other comma locale)
  const char* orig_loc_raw = std::setlocale(LC_NUMERIC, nullptr);
  const std::string orig_loc = orig_loc_raw ? orig_loc_raw : "C";
  struct LocaleGuard {
    std::string saved;
    ~LocaleGuard() { std::setlocale(LC_NUMERIC, saved.c_str()); }
  } loc_guard{orig_loc};

  const std::array<const char*, 6> comma_locales = {
      "fr_FR.UTF-8", "fr_FR.utf8", "de_DE.UTF-8",
      "de_DE.utf8",  "es_ES.UTF-8", "it_IT.UTF-8"};
  const char* active_comma_loc = nullptr;
  for (const char* loc : comma_locales) {
    if (std::setlocale(LC_NUMERIC, loc) != nullptr) {
      active_comma_loc = loc;
      break;
    }
  }
  if (active_comma_loc != nullptr) {
    const std::string w = rfl::json::write(1.5);
    CONF_CHECK(_ctx, w == "1.5",
               std::string("locale ") + active_comma_loc +
                   " write(1.5) got " + w);
    const auto r = rfl::json::read<double>("1.5");
    CONF_CHECK(_ctx, r.has_value() && *r == 1.5,
               std::string("locale ") + active_comma_loc + " read(1.5) failed");
    const auto bad_comma = rfl::json::read<double>("1,5");
    CONF_CHECK(_ctx, !bad_comma.has_value(),
               std::string("locale ") + active_comma_loc +
                   " must reject 1,5");
    check_generic_parity(_ctx, R"({"x":3.25,"y":[-0.5,1e-5]})",
                         "locale_generic");
    _ctx.note(std::string("decimal-comma locale verified with ") +
              active_comma_loc);
  } else {
    _ctx.note("fr_FR.UTF-8 / comma-decimal locale not installed on host; "
              "locale invariance check skipped gracefully");
  }
}

// ===========================================================================
// Module 6: JSON-RPC 2.0 §7 + OSS C++ Torture Structs
//           (clangd, lldb-dap, CMake, Silkworm, Godot, wide structs, istream)
// ===========================================================================

// JSON-RPC 2.0 §7 types
// Note: reflect-cpp models nullable JSON values with std::optional<T> and
// tri-state (absent vs null vs value) with std::optional<rfl::Generic>.
using RpcId = std::variant<std::int64_t, std::string>;

struct RpcRequest {
  std::string jsonrpc;
  std::string method;
  std::optional<rfl::Generic> params;
  std::optional<RpcId> id;
};

struct RpcTriStateRequest {
  std::string jsonrpc;
  std::string method;
  std::optional<rfl::Generic> id;
};

struct RpcErrorObj {
  int code = 0;
  std::string message;
  std::optional<rfl::Generic> data;
};

struct RpcResponse {
  std::string jsonrpc;
  std::optional<rfl::Generic> result;
  std::optional<RpcErrorObj> error;
  std::optional<RpcId> id;
};

using RpcBatchOrSingle =
    std::variant<RpcRequest, std::vector<std::variant<RpcRequest, rfl::Generic>>>;

// C++ keyword & special-char renames (Snapcast / lldb-dap / vcpkg)
struct KeywordAndDirectiveStruct {
  rfl::Rename<"return", int> ret = 0;
  rfl::Rename<"requires", bool> req = false;
  rfl::Rename<"default", std::string> def;
  rfl::Rename<"$schema", std::string> schema;
  rfl::Rename<"$__lldb_init", std::vector<std::string>> lldb_init;
  rfl::Rename<"gdb-remote-port", std::uint16_t> gdb_port = 0;
};

// LLVM clangd torture types (overlapping variant + mutual recursion + unique_ptr<Self>)
struct LspPos {
  int line = 0;
  int character = 0;
};
struct LspRange {
  LspPos start;
  LspPos end;
};
struct ClangdTextEdit {
  LspRange range;
  std::string newText;
};
struct ClangdInsertReplaceEdit {
  std::string newText;
  LspRange insert;
  LspRange replace;
};
using ClangdEditVariant = std::variant<ClangdTextEdit, ClangdInsertReplaceEdit>;

struct ClangdSelectionRange {
  LspRange range;
  std::unique_ptr<ClangdSelectionRange> parent;
};

struct ClangdCodeAction;
struct ClangdDiagnostic {
  LspRange range;
  std::string message;
  std::vector<rfl::Box<ClangdCodeAction>> quick_fixes;
};
struct ClangdCodeAction {
  std::string title;
  std::vector<ClangdDiagnostic> diagnostics;
};

// LLVM lldb-dap torture types (TaggedUnion, enum|string, stdio null-holes, polymorphic env)
enum class DapKnownMsg { cancelled, notStopped };
struct DapRequest {
  using Tag = rfl::Literal<"request">;
  int seq = 0;
  std::string command;
  std::vector<std::optional<std::string>> stdio;
  std::variant<std::map<std::string, std::optional<std::string>>,
               std::vector<std::string>>
      env;
};
struct DapResponse {
  using Tag = rfl::Literal<"response">;
  int seq = 0;
  bool success = false;
  std::optional<std::variant<DapKnownMsg, std::string>> message;
};
struct DapEvent {
  using Tag = rfl::Literal<"event">;
  int seq = 0;
  std::string event;
};
using DapMessage = rfl::TaggedUnion<"type", DapRequest, DapResponse, DapEvent>;

// CMake CMakePresets.json torture types
struct CMakeCacheVarObj {
  std::string type;
  std::variant<bool, std::string> value;
};
struct CMakeConditionObj;
using CMakeCondition =
    std::optional<std::variant<bool, rfl::Box<CMakeConditionObj>>>;
struct CMakeConditionObj {
  std::string type;
  std::optional<std::string> lhs;
  std::optional<std::string> rhs;
  std::optional<std::vector<CMakeCondition>> conditions;
};
struct CMakePreset {
  std::string name;
  std::map<std::string, std::optional<std::string>> environment;
  std::map<std::string,
           std::optional<std::variant<bool, std::string, CMakeCacheVarObj>>>
      cacheVariables;
  std::optional<CMakeCondition> condition;
};

// Silkworm Ethereum JSON-RPC torture types
struct SilkwormFilter {
  std::optional<std::variant<std::string, std::vector<std::string>>> address;
  std::vector<std::optional<std::variant<std::string, std::vector<std::string>>>>
      topics;
  std::uint64_t fromBlock = 0;
};

// Wide structs (64, 65, 128, 129 fields around kDirectMaxStructFields = 128)
#define RFL_CONF_F8(p) \
  int f_##p##_0 = 0; int f_##p##_1 = 1; int f_##p##_2 = 2; int f_##p##_3 = 3; \
  int f_##p##_4 = 4; int f_##p##_5 = 5; int f_##p##_6 = 6; int f_##p##_7 = 7;

struct Wide64 {
  RFL_CONF_F8(a) RFL_CONF_F8(b) RFL_CONF_F8(c) RFL_CONF_F8(d)
  RFL_CONF_F8(e) RFL_CONF_F8(f) RFL_CONF_F8(g) RFL_CONF_F8(h)
};
struct Wide65 {
  RFL_CONF_F8(a) RFL_CONF_F8(b) RFL_CONF_F8(c) RFL_CONF_F8(d)
  RFL_CONF_F8(e) RFL_CONF_F8(f) RFL_CONF_F8(g) RFL_CONF_F8(h)
  int f_extra = 64;
};
struct Wide128 {
  RFL_CONF_F8(a) RFL_CONF_F8(b) RFL_CONF_F8(c) RFL_CONF_F8(d)
  RFL_CONF_F8(e) RFL_CONF_F8(f) RFL_CONF_F8(g) RFL_CONF_F8(h)
  RFL_CONF_F8(i) RFL_CONF_F8(j) RFL_CONF_F8(k) RFL_CONF_F8(l)
  RFL_CONF_F8(m) RFL_CONF_F8(n) RFL_CONF_F8(o) RFL_CONF_F8(p)
};
struct Wide129 {
  RFL_CONF_F8(a) RFL_CONF_F8(b) RFL_CONF_F8(c) RFL_CONF_F8(d)
  RFL_CONF_F8(e) RFL_CONF_F8(f) RFL_CONF_F8(g) RFL_CONF_F8(h)
  RFL_CONF_F8(i) RFL_CONF_F8(j) RFL_CONF_F8(k) RFL_CONF_F8(l)
  RFL_CONF_F8(m) RFL_CONF_F8(n) RFL_CONF_F8(o) RFL_CONF_F8(p)
  int f_128 = 128;
};
#undef RFL_CONF_F8

// Adversarial 1-byte chunked streambuf
class OneByteStreamBuf : public std::streambuf {
 public:
  explicit OneByteStreamBuf(std::string_view _data) : data_(_data) {}

 protected:
  int_type underflow() override {
    if (pos_ >= data_.size()) return traits_type::eof();
    ch_ = data_[pos_];
    setg(&ch_, &ch_, &ch_ + 1);
    return traits_type::to_int_type(ch_);
  }
  int_type uflow() override {
    if (pos_ >= data_.size()) return traits_type::eof();
    ch_ = data_[pos_++];
    setg(&ch_, &ch_ + 1, &ch_ + 1);
    return traits_type::to_int_type(ch_);
  }
  std::streamsize xsgetn(char* _s, std::streamsize _n) override {
    if (pos_ >= data_.size() || _n <= 0) return 0;
    *_s = data_[pos_++];
    return 1;
  }

 private:
  std::string_view data_;
  std::size_t pos_ = 0;
  char ch_ = 0;
};

void test_jsonrpc_and_oss_torture_structs(TestContext& _ctx) {
  // 1. JSON-RPC 2.0 §7: 4-state id, "result": null, batches, params shapes
  const std::vector<std::string> rpc_requests = {
      R"({"jsonrpc":"2.0","method":"subtract","params":[42,23],"id":1})",
      R"({"jsonrpc":"2.0","method":"subtract","params":{"subtrahend":23,"minuend":42},"id":9007199254740993})",
      R"({"jsonrpc":"2.0","method":"update","params":[1,2,3,4,5]})",
      R"({"jsonrpc":"2.0","method":"foobar","id":null})",
      R"({"jsonrpc":"2.0","method":"str_id","params":null,"id":"req-abc-1"})",
  };
  for (std::size_t i = 0; i < rpc_requests.size(); ++i) {
    check_typed_parity<RpcRequest>(_ctx, rpc_requests[i],
                                   "rpc_req_" + std::to_string(i));
  }
  // Verify notification (absent id) vs "id": null distinction
  {
    const auto notif = rfl::json::read<RpcRequest>(rpc_requests[2]);
    const auto null_id = rfl::json::read<RpcRequest>(rpc_requests[3]);
    const auto i64_id = rfl::json::read<RpcRequest>(rpc_requests[1]);
    CONF_CHECK(_ctx, notif.has_value() && !notif->id.has_value(),
               "notification must have nullopt id");
    CONF_CHECK(_ctx, null_id.has_value() && !null_id->id.has_value(),
               "optional<variant<int64,string>> matches oracle on null id");
    check_typed_parity<RpcTriStateRequest>(_ctx, rpc_requests[2],
                                           "rpc_tristate_absent_id");
    check_typed_parity<RpcTriStateRequest>(_ctx, rpc_requests[3],
                                           "rpc_tristate_null_id");
    CONF_CHECK(_ctx,
               i64_id.has_value() && i64_id->id.has_value() &&
                   std::holds_alternative<std::int64_t>(*i64_id->id) &&
                   std::get<std::int64_t>(*i64_id->id) == 9007199254740993LL,
               "64-bit JSON-RPC id must not truncate to 32-bit");
  }
  // JSON-RPC 2.0 responses ("result": null vs "error")
  check_typed_parity<RpcResponse>(
      _ctx, R"({"jsonrpc":"2.0","result":null,"id":1})", "rpc_res_null");
  check_typed_parity<RpcResponse>(
      _ctx,
      R"({"jsonrpc":"2.0","error":{"code":-32601,"message":"Method not found","data":{"detail":[1,"x"]}},"id":"1"})",
      "rpc_res_error");
  // JSON-RPC 2.0 batches (empty [], invalid elements [1,2,3], mixed batch)
  for (const std::string& batch : {
           std::string("[]"),
           std::string("[1,2,3]"),
           std::string(
               R"([{"jsonrpc":"2.0","method":"sum","params":[1,2,4],"id":"1"},{"jsonrpc":"2.0","method":"notify_hello","params":[7]},{"foo":"boo"},1])"),
       }) {
    check_typed_parity<RpcBatchOrSingle>(_ctx, batch, "rpc_batch");
  }

  // Keyword & directive renames
  check_typed_parity<KeywordAndDirectiveStruct>(
      _ctx,
      R"({"return":7,"requires":true,"default":"abc","$schema":"https://example.org","$__lldb_init":["settings set"],"gdb-remote-port":1234})",
      "keyword_directive_struct");

  // 2. LLVM clangd: overlapping variant + unique_ptr<Self> + mutual recursion
  check_typed_parity<ClangdEditVariant>(
      _ctx,
      R"({"range":{"start":{"line":1,"character":2},"end":{"line":1,"character":5}},"newText":"foo"})",
      "clangd_text_edit");
  check_typed_parity<ClangdEditVariant>(
      _ctx,
      R"({"newText":"bar","insert":{"start":{"line":0,"character":0},"end":{"line":0,"character":1}},"replace":{"start":{"line":0,"character":0},"end":{"line":0,"character":3}}})",
      "clangd_insert_replace_edit");
  check_typed_parity<ClangdSelectionRange>(
      _ctx,
      R"({"range":{"start":{"line":1,"character":0},"end":{"line":1,"character":5}},"parent":{"range":{"start":{"line":0,"character":0},"end":{"line":2,"character":0}},"parent":null}})",
      "clangd_selection_range_recursive");
  check_typed_parity<ClangdDiagnostic>(
      _ctx,
      R"({"range":{"start":{"line":3,"character":1},"end":{"line":3,"character":9}},"message":"unused","quick_fixes":[{"title":"remove","diagnostics":[{"range":{"start":{"line":3,"character":1},"end":{"line":3,"character":9}},"message":"inner","quick_fixes":[]}]}]})",
      "clangd_mutual_recursion");

  // 3. LLVM lldb-dap: TaggedUnion, enum|string, stdio null-holes, polymorphic env
  check_typed_parity<DapMessage>(
      _ctx,
      R"({"type":"request","seq":1,"command":"launch","stdio":[null,"/tmp/out",null],"env":{"A":"1","EMPTY":null}})",
      "lldb_dap_request_map_env");
  check_typed_parity<DapMessage>(
      _ctx,
      R"({"type":"request","seq":2,"command":"launch","stdio":[null],"env":["A=1","B=2"]})",
      "lldb_dap_request_vec_env");
  check_typed_parity<DapMessage>(
      _ctx, R"({"type":"response","seq":3,"success":false,"message":"cancelled"})",
      "lldb_dap_response_enum");
  check_typed_parity<DapMessage>(
      _ctx,
      R"({"type":"response","seq":4,"success":false,"message":"custom error"})",
      "lldb_dap_response_fallback_str");

  // 4. CMake CMakePresets.json: map<string, optional<string>>, 4-way cacheVariables,
  //    recursive hybrid Condition
  const std::string cmake_json =
      R"({"name":"linux-rel","environment":{"CC":"clang","UNSET_ME":null},"cacheVariables":{"A":true,"B":"val","C":{"type":"BOOL","value":false},"D":null},"condition":{"type":"allOf","conditions":[true,null,{"type":"equals","lhs":"a","rhs":"a"}]}})";
  check_typed_parity<CMakePreset>(_ctx, cmake_json, "cmake_preset");
  {
    const auto p = rfl::json::read<CMakePreset>(cmake_json);
    CONF_CHECK(_ctx,
               p.has_value() && p->environment.contains("UNSET_ME") &&
                   !p->environment.at("UNSET_ME").has_value(),
               "CMake map<string, optional<string>> must preserve null entry");
  }

  // 5. Silkworm Ethereum JSON-RPC: 3-way topics array, address, uint64 > 2^53
  check_typed_parity<SilkwormFilter>(
      _ctx,
      R"({"address":"0xdeadbeef","topics":[null,"0xabc",["0x1","0x2"]],"fromBlock":18446744073709551615})",
      "silkworm_filter_single_addr");
  check_typed_parity<SilkwormFilter>(
      _ctx,
      R"({"address":["0x1","0x2"],"topics":[null,[]],"fromBlock":9007199254740993})",
      "silkworm_filter_multi_addr");

  // 6. Godot: 1e99999 / -1e99999 reject, NaN/±Inf throw on write, deep nesting
  check_generic_parity(_ctx, "1e99999", "godot_pos_inf_reject", false);
  check_generic_parity(_ctx, "-1e99999", "godot_neg_inf_reject", false);
  for (const double nf : {std::numeric_limits<double>::quiet_NaN(),
                          std::numeric_limits<double>::infinity(),
                          -std::numeric_limits<double>::infinity()}) {
    bool dir_threw = false;
    bool ora_threw = false;
    try {
      (void)rfl::json::write(nf);
    } catch (...) {
      dir_threw = true;
    }
    try {
      (void)write_oracle_yyjson_flag0(nf);
    } catch (...) {
      ora_threw = true;
    }
    CONF_CHECK(_ctx, dir_threw && ora_threw,
               "non-finite double must throw on write");
  }
  for (const std::size_t depth : {std::size_t{128}, std::size_t{129},
                                  std::size_t{200}, std::size_t{256},
                                  std::size_t{257}}) {
    const std::string deep =
        std::string(depth, '[') + "1" + std::string(depth, ']');
    check_generic_parity(_ctx, deep, "deep_nesting_" + std::to_string(depth),
                         true);
  }

  // 7. Wide structs (64 / 65 / 128 / 129 fields)
  {
    Wide64 w64;
    w64.f_h_7 = 640;
    const std::string j64 = rfl::json::write(w64);
    CONF_CHECK(_ctx, j64 == write_oracle_yyjson_flag0(w64), "wide64 write");
    check_typed_parity<Wide64>(_ctx, j64, "wide64_read");

    Wide65 w65;
    w65.f_extra = 650;
    const std::string j65 = rfl::json::write(w65);
    CONF_CHECK(_ctx, j65 == write_oracle_yyjson_flag0(w65), "wide65 write");
    check_typed_parity<Wide65>(_ctx, j65, "wide65_read");

    Wide128 w128;
    w128.f_p_7 = 1280;
    const std::string j128 = rfl::json::write(w128);
    CONF_CHECK(_ctx, j128 == write_oracle_yyjson_flag0(w128), "wide128 write");
    check_typed_parity<Wide128>(_ctx, j128, "wide128_read");

    Wide129 w129;
    w129.f_128 = 1290;
    const std::string j129 = rfl::json::write(w129);
    CONF_CHECK(_ctx, j129 == write_oracle_yyjson_flag0(w129), "wide129 write");
    check_typed_parity<Wide129>(_ctx, j129, "wide129_read");
  }

  // 8. 1-byte chunked streambuf
  {
    OneByteStreamBuf sb(cmake_json);
    std::istream is(&sb);
    const auto r = rfl::json::read<CMakePreset>(is);
    CONF_CHECK(_ctx, r.has_value() && r->name == "linux-rel",
               "1-byte chunked streambuf must parse cleanly");
  }
}

// ===========================================================================
// Module 7: Explicit Waves 1-4 Regressions (1 test per ID for exact red/green)
// ===========================================================================

// B1: write(obj, std::string& _out) safe aliasing & exception safety
// Note: Direct self-aliasing, direct subobjects, and root views/spans/refs/
// pointers/smart-pointers are guaranteed safe by write.hpp; indirect container/
// nested-view aliasing is a documented caller precondition on write(obj, out).
struct TwoBigStr {
  std::string a;
  std::string b;
};

void test_reg_b1_write_into_aliasing(TestContext& _ctx) {
  for (const std::size_t sz : {std::size_t{64}, std::size_t{5000}}) {
    // 1. Self-aliasing with escaping forcing growth > 2x
    std::string self_s(sz, '"');
    const std::string exp_self = rfl::json::write(self_s);
    rfl::json::write(self_s, self_s);
    CONF_CHECK(_ctx, self_s == exp_self, "B1 self-alias sz=" + std::to_string(sz));

    // 2. Direct member subobject aliasing
    TwoBigStr sub{std::string(sz, 'a'), std::string(sz, '"')};
    const std::string exp_sub = rfl::json::write(sub);
    rfl::json::write(sub, sub.a);
    CONF_CHECK(_ctx, sub.a == exp_sub, "B1 subobject sz=" + std::to_string(sz));

    // 3. Root string_view aliasing
    std::string sv_buf(sz, '\\');
    const std::string exp_sv = rfl::json::write(std::string_view(sv_buf));
    rfl::json::write(std::string_view(sv_buf), sv_buf);
    CONF_CHECK(_ctx, sv_buf == exp_sv, "B1 root string_view");

    // 4. Root span<const char> & span<const std::string>
    std::string sp_buf(sz, 'c');
    const std::string exp_sp =
        rfl::json::write(std::span<const char>(sp_buf.data(), sp_buf.size()));
    rfl::json::write(std::span<const char>(sp_buf.data(), sp_buf.size()),
                     sp_buf);
    CONF_CHECK(_ctx, sp_buf == exp_sp, "B1 root span<const char>");

    std::string sps_buf(sz, 'S');
    const std::string exp_sps =
        rfl::json::write(std::span<const std::string>(&sps_buf, 1));
    rfl::json::write(std::span<const std::string>(&sps_buf, 1), sps_buf);
    CONF_CHECK(_ctx, sps_buf == exp_sps, "B1 root span<const std::string>");

    // 5. reference_wrapper, optional, Rename, DefaultVal
    std::string ref_buf(sz, 'r');
    const std::string exp_ref = rfl::json::write(std::cref(ref_buf));
    rfl::json::write(std::cref(ref_buf), ref_buf);
    CONF_CHECK(_ctx, ref_buf == exp_ref, "B1 reference_wrapper");

    std::string opt_buf(sz, 'o');
    const std::optional<std::string_view> osv(opt_buf);
    const std::string exp_osv = rfl::json::write(osv);
    rfl::json::write(osv, opt_buf);
    CONF_CHECK(_ctx, opt_buf == exp_osv, "B1 optional<string_view>");

    std::string ren_buf(sz, 'w');
    const rfl::Rename<"k", std::string_view> rsv(ren_buf);
    const std::string exp_rsv = rfl::json::write(rsv);
    rfl::json::write(rsv, ren_buf);
    CONF_CHECK(_ctx, ren_buf == exp_rsv, "B1 Rename<string_view>");

    std::string dv_buf(sz, 'd');
    const rfl::DefaultVal<std::string_view> dsv(dv_buf);
    const std::string exp_dsv = rfl::json::write(dsv);
    rfl::json::write(dsv, dv_buf);
    CONF_CHECK(_ctx, dv_buf == exp_dsv, "B1 DefaultVal<string_view>");

    // 6. Raw pointer, unique_ptr, shared_ptr, Box, Ref
    std::string raw_buf(sz, 'p');
    const std::string* raw_p = &raw_buf;
    const std::string exp_raw = rfl::json::write<rfl::AllowRawPtrs>(raw_p);
    rfl::json::write<rfl::AllowRawPtrs>(raw_p, raw_buf);
    CONF_CHECK(_ctx, raw_buf == exp_raw, "B1 raw pointer");

    auto uq = std::make_unique<std::string>(sz, 'u');
    const std::string exp_uq = rfl::json::write(uq);
    rfl::json::write(uq, *uq);
    CONF_CHECK(_ctx, *uq == exp_uq, "B1 unique_ptr");

    auto sh = std::make_shared<std::string>(sz, 'h');
    const std::string exp_sh = rfl::json::write(sh);
    rfl::json::write(sh, *sh);
    CONF_CHECK(_ctx, *sh == exp_sh, "B1 shared_ptr");

    auto bx = rfl::Box<std::string>::make(sz, 'b');
    const std::string exp_bx = rfl::json::write(bx);
    rfl::json::write(bx, *bx);
    CONF_CHECK(_ctx, *bx == exp_bx, "B1 Box");

    auto rf = rfl::Ref<std::string>::make(sz, 'f');
    const std::string exp_rf = rfl::json::write(rf);
    rfl::json::write(rf, *rf);
    CONF_CHECK(_ctx, *rf == exp_rf, "B1 Ref");
  }

  // Exception safety: throwing during large write_into must leave _out usable
  std::string reuse(5000, 'x');
  bool threw = false;
  try {
    std::vector<double> bad(100, 1.0);
    bad.push_back(std::numeric_limits<double>::quiet_NaN());
    rfl::json::write(bad, reuse);
  } catch (...) {
    threw = true;
  }
  CONF_CHECK(_ctx, threw, "B1 NaN write_into must throw");
  rfl::json::write(std::string("recovered"), reuse);
  CONF_CHECK(_ctx, reuse == "\"recovered\"", "B1 buffer usable after throw");
}

// B2: bare "-0" vs "-0.0" vs "-0e0" parity with yyjson(0)
void test_reg_b2_bare_neg_zero(TestContext& _ctx) {
  // Bare "-0": yyjson parses as SINT 0 -> double/float yields +0.0 (signbit 0)
  {
    const auto d_dir = rfl::json::read<double>("-0");
    const auto d_ora = read_oracle_yyjson_flag0<double>("-0");
    CONF_CHECK(_ctx, d_dir && d_ora && std::signbit(*d_dir) == std::signbit(*d_ora) &&
                         !std::signbit(*d_dir),
               "B2 bare -0 -> double must have signbit 0");
    if (d_dir && d_ora) {
      CONF_CHECK(_ctx, rfl::json::write(*d_dir) == write_oracle_yyjson_flag0(*d_ora),
                 "B2 bare -0 write parity");
    }

    const auto f_dir = rfl::json::read<float>("-0");
    const auto f_ora = read_oracle_yyjson_flag0<float>("-0");
    CONF_CHECK(_ctx, f_dir && f_ora && std::signbit(*f_dir) == std::signbit(*f_ora) &&
                         !std::signbit(*f_dir),
               "B2 bare -0 -> float must have signbit 0");

    using U64OrDbl = std::variant<std::uint64_t, double>;
    const auto v_dir = rfl::json::read<U64OrDbl>("-0");
    const auto v_ora = read_oracle_yyjson_flag0<U64OrDbl>("-0");
    CONF_CHECK(_ctx, v_dir && v_ora && v_dir->index() == v_ora->index(),
               "B2 variant<uint64_t,double> index parity on -0");
    if (v_dir && v_ora && std::holds_alternative<double>(*v_dir)) {
      CONF_CHECK(_ctx,
                 std::signbit(std::get<double>(*v_dir)) ==
                     std::signbit(std::get<double>(*v_ora)),
                 "B2 variant<uint64_t,double> signbit parity on -0");
    }
  }
  // "-0.0" and "-0e0": MUST preserve -0.0 (signbit 1)
  for (const char* tok : {"-0.0", "-0e0", "-0.0e0"}) {
    const auto d_dir = rfl::json::read<double>(tok);
    const auto d_ora = read_oracle_yyjson_flag0<double>(tok);
    CONF_CHECK(_ctx, d_dir && d_ora && std::signbit(*d_dir) && std::signbit(*d_ora),
               std::string("B2 ") + tok + " must preserve -0.0 signbit");
  }
  // GeoJSON pair reader bare "-0" vs "-0.0"
  const std::string geo = "[[0,-0],[-0.0,1.0]]";
  const auto gd = rfl::json::read<std::vector<std::array<double, 2>>>(geo);
  const auto go = read_oracle_yyjson_flag0<std::vector<std::array<double, 2>>>(geo);
  CONF_CHECK(_ctx, gd && go && !std::signbit((*gd)[0][1]) && std::signbit((*gd)[1][0]) &&
                       rfl::json::write(*gd) == write_oracle_yyjson_flag0(*go),
             "B2 GeoJSON pair bare -0 vs -0.0 parity");
}

// B3: NoExtraFields vs NoExtraFields + FailFast contract
void test_reg_b3_no_extra_fields_contract(TestContext& _ctx) {
  const std::vector<std::string> bad_inputs = {
      R"({"bad": @@@})",
      R"({"bad": 1} junk)",
      std::string("{\"bad\":1}\0", 10),
  };
  // Plain NoExtraFields MUST validate syntax & trailing bytes identically to yyjson
  for (std::size_t i = 0; i < bad_inputs.size(); ++i) {
    const auto dir =
        rfl::json::read<SimpleSkipTarget, rfl::NoExtraFields>(bad_inputs[i]);
    const auto ora =
        read_oracle_yyjson_flag0<SimpleSkipTarget, rfl::NoExtraFields>(
            bad_inputs[i]);
    CONF_CHECK(_ctx, !dir && !ora && dir.error().what() == ora.error().what(),
               "B3 NoExtraFields alone syntax parity idx=" + std::to_string(i) +
                   " dir=" + (dir ? "OK" : dir.error().what()) +
                   " ora=" + (ora ? "OK" : ora.error().what()));
  }
  // NoExtraFields + FailFast intentionally early-aborts on first unknown key
  // when Stack +3 (DirectJsonFastError.hpp) is present; standalone Core #335
  // without Stack +3 falls back to yyjson DOM syntax error.
  const auto ff =
      rfl::json::read<SimpleSkipTarget, rfl::NoExtraFields, rfl::FailFast>(
          R"({"bad": @@@})");
#if __has_include(<rfl/json/internal/DirectJsonFastError.hpp>)
  CONF_CHECK(_ctx, !ff && ff.error().what() == "Value named 'bad' not used.",
             "B3 NoExtraFields+FailFast documented early-abort contract");
#else
  const auto ff_ora =
      read_oracle_yyjson_flag0<SimpleSkipTarget, rfl::NoExtraFields,
                               rfl::FailFast>(R"({"bad": @@@})");
  CONF_CHECK(_ctx, !ff && !ff_ora && ff.error().what() == ff_ora.error().what(),
             "B3 NoExtraFields+FailFast standalone Core #335 DOM parity");
#endif
}

// B4: std::shared_ptr / rfl::Ref structs must NOT unnecessarily disable DirectJsonReader.
// Layer B Core #335 leaves DirectJsonLegacyHooks as a no-op seam, so ALL four
// shared_ptr / rfl::Ref structs stay on the direct zero-DOM path. When the
// optional compat header (DirectJsonLegacyHooks.hpp) is active, structs also
// containing std::string/std::vector stay on DirectJsonReader while
// shared_ptr/Ref-only aggregates conservatively route to yyjson.
struct WithSharedPtrAndStrB4 {
  int id = 0;
  std::string name;
  std::shared_ptr<int> ptr;
};
struct WithRefAndStrB4 {
  int id = 0;
  std::string name;
  rfl::Ref<int> ref = rfl::Ref<int>::make(0);
};
struct WithSharedPtrOnlyB4 {
  int id = 0;
  std::shared_ptr<int> ptr;
};
struct WithRefOnlyB4 {
  int id = 0;
  rfl::Ref<int> ref = rfl::Ref<int>::make(0);
};

void test_reg_b4_shared_ptr_ref_direct_eligibility(TestContext& _ctx) {
  constexpr bool sp_str_hooks =
      rfl::json::internal::DirectJsonLegacyHooks<>::template has_read_hook_v<
          WithSharedPtrAndStrB4, rfl::Processors<>>;
  constexpr bool ref_str_hooks =
      rfl::json::internal::DirectJsonLegacyHooks<>::template has_read_hook_v<
          WithRefAndStrB4, rfl::Processors<>>;
  CONF_CHECK(_ctx, !sp_str_hooks,
             "B4 WithSharedPtrAndStr must remain eligible for DirectJsonReader");
  CONF_CHECK(_ctx, !ref_str_hooks,
             "B4 WithRefAndStr must remain eligible for DirectJsonReader");
#ifndef RFL_JSON_INTERNAL_DIRECTJSONLEGACYHOOKS_HPP_
  constexpr bool sp_only_direct =
      !rfl::json::internal::DirectJsonLegacyHooks<>::template has_read_hook_v<
          WithSharedPtrOnlyB4, rfl::Processors<>> &&
      rfl::json::internal::is_direct_json_read_root_v<WithSharedPtrOnlyB4,
                                                      rfl::Processors<>>;
  constexpr bool ref_only_direct =
      !rfl::json::internal::DirectJsonLegacyHooks<>::template has_read_hook_v<
          WithRefOnlyB4, rfl::Processors<>> &&
      rfl::json::internal::is_direct_json_read_root_v<WithRefOnlyB4,
                                                      rfl::Processors<>>;
  CONF_CHECK(_ctx, sp_only_direct,
             "B4 WithSharedPtrOnly must stay on DirectJsonReader in Core");
  CONF_CHECK(_ctx, ref_only_direct,
             "B4 WithRefOnly must stay on DirectJsonReader in Core");
#endif
  check_typed_parity<WithSharedPtrAndStrB4>(
      _ctx, R"({"id":1,"name":"ok","ptr":42})", "B4_shared_ptr_str_rt");
  check_typed_parity<WithRefAndStrB4>(
      _ctx, R"({"id":2,"name":"ok","ref":99})", "B4_ref_str_rt");
  check_typed_parity<WithSharedPtrOnlyB4>(
      _ctx, R"({"id":3,"ptr":7})", "B4_shared_ptr_only_rt");
  check_typed_parity<WithRefOnlyB4>(
      _ctx, R"({"id":4,"ref":8})", "B4_ref_only_rt");
}

// B5: Nested default-initialized ExtraFields preserved under DefaultIfMissing / DefaultVal
inline rfl::ExtraFields<int> make_seeded_extra() {
  rfl::ExtraFields<int> ex;
  ex["seed"] = 99;
  return ex;
}
struct NestedSeededExtraInner {
  int x = 10;
  rfl::ExtraFields<int> extra = make_seeded_extra();
};
struct NestedSeededExtraOuter {
  NestedSeededExtraInner inner;
};
struct NestedSeededExtraInnerWithDV {
  rfl::DefaultVal<int> x = 10;
  rfl::ExtraFields<int> extra = make_seeded_extra();
};
struct NestedSeededExtraOuterWithDV {
  NestedSeededExtraInnerWithDV inner;
};
#ifdef RFL_CONFORMANCE_TEST_NEW1_WRAPPER_EXTRA_FIELDS
struct NestedSeededExtraOuterDefaultVal {
  rfl::DefaultVal<NestedSeededExtraInner> inner;
};
#endif

void test_reg_b5_nested_default_extra_fields(TestContext& _ctx) {
  const std::string json = R"({"inner":{"x":5}})";
  check_typed_parity<NestedSeededExtraOuter, rfl::DefaultIfMissing>(
      _ctx, json, "B5_default_if_missing");
  const auto r1 =
      rfl::json::read<NestedSeededExtraOuter, rfl::DefaultIfMissing>(json);
  const auto o1 =
      read_oracle_yyjson_flag0<NestedSeededExtraOuter, rfl::DefaultIfMissing>(
          json);
  CONF_CHECK(_ctx, r1 && o1 && r1->inner.extra.size() == o1->inner.extra.size(),
             "B5 DefaultIfMissing nested ExtraFields size parity");

  check_typed_parity<NestedSeededExtraOuterWithDV>(_ctx, R"({"inner":{}})",
                                                   "B5_default_val_member");
#ifdef RFL_CONFORMANCE_TEST_NEW1_WRAPPER_EXTRA_FIELDS
  check_typed_parity<NestedSeededExtraOuterDefaultVal>(_ctx, json,
                                                       "B5_default_val_wrapper");
#endif
}

// B6: DefaultVal<Skip<T>> & Skip<DefaultVal<T>>
struct SkipDefaultCombo {
  int a = 0;
  rfl::DefaultVal<rfl::Skip<int>> b = 77;
  rfl::Skip<rfl::DefaultVal<int>> c = 88;
};

void test_reg_b6_default_val_skip_unwrap(TestContext& _ctx) {
  const SkipDefaultCombo orig{5, 77, 88};
  CONF_CHECK(_ctx, rfl::json::write(orig) == write_oracle_yyjson_flag0(orig),
             "B6 write parity");
  check_typed_parity<SkipDefaultCombo>(_ctx, R"({"a":9})", "B6_read");
  check_typed_parity<SkipDefaultCombo>(_ctx, R"({"a":9,"b":1,"c":2})",
                                       "B6_read_ignored_skip_keys");
}

// B7: Control char 0x00..0x1F delimiter checks & TLS bailout hygiene
struct ThrowingReflVal {
  int v = 0;
};
}  // namespace rfl_conformance_tier0

namespace rfl {
template <>
struct Reflector<rfl_conformance_tier0::ThrowingReflVal> {
  struct ReflType {
    int v = 0;
  };
  static rfl_conformance_tier0::ThrowingReflVal to(const ReflType& _r) {
    if (_r.v < 0) throw std::runtime_error("intentional reflector throw");
    return {_r.v};
  }
  static ReflType from(const rfl_conformance_tier0::ThrowingReflVal& _x) {
    return {_x.v};
  }
};
}  // namespace rfl

namespace rfl_conformance_tier0 {

void test_reg_b7_ctrl_delimiters_and_tls_bailout(TestContext& _ctx) {
  // Control chars 0x01..0x1F (except \t=0x09, \n=0x0A, \r=0x0D) must be rejected
  for (int ch = 1; ch < 0x20; ++ch) {
    if (ch == '\t' || ch == '\n' || ch == '\r') continue;
    std::string arr = "[1,";
    arr.push_back(static_cast<char>(ch));
    arr += "2]";
    check_typed_parity<std::vector<int>>(_ctx, arr,
                                         "B7_arr_ctrl_" + std::to_string(ch));
    std::string var = "";
    var.push_back(static_cast<char>(ch));
    var += "1";
    check_typed_parity<std::variant<int, std::string>>(
        _ctx, var, "B7_var_ctrl_" + std::to_string(ch));
  }

  // B7b: throwing inside Reflector::to during direct variant probing never
  // leaves TLS direct_reader_bailout_flag() poisoned after try_read_str exits.
  {
    using ThrowVar = std::variant<ThrowingReflVal, int>;
    std::optional<ThrowVar> out_v;
    std::optional<rfl::Error> fast_err;
    const bool handled =
        rfl::json::internal::DirectJsonReader<rfl::Processors<>>::try_read_str(
            R"({"v":-1})", out_v, fast_err);
    CONF_CHECK(_ctx, !handled,
               "B7b throwing Reflector::to inside variant must bail out cleanly");
    CONF_CHECK(_ctx, !rfl::json::internal::direct_reader_bailout_flag(),
               "B7b TLS direct_reader_bailout_flag() must be cleared on exit");
  }
  // Subsequent direct reads on the same thread must remain clean and accurate
  check_typed_parity<SimpleSkipTarget>(_ctx, R"({"a":42})",
                                       "B7_post_throw_struct");
  check_generic_parity(_ctx, R"({"k":[1,2,3]})", "B7_post_throw_generic", true);
}

// H1: Exact yyjson(0) oracle verification (no YYJSON_READ_ALLOW_BOM contamination)
void test_reg_h1_bom_oracle_parity(TestContext& _ctx) {
  const std::string bom_obj("\xef\xbb\xbf{}", 5);
  const auto dir = rfl::json::read<rfl::Generic>(bom_obj);
  const auto ora = read_oracle_yyjson_flag0<rfl::Generic>(bom_obj);
  CONF_CHECK(_ctx, !dir.has_value(), "H1 direct must reject UTF-8 BOM at flag=0");
  CONF_CHECK(_ctx, !ora.has_value(),
             "H1 oracle read_yyjson_fallback(..., 0) must reject UTF-8 BOM");
}

// LR-1: Forward-declared incomplete types in rfl::Skip<ImFont*>
// Gated behind RFL_CONFORMANCE_TEST_SKIP_INCOMPLETE so Tier 0 still compiles
// on pre-#104 checkouts; run_conformance.py ALSO compiles probes/probe_lr1_skip_incomplete.cpp!
#ifdef RFL_CONFORMANCE_TEST_SKIP_INCOMPLETE
struct ForwardDeclaredImFont;
struct SkipIncompleteCfg {
  std::string name;
  rfl::Skip<ForwardDeclaredImFont*> ptr = nullptr;
  rfl::Skip<std::unordered_map<int, ForwardDeclaredImFont*>> map;
};
#endif

void test_reg_lr1_skip_incomplete(TestContext& _ctx) {
#ifdef RFL_CONFORMANCE_TEST_SKIP_INCOMPLETE
  const SkipIncompleteCfg orig{.name = "imgui"};
  const std::string w_dir = rfl::json::write(orig);
  const std::string w_ora = write_oracle_yyjson_flag0(orig);
  CONF_CHECK(_ctx, w_dir == w_ora && w_dir == R"({"name":"imgui"})",
             "LR-1 write parity");
  const auto r_dir = rfl::json::read<SkipIncompleteCfg>(w_dir);
  const auto r_ora = read_oracle_yyjson_flag0<SkipIncompleteCfg>(w_dir);
  CONF_CHECK(_ctx,
             r_dir && r_ora && r_dir->name == "imgui" &&
                 r_dir->ptr.value() == nullptr,
             "LR-1 read parity");
#else
  _ctx.skip("Compile with -DRFL_CONFORMANCE_TEST_SKIP_INCOMPLETE (or run "
            "probes/probe_lr1_skip_incomplete.cpp via run_conformance.py)");
#endif
}

// W2-R1: C++20 [[no_unique_address]] empty member makes std::is_empty_v<Outer> == true
// despite rfl::num_fields<Outer> == 1!
struct EmptyLeafW2R1 {};
struct OuterNUAW2R1 {
  [[no_unique_address]] EmptyLeafW2R1 e;
};
struct CustomParsedEmptyW2R1 {
  CustomParsedEmptyW2R1() = default;
  explicit CustomParsedEmptyW2R1(int) {}
};
static_assert(!std::is_aggregate_v<CustomParsedEmptyW2R1> &&
              std::is_empty_v<CustomParsedEmptyW2R1>);
}  // namespace rfl_conformance_tier0

namespace rfl::parsing {
template <class R, class W, class ProcessorsType>
struct Parser<R, W, rfl_conformance_tier0::CustomParsedEmptyW2R1,
              ProcessorsType> {
  using InputVarType = typename R::InputVarType;
  static Result<rfl_conformance_tier0::CustomParsedEmptyW2R1> read(
      const R& _r, const InputVarType& _var) noexcept {
    const auto v = _r.template to_basic_type<int>(_var);
    if (!v || *v != 42) {
      return error("expected custom marker 42");
    }
    return rfl_conformance_tier0::CustomParsedEmptyW2R1{};
  }
  template <class P>
  static void write(const W& _w,
                    const rfl_conformance_tier0::CustomParsedEmptyW2R1&,
                    const P& _parent) {
    Parent<W>::add_value(_w, 42, _parent);
  }
};
}  // namespace rfl::parsing

namespace rfl_conformance_tier0 {
struct OuterNUAWithCustomParserW2R1 {
  [[no_unique_address]] CustomParsedEmptyW2R1 e;
};

static int g_w2r1_hook_calls = 0;
struct HookedEmptyW2R1 {
  using ReflectionType = int;
  HookedEmptyW2R1() = default;
  explicit HookedEmptyW2R1(const int) { ++g_w2r1_hook_calls; }
  int reflection() const { return 77; }
};
struct OuterNUAHookedW2R1 {
  [[no_unique_address]] HookedEmptyW2R1 e;
};

void test_reg_w2r1_no_unique_address(TestContext& _ctx) {
  static_assert(rfl::num_fields<OuterNUAW2R1> == 1);
  // 0. Trait check: 1-field [[no_unique_address]] struct is NOT an empty struct
  //    and MUST NOT bypass nested custom Parser hooks.
  constexpr bool misclassified_empty =
      rfl::internal::direct::is_direct_empty_struct_v<OuterNUAW2R1>;
  CONF_CHECK(_ctx, !misclassified_empty,
             "W2-R1 is_direct_empty_struct_v<OuterNUAW2R1> must be false (has 1 field)");
#ifdef RFL_JSON_INTERNAL_DIRECTJSONLEGACYHOOKS_HPP_
  constexpr bool sees_custom_parser =
      rfl::json::internal::DirectJsonLegacyHooks<>::template has_write_hook_v<
          OuterNUAWithCustomParserW2R1, rfl::Processors<>>;
  CONF_CHECK(_ctx, sees_custom_parser,
             "W2-R1 DirectJsonLegacyHooks::has_write_hook_v<OuterNUAWithCustomParserW2R1> must be true");
#endif

  // 1. Custom Parser inside [[no_unique_address]] must NOT be bypassed
  const std::string wc_dir = rfl::json::write(OuterNUAWithCustomParserW2R1{});
  const std::string wc_ora =
      write_oracle_yyjson_flag0(OuterNUAWithCustomParserW2R1{});
  CONF_CHECK(_ctx, wc_dir == wc_ora && wc_dir == R"({"e":42})",
             "W2-R1 write OuterNUAWithCustomParser: dir=" + wc_dir +
                 " ora=" + wc_ora);
  check_typed_parity<OuterNUAWithCustomParserW2R1>(
      _ctx, R"({"e":42})", "W2-R1_custom_parser_read");

  // 2. Write parity: MUST emit {"e":{}}, NOT {}
  const std::string w_dir = rfl::json::write(OuterNUAW2R1{});
  const std::string w_ora = write_oracle_yyjson_flag0(OuterNUAW2R1{});
  CONF_CHECK(_ctx, w_dir == w_ora && w_dir == R"({"e":{}})",
             "W2-R1 write OuterNUA: dir=" + w_dir + " ora=" + w_ora);

  // 3. Read missing required field "{}": MUST reject identically to oracle
  const auto miss_dir = rfl::json::read<OuterNUAW2R1>("{}");
  const auto miss_ora = read_oracle_yyjson_flag0<OuterNUAW2R1>("{}");
  CONF_CHECK(_ctx, miss_dir.has_value() == miss_ora.has_value() && !miss_dir,
             "W2-R1 reading '{}' into OuterNUA must fail (missing field 'e')");

  // 4. Hooked [[no_unique_address]] empty member must NOT bypass ReflectionType hook
  const std::string wh_dir = rfl::json::write(OuterNUAHookedW2R1{});
  const std::string wh_ora = write_oracle_yyjson_flag0(OuterNUAHookedW2R1{});
  CONF_CHECK(_ctx, wh_dir == wh_ora && wh_dir == R"({"e":77})",
             "W2-R1 write OuterNUAHooked: dir=" + wh_dir + " ora=" + wh_ora);

  g_w2r1_hook_calls = 0;
  const auto rh_dir = rfl::json::read<OuterNUAHookedW2R1>(R"({"e":77})");
  CONF_CHECK(_ctx, rh_dir.has_value() && g_w2r1_hook_calls == 1,
             "W2-R1 read OuterNUAHooked must invoke HookedEmptyW2R1(int) "
             "(calls=" + std::to_string(g_w2r1_hook_calls) + ")");
}

// R1: Non-aggregate C++20 reflected class inside aggregate outer struct
static int g_r1_dtor_calls = 0;
struct NonAggChildR1 {
  int y = 0;
  explicit NonAggChildR1(int _v) : y(_v) {}
  NonAggChildR1(const NonAggChildR1& _o) : y(_o.y) {}
  NonAggChildR1(NonAggChildR1&& _o) noexcept : y(_o.y) {}
  NonAggChildR1& operator=(const NonAggChildR1&) = default;
  NonAggChildR1& operator=(NonAggChildR1&&) noexcept = default;
  ~NonAggChildR1() { ++g_r1_dtor_calls; }
};
static_assert(!std::is_aggregate_v<NonAggChildR1>);

struct OuterWithNonAggR1 {
  NonAggChildR1 a;
  int b;
};

void test_reg_r1_non_aggregate_hooks(TestContext& _ctx) {
#ifdef RFL_JSON_INTERNAL_DIRECTJSONLEGACYHOOKS_HPP_
  constexpr bool has_read_hooks =
      rfl::json::internal::DirectJsonLegacyHooks<>::template has_read_hook_v<
          OuterWithNonAggR1, rfl::Processors<>>;
  CONF_CHECK(_ctx, has_read_hooks,
             "R1 DirectJsonLegacyHooks::has_read_hook_v<OuterWithNonAggR1> must be true");
#endif

  const std::string json = R"({"a":{"y":11},"b":22})";
  g_r1_dtor_calls = 0;
  auto r_dir = rfl::json::read<OuterWithNonAggR1>(json);
  const int dir_dtors = g_r1_dtor_calls;
  g_r1_dtor_calls = 0;
  auto r_ora = read_oracle_yyjson_flag0<OuterWithNonAggR1>(json);
  const int ora_dtors = g_r1_dtor_calls;

  CONF_CHECK(_ctx, r_dir && r_ora && r_dir->a.y == 11 && r_dir->b == 22,
             "R1 read values must match");
#ifdef RFL_JSON_INTERNAL_DIRECTJSONLEGACYHOOKS_HPP_
  CONF_CHECK(_ctx, dir_dtors == ora_dtors,
             "R1 destructor side-effect count parity: dir=" +
                 std::to_string(dir_dtors) + " vs ora=" +
                 std::to_string(ora_dtors));
#else
  // Core #335 intentionally omits recursive user-dtor detection (moved to the
  // optional Side Compat PR #355); verify value/write parity and balanced dtors.
  CONF_CHECK(_ctx, dir_dtors > 0 && rfl::json::write(*r_dir) ==
                                         write_oracle_yyjson_flag0(*r_ora),
             "R1 Core value & write parity for non-aggregate child");
#endif
}

// W2-R2: Empty-string rfl::TaggedUnion<"", ...> discriminator
struct EmptyDiscArmA {
  using Tag = rfl::Literal<"ArmA">;
  int x = 0;
  rfl::ExtraFields<rfl::Generic> extra;
};
struct EmptyDiscArmB {
  using Tag = rfl::Literal<"ArmB">;
  std::string s;
};
using EmptyDiscTU = rfl::TaggedUnion<"", EmptyDiscArmA, EmptyDiscArmB>;

struct EmptyDiscStrictA {
  using Tag = rfl::Literal<"ArmA">;
  int x = 0;
};
struct EmptyDiscStrictB {
  using Tag = rfl::Literal<"ArmB">;
  std::string s;
};
using EmptyDiscStrictTU =
    rfl::TaggedUnion<"", EmptyDiscStrictA, EmptyDiscStrictB>;

void test_reg_w2r2_empty_tagged_union_disc(TestContext& _ctx) {
  // 1. Non-first empty discriminator must NOT leak "" into ExtraFields
  const std::vector<std::string> inputs = {
      R"({"x":42,"":"ArmA"})",
      R"({"" : "ArmA", "x": 42})",
      R"({"x":42,"" : "ArmA","keep":7})",
  };
  for (std::size_t i = 0; i < inputs.size(); ++i) {
    const auto r_dir = rfl::json::read<EmptyDiscTU>(inputs[i]);
    const auto r_ora = read_oracle_yyjson_flag0<EmptyDiscTU>(inputs[i]);
    CONF_CHECK(_ctx, r_dir.has_value() && r_ora.has_value(),
               "W2-R2 read failed idx=" + std::to_string(i));
    if (r_dir && r_ora) {
      const auto* ad = rfl::get_if<EmptyDiscArmA>(&r_dir->variant());
      const auto* ao = rfl::get_if<EmptyDiscArmA>(&r_ora->variant());
      CONF_CHECK(_ctx,
                 ad != nullptr && ao != nullptr &&
                     ad->extra.size() == ao->extra.size() &&
                     !ad->extra.get("").has_value(),
                 "W2-R2 empty discriminator leaked into ExtraFields idx=" +
                     std::to_string(i) + " dir_extra_sz=" +
                     (ad ? std::to_string(ad->extra.size()) : "null") +
                     " ora_extra_sz=" +
                     (ao ? std::to_string(ao->extra.size()) : "null"));
    }
  }

  // 2. std::variant<TaggedUnion<"">, Generic> under NoExtraFields must pick TaggedUnion
  using VarTUOrGen = std::variant<EmptyDiscStrictTU, rfl::Generic>;
  const std::string non_first = R"({"x":42,"":"ArmA"})";
  const auto vd = rfl::json::read<VarTUOrGen, rfl::NoExtraFields>(non_first);
  const auto vo =
      read_oracle_yyjson_flag0<VarTUOrGen, rfl::NoExtraFields>(non_first);
  CONF_CHECK(_ctx,
             vd.has_value() && vo.has_value() && vd->index() == vo->index() &&
                 vd->index() == 0u,
             "W2-R2 variant<TaggedUnion<\"\">, Generic> selected wrong arm: dir=" +
                 (vd ? std::to_string(vd->index()) : "ERR") + " ora=" +
                 (vo ? std::to_string(vo->index()) : "ERR"));
}

// W2-R3: Default-initialized non-empty ExtraFields WITHOUT DefaultIfMissing/DefaultVal
// (noexcept default initializer triggers _fresh_default == true on DirectJsonReader!)
inline rfl::ExtraFields<int> make_seeded_extra_noexcept() noexcept {
  rfl::ExtraFields<int> ex;
  ex["seed"] = 99;
  return ex;
}
struct SeededExtraPlainW2R3 {
  int x = 0;
  rfl::ExtraFields<int> extra = make_seeded_extra_noexcept();
};

void test_reg_w2r3_default_extra_fields_cleared(TestContext& _ctx) {
  const std::string json = R"({"x":1})";
  const auto r_dir = rfl::json::read<SeededExtraPlainW2R3>(json);
  const auto r_ora = read_oracle_yyjson_flag0<SeededExtraPlainW2R3>(json);
  CONF_CHECK(_ctx, r_dir.has_value() && r_ora.has_value(),
             "W2-R3 read must succeed");
  if (r_dir && r_ora) {
    CONF_CHECK(_ctx, r_dir->extra.size() == r_ora->extra.size() && r_dir->extra.empty(),
               "W2-R3 seeded ExtraFields must be cleared without DefaultIfMissing: "
               "dir_sz=" + std::to_string(r_dir->extra.size()) +
                   " ora_sz=" + std::to_string(r_ora->extra.size()));
  }
}

// W3C-9 (companion to W2-R4): Clang silent field-name corruption on Pair<LocalInOpRShift, int>
template <class A, class B>
struct OpPairW3C9 {
  A first;
  B second;
};

struct OpRShiftHolderW3C9 {
  std::string operator>>(int) const {
    struct LocalInOpRShift {
      int val = 0;
    };
    const OpPairW3C9<LocalInOpRShift, int> p{{7}, 9};
    return rfl::json::write(p);
  }
};

void test_reg_w3c9_clang_op_rshift_field_names(TestContext& _ctx) {
  const OpRShiftHolderW3C9 h;
  const std::string out = (h >> 1);
  CONF_CHECK(_ctx, out == R"({"first":{"val":7},"second":9})",
             "W3C-9 Pair<LocalInOpRShift, int> field names corrupted: got " + out);

#if (defined(__clang__) || defined(__GNUC__)) && !defined(_MSC_VER)
  // Directly exercise parse_void_ptr_array_field_names on Clang's qualified
  // operator<< (W2-R4), operator>> (W3C-9), and operator-> signatures, which
  // fail whenever '<' or '>' inside operator tokens mutates a_depth!
  {
    constexpr std::string_view kClangOpLShift =
        "std::string_view void_ptr_array_signature() "
        "[_ptrs = VoidPtrArray<2>{{&fake_object<S::operator<<(int)::Local>.alpha, "
        "&fake_object<S::operator<<(int)::Local>.beta}}]";
    constexpr auto names =
        rfl::internal::cpp20::parse_void_ptr_array_field_names<2>(
            kClangOpLShift);
    CONF_CHECK(_ctx, names[0] == "alpha" && names[1] == "beta",
               "W2-R4 parse_void_ptr_array_field_names(operator<<): got {\"" +
                   std::string(names[0]) + "\", \"" + std::string(names[1]) +
                   "\"}");
  }
  {
    constexpr std::string_view kClangOpRShift =
        "std::string_view void_ptr_array_signature() "
        "[_ptrs = VoidPtrArray<2>{{&fake_object<Pair<S::operator>>(int)::Local, int>>.first, "
        "&fake_object<Pair<S::operator>>(int)::Local, int>>.second}}]";
    constexpr auto names =
        rfl::internal::cpp20::parse_void_ptr_array_field_names<2>(
            kClangOpRShift);
    CONF_CHECK(_ctx, names[0] == "first" && names[1] == "second",
               "W3C-9 parse_void_ptr_array_field_names(Pair<operator>>, int>): got {\"" +
                   std::string(names[0]) + "\", \"" + std::string(names[1]) +
                   "\"}");
  }
  {
    constexpr std::string_view kClangOpArrow =
        "std::string_view void_ptr_array_signature() "
        "[_ptrs = VoidPtrArray<2>{{&fake_object<Pair<S::operator->()::Local, int>>.x, "
        "&fake_object<Pair<S::operator->()::Local, int>>.y}}]";
    constexpr auto names =
        rfl::internal::cpp20::parse_void_ptr_array_field_names<2>(
            kClangOpArrow);
    CONF_CHECK(_ctx, names[0] == "x" && names[1] == "y",
               "W3C-9 parse_void_ptr_array_field_names(Pair<operator->, int>): got {\"" +
                   std::string(names[0]) + "\", \"" + std::string(names[1]) +
                   "\"}");
  }
#endif

#ifdef RFL_CONFORMANCE_TEST_CLANG_OP_LSHIFT
  struct OpLShiftHolder {
    std::string operator<<(int) const {
      struct LocalInOpLShift {
        int a = 1;
        int b = 2;
      };
      return rfl::json::write(LocalInOpLShift{3, 4});
    }
  };
  const OpLShiftHolder lh;
  const std::string lout = (lh << 1);
  CONF_CHECK(_ctx, lout == R"({"a":3,"b":4})",
             "W2-R4 operator<< local struct got " + lout);
#else
  _ctx.note("W2-R4 standalone probe also tested via probes/probe_w2r4_clang_op_lshift.cpp");
#endif
}

// LR-3 + R3: read_from_istream exceptions(eofbit) & truncated/failing streambuf
class FailingAfterPrefixBuf : public std::streambuf {
 public:
  explicit FailingAfterPrefixBuf(std::string _prefix, bool _throw_on_next)
      : prefix_(std::move(_prefix)), throw_on_next_(_throw_on_next) {}

 protected:
  int_type underflow() override {
    if (sent_) {
      if (throw_on_next_) {
        throw std::runtime_error("simulated I/O error mid-stream");
      }
      return traits_type::eof();
    }
    sent_ = true;
    setg(prefix_.data(), prefix_.data(), prefix_.data() + prefix_.size());
    return traits_type::to_int_type(prefix_[0]);
  }
  std::streamsize xsgetn(char* _s, std::streamsize _n) override {
    if (!sent_) {
      sent_ = true;
      const auto k = static_cast<std::streamsize>(prefix_.size());
      const auto take = _n < k ? _n : k;
      std::memcpy(_s, prefix_.data(), static_cast<std::size_t>(take));
      return take;
    }
    if (throw_on_next_) {
      throw std::runtime_error("simulated I/O error in xsgetn");
    }
    return 0;
  }

 private:
  std::string prefix_;
  bool throw_on_next_ = false;
  bool sent_ = false;
};

void test_reg_lr3_r3_read_from_istream(TestContext& _ctx) {
  // R3: Valid JSON with stream.exceptions(std::ios::eofbit) must NOT throw
  {
    std::istringstream iss(R"({"a":42})");
    iss.exceptions(std::ios::eofbit);
    bool threw_eof = false;
    std::optional<int> got;
    try {
      const auto r = rfl::json::read<SimpleSkipTarget>(iss);
      if (r) got = r->a;
    } catch (const std::ios_base::failure&) {
      threw_eof = true;
    }
    CONF_CHECK(_ctx, !threw_eof && got.has_value() && *got == 42,
               std::string("R3 read(istream) with exceptions(eofbit) ") +
                   (threw_eof ? "threw ios_base::failure" : "failed"));
  }

  // LR-3: Stream throwing mid-read after valid prefix "1" must NOT silently succeed with 1
  {
    FailingAfterPrefixBuf sb("1", /*throw_on_next=*/true);
    std::istream is(&sb);
    bool threw = false;
    bool succeeded = false;
    int val = -1;
    try {
      const auto r = rfl::json::read<int>(is);
      if (r.has_value()) {
        succeeded = true;
        val = *r;
      }
    } catch (...) {
      threw = true;
    }
    // Either propagating the I/O exception or returning an Error (with badbit set)
    // is safe; silently succeeding with 1 on a broken stream is the LR-3 bug!
    CONF_CHECK(_ctx, threw || !succeeded,
               "LR-3 broken streambuf after prefix '1' silently succeeded with " +
                   std::to_string(val));
  }
}

// W3C-7: rfl::Variant conditional noexcept (must not std::terminate on throwing move/copy)
struct ThrowingMoveW3C7 {
  int v = 0;
  bool arm_throw = false;
  ThrowingMoveW3C7() = default;
  ThrowingMoveW3C7(int _v, bool _arm = false) : v(_v), arm_throw(_arm) {}
  ThrowingMoveW3C7(const ThrowingMoveW3C7& _o) : v(_o.v), arm_throw(_o.arm_throw) {
    if (_o.arm_throw) throw std::runtime_error("copy boom");
  }
  ThrowingMoveW3C7(ThrowingMoveW3C7&& _o) noexcept(false)
      : v(_o.v), arm_throw(_o.arm_throw) {
    if (_o.arm_throw) throw std::runtime_error("move boom");
  }
  ThrowingMoveW3C7& operator=(const ThrowingMoveW3C7& _o) {
    if (_o.arm_throw) throw std::runtime_error("copy-assign boom");
    v = _o.v;
    arm_throw = _o.arm_throw;
    return *this;
  }
  ThrowingMoveW3C7& operator=(ThrowingMoveW3C7&& _o) noexcept(false) {
    if (_o.arm_throw) throw std::runtime_error("move-assign boom");
    v = _o.v;
    arm_throw = _o.arm_throw;
    return *this;
  }
};

void test_reg_w3c7_variant_conditional_noexcept(TestContext& _ctx) {
  using Var = rfl::Variant<int, ThrowingMoveW3C7>;
  constexpr bool nothrow_copy_ctor = std::is_nothrow_copy_constructible_v<Var>;
  constexpr bool nothrow_move_ctor = std::is_nothrow_move_constructible_v<Var>;
  constexpr bool nothrow_move_assign = std::is_nothrow_move_assignable_v<Var>;
  constexpr bool nothrow_val_move_assign =
      std::is_nothrow_assignable_v<Var&, ThrowingMoveW3C7&&>;
  constexpr bool nothrow_swap = std::is_nothrow_swappable_v<Var>;

  CONF_CHECK(_ctx, !nothrow_copy_ctor,
             "W3C-7 Variant(const Variant&) must not be noexcept for ThrowingMove");
  CONF_CHECK(_ctx, !nothrow_move_ctor,
             "W3C-7 Variant(Variant&&) must not be noexcept for ThrowingMove");
  CONF_CHECK(_ctx, !nothrow_move_assign,
             "W3C-7 Variant::operator=(Variant&&) must not be noexcept for ThrowingMove");
  CONF_CHECK(_ctx, !nothrow_val_move_assign,
             "W3C-7 Variant::operator=(T&&) must not be noexcept for ThrowingMove");
  CONF_CHECK(_ctx, !nothrow_swap,
             "W3C-7 Variant::swap must not be noexcept for ThrowingMove");

  // Only invoke the runtime throw path when traits are non-noexcept so we don't
  // call std::terminate() on pre-#104 checkouts while still proving runtime safety
  // once fixed.
  if (!nothrow_copy_ctor && !nothrow_move_assign) {
    Var src(ThrowingMoveW3C7{7, false});
    rfl::get<ThrowingMoveW3C7>(src).arm_throw = true;
    bool caught_copy = false;
    try {
      Var dst(src);
      (void)dst;
    } catch (const std::runtime_error&) {
      caught_copy = true;
    }
    CONF_CHECK(_ctx, caught_copy, "W3C-7 runtime copy throw must be catchable");

    Var dst2(42);
    bool caught_move = false;
    try {
      dst2 = std::move(src);
    } catch (const std::runtime_error&) {
      caught_move = true;
    }
    CONF_CHECK(_ctx, caught_move, "W3C-7 runtime move-assign throw must be catchable");
  }
}

// W4-1: Root rfl::Generic + AddNamespacedTagsToVariants (and AddTagsToVariants)
// Note: AddTagsToVariants on rfl::Generic fails upstream FieldVariantParser's
// static_assert(no_duplicate_field_names) because Object<Generic> and
// vector<Generic> share stripped tag "Generic>"; AddNamespacedTagsToVariants
// has distinct tags and exercises the exact W4-1 missing
// is_direct_processor_pack_v guard on root Generic read & write!
void test_reg_w4_1_root_generic_add_tags(TestContext& _ctx) {
  const rfl::Generic g_int(std::int64_t{42});
  const std::string w_dir =
      rfl::json::write<rfl::AddNamespacedTagsToVariants>(g_int);
  const std::string w_ora =
      write_oracle_yyjson_flag0<rfl::AddNamespacedTagsToVariants>(g_int);
  CONF_CHECK(_ctx, w_dir == w_ora,
             "W4-1 write<AddNamespacedTagsToVariants>(Generic): dir=" +
                 w_dir + " vs ora=" + w_ora);
  const auto r_dir =
      rfl::json::read<rfl::Generic, rfl::AddNamespacedTagsToVariants>(w_ora);
  const auto r_ora =
      read_oracle_yyjson_flag0<rfl::Generic, rfl::AddNamespacedTagsToVariants>(
          w_ora);
  CONF_CHECK(_ctx, r_dir.has_value() && r_ora.has_value(),
             "W4-1 read<Generic, AddNamespacedTagsToVariants> must succeed");
  if (r_dir && r_ora) {
    std::string diff;
    CONF_CHECK(_ctx, generic_equal_exact(*r_dir, *r_ora, diff),
               "W4-1 read<Generic, AddNamespacedTagsToVariants> diff: " + diff);
  }
}

// W2-R5: Embedded NUL in rfl::TaggedUnion<"a\0b", ...> discriminator
struct NulDiscArmA {
  using Tag = rfl::Literal<"ArmA">;
  int x = 0;
};
struct NulDiscArmB {
  using Tag = rfl::Literal<"ArmB">;
  int y = 0;
};
using NulDiscTU = rfl::TaggedUnion<"a\0b", NulDiscArmA, NulDiscArmB>;

void test_reg_w2r5_nul_tagged_union_disc(TestContext& _ctx) {
  const std::string input = R"({"a\u0000b":"ArmA","x":7})";
  const auto r_dir = rfl::json::read<NulDiscTU>(input);
  const auto r_ora = read_oracle_yyjson_flag0<NulDiscTU>(input);
  CONF_CHECK(_ctx, r_dir.has_value() && r_ora.has_value(),
             std::string("W2-R5 NUL discriminator read parity: dir=") +
                 (r_dir ? "OK" : r_dir.error().what()) +
                 " ora=" + (r_ora ? "OK" : r_ora.error().what()));
  if (r_dir && r_ora) {
    const std::string w_dir = rfl::json::write(*r_dir);
    const std::string w_ora = write_oracle_yyjson_flag0(*r_ora);
    CONF_CHECK(_ctx, w_dir == w_ora,
               "W2-R5 write parity: dir=" + w_dir + " ora=" + w_ora);
  }
}

// R2: Default-constructed std::string_view{} (data() == nullptr, size() == 0)
// in DOM Writer (object keys & values) vs Direct write parity
void test_reg_r2_null_string_view_write(TestContext& _ctx) {
  auto check_sv_write = [&](const auto& obj, const std::string& label) {
    bool dir_ok = false;
    bool ora_ok = false;
    std::string w_dir;
    std::string w_ora;
    std::string dir_err;
    std::string ora_err;
    try {
      w_dir = rfl::json::write(obj);
      dir_ok = true;
    } catch (const std::exception& e) {
      dir_err = e.what();
    }
    try {
      w_ora = write_oracle_yyjson_flag0(obj);
      ora_ok = true;
    } catch (const std::exception& e) {
      ora_err = e.what();
    }
    CONF_CHECK(_ctx, dir_ok && ora_ok && w_dir == w_ora,
               "R2 " + label + ": dir=" + (dir_ok ? w_dir : ("THROW:" + dir_err)) +
                   " vs ora=" + (ora_ok ? w_ora : ("THROW:" + ora_err)));
  };

  check_sv_write(std::string_view{}, "root_sv");
  check_sv_write(std::map<std::string_view, int>{{std::string_view{}, 1}},
                 "map_sv_int");
  check_sv_write(
      std::map<std::string_view, std::vector<int>>{{std::string_view{}, {1}}},
      "map_sv_vec");
  check_sv_write(
      std::map<std::string_view, std::optional<int>>{
          {std::string_view{}, std::nullopt}},
      "map_sv_null");
  check_sv_write(
      std::map<std::string_view, SimpleSkipTarget>{{std::string_view{}, {5}}},
      "map_sv_obj");

  // Direct Writer API with default-constructed std::string_view{} (data()==nullptr)
  // hitting Writer.hpp:160 & Writer.cpp:75, 98, 120 directly.
  {
    rfl::json::Writer w;
    auto root = w.object_as_root(4);
    auto check_writer_op = [&](const char* op_name, auto fn) {
      bool ok = false;
      std::string err;
      try {
        fn();
        ok = true;
      } catch (const std::exception& e) {
        err = e.what();
      }
      CONF_CHECK(_ctx, ok,
                 std::string("R2 Writer::") + op_name +
                     "(std::string_view{}) threw: " + err);
    };
    check_writer_op("add_value_to_object",
                    [&] { w.add_value_to_object(std::string_view{}, 1, &root); });
    check_writer_op("add_array_to_object",
                    [&] { w.add_array_to_object(std::string_view{}, 0, &root); });
    check_writer_op("add_object_to_object",
                    [&] { w.add_object_to_object(std::string_view{}, 0, &root); });
    check_writer_op("add_null_to_object",
                    [&] { w.add_null_to_object(std::string_view{}, &root); });
  }
}

// R4: valueless_by_exception() rfl::Generic must throw std::bad_variant_access
struct ThrowToObjR4 {
  operator rfl::Generic::Object() const {
    throw std::runtime_error("make valueless");
  }
};

inline rfl::Generic make_valueless_generic() {
  rfl::Generic::VariantType v(true);
  try {
    v.emplace<rfl::Generic::Object>(ThrowToObjR4{});
  } catch (const std::runtime_error&) {
  }
  return rfl::Generic(std::move(v));
}

void test_reg_r4_valueless_generic(TestContext& _ctx) {
  const rfl::Generic g = make_valueless_generic();
  CONF_CHECK(_ctx, g.get().valueless_by_exception(),
             "R4 setup: Generic must be valueless_by_exception");

  bool dir_bva = false;
  bool ora_bva = false;
  std::string dir_out;
  try {
    dir_out = rfl::json::write(g);
  } catch (const std::bad_variant_access&) {
    dir_bva = true;
  }
  try {
    (void)write_oracle_yyjson_flag0(g);
  } catch (const std::bad_variant_access&) {
    ora_bva = true;
  }
  CONF_CHECK(_ctx, dir_bva && ora_bva,
             "R4 direct write(valueless Generic) must throw std::bad_variant_access "
             "(dir_bva=" + std::string(dir_bva ? "1" : "0") +
                 " dir_out=" + dir_out +
                 " ora_bva=" + (ora_bva ? "1" : "0") + ")");

  // Also check deep iterative path (depth >= 256)
  rfl::Generic deep = make_valueless_generic();
  for (int i = 0; i < 260; ++i) {
    rfl::Generic::Array arr;
    arr.push_back(std::move(deep));
    deep = rfl::Generic(std::move(arr));
  }
  bool deep_bva = false;
  try {
    (void)rfl::json::write(deep);
  } catch (const std::bad_variant_access&) {
    deep_bva = true;
  }
  CONF_CHECK(_ctx, deep_bva,
             "R4 deep iterative write(valueless Generic) must throw std::bad_variant_access");
}

// W3-A1: const map values & const move-only map values
void test_reg_w3a1_const_map_variant_values(TestContext& _ctx) {
  check_typed_parity<std::map<std::string, const int>>(
      _ctx, R"({"a":1,"b":2,"a":3})", "W3-A1_map_const_int");
  check_typed_parity<std::variant<const int, std::string>>(
      _ctx, "42", "W3-A1_variant_const_int");
#ifdef RFL_CONFORMANCE_TEST_W3A1_CONST_MOVE_ONLY
  check_typed_parity<std::map<std::string, const std::unique_ptr<int>>>(
      _ctx, R"({"a":7,"b":null})", "W3-A1_map_const_uptr");
#else
  _ctx.note("W3-A1 const move-only compile probe tested separately via "
            "probes/probe_w3a1_const_move_only.cpp");
#endif
}

}  // namespace rfl_conformance_tier0

int main(int argc, char** argv) {
  using namespace rfl_conformance;
  using namespace rfl_conformance_tier0;

  const CliOptions opts = parse_cli(argc, argv);

  const std::vector<TestCase> cases = {
      // Core External Parser & OSS Conformance Modules
      {"T0-M1", "conformance", "JSONTestSuite_35_i_cases_vs_yyjson_flag0",
       test_json_test_suite_35_i_cases},
      {"T0-M2", "conformance", "malformed_inside_skipped_fields_and_keys",
       test_malformed_inside_skipped_fields},
      {"T0-M3", "conformance", "glaze26_utf8_and_simdjson_dense_escape_0_70",
       test_utf8_and_dense_escape_sweeps},
      {"T0-M4", "guard-page", "posix_mmap_PROT_NONE_nnt_slices",
       test_mmap_guard_page_nnt},
      {"T0-M5", "ieee754", "hard_floats_7125_shorter_interval_LR2_locale",
       test_ieee754_floats_and_locale},
      {"T0-M6", "oss-torture", "jsonrpc_2_0_and_oss_structs_wide_istream",
       test_jsonrpc_and_oss_torture_structs},

      // Explicit Waves 1-4 Regressions (one per ID)
      {"REG-B1", "wave1", "B1_write_into_aliasing_and_exception_safety",
       test_reg_b1_write_into_aliasing},
      {"REG-B2", "wave1", "B2_bare_neg_zero_vs_neg_zero_point_zero",
       test_reg_b2_bare_neg_zero},
      {"REG-B3", "wave1", "B3_no_extra_fields_vs_fail_fast_contract",
       test_reg_b3_no_extra_fields_contract},
      {"REG-B4", "wave1", "B4_shared_ptr_and_ref_direct_eligibility",
       test_reg_b4_shared_ptr_ref_direct_eligibility},
      {"REG-B5", "wave1", "B5_nested_default_extra_fields_preservation",
       test_reg_b5_nested_default_extra_fields},
      {"REG-B6", "wave1", "B6_default_val_skip_unwrap_parity",
       test_reg_b6_default_val_skip_unwrap},
      {"REG-B7", "wave1", "B7_ctrl_delimiters_and_tls_bailout_hygiene",
       test_reg_b7_ctrl_delimiters_and_tls_bailout},
      {"REG-H1", "wave1", "H1_exact_yyjson_flag0_bom_oracle_parity",
       test_reg_h1_bom_oracle_parity},
      {"REG-LR1", "wave2", "LR1_forward_declared_skip_incomplete_type",
       test_reg_lr1_skip_incomplete},
      {"REG-W2R1", "wave2", "W2R1_no_unique_address_empty_struct",
       test_reg_w2r1_no_unique_address},
      {"REG-R1", "wave2", "R1_non_aggregate_reflected_class_hooks",
       test_reg_r1_non_aggregate_hooks},
      {"REG-W2R2", "wave2", "W2R2_empty_string_tagged_union_discriminator",
       test_reg_w2r2_empty_tagged_union_disc},
      {"REG-W2R3", "wave2", "W2R3_default_extra_fields_cleared_without_default_if_missing",
       test_reg_w2r3_default_extra_fields_cleared},
      {"REG-W3C9", "wave2-3", "W3C9_W2R4_clang_operator_shift_field_names",
       test_reg_w3c9_clang_op_rshift_field_names},
      {"REG-LR3-R3", "wave2", "LR3_R3_read_from_istream_eofbit_and_io_error",
       test_reg_lr3_r3_read_from_istream},
      {"REG-W3C7", "wave3", "W3C7_variant_conditional_noexcept",
       test_reg_w3c7_variant_conditional_noexcept},
      {"REG-W4-1", "wave4", "W4_1_root_generic_add_tags_to_variants",
       test_reg_w4_1_root_generic_add_tags},
      {"REG-W2R5", "wave2", "W2R5_embedded_nul_tagged_union_discriminator",
       test_reg_w2r5_nul_tagged_union_disc},
      {"REG-R2", "wave2", "R2_default_constructed_string_view_write_parity",
       test_reg_r2_null_string_view_write},
      {"REG-R4", "wave2", "R4_valueless_by_exception_generic_parity",
       test_reg_r4_valueless_generic},
      {"REG-W3A1", "wave3", "W3A1_const_map_and_variant_values",
       test_reg_w3a1_const_map_variant_values},
  };

  return run_suite("tier0_json_conformance", cases, opts);
}
