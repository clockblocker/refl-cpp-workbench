#include <atomic>
#include <iostream>
#include <rfl/ExtraFields.hpp>
#include <rfl/Generic.hpp>
#include <rfl/Object.hpp>
#include <string>
#include <string_view>
#include <thread>
#include <vector>

// Concurrent const-reader stress test / ThreadSanitizer reproducer.
// Under the old rotating-cursor implementation (mutable std::size_t i_),
// concurrent const calls to at()/get() race on i_ (UB, flagged by TSan) and
// alternate duplicate values across threads. Under deterministic first-match
// lookup with no mutable state, all concurrent const reads are data-race free
// and consistently observe the first matching entry.
int main() {
  rfl::Object<std::string> raw_obj;
  raw_obj.insert(std::string("role"), std::string("user"));
  raw_obj.insert(std::string("alpha"), std::string("1"));
  raw_obj.insert(std::string("beta"), std::string("2"));
  raw_obj.insert(std::string("role"), std::string("admin"));
  raw_obj.insert(std::string("gamma"), std::string("3"));
  const rfl::Object<std::string> obj = std::move(raw_obj);

  rfl::Object<rfl::Generic> g_raw;
  g_raw.insert(std::string("role"), rfl::Generic(std::string("user")));
  g_raw.insert(std::string("x"), rfl::Generic(int64_t{7}));
  g_raw.insert(std::string("role"), rfl::Generic(std::string("admin")));
  const rfl::Generic gen(std::move(g_raw));

  rfl::ExtraFields<int> ef_raw;
  ef_raw.insert(std::string("k"), 10);
  ef_raw.insert(std::string("m"), 20);
  ef_raw.insert(std::string("k"), 30);
  const rfl::ExtraFields<int> ef = std::move(ef_raw);

  constexpr int kThreads = 8;
  constexpr int kIters = 20000;
  std::atomic<int> ready{0};
  std::atomic<bool> go{false};
  std::atomic<int> mismatches{0};

  std::vector<std::thread> threads;
  threads.reserve(kThreads);
  for (int t = 0; t < kThreads; ++t) {
    threads.emplace_back([&, t]() {
      ready.fetch_add(1, std::memory_order_acq_rel);
      while (!go.load(std::memory_order_acquire)) {
      }
      for (int i = 0; i < kIters; ++i) {
        if (obj.at("role") != "user") {
          mismatches.fetch_add(1, std::memory_order_relaxed);
        }
        if (obj.get("role").value() != "user") {
          mismatches.fetch_add(1, std::memory_order_relaxed);
        }
        if (obj.at((i + t) % 2 == 0 ? "alpha" : "gamma").empty()) {
          mismatches.fetch_add(1, std::memory_order_relaxed);
        }
        if (obj.get("missing").has_value()) {
          mismatches.fetch_add(1, std::memory_order_relaxed);
        }
        if (obj.count("role") != 2U) {
          mismatches.fetch_add(1, std::memory_order_relaxed);
        }
        const auto* gobj = std::get_if<rfl::Generic::Object>(&gen.variant());
        if (!gobj || gobj->at("role").to_string().value() != "user") {
          mismatches.fetch_add(1, std::memory_order_relaxed);
        }
        if (ef.at("k") != 10 || ef.get("m").value() != 20) {
          mismatches.fetch_add(1, std::memory_order_relaxed);
        }
      }
    });
  }

  while (ready.load(std::memory_order_acquire) < kThreads) {
  }
  go.store(true, std::memory_order_release);
  for (auto& th : threads) {
    th.join();
  }

  std::cout << "threads=" << kThreads << " iters=" << kIters
            << " mismatches=" << mismatches.load() << "\n";
  if (mismatches.load() != 0) {
    return 1;
  }
  return 0;
}
