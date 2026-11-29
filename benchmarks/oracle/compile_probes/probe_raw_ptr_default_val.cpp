// Compile probe: raw pointer to rfl::DefaultVal<int>
// Verifies whether has_default_val_v wrongly evaluates true on raw pointers
// (bug in stale #126 copy inside all-linear-scale).
#include <rfl.hpp>
#include <rfl/json.hpp>

struct RawPtrDefaultVal {
  rfl::DefaultVal<int>* p = nullptr;
};

static_assert(!rfl::internal::has_default_val_v<RawPtrDefaultVal>,
              "Raw pointer to DefaultVal must NOT make has_default_val_v true");

int main() {
  RawPtrDefaultVal s{};
  auto j = rfl::json::write<rfl::AllowRawPtrs>(s);
  (void)j;
  return 0;
}
