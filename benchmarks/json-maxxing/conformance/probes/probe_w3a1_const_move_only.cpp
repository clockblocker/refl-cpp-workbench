// Compile + runtime probe for Wave 3 W3-A1:
// Missing std::remove_cvref_t in DirectJsonReader::read_string_map causes a
// hard compile error on std::map<std::string, const std::unique_ptr<int>>
// (whereas read_yyjson_fallback compiles and passes cleanly on Clang and GCC),
// and causes bailouts on std::map<std::string, const int> /
// std::variant<const int, std::string>.

#include <iostream>
#include <map>
#include <memory>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <string>
#include <variant>

template <class T>
auto read_dom_oracle(const std::string_view _js) {
#if __has_include(<rfl/json/Flags.hpp>)
  return rfl::json::internal::read_dom_fallback<T>(_js, 0);
#else
  return rfl::json::internal::read_yyjson_fallback<T>(_js, 0);
#endif
}

int main() {
  const std::string map_js = R"({"a":7,"b":null})";
  const auto rm =
      rfl::json::read<std::map<std::string, const std::unique_ptr<int>>>(
          map_js);
  const auto rm_ora =
      read_dom_oracle<std::map<std::string, const std::unique_ptr<int>>>(
          map_js);
  if (!rm || !rm_ora || rm->size() != 2u || !rm->at("a") ||
      *rm->at("a") != 7 || rm->at("b") != nullptr) {
    std::cerr << "W3-A1 map<string, const unique_ptr<int>> failed\n";
    return 1;
  }

  const auto rv =
      rfl::json::read<std::variant<const int, std::string>>("42");
  const auto rv_ora =
      read_dom_oracle<std::variant<const int, std::string>>("42");
  if (!rv || !rv_ora || rv->index() != 0u || std::get<0>(*rv) != 42) {
    std::cerr << "W3-A1 variant<const int, string> failed\n";
    return 1;
  }
  return 0;
}
