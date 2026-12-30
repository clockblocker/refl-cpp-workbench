// Standalone reproducible allocation-count and bad_alloc-fallback probe for
// reflect-cpp PRs #423 (Generic writer size-hint reservation) and #425
// (Object zero-allocation search-key handling in try_get/contains/erase).
//
// Build (non-ASan so custom global operator new intercepts calls):
//   # Standalone PR #423 (enable -DEXPECT_RESERVE_BAD_ALLOC on #423+; omit on pre-#423 baseline):
//   clang++ -std=c++20 -O0 -DEXPECT_RESERVE_BAD_ALLOC \
//     -I<rfl>/include -I<rfl>/include/rfl/thirdparty \
//     <rfl>/src/rfl/Generic.cpp <rfl>/src/rfl/generic/Writer.cpp \
//     queue-tests/standalone/probe_generic_alloc_counts.cpp -o probe_generic_alloc_counts
//
//   # Combined #209 (adds PR #425 zero-alloc lookup/erase assertions):
//   clang++ -std=c++20 -O0 -DTEST_PR425 -DEXPECT_RESERVE_BAD_ALLOC \
//     -I<rfl>/include -I<rfl>/include/rfl/thirdparty \
//     <rfl>/src/rfl/Generic.cpp <rfl>/src/rfl/generic/Writer.cpp \
//     queue-tests/standalone/probe_generic_alloc_counts.cpp -o probe_generic_alloc_counts
//   ./probe_generic_alloc_counts

#include <atomic>
#include <cassert>
#include <cstddef>
#include <cstdlib>
#include <iostream>
#include <new>
#include <rfl/Generic.hpp>
#include <rfl/Object.hpp>
#include <rfl/to_generic.hpp>
#include <string>
#include <string_view>
#include <vector>

static std::atomic<std::size_t> g_allocs{0};
static std::atomic<std::size_t> g_fail_above{0};
static std::atomic<std::size_t> g_failed_allocs{0};

void* operator new(std::size_t n) {
  const auto limit = g_fail_above.load(std::memory_order_relaxed);
  if (limit != 0 && n >= limit) {
    g_failed_allocs.fetch_add(1, std::memory_order_relaxed);
    throw std::bad_alloc();
  }
  g_allocs.fetch_add(1, std::memory_order_relaxed);
  void* p = std::malloc(n == 0 ? 1 : n);
  if (!p) throw std::bad_alloc();
  return p;
}
void operator delete(void* p) noexcept { std::free(p); }
void operator delete(void* p, std::size_t) noexcept { std::free(p); }

struct Struct16 {
  int f00 = 0, f01 = 1, f02 = 2, f03 = 3, f04 = 4, f05 = 5, f06 = 6, f07 = 7;
  int f08 = 8, f09 = 9, f10 = 10, f11 = 11, f12 = 12, f13 = 13, f14 = 14, f15 = 15;
};

int main() {
  // 1. Writer reserve allocation counts: 64-element vector & 16-field struct.
  const std::vector<int> vec64(64, 1);
  g_allocs.store(0);
  auto gv = rfl::to_generic(vec64);
  const auto vec_allocs = g_allocs.load();
  assert(gv.to_array().value().size() == 64);

  const Struct16 s16{};
  g_allocs.store(0);
  auto gs = rfl::to_generic(s16);
  const auto s16_allocs = g_allocs.load();
  assert(gs.to_object().value().size() == 16);

  // 2. Deterministic bad_alloc injection on reserve hint: verify the reserve
  //    allocation was actually attempted, threw bad_alloc, was caught, and
  //    ordinary growth still succeeded.
  rfl::generic::Writer w;
  g_failed_allocs.store(0);
  g_fail_above.store(100000);
  auto arr = w.array_as_root(10000);
  g_fail_above.store(0);
  const auto failed_attempts = g_failed_allocs.load();
  w.add_value_to_array(1, &arr);
  w.add_value_to_array(2, &arr);
  assert(arr.val_->size() == 2);

  std::cout << "vec64_allocs=" << vec_allocs
            << " s16_allocs=" << s16_allocs
            << " reserve_bad_alloc_caught=" << failed_attempts << "\n";
#ifdef EXPECT_RESERVE_BAD_ALLOC
  assert(failed_attempts >= 1);
#endif

#ifdef TEST_PR425
  rfl::Object<std::string> obj;
  const std::string long_present(64, 'a');
  const std::string long_missing(64, 'm');
  obj.insert(long_present, std::string("erased_") + long_present + "_tail");
  obj.insert(std::string("keep_key_beyond_sso_threshold_123456"),
             std::string("p_") + long_present + "_s");
  obj.insert(long_present, std::string(64, '2'));

  g_allocs.store(0);
  const auto* p_miss = obj.try_get(std::string_view(long_missing));
  const auto a_try_miss = g_allocs.load();
  assert(p_miss == nullptr);

  g_allocs.store(0);
  const bool c_miss = obj.contains(std::string_view(long_missing));
  const auto a_contains_miss = g_allocs.load();
  assert(!c_miss);

  g_allocs.store(0);
  const auto e_miss = obj.erase(std::string_view(long_missing));
  const auto a_erase_miss = g_allocs.load();
  assert(e_miss == 0);

  const std::string_view aliased(
      obj.try_get("keep_key_beyond_sso_threshold_123456")->data() + 2,
      long_present.size());
  g_allocs.store(0);
  const auto e_hit = obj.erase(aliased);
  const auto a_erase_hit = g_allocs.load();
  assert(e_hit == 2);
  assert(obj.size() == 1);

  std::cout << "pr425 try_miss=" << a_try_miss
            << " contains_miss=" << a_contains_miss
            << " erase_miss=" << a_erase_miss
            << " erase_hit_aliased=" << a_erase_hit << "\n";
  assert(a_try_miss == 0 && a_contains_miss == 0 && a_erase_miss == 0 &&
         a_erase_hit == 0);
#endif
  return 0;
}
