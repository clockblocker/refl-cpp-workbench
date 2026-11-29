// Compile probe: raw pointer to rfl::Rename<"x", int>
// Verifies whether TableStructParser / DirectFieldNames hard-errors due to
// pointer-stripping is_rename_v.
#include <rfl.hpp>
#include <rfl/json.hpp>

struct RawPtrRename {
  rfl::Rename<"x", int>* p = nullptr;
};

int main() {
  RawPtrRename s{};
  auto j = rfl::json::write<rfl::AllowRawPtrs>(s);
  (void)j;
  return 0;
}
