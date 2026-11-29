// Compile probe: raw pointer to rfl::Flatten<Inner>
// Verifies whether TableStructParser / DirectFieldNames hard-errors due to
// pointer-stripping is_flatten_field_v.
#include <rfl.hpp>
#include <rfl/json.hpp>

struct Inner {
  int a = 1;
};

struct RawPtrFlatten {
  rfl::Flatten<Inner>* p = nullptr;
};

int main() {
  RawPtrFlatten s{};
  auto j = rfl::json::write<rfl::AllowRawPtrs>(s);
  (void)j;
  return 0;
}
