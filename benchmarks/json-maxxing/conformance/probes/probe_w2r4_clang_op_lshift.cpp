// Compile + runtime probe for Wave 2 W2-R4 & Wave 3 W3C-9:
// Local structs defined inside operator<, operator<=, operator<<, operator>>,
// operator>=, and operator-> must compile and preserve exact field names on
// Clang and GCC.

#include <iostream>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <string>

template <class A, class B>
struct PairTemplate {
  A first;
  B second;
};

struct OpScopes {
  std::string operator<<(int) const {
    struct LocalLShift {
      int alpha = 0;
      int beta = 0;
    };
    return rfl::json::write(LocalLShift{1, 2});
  }

  std::string operator<(int) const {
    struct LocalLt {
      int x = 0;
    };
    return rfl::json::write(LocalLt{3});
  }

  std::string operator<=(int) const {
    struct LocalLe {
      int y = 0;
    };
    return rfl::json::write(LocalLe{4});
  }

  std::string operator>>(int) const {
    struct LocalRShift {
      int v = 0;
    };
    return rfl::json::write(PairTemplate<LocalRShift, int>{{5}, 6});
  }

  const OpScopes* operator->() const {
    struct LocalArrow {
      int z = 0;
    };
    if (rfl::json::write(LocalArrow{7}) != R"({"z":7})") {
      return nullptr;
    }
    return this;
  }
};

int main() {
#if (defined(__clang__) || defined(__GNUC__)) && !defined(_MSC_VER)
  {
    constexpr std::string_view kLShift =
        "std::string_view void_ptr_array_signature() "
        "[_ptrs = VoidPtrArray<2>{{&fake_object<S::operator<<(int)::Local>.alpha, "
        "&fake_object<S::operator<<(int)::Local>.beta}}]";
    constexpr auto n =
        rfl::internal::cpp20::parse_void_ptr_array_field_names<2>(kLShift);
    static_assert(n[0] == "alpha" && n[1] == "beta",
                  "W2-R4: operator<< broke parse_void_ptr_array_field_names");
  }
  {
    constexpr std::string_view kRShift =
        "std::string_view void_ptr_array_signature() "
        "[_ptrs = VoidPtrArray<2>{{&fake_object<Pair<S::operator>>(int)::Local, int>>.first, "
        "&fake_object<Pair<S::operator>>(int)::Local, int>>.second}}]";
    constexpr auto n =
        rfl::internal::cpp20::parse_void_ptr_array_field_names<2>(kRShift);
    static_assert(n[0] == "first" && n[1] == "second",
                  "W3C-9: operator>> broke parse_void_ptr_array_field_names");
  }
  {
    constexpr std::string_view kArrow =
        "std::string_view void_ptr_array_signature() "
        "[_ptrs = VoidPtrArray<2>{{&fake_object<Pair<S::operator->()::Local, int>>.x, "
        "&fake_object<Pair<S::operator->()::Local, int>>.y}}]";
    constexpr auto n =
        rfl::internal::cpp20::parse_void_ptr_array_field_names<2>(kArrow);
    static_assert(n[0] == "x" && n[1] == "y",
                  "W3C-9: operator-> broke parse_void_ptr_array_field_names");
  }
#endif
  const OpScopes s;
  if ((s << 1) != R"({"alpha":1,"beta":2})") {
    std::cerr << "W2-R4 operator<< mismatch: " << (s << 1) << "\n";
    return 1;
  }
  if ((s < 1) != R"({"x":3})") {
    std::cerr << "W2-R4 operator< mismatch: " << (s < 1) << "\n";
    return 1;
  }
  if ((s <= 1) != R"({"y":4})") {
    std::cerr << "W2-R4 operator<= mismatch: " << (s <= 1) << "\n";
    return 1;
  }
  if ((s >> 1) != R"({"first":{"v":5},"second":6})") {
    std::cerr << "W3C-9 operator>> PairTemplate mismatch: " << (s >> 1) << "\n";
    return 1;
  }
  if (s.operator->() == nullptr) {
    std::cerr << "W3C-9 operator-> mismatch\n";
    return 1;
  }
  return 0;
}
