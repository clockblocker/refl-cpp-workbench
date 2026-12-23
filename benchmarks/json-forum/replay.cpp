#include <rfl/json/write.hpp>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <iostream>
#include <string>
#include <vector>

struct Message {
  std::int64_t topic_id;
  std::int64_t created;
  std::string content;
};

static std::string field() {
  std::string n;
  if (!std::getline(std::cin, n)) std::abort();
  std::string value(std::stoul(n), '\0');
  if (!std::cin.read(value.data(), value.size())) std::abort();
  return value;
}

static volatile std::size_t sink;
template <class T>
void measure(const char* label, const std::vector<T>& values, int passes) {
  // Python's compact encoder is the independent byte oracle. No input or
  // escaped text appears in stdout, including on failure.
  std::size_t bytes = 0;
  for (const auto& value : values) {
    auto expected = field();
    auto actual = rfl::json::write(value);
    if (actual != expected) {
      std::fprintf(stderr, "%s wire mismatch: %zu vs %zu bytes\n", label,
                   actual.size(), expected.size());
      std::exit(2);
    }
    bytes += actual.size();
  }
  auto cycle = [&]() {
    std::size_t n = 0;
    for (const auto& value : values) {
      auto json = rfl::json::write(value);
      asm volatile("" : : "r"(json.data()), "r"(json.size()) : "memory");
      n += json.size();
    }
    return n;
  };
  for (int i = 0; i < 4; ++i) sink = cycle();
  std::size_t count = 0;
  auto start = std::chrono::steady_clock::now();
  for (int i = 0; i < passes; ++i) count += cycle();
  auto ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
      std::chrono::steady_clock::now() - start).count();
  sink = count;
  if (count != bytes * passes || ns <= 0) std::abort();
  std::printf("%s %zu %d %zu %lld\n", label, values.size(), passes, bytes,
              static_cast<long long>(ns));
}

int main() {
  std::vector<std::vector<Message>> threads(std::stoul(field()));
  std::vector<std::string> bodies;
  std::vector<Message> messages;
  for (auto& thread : threads) {
    auto n = std::stoul(field());
    for (std::size_t i = 0; i < n; ++i) {
      thread.push_back({std::stoll(field()), std::stoll(field()), field()});
      bodies.push_back(thread.back().content);
      messages.push_back(thread.back());
    }
  }
  measure("body", bodies, 120);
  measure("message", messages, 80);
  measure("thread", threads, 80);
  measure("repeated", std::vector<std::string>{field()}, 1200);
  if (std::cin.peek() != EOF) return 3;
}
