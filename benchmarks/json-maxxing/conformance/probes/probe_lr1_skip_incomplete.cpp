// Compile + runtime probe for Wave 2 LR-1:
// Incomplete / forward-declared types inside rfl::Skip<...> (reflect-cpp#299).

#include <iostream>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <string>
#include <unordered_map>

struct ForwardDeclaredImFont;

struct ImGuiConfig {
  std::string name;
  rfl::Skip<ForwardDeclaredImFont*> ptr = nullptr;
  rfl::Skip<std::unordered_map<int, ForwardDeclaredImFont*>> font_map;
};

int main() {
  const ImGuiConfig orig{.name = "imgui"};
  const std::string w_dir = rfl::json::write(orig);
  const std::string w_pretty = rfl::json::write(orig, rfl::json::pretty);
  if (w_dir != R"({"name":"imgui"})") {
    std::cerr << "LR-1 write mismatch: " << w_dir << "\n";
    return 1;
  }
  if (w_pretty.find("\"name\"") == std::string::npos) {
    std::cerr << "LR-1 pretty write mismatch: " << w_pretty << "\n";
    return 1;
  }
  const auto r_dir = rfl::json::read<ImGuiConfig>(w_dir);
#if __has_include(<rfl/json/Flags.hpp>)
  const auto r_ora =
      rfl::json::internal::read_dom_fallback<ImGuiConfig>(w_dir, 0);
#else
  const auto r_ora =
      rfl::json::internal::read_yyjson_fallback<ImGuiConfig>(w_dir, 0);
#endif
  if (!r_dir || !r_ora || r_dir->name != "imgui" ||
      r_dir->ptr.value() != nullptr) {
    std::cerr << "LR-1 read mismatch\n";
    return 1;
  }
  return 0;
}
