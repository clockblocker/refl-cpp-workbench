#include "bench_common.hpp"

#include <stdexcept>
#include <string>

namespace wb {
namespace {

// 8 mixed-type fields per macro block
#define WB_WIDE_BLOCK_8(P)                                \
    int f_##P##_0 = 10;                                   \
    double f_##P##_1 = 1.5;                               \
    bool f_##P##_2 = true;                                \
    std::string f_##P##_3 = "val_" #P;                    \
    std::optional<int> f_##P##_4 = 42;                    \
    int f_##P##_5 = 5;                                    \
    double f_##P##_6 = 6.25;                              \
    std::string f_##P##_7 = "tag_" #P;

#define WB_WIDE_BLOCK_32(P) \
    WB_WIDE_BLOCK_8(P##_a)  \
    WB_WIDE_BLOCK_8(P##_b)  \
    WB_WIDE_BLOCK_8(P##_c)  \
    WB_WIDE_BLOCK_8(P##_d)

#define WB_WIDE_BLOCK_64(P) \
    WB_WIDE_BLOCK_32(P##_0) \
    WB_WIDE_BLOCK_32(P##_1)

struct WideRecord32 {
    WB_WIDE_BLOCK_32(w0)
};

struct WideRecord64 {
    WB_WIDE_BLOCK_64(w0)
};

struct WideRecord128 {
    WB_WIDE_BLOCK_64(w0)
    WB_WIDE_BLOCK_64(w1)
};

#ifdef WB_ENABLE_WIDE_256
struct WideRecord256 {
    WB_WIDE_BLOCK_64(w0)
    WB_WIDE_BLOCK_64(w1)
    WB_WIDE_BLOCK_64(w2)
    WB_WIDE_BLOCK_64(w3)
};
#endif

template <class T>
std::size_t exercise_wide(const char* label, std::size_t expected_fields) {
    T rec{};
    const auto encoded = rfl::json::write(rec);
    const auto decoded = rfl::json::read<T>(encoded);
    if (!decoded) {
        throw std::runtime_error(std::string(label) + " decode failed: " + decoded.error().what());
    }
    const auto reencoded = rfl::json::write(*decoded);
    if (reencoded != encoded) {
        throw std::runtime_error(std::string(label) + " roundtrip mismatch");
    }

    auto copy = *decoded;
    const auto view = rfl::to_view(copy);
    std::size_t fields = 0;
    view.apply([&](const auto&) { ++fields; });
    if (fields != expected_fields) {
        throw std::runtime_error(std::string(label) + " unexpected field count");
    }

    const auto schema = rfl::json::to_schema<T>();
    if (schema.empty()) {
        throw std::runtime_error(std::string(label) + " empty schema");
    }
    return encoded.size() + schema.size() + fields;
}

}  // namespace

std::size_t roundtrip_wide_suite() {
    std::size_t acc = exercise_wide<WideRecord32>("WideRecord32", 32) +
                      exercise_wide<WideRecord64>("WideRecord64", 64) +
                      exercise_wide<WideRecord128>("WideRecord128", 128);
#ifdef WB_ENABLE_WIDE_256
    acc += exercise_wide<WideRecord256>("WideRecord256", 256);
#endif
    return acc;
}

}  // namespace wb
