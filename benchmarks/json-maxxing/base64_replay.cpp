#include <rfl/Bytestring.hpp>
#include <rfl/json/read.hpp>
#include <rfl/json/write.hpp>

#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <string>

static std::string field() {
  std::string n;
  if (!std::getline(std::cin, n)) std::abort();
  std::string value(std::stoul(n), '\0');
  if (!std::cin.read(value.data(), value.size())) std::abort();
  return value;
}

template <class F>
static void measure(const char* label, std::size_t n, std::size_t bytes, F run) {
  const auto passes = std::max<std::size_t>(2, 1048576 / (n + 64));
  run();
  const auto start = std::chrono::steady_clock::now();
  for (std::size_t i = 0; i < passes; ++i) run();
  const auto ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
      std::chrono::steady_clock::now() - start).count();
  std::printf("%s_%zu 1 %zu %zu %lld\n", label, n, passes, bytes,
              static_cast<long long>(ns));
}

static void consume(const auto& result) {
  asm volatile("" : : "r"(result.data()), "r"(result.size()) : "memory");
}

int main() {
  while (std::cin.peek() != EOF) {
    const auto raw = field();
    const auto wire = field();
    rfl::Bytestring bytes(raw.size());
    std::memcpy(bytes.data(), raw.data(), raw.size());
    const auto read = rfl::json::read<rfl::Bytestring>(wire);
    if (rfl::json::write(bytes) != wire || !read || *read != bytes)
      return 2;
    measure("write", raw.size(), wire.size(), [&] {
      consume(rfl::json::write(bytes));
    });
    measure("read", raw.size(), wire.size(), [&] {
      const auto result = rfl::json::read<rfl::Bytestring>(wire);
      if (!result) std::abort();
      consume(*result);
    });
  }
}
