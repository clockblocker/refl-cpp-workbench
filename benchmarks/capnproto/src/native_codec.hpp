#pragma once

#include <capnp/common.h>
#include <kj/array.h>

#include <cstddef>
#include <vector>

#include "model.hpp"

namespace wb_capnp {

std::vector<char> native_write_packed(const LogisticsBatch& batch);

kj::Array<kj::byte> native_write_packed_prealloc(const LogisticsBatch& batch,
                                                 std::size_t word_hint);

kj::Array<capnp::word> native_write_unpacked(const LogisticsBatch& batch,
                                             std::size_t word_hint);

LogisticsBatch native_read_packed_materialize(const std::vector<char>& bytes);

BatchDigest native_read_packed_traverse(const std::vector<char>& bytes);

BatchDigest native_read_unpacked_zerocopy(
    kj::ArrayPtr<const capnp::word> words);

std::vector<char> native_write_packed_flat(const FlatReadingsBatch& batch);

kj::Array<capnp::word> native_write_unpacked_flat(
    const FlatReadingsBatch& batch, std::size_t word_hint);

FlatReadingsBatch native_read_packed_materialize_flat(
    const std::vector<char>& bytes);

BatchDigest native_read_unpacked_zerocopy_flat(
    kj::ArrayPtr<const capnp::word> words);

kj::Array<capnp::word> native_build_direct_unpacked(
    const ScaleSpec& spec, std::size_t word_hint,
    std::uint64_t seed = 0x51a7c0deULL);

kj::Array<capnp::word> native_build_direct_unpacked_flat(
    std::size_t count, std::size_t word_hint,
    std::uint64_t seed = 0x7711aa33ULL);

}  // namespace wb_capnp
