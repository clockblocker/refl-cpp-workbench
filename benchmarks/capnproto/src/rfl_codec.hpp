#pragma once

#include <capnp/common.h>
#include <kj/array.h>

#include <cstddef>
#include <string>
#include <vector>

#include "model.hpp"

namespace wb_capnp {

struct RflSchemaStats {
  double logistics_schema_ms = 0.0;
  double flat_schema_ms = 0.0;
  std::string logistics_schema_str;
};

RflSchemaStats rfl_init_schemas();

bool rfl_has_unpacked() noexcept;

bool rfl_has_view() noexcept;

bool rfl_has_builder() noexcept;

kj::Array<capnp::word> rfl_build_direct_unpacked(
    const ScaleSpec& spec, std::size_t word_hint,
    std::uint64_t seed = 0x51a7c0deULL);

kj::Array<capnp::word> rfl_build_direct_unpacked_flat(
    std::size_t count, std::size_t word_hint,
    std::uint64_t seed = 0x7711aa33ULL);

std::vector<char> rfl_write_packed(const LogisticsBatch& batch);

kj::Array<capnp::word> rfl_write_unpacked(const LogisticsBatch& batch,
                                          std::size_t word_hint);

LogisticsBatch rfl_read_packed(const std::vector<char>& bytes);

LogisticsBatch rfl_read_unpacked(kj::ArrayPtr<const capnp::word> words);

BatchDigest rfl_read_packed_traverse(const std::vector<char>& bytes);

BatchDigest rfl_read_unpacked_zerocopy(kj::ArrayPtr<const capnp::word> words);

std::vector<char> rfl_write_packed_flat(const FlatReadingsBatch& batch);

kj::Array<capnp::word> rfl_write_unpacked_flat(const FlatReadingsBatch& batch,
                                               std::size_t word_hint);

FlatReadingsBatch rfl_read_packed_flat(const std::vector<char>& bytes);

FlatReadingsBatch rfl_read_unpacked_flat(kj::ArrayPtr<const capnp::word> words);

BatchDigest rfl_read_unpacked_zerocopy_flat(
    kj::ArrayPtr<const capnp::word> words);

}  // namespace wb_capnp
