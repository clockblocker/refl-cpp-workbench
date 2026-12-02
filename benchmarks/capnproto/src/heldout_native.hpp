#pragma once

#include <capnp/common.h>
#include <kj/array.h>

#include <cstddef>
#include <vector>

#include "heldout_model.hpp"

namespace wb_capnp {

// --- ServiceManifest ---
std::vector<char> native_write_packed_manifest(const ServiceManifest& m);
kj::Array<capnp::word> native_write_unpacked_manifest(const ServiceManifest& m,
                                                      std::size_t word_hint);
ServiceManifest native_read_packed_materialize_manifest(
    const std::vector<char>& bytes);
BatchDigest native_read_unpacked_zerocopy_manifest(
    kj::ArrayPtr<const capnp::word> words);

// --- ProtocolBatch ---
std::vector<char> native_write_packed_protocol(const ProtocolBatch& b);
kj::Array<capnp::word> native_write_unpacked_protocol(const ProtocolBatch& b,
                                                      std::size_t word_hint);
ProtocolBatch native_read_packed_materialize_protocol(
    const std::vector<char>& bytes);
BatchDigest native_read_unpacked_zerocopy_protocol(
    kj::ArrayPtr<const capnp::word> words);

// --- SensorStream ---
std::vector<char> native_write_packed_sensor(const SensorStream& s);
kj::Array<capnp::word> native_write_unpacked_sensor(const SensorStream& s,
                                                    std::size_t word_hint);
SensorStream native_read_packed_materialize_sensor(
    const std::vector<char>& bytes);
BatchDigest native_read_unpacked_zerocopy_sensor(
    kj::ArrayPtr<const capnp::word> words);

// --- HierarchyTree ---
std::vector<char> native_write_packed_tree(const HierarchyTree& t);
kj::Array<capnp::word> native_write_unpacked_tree(const HierarchyTree& t,
                                                  std::size_t word_hint);
HierarchyTree native_read_packed_materialize_tree(
    const std::vector<char>& bytes);
BatchDigest native_read_unpacked_zerocopy_tree(
    kj::ArrayPtr<const capnp::word> words);

}  // namespace wb_capnp
