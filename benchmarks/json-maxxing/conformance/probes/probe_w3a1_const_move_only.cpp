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

int main() {
  const std::string map_js = R"({"a":7,"b":null})";
  const auto rm =
      rfl::json::read<std::map<std::string, const std::unique_ptr<int>>>(
          map_js);
  const auto rm_ora = rfl::json::internal::read_yyjson_fallback<
      std::map<std::string, const std::unique_ptr<int>>>(map_js, 0);
  if (!rm || !rm_ora || rm->size() != 2u || !rm->at("a") ||
      *rm->at("a") != 7 || rm->at("b") != nullptr) {
    std::cerr << "W3-A1 map<string, const unique_ptr<int>> failed\n";
    return 1;
  }

  const auto rv =
      rfl::json::read<std::variant<const int, std::string>>("42");
  const auto rv_ora = rfl::json::internal::read_yyjson_fallback<
      std::variant<const int, std::string>>("42", 0);
  if (!rv || !rv_ora || rv->index() != 0u || std::get<0>(*rv) != 42) {
    std::cerr << "W3-A1 variant<const int, string> failed\n";
    return 1;
  }
  return 0;
}
