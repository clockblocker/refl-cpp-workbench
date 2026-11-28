#include "bench_common.hpp"

#include <stdexcept>

namespace wb {
namespace {

// Macro-generate 60 distinct reflected aggregate types with nested vectors,
// optionals, variants, and renamed fields to stress compile-time reflection scaling.
#define WB_DEFINE_RECORD(N)                                                   \
    struct Record##N {                                                        \
        int id = N;                                                           \
        rfl::Rename<"label_name", std::string> label = "rec_" #N;             \
        double score = static_cast<double>(N) * 1.25;                         \
        bool active = (N % 2) == 0;                                           \
        std::optional<int> parent_id = (N > 0) ? std::optional<int>(N - 1) : std::nullopt; \
        std::vector<int> buckets = {N, N + 1, N + 2};                         \
        std::variant<int, std::string> payload = std::string("p" #N);         \
    };                                                                        \
    inline std::size_t exercise_##N() {                                       \
        Record##N r{};                                                        \
        const auto s = rfl::json::write(r);                                   \
        const auto back = rfl::json::read<Record##N>(s);                      \
        if (!back) throw std::runtime_error("Record" #N " failed");           \
        return s.size() + back->buckets.size();                               \
    }

#define WB_DEFINE_BATCH_10(P) \
    WB_DEFINE_RECORD(P##0)    \
    WB_DEFINE_RECORD(P##1)    \
    WB_DEFINE_RECORD(P##2)    \
    WB_DEFINE_RECORD(P##3)    \
    WB_DEFINE_RECORD(P##4)    \
    WB_DEFINE_RECORD(P##5)    \
    WB_DEFINE_RECORD(P##6)    \
    WB_DEFINE_RECORD(P##7)    \
    WB_DEFINE_RECORD(P##8)    \
    WB_DEFINE_RECORD(P##9)

WB_DEFINE_BATCH_10(1)
WB_DEFINE_BATCH_10(2)
WB_DEFINE_BATCH_10(3)
WB_DEFINE_BATCH_10(4)
WB_DEFINE_BATCH_10(5)
WB_DEFINE_BATCH_10(6)

#define WB_CALL_BATCH_10(P)                                                      \
    (exercise_##P##0() + exercise_##P##1() + exercise_##P##2() + exercise_##P##3() + \
     exercise_##P##4() + exercise_##P##5() + exercise_##P##6() + exercise_##P##7() + \
     exercise_##P##8() + exercise_##P##9())

}  // namespace

std::size_t roundtrip_large_suite() {
    return WB_CALL_BATCH_10(1) + WB_CALL_BATCH_10(2) + WB_CALL_BATCH_10(3) +
           WB_CALL_BATCH_10(4) + WB_CALL_BATCH_10(5) + WB_CALL_BATCH_10(6);
}

}  // namespace wb
