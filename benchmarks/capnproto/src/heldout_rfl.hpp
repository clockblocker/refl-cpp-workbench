#pragma once

#include <capnp/common.h>
#include <kj/array.h>

#include <cstddef>
#include <string>
#include <vector>

#include "heldout_model.hpp"

namespace wb_capnp {

struct HeldoutRflSchemaStats {
  double manifest_schema_ms = 0.0;
  double protocol_schema_ms = 0.0;
  double sensor_schema_ms = 0.0;
  double tree_schema_ms = 0.0;
  std::string manifest_schema_str;
  std::string protocol_schema_str;
  std::string sensor_schema_str;
  std::string tree_schema_str;
};

HeldoutRflSchemaStats rfl_init_heldout_schemas();

// --- ServiceManifest ---
std::vector<char> rfl_write_packed_manifest(const ServiceManifest& m);
kj::Array<capnp::word> rfl_write_unpacked_manifest(const ServiceManifest& m,
                                                   std::size_t word_hint);
ServiceManifest rfl_read_packed_manifest(const std::vector<char>& bytes);
ServiceManifest rfl_read_unpacked_manifest(
    kj::ArrayPtr<const capnp::word> words);
BatchDigest rfl_read_unpacked_zerocopy_manifest(
    kj::ArrayPtr<const capnp::word> words);

// --- ProtocolBatch ---
std::vector<char> rfl_write_packed_protocol(const ProtocolBatch& b);
kj::Array<capnp::word> rfl_write_unpacked_protocol(const ProtocolBatch& b,
                                                   std::size_t word_hint);
ProtocolBatch rfl_read_packed_protocol(const std::vector<char>& bytes);
ProtocolBatch rfl_read_unpacked_protocol(kj::ArrayPtr<const capnp::word> words);
BatchDigest rfl_read_unpacked_zerocopy_protocol(
    kj::ArrayPtr<const capnp::word> words);

// --- SensorStream ---
std::vector<char> rfl_write_packed_sensor(const SensorStream& s);
kj::Array<capnp::word> rfl_write_unpacked_sensor(const SensorStream& s,
                                                 std::size_t word_hint);
SensorStream rfl_read_packed_sensor(const std::vector<char>& bytes);
SensorStream rfl_read_unpacked_sensor(kj::ArrayPtr<const capnp::word> words);
BatchDigest rfl_read_unpacked_zerocopy_sensor(
    kj::ArrayPtr<const capnp::word> words);

// --- HierarchyTree ---
std::vector<char> rfl_write_packed_tree(const HierarchyTree& t);
kj::Array<capnp::word> rfl_write_unpacked_tree(const HierarchyTree& t,
                                               std::size_t word_hint);
HierarchyTree rfl_read_packed_tree(const std::vector<char>& bytes);
HierarchyTree rfl_read_unpacked_tree(kj::ArrayPtr<const capnp::word> words);
BatchDigest rfl_read_unpacked_zerocopy_tree(
    kj::ArrayPtr<const capnp::word> words);

}  // namespace wb_capnp
