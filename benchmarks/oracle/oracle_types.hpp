#ifndef WORKBENCH_ORACLE_TYPES_HPP_
#define WORKBENCH_ORACLE_TYPES_HPP_

#include <atomic>
#include <chrono>
#include <cstdint>
#include <map>
#include <memory>
#include <optional>
#include <rfl.hpp>
#include <stdexcept>
#include <string>
#include <variant>
#include <vector>

namespace wb_oracle {

// Strict lifetime & double-destroy tracker for ASan/UBSan + error-path checks.
struct LiveCounter {
  static inline std::atomic<int64_t> live{0};
  static inline std::atomic<int64_t> constructed{0};
  static inline std::atomic<int64_t> destroyed{0};
  static inline std::atomic<int64_t> double_destroys{0};

  static void reset() noexcept {
    live.store(0);
    constructed.store(0);
    destroyed.store(0);
    double_destroys.store(0);
  }
};

// Move-only, NON-default-constructible tracked type with throwing parse trigger.
struct TrackedNDC {
  using ReflectionType = std::string;

  static constexpr uint64_t kAliveMagic = 0xA11CE5AFE1234567ULL;
  static constexpr uint64_t kDeadMagic = 0xDEADDEADDEADDEADULL;

  std::string value;
  uint64_t magic = kAliveMagic;

  TrackedNDC() = delete;
  TrackedNDC(const TrackedNDC&) = delete;
  TrackedNDC& operator=(const TrackedNDC&) = delete;

  explicit TrackedNDC(std::string v) : value(std::move(v)), magic(kAliveMagic) {
    if (value == "__THROW__") {
      throw std::runtime_error("TrackedNDC intentional construction throw");
    }
    LiveCounter::live.fetch_add(1);
    LiveCounter::constructed.fetch_add(1);
  }

  TrackedNDC(TrackedNDC&& other) noexcept
      : value(std::move(other.value)), magic(kAliveMagic) {
    LiveCounter::live.fetch_add(1);
    LiveCounter::constructed.fetch_add(1);
  }

  TrackedNDC& operator=(TrackedNDC&& other) noexcept {
    if (this != &other) {
      value = std::move(other.value);
    }
    return *this;
  }

  ~TrackedNDC() {
    if (magic != kAliveMagic) {
      LiveCounter::double_destroys.fetch_add(1);
    } else {
      magic = kDeadMagic;
      LiveCounter::live.fetch_sub(1);
      LiveCounter::destroyed.fetch_add(1);
    }
  }

  const std::string& reflection() const { return value; }
};

// Move-only, default-constructible tracked type (usable with DefaultIfMissing).
struct TrackedDC {
  using ReflectionType = std::string;

  static constexpr uint64_t kAliveMagic = 0xBEEF5AFE76543210ULL;
  static constexpr uint64_t kDeadMagic = 0xDEADDEADDEADDEADULL;

  std::string value;
  uint64_t magic = kAliveMagic;

  TrackedDC() : value("default"), magic(kAliveMagic) {
    LiveCounter::live.fetch_add(1);
    LiveCounter::constructed.fetch_add(1);
  }

  explicit TrackedDC(std::string v) : value(std::move(v)), magic(kAliveMagic) {
    if (value == "__THROW__") {
      throw std::runtime_error("TrackedDC intentional construction throw");
    }
    LiveCounter::live.fetch_add(1);
    LiveCounter::constructed.fetch_add(1);
  }

  TrackedDC(const TrackedDC&) = delete;
  TrackedDC& operator=(const TrackedDC&) = delete;

  TrackedDC(TrackedDC&& other) noexcept
      : value(std::move(other.value)), magic(kAliveMagic) {
    LiveCounter::live.fetch_add(1);
    LiveCounter::constructed.fetch_add(1);
  }

  TrackedDC& operator=(TrackedDC&& other) noexcept {
    if (this != &other) {
      value = std::move(other.value);
    }
    return *this;
  }

  ~TrackedDC() {
    if (magic != kAliveMagic) {
      LiveCounter::double_destroys.fetch_add(1);
    } else {
      magic = kDeadMagic;
      LiveCounter::live.fetch_sub(1);
      LiveCounter::destroyed.fetch_add(1);
    }
  }

  const std::string& reflection() const { return value; }
};

// Copyable tracked type (usable in `const` fields so enclosing struct remains movable/copyable).
struct TrackedCopyable {
  using ReflectionType = std::string;

  static constexpr uint64_t kAliveMagic = 0xCAFE5AFE11223344ULL;
  static constexpr uint64_t kDeadMagic = 0xDEADDEADDEADDEADULL;

  std::string value;
  uint64_t magic = kAliveMagic;

  TrackedCopyable() : value("cdefault"), magic(kAliveMagic) {
    LiveCounter::live.fetch_add(1);
    LiveCounter::constructed.fetch_add(1);
  }

  explicit TrackedCopyable(std::string v)
      : value(std::move(v)), magic(kAliveMagic) {
    LiveCounter::live.fetch_add(1);
    LiveCounter::constructed.fetch_add(1);
  }

  TrackedCopyable(const TrackedCopyable& other)
      : value(other.value), magic(kAliveMagic) {
    LiveCounter::live.fetch_add(1);
    LiveCounter::constructed.fetch_add(1);
  }

  TrackedCopyable(TrackedCopyable&& other) noexcept
      : value(std::move(other.value)), magic(kAliveMagic) {
    LiveCounter::live.fetch_add(1);
    LiveCounter::constructed.fetch_add(1);
  }

  TrackedCopyable& operator=(const TrackedCopyable& other) {
    if (this != &other) value = other.value;
    return *this;
  }

  TrackedCopyable& operator=(TrackedCopyable&& other) noexcept {
    if (this != &other) value = std::move(other.value);
    return *this;
  }

  ~TrackedCopyable() {
    if (magic != kAliveMagic) {
      LiveCounter::double_destroys.fetch_add(1);
    } else {
      magic = kDeadMagic;
      LiveCounter::live.fetch_sub(1);
      LiveCounter::destroyed.fetch_add(1);
    }
  }

  const std::string& reflection() const { return value; }
};

// Throwing-move type for testing partial destruction / const-field replacement.
struct ThrowingMoveObj {
  using ReflectionType = std::string;

  static inline std::atomic<int64_t> live{0};
  static inline std::atomic<int64_t> double_destroys{0};
  static inline std::atomic<int64_t> move_calls{0};
  static inline std::atomic<int64_t> throw_on_move_call{0};  // 1-indexed; 0 = disabled

  static constexpr uint64_t kAliveMagic = 0xC0FFEE1234567890ULL;
  static constexpr uint64_t kDeadMagic = 0xBAD0BAD0BAD0BAD0ULL;

  std::string value;
  uint64_t magic = kAliveMagic;

  static void reset() noexcept {
    live.store(0);
    double_destroys.store(0);
    move_calls.store(0);
    throw_on_move_call.store(0);
  }

  ThrowingMoveObj() : value("init"), magic(kAliveMagic) {
    live.fetch_add(1);
  }

  explicit ThrowingMoveObj(std::string v)
      : value(std::move(v)), magic(kAliveMagic) {
    live.fetch_add(1);
  }

  ThrowingMoveObj(const ThrowingMoveObj& o)
      : value(o.value), magic(kAliveMagic) {
    live.fetch_add(1);
  }

  ThrowingMoveObj(ThrowingMoveObj&& o)
      : value(o.value), magic(kDeadMagic) {
    if (o.value == "__THROW_MOVE__") {
      const int64_t n = move_calls.fetch_add(1) + 1;
      const int64_t target = throw_on_move_call.load();
      if (target > 0 && n == target) {
        throw std::runtime_error("ThrowingMoveObj move ctor threw at move #" +
                                 std::to_string(n));
      }
    }
    magic = kAliveMagic;
    live.fetch_add(1);
  }

  ThrowingMoveObj& operator=(ThrowingMoveObj&& o) {
    value = std::move(o.value);
    return *this;
  }

  ~ThrowingMoveObj() {
    if (magic != kAliveMagic) {
      double_destroys.fetch_add(1);
    } else {
      magic = kDeadMagic;
      live.fetch_sub(1);
    }
  }

  const std::string& reflection() const { return value; }
};

enum class Color { red = 1, green = 2, blue = 3 };

using PositiveInt = rfl::Validator<int, rfl::Minimum<1>, rfl::Maximum<100>>;
using NonEmptyStr = rfl::Validator<std::string, rfl::Size<rfl::Minimum<1>>>;

struct SmallNested {
  int nested_id = 0;
  std::string nested_label = "lbl";
  std::optional<int> nested_opt = std::nullopt;
};

struct FlatPart {
  int flat_id = 7;
  std::string flat_tag = "ftag";
};

namespace gen {
using wb_oracle::Color;
using wb_oracle::FlatPart;
using wb_oracle::NonEmptyStr;
using wb_oracle::PositiveInt;
using wb_oracle::SmallNested;
using wb_oracle::TrackedDC;
using wb_oracle::TrackedNDC;
}  // namespace gen

}  // namespace wb_oracle

#endif  // WORKBENCH_ORACLE_TYPES_HPP_
