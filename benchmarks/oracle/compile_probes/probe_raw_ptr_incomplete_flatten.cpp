// Compile probe: raw pointer to rfl::Flatten<Incomplete>
// Verifies whether has_default_val_v hard-errors on incomplete pointee.
#include <rfl.hpp>

struct Incomplete;

struct RawPtrIncompleteFlatten {
  rfl::Flatten<Incomplete>* p = nullptr;
};

static_assert(!rfl::internal::has_default_val_v<RawPtrIncompleteFlatten>);

int main() { return 0; }
