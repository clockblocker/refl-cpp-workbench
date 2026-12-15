// Compile + runtime probe for newly discovered regression (NEW-1):
// Wrapping a struct containing rfl::ExtraFields<T> inside rfl::DefaultVal<...>,
// rfl::Rename<...>, or rfl::Box<...> fails to compile in DirectJsonReader.hpp:336
// because rfl::atomic::is_atomic_v<direct_single_child_t<U>> is instantiated
// and rfl::atomic::internal::IsAtomicValue<rfl::ExtraFields<T>> invokes
// apply_to_fields on ExtraFields (an aggregate inheriting from rfl::Object),
// while read_yyjson_fallback compiles cleanly!

#include <iostream>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <string>

struct InnerWithExtra {
  int x = 10;
  rfl::ExtraFields<int> extra;
};

struct OuterDefaultValExtra {
  rfl::DefaultVal<InnerWithExtra> inner;
};

struct OuterBoxExtra {
  rfl::Box<InnerWithExtra> inner = rfl::Box<InnerWithExtra>::make();
};

int main() {
  const std::string js = R"({"inner":{"x":5,"k":9}})";
  const auto r1 = rfl::json::read<OuterDefaultValExtra>(js);
  const auto o1 =
      rfl::json::internal::read_yyjson_fallback<OuterDefaultValExtra>(js, 0);
  if (!r1 || !o1 || r1->inner.value().x != 5 ||
      r1->inner.value().extra.size() != 1u) {
    std::cerr << "NEW-1 DefaultVal<InnerWithExtra> read mismatch\n";
    return 1;
  }

  const auto r2 = rfl::json::read<OuterBoxExtra>(js);
  const auto o2 =
      rfl::json::internal::read_yyjson_fallback<OuterBoxExtra>(js, 0);
  if (!r2 || !o2 || r2->inner->x != 5 || r2->inner->extra.size() != 1u) {
    std::cerr << "NEW-1 Box<InnerWithExtra> read mismatch\n";
    return 1;
  }
  return 0;
}
