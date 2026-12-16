#pragma once

#include <array>
#include <charconv>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <limits>
#include <numeric>
#include <optional>
#include <random>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace json_maxxing::glaze_fixtures {

// =========================================================================
// Canonical RFC-8259 JSON encoding helpers (shared between reflect-cpp &
// Glaze so every _read workload parses byte-for-byte identical input JSON)
// =========================================================================

inline void append_json_string(std::string& out, std::string_view s) {
  out.push_back('"');
  for (unsigned char c : s) {
    switch (c) {
      case '"': out.append("\\\"", 2); break;
      case '\\': out.append("\\\\", 2); break;
      case '\b': out.append("\\b", 2); break;
      case '\f': out.append("\\f", 2); break;
      case '\n': out.append("\\n", 2); break;
      case '\r': out.append("\\r", 2); break;
      case '\t': out.append("\\t", 2); break;
      default:
        if (c < 0x20) {
          char buf[8];
          std::snprintf(buf, sizeof(buf), "\\u%04x", static_cast<unsigned>(c));
          out.append(buf, 6);
        } else {
          out.push_back(static_cast<char>(c));
        }
    }
  }
  out.push_back('"');
}

template <class Int>
inline void append_int(std::string& out, Int v) {
  char buf[32];
  auto [ptr, ec] = std::to_chars(buf, buf + sizeof(buf), v);
  if (ec != std::errc{}) {
    throw std::runtime_error("append_int failed");
  }
  out.append(buf, static_cast<std::size_t>(ptr - buf));
}

template <class Float>
inline void append_float(std::string& out, Float v) {
  char buf[64];
  auto [ptr, ec] = std::to_chars(buf, buf + sizeof(buf), v, std::chars_format::general);
  if (ec != std::errc{}) {
    throw std::runtime_error("append_float failed");
  }
  out.append(buf, static_cast<std::size_t>(ptr - buf));
}

inline std::string serialize_string_vec_json(const std::vector<std::string>& vec) {
  std::string out;
  out.reserve(vec.size() * 280 + 16);
  out.push_back('[');
  for (std::size_t i = 0; i < vec.size(); ++i) {
    if (i > 0) out.push_back(',');
    append_json_string(out, vec[i]);
  }
  out.push_back(']');
  return out;
}

// =========================================================================
// PART 1: Published Glaze Benchmarks (stephenberry/json_performance)
//   1. obj_t  — Glaze README headline benchmark (670 B minified)
//   2. abc_t  — Out-of-sequence 26-key ABC test (z..a JSON -> a..z struct)
// =========================================================================

inline constexpr std::string_view kPubObjMinifiedJson =
    R"({"fixed_object":{"int_array":[0,1,2,3,4,5,6],"float_array":[0.1,0.2,0.3,0.4,0.5,0.6],"double_array":[3288398.238,2.33e+24,28.9,0.928759872,0.22222848,0.1,0.2,0.3,0.4]},"fixed_name_object":{"name0":"James","name1":"Abraham","name2":"Susan","name3":"Frank","name4":"Alicia"},"another_object":{"string":"here is some text","another_string":"Hello World","escaped_text":"{\"some key\":\"some string value\"}","boolean":false,"nested_object":{"v3s":[[0.12345,0.23456,0.001345],[0.3894675,97.39827,297.92387],[18.18,87.289,2988.298]],"id":"298728949872"}},"string_array":["Cat","Dog","Elephant","Tiger"],"string":"Hello world","number":3.14,"boolean":true,"another_bool":false})";

struct FixedObject {
  std::vector<int> int_array;
  std::vector<float> float_array;
  std::vector<double> double_array;
};

struct FixedNameObject {
  std::string name0;
  std::string name1;
  std::string name2;
  std::string name3;
  std::string name4;
};

struct NestedObject {
  std::vector<std::array<double, 3>> v3s;
  std::string id;
};

struct AnotherObject {
  std::string string;
  std::string another_string;
  std::string escaped_text;
  bool boolean = false;
  NestedObject nested_object;
};

struct PubObj {
  FixedObject fixed_object;
  FixedNameObject fixed_name_object;
  AnotherObject another_object;
  std::vector<std::string> string_array;
  std::string string;
  double number = 0.0;
  bool boolean = false;
  bool another_bool = false;
};

inline void verify_pub_obj(const PubObj& o, const char* tag) {
  if (o.fixed_object.int_array.size() != 7 || o.fixed_object.int_array[6] != 6 ||
      o.fixed_object.float_array.size() != 6 || o.fixed_object.double_array.size() != 9 ||
      o.fixed_name_object.name0 != "James" || o.fixed_name_object.name4 != "Alicia" ||
      o.another_object.string != "here is some text" ||
      o.another_object.another_string != "Hello World" ||
      o.another_object.escaped_text != "{\"some key\":\"some string value\"}" ||
      o.another_object.boolean != false ||
      o.another_object.nested_object.v3s.size() != 3 ||
      o.another_object.nested_object.id != "298728949872" ||
      o.string_array.size() != 4 || o.string_array[3] != "Tiger" ||
      o.string != "Hello world" || std::abs(o.number - 3.14) > 1e-12 ||
      o.boolean != true || o.another_bool != false) {
    throw std::runtime_error(std::string(tag) + ": PubObj verification mismatch");
  }
}

struct AbcObj {
  std::vector<std::int64_t> a, b, c, d, e, f, g, h, i, j, k, l, m;
  std::vector<std::int64_t> n, o, p, q, r, s, t, u, v, w, x, y, z;
};

inline AbcObj make_abc_obj() {
  AbcObj obj;
  auto fill = [](std::vector<std::int64_t>& vec) {
    vec.resize(1000);
    std::iota(vec.begin(), vec.end(), std::int64_t{0});
  };
  fill(obj.a); fill(obj.b); fill(obj.c); fill(obj.d); fill(obj.e); fill(obj.f); fill(obj.g);
  fill(obj.h); fill(obj.i); fill(obj.j); fill(obj.k); fill(obj.l); fill(obj.m); fill(obj.n);
  fill(obj.o); fill(obj.p); fill(obj.q); fill(obj.r); fill(obj.s); fill(obj.t); fill(obj.u);
  fill(obj.v); fill(obj.w); fill(obj.x); fill(obj.y); fill(obj.z);
  return obj;
}

// Reversed key order "z" .. "a" (verbatim ABC out-of-sequence test from json_performance)
inline std::string make_abc_reversed_json() {
  std::string arr;
  arr.reserve(4096);
  arr.push_back('[');
  for (int i = 0; i < 1000; ++i) {
    if (i > 0) arr.push_back(',');
    append_int(arr, i);
  }
  arr.push_back(']');

  std::string out;
  out.reserve(26 * (arr.size() + 6) + 8);
  out.push_back('{');
  for (int idx = 25; idx >= 0; --idx) {
    if (idx < 25) out.push_back(',');
    out.push_back('"');
    out.push_back(static_cast<char>('a' + idx));
    out.append("\":", 2);
    out.append(arr);
  }
  out.push_back('}');
  return out;
}

inline void verify_abc_obj(const AbcObj& o, const char* tag) {
  auto chk = [&](const std::vector<std::int64_t>& vec) {
    return vec.size() == 1000 && vec.front() == 0 && vec[500] == 500 && vec.back() == 999;
  };
  if (!chk(o.a) || !chk(o.b) || !chk(o.c) || !chk(o.d) || !chk(o.e) || !chk(o.f) ||
      !chk(o.g) || !chk(o.h) || !chk(o.i) || !chk(o.j) || !chk(o.k) || !chk(o.l) ||
      !chk(o.m) || !chk(o.n) || !chk(o.o) || !chk(o.p) || !chk(o.q) || !chk(o.r) ||
      !chk(o.s) || !chk(o.t) || !chk(o.u) || !chk(o.v) || !chk(o.w) || !chk(o.x) ||
      !chk(o.y) || !chk(o.z)) {
    throw std::runtime_error(std::string(tag) + ": AbcObj verification mismatch");
  }
}

// =========================================================================
// PART 2: Glaze In-Repo Benchmarks (tests/json_performance/ + benchmarks/)
// =========================================================================

// --- 2.1 Strings (tests/json_performance/json_perf_strings.cpp) ---
inline constexpr std::string_view kEscapedCharset{
    "!#$%&'()*+,-./0123456789:;<=>?@ABCDEFGHIJKLMNOPQRSTUVWXYZ[]^_`abcdefghijklmnopqrstuvwxyz{|}~\"\\\r\b\f\t\n"};
inline constexpr std::string_view kBasicCharset{
    "!#$%&'()*+,-./0123456789:;<=>?@ABCDEFGHIJKLMNOPQRSTUVWXYZ[]^_`abcdefghijklmnopqrstuvwxyz{|}~"};

inline std::vector<std::string> make_strings_vec(std::size_t n, std::string_view cs, std::uint32_t seed) {
  std::mt19937 gen{seed};
  std::uniform_int_distribution<std::uint32_t> len_dist{0, 512};
  std::uniform_int_distribution<std::size_t> ch_dist{0, cs.size() - 1};
  std::vector<std::string> vec;
  vec.reserve(n);
  for (std::size_t i = 0; i < n; ++i) {
    const auto len = len_dist(gen);
    std::string s;
    s.reserve(len);
    for (std::uint32_t x = 0; x < len; ++x) {
      s.push_back(cs[ch_dist(gen)]);
    }
    vec.push_back(std::move(s));
  }
  return vec;
}

// --- 2.2 Big Mixed UTF-8/Emoji + Numeric Object (json_perf_benchmark.cpp) ---
struct BigMixedItem {
  std::vector<std::string> testStrings;
  std::vector<std::uint64_t> testUints;
  std::vector<double> testDoubles;
  std::vector<std::int64_t> testInts;
  std::vector<bool> testBools;
};

struct BigMixedObj {
  std::vector<BigMixedItem> a, b, c, d, e, f, g, h, i, j, k, l, m;
  std::vector<BigMixedItem> n, o, p, q, r, s, t, u, v, w, x, y, z;
};

namespace detail {

inline std::string make_emoji_utf8(std::mt19937_64& gen) {
  static constexpr std::array<std::pair<char32_t, char32_t>, 7> kEmojiRanges = {{
      {0x1F600, 0x1F64F},
      {0x1F300, 0x1F5FF},
      {0x1F680, 0x1F6FF},
      {0x2600, 0x26FF},
      {0x2700, 0x27BF},
      {0x1F900, 0x1F9FF},
      {0x1FA70, 0x1FAFF},
  }};
  std::size_t total = 0;
  for (const auto& [lo, hi] : kEmojiRanges) {
    total += static_cast<std::size_t>(hi - lo + 1);
  }
  std::uniform_int_distribution<std::size_t> dis(0, total - 1);
  std::size_t idx = dis(gen);
  char32_t cp = 0x1F600;
  for (const auto& [lo, hi] : kEmojiRanges) {
    const std::size_t span = static_cast<std::size_t>(hi - lo + 1);
    if (idx < span) {
      cp = static_cast<char32_t>(lo + idx);
      break;
    }
    idx -= span;
  }
  std::string res;
  if (cp <= 0x7F) {
    res.push_back(static_cast<char>(cp));
  } else if (cp <= 0x7FF) {
    res.push_back(static_cast<char>(0xC0 | ((cp >> 6) & 0x1F)));
    res.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
  } else if (cp <= 0xFFFF) {
    res.push_back(static_cast<char>(0xE0 | ((cp >> 12) & 0x0F)));
    res.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
    res.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
  } else {
    res.push_back(static_cast<char>(0xF0 | ((cp >> 18) & 0x07)));
    res.push_back(static_cast<char>(0x80 | ((cp >> 12) & 0x3F)));
    res.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
    res.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
  }
  return res;
}

inline void append_big_mixed_vec_json(std::string& out, char key, const std::vector<BigMixedItem>& vec, bool comma) {
  if (comma) out.push_back(',');
  out.push_back('"');
  out.push_back(key);
  out.append("\":[", 3);
  for (std::size_t i = 0; i < vec.size(); ++i) {
    if (i > 0) out.push_back(',');
    const auto& it = vec[i];
    out.append("{\"testStrings\":[");
    for (std::size_t j = 0; j < it.testStrings.size(); ++j) {
      if (j > 0) out.push_back(',');
      append_json_string(out, it.testStrings[j]);
    }
    out.append("],\"testUints\":[");
    for (std::size_t j = 0; j < it.testUints.size(); ++j) {
      if (j > 0) out.push_back(',');
      append_int(out, it.testUints[j]);
    }
    out.append("],\"testDoubles\":[");
    for (std::size_t j = 0; j < it.testDoubles.size(); ++j) {
      if (j > 0) out.push_back(',');
      append_float(out, it.testDoubles[j]);
    }
    out.append("],\"testInts\":[");
    for (std::size_t j = 0; j < it.testInts.size(); ++j) {
      if (j > 0) out.push_back(',');
      append_int(out, it.testInts[j]);
    }
    out.append("],\"testBools\":[");
    for (std::size_t j = 0; j < it.testBools.size(); ++j) {
      if (j > 0) out.push_back(',');
      out.append(it.testBools[j] ? "true" : "false");
    }
    out.append("]}");
  }
  out.push_back(']');
}

}  // namespace detail

inline BigMixedObj make_big_mixed_obj() {
  std::mt19937_64 gen{1};

  auto rand_normal_pos = [&](double mean, double sd) -> double {
    std::normal_distribution<double> dist{mean, sd};
    double r = dist(gen);
    if (r < 0.0) r = -r;
    return r;
  };
  auto rand_u64_range = [&](std::uint64_t hi) -> std::uint64_t {
    std::uniform_int_distribution<std::uint64_t> dis(0, hi);
    return dis(gen);
  };
  auto rand_bool = [&]() -> bool {
    return rand_normal_pos(50.0, 50.0) >= 50.0;
  };
  auto rand_string = [&]() -> std::string {
    const auto len = static_cast<std::int32_t>(std::min(rand_normal_pos(64.0, 16.0), 256.0));
    const std::uint64_t ucount = rand_u64_range(static_cast<std::uint64_t>(std::max<std::int32_t>(0, len / 8)));
    const std::int32_t emoji_pos = (ucount > 0) ? static_cast<std::int32_t>(static_cast<double>(len) / static_cast<double>(ucount)) : -1;
    std::string res;
    res.reserve(static_cast<std::size_t>(std::max<std::int32_t>(0, len)) + 8);
    for (std::int32_t ix = 0; ix < len; ++ix) {
      if (ix == emoji_pos) {
        res += detail::make_emoji_utf8(gen);
      }
      res.push_back(kEscapedCharset[rand_u64_range(kEscapedCharset.size() - 1)]);
    }
    return res;
  };
  auto rand_double = [&]() -> double {
    double v = rand_normal_pos(0.0, (std::numeric_limits<double>::max)() / 50000000.0);
    if (!std::isfinite(v)) v = 1.0e100;
    return rand_bool() ? v : -v;
  };
  auto rand_uint = [&]() -> std::uint64_t {
    constexpr double kMaxU64Double = 18446744073709549568.0;  // largest double < 2^64
    double v = rand_normal_pos(static_cast<double>((std::numeric_limits<std::uint64_t>::max)() / 2),
                               static_cast<double>((std::numeric_limits<std::uint64_t>::max)() / 2));
    if (!std::isfinite(v) || v > kMaxU64Double) v = kMaxU64Double;
    return static_cast<std::uint64_t>(v);
  };
  auto rand_int = [&]() -> std::int64_t {
    constexpr double kMaxI64Double = 9223372036854774784.0;  // largest double < 2^63
    double v = rand_normal_pos(0.0, static_cast<double>((std::numeric_limits<std::int64_t>::max)()));
    if (!std::isfinite(v) || v > kMaxI64Double) v = kMaxI64Double;
    const auto mag = static_cast<std::int64_t>(v);
    return rand_bool() ? mag : -mag;
  };

  auto fill = [&](std::vector<BigMixedItem>& vec) {
    const auto sz1 = static_cast<std::size_t>(std::min(rand_normal_pos(35.0, 10.0), 80.0));
    const double sz2 = std::min(rand_normal_pos(15.0, 10.0), 40.0);
    const double sz3 = std::min(rand_normal_pos(5.0, 1.0), 10.0);
    vec.resize(sz1);
    for (std::size_t x = 0; x < sz1; ++x) {
      auto n_str = static_cast<std::size_t>(std::min(rand_normal_pos(sz2, sz3), 50.0));
      vec[x].testStrings.reserve(n_str);
      for (std::size_t y = 0; y < n_str; ++y) vec[x].testStrings.push_back(rand_string());

      auto n_u = static_cast<std::size_t>(std::min(rand_normal_pos(sz2, sz3), 50.0));
      vec[x].testUints.reserve(n_u);
      for (std::size_t y = 0; y < n_u; ++y) vec[x].testUints.push_back(rand_uint());

      auto n_i = static_cast<std::size_t>(std::min(rand_normal_pos(sz2, sz3), 50.0));
      vec[x].testInts.reserve(n_i);
      for (std::size_t y = 0; y < n_i; ++y) vec[x].testInts.push_back(rand_int());

      auto n_b = static_cast<std::size_t>(std::min(rand_normal_pos(sz2, sz3), 50.0));
      vec[x].testBools.reserve(n_b);
      for (std::size_t y = 0; y < n_b; ++y) vec[x].testBools.push_back(rand_bool());

      auto n_d = static_cast<std::size_t>(std::min(rand_normal_pos(sz2, sz3), 50.0));
      vec[x].testDoubles.reserve(n_d);
      for (std::size_t y = 0; y < n_d; ++y) vec[x].testDoubles.push_back(rand_double());
    }
  };

  BigMixedObj obj;
  fill(obj.a); fill(obj.b); fill(obj.c); fill(obj.d); fill(obj.e); fill(obj.f); fill(obj.g);
  fill(obj.h); fill(obj.i); fill(obj.j); fill(obj.k); fill(obj.l); fill(obj.m); fill(obj.n);
  fill(obj.o); fill(obj.p); fill(obj.q); fill(obj.r); fill(obj.s); fill(obj.t); fill(obj.u);
  fill(obj.v); fill(obj.w); fill(obj.x); fill(obj.y); fill(obj.z);
  return obj;
}

inline std::string serialize_big_mixed_json(const BigMixedObj& obj) {
  std::string out;
  out.reserve(3 * 1024 * 1024);
  out.push_back('{');
  detail::append_big_mixed_vec_json(out, 'a', obj.a, false);
  detail::append_big_mixed_vec_json(out, 'b', obj.b, true);
  detail::append_big_mixed_vec_json(out, 'c', obj.c, true);
  detail::append_big_mixed_vec_json(out, 'd', obj.d, true);
  detail::append_big_mixed_vec_json(out, 'e', obj.e, true);
  detail::append_big_mixed_vec_json(out, 'f', obj.f, true);
  detail::append_big_mixed_vec_json(out, 'g', obj.g, true);
  detail::append_big_mixed_vec_json(out, 'h', obj.h, true);
  detail::append_big_mixed_vec_json(out, 'i', obj.i, true);
  detail::append_big_mixed_vec_json(out, 'j', obj.j, true);
  detail::append_big_mixed_vec_json(out, 'k', obj.k, true);
  detail::append_big_mixed_vec_json(out, 'l', obj.l, true);
  detail::append_big_mixed_vec_json(out, 'm', obj.m, true);
  detail::append_big_mixed_vec_json(out, 'n', obj.n, true);
  detail::append_big_mixed_vec_json(out, 'o', obj.o, true);
  detail::append_big_mixed_vec_json(out, 'p', obj.p, true);
  detail::append_big_mixed_vec_json(out, 'q', obj.q, true);
  detail::append_big_mixed_vec_json(out, 'r', obj.r, true);
  detail::append_big_mixed_vec_json(out, 's', obj.s, true);
  detail::append_big_mixed_vec_json(out, 't', obj.t, true);
  detail::append_big_mixed_vec_json(out, 'u', obj.u, true);
  detail::append_big_mixed_vec_json(out, 'v', obj.v, true);
  detail::append_big_mixed_vec_json(out, 'w', obj.w, true);
  detail::append_big_mixed_vec_json(out, 'x', obj.x, true);
  detail::append_big_mixed_vec_json(out, 'y', obj.y, true);
  detail::append_big_mixed_vec_json(out, 'z', obj.z, true);
  out.push_back('}');
  return out;
}

inline std::size_t count_big_mixed_items(const BigMixedObj& o) {
  return o.a.size() + o.b.size() + o.c.size() + o.d.size() + o.e.size() + o.f.size() +
         o.g.size() + o.h.size() + o.i.size() + o.j.size() + o.k.size() + o.l.size() +
         o.m.size() + o.n.size() + o.o.size() + o.p.size() + o.q.size() + o.r.size() +
         o.s.size() + o.t.size() + o.u.size() + o.v.size() + o.w.size() + o.x.size() +
         o.y.size() + o.z.size();
}

// --- 2.3 Discord Guild Schema (tests/json_performance/json_perf_discord.cpp) ---
// Preserves all 8 structs and all 143 field names from Glaze's json_perf_discord.cpp,
// using std::optional<std::string> for nullable string fields and realistic populated
// channels/members/roles so every wide struct (56-field guild, 31-field channel,
// 18-field user, 13-field member, 13-field role) is genuinely exercised.
struct DiscordIconEmoji {
  std::optional<std::string> name;
  std::optional<std::string> id;
};

struct DiscordPermissionOverwrite {
  std::string allow;
  std::string deny;
  std::string id;
  std::int64_t type = 0;
};

struct DiscordChannel {
  std::vector<DiscordPermissionOverwrite> permission_overwrites;
  std::optional<std::string> last_message_id;
  std::int64_t default_thread_rate_limit_per_user = 0;
  std::vector<std::string> applied_tags;
  std::vector<std::string> recipients;
  std::int64_t default_auto_archive_duration = 0;
  std::optional<std::string> status;
  std::string last_pin_timestamp;
  std::optional<std::string> topic;
  std::int64_t rate_limit_per_user = 0;
  DiscordIconEmoji icon_emoji;
  std::int64_t total_message_sent = 0;
  std::int64_t video_quality_mode = 0;
  std::string application_id;
  std::string permissions;
  std::int64_t message_count = 0;
  std::string parent_id;
  std::int64_t member_count = 0;
  std::string owner_id;
  std::string guild_id;
  std::int64_t user_limit = 0;
  std::int64_t position = 0;
  std::string name;
  std::string icon;
  std::int64_t version = 0;
  std::int64_t bitrate = 0;
  std::string id;
  std::int64_t flags = 0;
  std::int64_t type = 0;
  bool managed = false;
  bool nsfw = false;
};

struct DiscordUser {
  std::optional<std::string> avatar_decoration_data;
  std::optional<std::string> display_name;
  std::optional<std::string> global_name;
  std::optional<std::string> avatar;
  std::optional<std::string> banner;
  std::optional<std::string> locale;
  std::string discriminator;
  std::string user_name;
  std::int64_t accent_color = 0;
  std::int64_t premium_type = 0;
  std::int64_t public_flags = 0;
  std::string email;
  bool mfa_enabled = false;
  std::string id;
  std::int64_t flags = 0;
  bool verified = false;
  bool system = false;
  bool bot = false;
};

struct DiscordMember {
  std::optional<std::string> communication_disabled_until;
  std::optional<std::string> premium_since;
  std::optional<std::string> nick;
  std::optional<std::string> avatar;
  std::vector<std::string> roles;
  std::string permissions;
  std::string joined_at;
  std::string guild_id;
  DiscordUser user;
  std::int64_t flags = 0;
  bool pending = false;
  bool deaf = false;
  bool mute = false;
};

struct DiscordTags {
  std::optional<std::string> premium_subscriber;
  std::optional<std::string> bot_id;
};

struct DiscordRole {
  std::optional<std::string> unicode_emoji;
  std::optional<std::string> icon;
  std::string permissions;
  std::int64_t position = 0;
  std::string name;
  bool mentionable = false;
  std::int64_t version = 0;
  std::string id;
  DiscordTags tags;
  std::int64_t color = 0;
  std::int64_t flags = 0;
  bool managed = false;
  bool hoist = false;
};

struct DiscordGuild {
  std::optional<std::string> latest_on_boarding_question_id;
  std::vector<std::string> guild_scheduled_events;
  std::optional<std::string> safety_alerts_channel_id;
  std::optional<std::string> inventory_settings;
  std::vector<std::string> voice_states;
  std::optional<std::string> discovery_splash;
  std::optional<std::string> vanity_url_code;
  std::optional<std::string> application_id;
  std::optional<std::string> afk_channel_id;
  std::int64_t default_message_notifications = 0;
  std::int64_t max_stage_video_channel_users = 0;
  std::string public_updates_channel_id;
  std::optional<std::string> description;
  std::vector<std::string> threads;
  std::vector<DiscordChannel> channels;
  std::int64_t premium_subscription_count = 0;
  std::int64_t approximate_presence_count = 0;
  std::vector<std::string> features;
  std::vector<std::string> stickers;
  bool premium_progress_bar_enabled = false;
  std::vector<DiscordMember> members;
  std::optional<std::string> hub_type;
  std::int64_t approximate_member_count = 0;
  std::int64_t explicit_content_filter = 0;
  std::int64_t max_video_channel_users = 0;
  std::optional<std::string> splash;
  std::optional<std::string> banner;
  std::string system_channel_id;
  std::string widget_channel_id;
  std::string preferred_locale;
  std::int64_t system_channel_flags = 0;
  std::string rules_channel_id;
  std::vector<DiscordRole> roles;
  std::int64_t verification_level = 0;
  std::string permissions;
  std::int64_t max_presences = 0;
  std::string discovery;
  std::string joined_at;
  std::int64_t member_count = 0;
  std::int64_t premium_tier = 0;
  std::string owner_id;
  std::int64_t max_members = 0;
  std::int64_t afk_timeout = 0;
  bool widget_enabled = false;
  std::string region;
  std::int64_t nsfw_level = 0;
  std::int64_t mfa_level = 0;
  std::string name;
  std::string icon;
  bool unavailable = false;
  std::string id;
  std::int64_t flags = 0;
  bool large = false;
  bool owner = false;
  bool nsfw = false;
  bool lazy = false;
};

struct DiscordMessage {
  std::string t;
  DiscordGuild d;
  std::int64_t op = 0;
  std::int64_t s = 0;
};

inline DiscordMessage make_discord_message() {
  DiscordMessage msg;
  msg.t = "GUILD_CREATE";
  msg.op = 0;
  msg.s = 4219;

  auto& g = msg.d;
  g.id = "948271645012345678";
  g.name = "C++ Reflection & Serialization";
  g.icon = "a_8f4c12093a7b45e1";
  g.description = "Low-latency C++20/23 serialization & reflection guild";
  g.vanity_url_code = "cpp-refl";
  g.public_updates_channel_id = "948271645012345700";
  g.system_channel_id = "948271645012345701";
  g.widget_channel_id = "948271645012345702";
  g.rules_channel_id = "948271645012345703";
  g.preferred_locale = "en-US";
  g.permissions = "2248473465835073";
  g.discovery = "enabled";
  g.joined_at = "2024-03-15T18:22:10.451000+00:00";
  g.owner_id = "110022003300440055";
  g.region = "us-west";
  g.default_message_notifications = 1;
  g.max_stage_video_channel_users = 50;
  g.premium_subscription_count = 14;
  g.approximate_presence_count = 412;
  g.approximate_member_count = 2850;
  g.explicit_content_filter = 2;
  g.max_video_channel_users = 25;
  g.system_channel_flags = 3;
  g.verification_level = 2;
  g.max_presences = 50000;
  g.member_count = 2850;
  g.premium_tier = 3;
  g.max_members = 500000;
  g.afk_timeout = 300;
  g.nsfw_level = 0;
  g.mfa_level = 1;
  g.flags = 0;
  g.premium_progress_bar_enabled = true;
  g.widget_enabled = true;
  g.unavailable = false;
  g.large = true;
  g.owner = false;
  g.nsfw = false;
  g.lazy = true;
  g.features = {"COMMUNITY", "NEWS", "VANITY_URL", "ANIMATED_ICON", "BANNER"};
  g.stickers = {"990011223344", "990011223345"};

  for (int r = 0; r < 10; ++r) {
    DiscordRole role;
    role.id = "9500000000000000" + std::to_string(10 + r);
    role.name = "role-" + std::to_string(r);
    role.permissions = "1071698660929";
    role.position = r;
    role.version = 1;
    role.color = 0x3498DB + r * 0x1010;
    role.flags = 0;
    role.mentionable = (r % 2 == 0);
    role.managed = (r == 0);
    role.hoist = (r < 3);
    if (r == 0) role.tags.bot_id = "880011223344556677";
    if (r % 3 == 0) role.unicode_emoji = "wrench";
    g.roles.push_back(std::move(role));
  }

  for (int c = 0; c < 12; ++c) {
    DiscordChannel ch;
    ch.id = "9600000000000000" + std::to_string(10 + c);
    ch.guild_id = g.id;
    ch.parent_id = "960000000000000001";
    ch.owner_id = g.owner_id;
    ch.application_id = "0";
    ch.permissions = "1071698660929";
    ch.last_pin_timestamp = "2025-05-01T12:00:00+00:00";
    ch.name = "channel-" + std::to_string(c);
    ch.icon = "";
    ch.position = c;
    ch.type = (c % 4 == 0) ? 2 : 0;
    ch.bitrate = (ch.type == 2) ? 64000 : 0;
    ch.default_auto_archive_duration = 1440;
    ch.rate_limit_per_user = (c % 3) * 5;
    ch.total_message_sent = 10000 + c * 777;
    ch.message_count = 500 + c * 13;
    ch.member_count = 40 + c;
    ch.version = 3;
    ch.flags = 0;
    ch.managed = false;
    ch.nsfw = false;
    if (c % 2 == 0) {
      ch.last_message_id = "9700000000000000" + std::to_string(10 + c);
      ch.topic = "Discussion topic for channel " + std::to_string(c);
      ch.icon_emoji.name = "rocket";
    }
    for (int ow = 0; ow < 2; ++ow) {
      ch.permission_overwrites.push_back(DiscordPermissionOverwrite{
          .allow = "1024",
          .deny = "0",
          .id = "9500000000000000" + std::to_string(10 + ow),
          .type = ow,
      });
    }
    g.channels.push_back(std::move(ch));
  }

  for (int m = 0; m < 24; ++m) {
    DiscordMember mem;
    mem.guild_id = g.id;
    mem.joined_at = "2024-06-10T09:15:30.000000+00:00";
    mem.permissions = "1071698660929";
    mem.roles = {"950000000000000010", "95000000000000001" + std::to_string(m % 9)};
    mem.flags = m & 3;
    mem.pending = false;
    mem.deaf = false;
    mem.mute = (m % 11 == 0);
    if (m % 2 == 0) mem.nick = "dev_" + std::to_string(m);
    if (m % 5 == 0) mem.premium_since = "2024-09-01T00:00:00+00:00";

    auto& u = mem.user;
    u.id = "2200000000000000" + std::to_string(10 + m);
    u.user_name = "user_" + std::to_string(m);
    u.discriminator = "0";
    u.email = "user" + std::to_string(m) + "@example.org";
    u.accent_color = 0x1ABC9C + m * 257;
    u.premium_type = m % 3;
    u.public_flags = 64;
    u.flags = 64;
    u.mfa_enabled = (m % 2 == 0);
    u.verified = true;
    u.system = false;
    u.bot = (m == 0);
    if (m % 2 == 0) u.global_name = "Developer " + std::to_string(m);
    if (m % 3 == 0) u.avatar = "av_" + std::to_string(m) + "deadbeef";
    if (m % 4 == 0) u.locale = "en-US";
    g.members.push_back(std::move(mem));
  }

  return msg;
}

inline void verify_discord_message(const DiscordMessage& m, const char* tag) {
  if (m.t != "GUILD_CREATE" || m.op != 0 || m.s != 4219 ||
      m.d.id != "948271645012345678" || m.d.channels.size() != 12 ||
      m.d.members.size() != 24 || m.d.roles.size() != 10 ||
      m.d.channels[0].permission_overwrites.size() != 2 ||
      m.d.members[23].user.user_name != "user_23" ||
      !m.d.vanity_url_code || *m.d.vanity_url_code != "cpp-refl") {
    throw std::runtime_error(std::string(tag) + ": DiscordMessage verification mismatch");
  }
}

// --- 2.4 Numbers (tests/json_performance/json_perf_numbers.cpp) ---
struct IntegersItem {
  std::int32_t a = 0;
  std::uint32_t b = 0;
  std::int64_t c = 0;
  std::uint64_t d = 0;
};

inline std::vector<IntegersItem> make_integers_vec(std::size_t n = 1000) {
  std::vector<IntegersItem> vec;
  vec.reserve(n);
  std::mt19937_64 rng{0x12345678ULL};
  for (std::size_t i = 0; i < n; ++i) {
    if (i % 4 == 0) {
      // Small values (like json_perf_numbers loop i=0..N)
      vec.push_back(IntegersItem{
          static_cast<std::int32_t>(i) - 500,
          static_cast<std::uint32_t>(i),
          static_cast<std::int64_t>(i) * 1000LL - 500000LL,
          static_cast<std::uint64_t>(i) * 1000ULL,
      });
    } else {
      const std::uint64_t r1 = rng();
      const std::uint64_t r2 = rng();
      vec.push_back(IntegersItem{
          static_cast<std::int32_t>(r1),
          static_cast<std::uint32_t>(r1 >> 32),
          static_cast<std::int64_t>(r2),
          r1 ^ (r2 << 1),
      });
    }
  }
  return vec;
}

inline std::string serialize_integers_vec_json(const std::vector<IntegersItem>& vec) {
  std::string out;
  out.reserve(vec.size() * 72 + 16);
  out.push_back('[');
  for (std::size_t i = 0; i < vec.size(); ++i) {
    if (i > 0) out.push_back(',');
    out.append("{\"a\":");
    append_int(out, vec[i].a);
    out.append(",\"b\":");
    append_int(out, vec[i].b);
    out.append(",\"c\":");
    append_int(out, vec[i].c);
    out.append(",\"d\":");
    append_int(out, vec[i].d);
    out.push_back('}');
  }
  out.push_back(']');
  return out;
}

inline std::vector<std::uint64_t> make_u64_vec(std::size_t n = 10000) {
  std::vector<std::uint64_t> vec;
  vec.reserve(n);
  std::mt19937_64 rng{0xCAFEBABEULL};
  for (std::size_t i = 0; i < n; ++i) {
    switch (i % 4) {
      case 0: vec.push_back(static_cast<std::uint64_t>(i)); break;
      case 1: vec.push_back(rng() & 0xFFFFFFFFULL); break;
      case 2: vec.push_back(rng() & 0x0000FFFFFFFFFFFFULL); break;
      default: vec.push_back(rng()); break;
    }
  }
  return vec;
}

inline std::string serialize_u64_vec_json(const std::vector<std::uint64_t>& vec) {
  std::string out;
  out.reserve(vec.size() * 16 + 16);
  out.push_back('[');
  for (std::size_t i = 0; i < vec.size(); ++i) {
    if (i > 0) out.push_back(',');
    append_int(out, vec[i]);
  }
  out.push_back(']');
  return out;
}

inline std::vector<float> make_float_vec(std::size_t n = 10000) {
  std::vector<float> vec;
  vec.reserve(n);
  std::mt19937 rng{0xF10A7123U};
  std::uniform_real_distribution<float> d_unit{-1000.0f, 1000.0f};
  std::uniform_real_distribution<float> d_mant{1.0f, 9.999999f};
  std::uniform_int_distribution<int> d_exp{-18, 18};
  for (std::size_t i = 0; i < n; ++i) {
    if (i % 5 == 0) {
      vec.push_back(static_cast<float>(i) * 0.125f - 625.0f);
    } else if (i % 5 == 1) {
      vec.push_back(d_unit(rng));
    } else {
      const float m = d_mant(rng);
      const float sign = (i & 1) ? -1.0f : 1.0f;
      vec.push_back(sign * m * std::pow(10.0f, static_cast<float>(d_exp(rng))));
    }
  }
  return vec;
}

inline std::string serialize_float_vec_json(const std::vector<float>& vec) {
  std::string out;
  out.reserve(vec.size() * 16 + 16);
  out.push_back('[');
  for (std::size_t i = 0; i < vec.size(); ++i) {
    if (i > 0) out.push_back(',');
    append_float(out, vec[i]);
  }
  out.push_back(']');
  return out;
}

// --- 2.5 Generic JSON (benchmarks/generic_benchmark.cpp) ---
inline constexpr std::string_view kGenericSmallJson = R"({
   "id": 12345,
   "name": "Alice Smith",
   "email": "alice@example.com",
   "age": 30,
   "active": true,
   "score": 98.5,
   "role": "admin",
   "verified": false
})";

inline constexpr std::string_view kGenericMediumJson = R"({
   "user": {
      "id": 12345,
      "name": "Alice Smith",
      "email": "alice@example.com",
      "age": 30,
      "active": true
   },
   "settings": {
      "theme": "dark",
      "language": "en",
      "notifications": true,
      "timezone": "UTC",
      "currency": "USD"
   },
   "scores": [95, 87, 92, 88, 91],
   "metadata": {
      "created": "2024-01-15",
      "updated": "2024-06-20",
      "version": 3,
      "source": "api",
      "format": "json"
   },
   "tags": ["premium", "verified", "active"]
})";

inline std::string make_generic_large_json(std::size_t count = 100) {
  std::string json = R"({"users":[)";
  json.reserve(count * 120 + 32);
  for (std::size_t i = 0; i < count; ++i) {
    if (i > 0) json.push_back(',');
    json += R"({"id":)";
    json += std::to_string(i);
    json += R"(,"name":"User )";
    json += std::to_string(i);
    json += R"(","email":"user)";
    json += std::to_string(i);
    json += R"(@test.com","age":)";
    json += std::to_string(20 + (i % 50));
    json += R"(,"active":)";
    json += (i % 2 == 0) ? "true" : "false";
    json += R"(,"score":)";
    json += std::to_string(i * 10);
    json.push_back('}');
  }
  json += R"(],"count":)";
  json += std::to_string(count);
  json.push_back('}');
  return json;
}

}  // namespace json_maxxing::glaze_fixtures
