#pragma once

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <string>
#include <string_view>
#include <vector>

#if defined(QBT_BENCH_ALLOC_AUDIT) && QBT_BENCH_ALLOC_AUDIT
#include <malloc.h>

extern "C" {
void *__libc_malloc(size_t);
void *__libc_calloc(size_t, size_t);
void *__libc_realloc(void *, size_t);
void __libc_free(void *);
void *__libc_memalign(size_t, size_t);
}
#endif

namespace qbt::bench {

// ---------------------------------------------------------------------------
// Anti-DCE helpers & deterministic FNV-1a 64-bit checksum
// ---------------------------------------------------------------------------

inline volatile std::uint64_t g_blackhole = 0;

template <class T>
inline void doNotOptimize(const T &val) noexcept
{
    asm volatile("" : : "r,m"(val) : "memory");
}

inline std::uint64_t fnv1a64(const void *data, const std::size_t len, std::uint64_t h = 14695981039346656037ULL) noexcept
{
    const auto *p = static_cast<const unsigned char *>(data);
    for (std::size_t i = 0; i < len; ++i)
    {
        h ^= static_cast<std::uint64_t>(p[i]);
        h *= 1099511628211ULL;
    }
    return h;
}

inline std::uint64_t hashMix(std::uint64_t h, const std::uint64_t v) noexcept
{
    h ^= v + 0x9e3779b97f4a7c15ULL + (h << 6) + (h >> 2);
    return h;
}

// ---------------------------------------------------------------------------
// Separate heap allocation interposition (compiled ONLY in *_alloc binaries)
// Captures EVERY dynamic heap allocation across Qt6Core, libstdc++, yyjson,
// and reflect-cpp on the benchmark thread.
// ---------------------------------------------------------------------------

struct AllocSnapshot {
    std::uint64_t alloc_calls = 0;       // malloc + calloc + memalign/aligned_alloc/posix_memalign
    std::uint64_t realloc_calls = 0;     // realloc + reallocarray
    std::uint64_t free_calls = 0;        // non-null free calls
    std::uint64_t requested_bytes = 0;   // sum of requested sizes across alloc + realloc
    std::uint64_t usable_alloc_bytes = 0;// sum of malloc_usable_size() on alloc + realloc
    std::uint64_t live_usable_bytes = 0; // current live usable bytes (delta from begin)
    std::uint64_t peak_live_usable_bytes = 0;
};

#if defined(QBT_BENCH_ALLOC_AUDIT) && QBT_BENCH_ALLOC_AUDIT

namespace alloc_detail {
inline thread_local bool t_active = false;
inline thread_local bool t_in_hook = false;
inline thread_local AllocSnapshot t_snap{};
inline thread_local std::int64_t t_signed_live = 0;

inline void recordAlloc(void *p, const std::size_t req) noexcept
{
    if (!p)
        return;
    const std::size_t usable = malloc_usable_size(p);
    ++t_snap.alloc_calls;
    t_snap.requested_bytes += req;
    t_snap.usable_alloc_bytes += usable;
    t_signed_live += static_cast<std::int64_t>(usable);
    if (t_signed_live > 0 && static_cast<std::uint64_t>(t_signed_live) > t_snap.peak_live_usable_bytes)
        t_snap.peak_live_usable_bytes = static_cast<std::uint64_t>(t_signed_live);
}

inline void recordFree(void *p) noexcept
{
    if (!p)
        return;
    const std::size_t usable = malloc_usable_size(p);
    ++t_snap.free_calls;
    t_signed_live -= static_cast<std::int64_t>(usable);
}
}  // namespace alloc_detail

inline void allocAuditResetAndBegin() noexcept
{
    alloc_detail::t_snap = {};
    alloc_detail::t_signed_live = 0;
    alloc_detail::t_active = true;
}

inline AllocSnapshot allocAuditEnd() noexcept
{
    alloc_detail::t_active = false;
    AllocSnapshot out = alloc_detail::t_snap;
    out.live_usable_bytes = (alloc_detail::t_signed_live > 0)
        ? static_cast<std::uint64_t>(alloc_detail::t_signed_live)
        : 0ULL;
    return out;
}

#else

inline void allocAuditResetAndBegin() noexcept {}
inline AllocSnapshot allocAuditEnd() noexcept { return {}; }

#endif  // QBT_BENCH_ALLOC_AUDIT

// ---------------------------------------------------------------------------
// Stats & JSON escaping helpers
// ---------------------------------------------------------------------------

struct BlockStats {
    std::string name;
    std::string category;
    int scale = 0;
    std::size_t payload_bytes = 0;
    int warmup_iters = 0;
    int blocks = 0;
    int iters_per_block = 0;
    std::uint64_t checksum = 0;
    double median_ns = 0.0;
    double mean_ns = 0.0;
    double iqr_ns = 0.0;
    double p95_ns = 0.0;
    double min_ns = 0.0;
    double max_ns = 0.0;
    double median_mb_s = 0.0;
    std::vector<double> per_block_ns;

    // Populated ONLY in alloc-audit mode (0 in timing mode)
    bool has_alloc = false;
    AllocSnapshot alloc_holding_result{};
    AllocSnapshot alloc_after_destroy{};
    std::string alloc_notes;
};

inline double percentileSorted(const std::vector<double> &s, const double p)
{
    if (s.empty())
        return 0.0;
    const double idx = p * static_cast<double>(s.size() - 1);
    const auto lo = static_cast<std::size_t>(std::floor(idx));
    const auto hi = static_cast<std::size_t>(std::ceil(idx));
    if (lo == hi)
        return s[lo];
    const double frac = idx - static_cast<double>(lo);
    return s[lo] * (1.0 - frac) + s[hi] * frac;
}

inline void finalizeStats(BlockStats &st)
{
    if (st.per_block_ns.empty())
        return;
    std::vector<double> s = st.per_block_ns;
    std::sort(s.begin(), s.end());
    double sum = 0.0;
    for (const double v : s)
        sum += v;
    st.min_ns = s.front();
    st.max_ns = s.back();
    st.mean_ns = sum / static_cast<double>(s.size());
    st.median_ns = percentileSorted(s, 0.50);
    st.p95_ns = percentileSorted(s, 0.95);
    st.iqr_ns = percentileSorted(s, 0.75) - percentileSorted(s, 0.25);
    if (st.payload_bytes > 0 && st.median_ns > 0.0)
        st.median_mb_s = (static_cast<double>(st.payload_bytes) / (1024.0 * 1024.0)) / (st.median_ns * 1e-9);
}

// Fn must return a result object `R` whose bytes/checksum are extracted via
// `extract(R) -> std::pair<std::size_t, std::uint64_t>`.
template <class Fn, class Extract>
BlockStats runWorkload(
    const std::string &name,
    const std::string &category,
    const int scale,
    const int warmupIters,
    const int blocks,
    const int itersPerBlock,
    const bool allocOnlyMode,
    const std::string &allocNotes,
    Fn &&fn,
    Extract &&extract)
{
    BlockStats st;
    st.name = name;
    st.category = category;
    st.scale = scale;
    st.warmup_iters = warmupIters;
    st.blocks = blocks;
    st.iters_per_block = itersPerBlock;
    st.alloc_notes = allocNotes;

    // Warmup (also settles one-time static caches & glibc arenas)
    std::uint64_t check = 0;
    std::size_t bytes = 0;
    for (int i = 0; i < std::max(1, warmupIters); ++i)
    {
        auto res = fn();
        const auto [b, h] = extract(res);
        bytes = b;
        check = h;
        doNotOptimize(b);
        doNotOptimize(h);
    }
    st.payload_bytes = bytes;
    st.checksum = check;

    if (allocOnlyMode)
    {
        st.has_alloc = true;
        // Measure ONE single clean post-warmup invocation, recording both
        // live bytes while holding the result AND after result destruction.
        {
            allocAuditResetAndBegin();
            {
                auto res = fn();
                const auto [b, h] = extract(res);
                st.payload_bytes = b;
                st.checksum = h;
                g_blackhole ^= h ^ static_cast<std::uint64_t>(b);
                // Snapshot while result is still alive
                st.alloc_holding_result = allocAuditEnd();
                // Re-enable briefly to count result destruction frees too!
#if defined(QBT_BENCH_ALLOC_AUDIT) && QBT_BENCH_ALLOC_AUDIT
                alloc_detail::t_active = true;
#endif
            }
            st.alloc_after_destroy = allocAuditEnd();
        }
        return st;
    }

    st.per_block_ns.reserve(static_cast<std::size_t>(blocks));
    std::uint64_t sink = 0;
    for (int b = 0; b < blocks; ++b)
    {
        const auto t0 = std::chrono::steady_clock::now();
        for (int it = 0; it < itersPerBlock; ++it)
        {
            auto res = fn();
            const auto [sz, h] = extract(res);
            sink ^= h ^ static_cast<std::uint64_t>(sz);
            doNotOptimize(sz);
            doNotOptimize(h);
        }
        const auto t1 = std::chrono::steady_clock::now();
        const double totalNs = static_cast<double>(
            std::chrono::duration_cast<std::chrono::nanoseconds>(t1 - t0).count());
        st.per_block_ns.push_back(totalNs / static_cast<double>(itersPerBlock));
    }
    g_blackhole ^= sink;
    finalizeStats(st);
    return st;
}

inline std::string jsonEscape(const std::string_view s)
{
    std::string out;
    out.reserve(s.size() + 8);
    for (const char c : s)
    {
        switch (c)
        {
        case '"': out += "\\\""; break;
        case '\\': out += "\\\\"; break;
        case '\n': out += "\\n"; break;
        case '\r': out += "\\r"; break;
        case '\t': out += "\\t"; break;
        default: out.push_back(c); break;
        }
    }
    return out;
}

inline void writeDumpFile(const std::filesystem::path &dir, const std::string &name, const std::string_view content)
{
    if (dir.empty())
        return;
    std::filesystem::create_directories(dir);
    std::ofstream ofs(dir / name, std::ios::binary | std::ios::trunc);
    ofs.write(content.data(), static_cast<std::streamsize>(content.size()));
}

inline void printReportJson(
    const std::string &variant,
    const bool allocMode,
    const std::vector<BlockStats> &results)
{
    std::ostringstream oss;
    oss << std::fixed << std::setprecision(3);
    oss << "{\n";
    oss << "  \"variant\": \"" << jsonEscape(variant) << "\",\n";
    oss << "  \"mode\": \"" << (allocMode ? "alloc_audit" : "timing") << "\",\n";
    oss << "  \"blackhole\": \"" << std::hex << g_blackhole << std::dec << "\",\n";
    oss << "  \"workloads\": [\n";
    for (std::size_t i = 0; i < results.size(); ++i)
    {
        const auto &r = results[i];
        oss << "    {\n";
        oss << "      \"name\": \"" << jsonEscape(r.name) << "\",\n";
        oss << "      \"category\": \"" << jsonEscape(r.category) << "\",\n";
        oss << "      \"scale\": " << r.scale << ",\n";
        oss << "      \"payload_bytes\": " << r.payload_bytes << ",\n";
        oss << "      \"checksum_hex\": \"" << std::hex << r.checksum << std::dec << "\"";
        if (!allocMode)
        {
            oss << ",\n";
            oss << "      \"warmup_iters\": " << r.warmup_iters << ",\n";
            oss << "      \"blocks\": " << r.blocks << ",\n";
            oss << "      \"iters_per_block\": " << r.iters_per_block << ",\n";
            oss << "      \"median_ns\": " << r.median_ns << ",\n";
            oss << "      \"mean_ns\": " << r.mean_ns << ",\n";
            oss << "      \"iqr_ns\": " << r.iqr_ns << ",\n";
            oss << "      \"p95_ns\": " << r.p95_ns << ",\n";
            oss << "      \"min_ns\": " << r.min_ns << ",\n";
            oss << "      \"max_ns\": " << r.max_ns << ",\n";
            oss << "      \"median_mb_s\": " << r.median_mb_s << ",\n";
            oss << "      \"per_block_ns\": [";
            for (std::size_t j = 0; j < r.per_block_ns.size(); ++j)
            {
                if (j > 0)
                    oss << ", ";
                oss << r.per_block_ns[j];
            }
            oss << "]\n";
        }
        else
        {
            const auto &ah = r.alloc_holding_result;
            const auto &ad = r.alloc_after_destroy;
            const double amp = (r.payload_bytes > 0)
                ? static_cast<double>(ah.requested_bytes) / static_cast<double>(r.payload_bytes)
                : 0.0;
            const std::int64_t overheadBytes = static_cast<std::int64_t>(ah.requested_bytes)
                - static_cast<std::int64_t>(r.payload_bytes);
            oss << ",\n";
            oss << "      \"counted_allocs\": {\n";
            oss << "        \"alloc_calls\": " << ah.alloc_calls << ",\n";
            oss << "        \"realloc_calls\": " << ah.realloc_calls << ",\n";
            oss << "        \"total_alloc_events\": " << (ah.alloc_calls + ah.realloc_calls) << ",\n";
            oss << "        \"free_calls_during_op\": " << ah.free_calls << ",\n";
            oss << "        \"free_calls_after_destroy\": " << ad.free_calls << ",\n";
            oss << "        \"total_requested_bytes\": " << ah.requested_bytes << ",\n";
            oss << "        \"total_usable_bytes\": " << ah.usable_alloc_bytes << ",\n";
            oss << "        \"peak_live_usable_bytes\": " << ah.peak_live_usable_bytes << ",\n";
            oss << "        \"result_live_usable_bytes\": " << ah.live_usable_bytes << ",\n";
            oss << "        \"net_live_after_destroy_bytes\": " << ad.live_usable_bytes << ",\n";
            oss << "        \"intermediate_requested_overhead_bytes\": " << overheadBytes << ",\n";
            oss << "        \"alloc_amplification_vs_payload\": " << amp << "\n";
            oss << "      },\n";
            oss << "      \"alloc_notes\": \"" << jsonEscape(r.alloc_notes) << "\"\n";
        }
        oss << "    }" << ((i + 1 < results.size()) ? "," : "") << "\n";
    }
    oss << "  ]\n";
    oss << "}\n";
    std::cout << oss.str();
}

}  // namespace qbt::bench

// ---------------------------------------------------------------------------
// Global C allocator interposers (ONLY compiled in *_alloc binaries)
// ---------------------------------------------------------------------------
#if defined(QBT_BENCH_ALLOC_AUDIT) && QBT_BENCH_ALLOC_AUDIT

extern "C" {

void *malloc(size_t size)
{
    void *p = __libc_malloc(size);
    if (qbt::bench::alloc_detail::t_active && !qbt::bench::alloc_detail::t_in_hook)
    {
        qbt::bench::alloc_detail::t_in_hook = true;
        qbt::bench::alloc_detail::recordAlloc(p, size);
        qbt::bench::alloc_detail::t_in_hook = false;
    }
    return p;
}

void *calloc(size_t nmemb, size_t size)
{
    void *p = __libc_calloc(nmemb, size);
    if (qbt::bench::alloc_detail::t_active && !qbt::bench::alloc_detail::t_in_hook)
    {
        qbt::bench::alloc_detail::t_in_hook = true;
        qbt::bench::alloc_detail::recordAlloc(p, nmemb * size);
        qbt::bench::alloc_detail::t_in_hook = false;
    }
    return p;
}

void *realloc(void *ptr, size_t size)
{
    const bool track = qbt::bench::alloc_detail::t_active && !qbt::bench::alloc_detail::t_in_hook;
    std::size_t oldUsable = 0;
    if (track && ptr)
        oldUsable = malloc_usable_size(ptr);
    void *p = __libc_realloc(ptr, size);
    if (track)
    {
        qbt::bench::alloc_detail::t_in_hook = true;
        if (ptr && (p || size == 0))
            qbt::bench::alloc_detail::t_signed_live -= static_cast<std::int64_t>(oldUsable);
        if (p)
        {
            const std::size_t newUsable = malloc_usable_size(p);
            ++qbt::bench::alloc_detail::t_snap.realloc_calls;
            qbt::bench::alloc_detail::t_snap.requested_bytes += size;
            qbt::bench::alloc_detail::t_snap.usable_alloc_bytes += newUsable;
            qbt::bench::alloc_detail::t_signed_live += static_cast<std::int64_t>(newUsable);
            if (qbt::bench::alloc_detail::t_signed_live > 0
                && static_cast<std::uint64_t>(qbt::bench::alloc_detail::t_signed_live)
                    > qbt::bench::alloc_detail::t_snap.peak_live_usable_bytes)
            {
                qbt::bench::alloc_detail::t_snap.peak_live_usable_bytes =
                    static_cast<std::uint64_t>(qbt::bench::alloc_detail::t_signed_live);
            }
        }
        else if (ptr && size == 0)
        {
            ++qbt::bench::alloc_detail::t_snap.free_calls;
        }
        qbt::bench::alloc_detail::t_in_hook = false;
    }
    return p;
}

void *reallocarray(void *ptr, size_t nmemb, size_t size)
{
    if (nmemb != 0 && size > static_cast<size_t>(-1) / nmemb)
        return nullptr;
    return realloc(ptr, nmemb * size);
}

void free(void *ptr)
{
    if (ptr && qbt::bench::alloc_detail::t_active && !qbt::bench::alloc_detail::t_in_hook)
    {
        qbt::bench::alloc_detail::t_in_hook = true;
        qbt::bench::alloc_detail::recordFree(ptr);
        qbt::bench::alloc_detail::t_in_hook = false;
    }
    __libc_free(ptr);
}

void *memalign(size_t alignment, size_t size)
{
    void *p = __libc_memalign(alignment, size);
    if (qbt::bench::alloc_detail::t_active && !qbt::bench::alloc_detail::t_in_hook)
    {
        qbt::bench::alloc_detail::t_in_hook = true;
        qbt::bench::alloc_detail::recordAlloc(p, size);
        qbt::bench::alloc_detail::t_in_hook = false;
    }
    return p;
}

void *aligned_alloc(size_t alignment, size_t size)
{
    return memalign(alignment, size);
}

int posix_memalign(void **memptr, size_t alignment, size_t size)
{
    if (alignment < sizeof(void *) || (alignment & (alignment - 1)) != 0)
        return 22;  // EINVAL
    void *p = __libc_memalign(alignment, size);
    if (!p && size != 0)
        return 12;  // ENOMEM
    if (qbt::bench::alloc_detail::t_active && !qbt::bench::alloc_detail::t_in_hook)
    {
        qbt::bench::alloc_detail::t_in_hook = true;
        qbt::bench::alloc_detail::recordAlloc(p, size);
        qbt::bench::alloc_detail::t_in_hook = false;
    }
    *memptr = p;
    return 0;
}

}  // extern "C"

#endif  // QBT_BENCH_ALLOC_AUDIT
