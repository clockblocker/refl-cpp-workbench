// Compile probe: raw pointer to rfl::ExtraFields<int>
// Verifies whether TableStructParser::extra_fields_info hard-errors due to
// pointer-stripping is_extra_fields_v.
#include <rfl.hpp>
#include <rfl/json.hpp>

struct RawPtrExtraFields {
  rfl::ExtraFields<int>* p = nullptr;
};

int main() {
  RawPtrExtraFields s{};
  auto j = rfl::json::write<rfl::AllowRawPtrs>(s);
  (void)j;
  return 0;
}
