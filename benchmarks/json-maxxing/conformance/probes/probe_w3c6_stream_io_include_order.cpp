// Compile + runtime probe for Wave 3 W3C-6:
// Including <rfl/json/internal/stream_io.hpp> (or <rfl/json/save.hpp>) BEFORE
// <rfl/json/read.hpp> and <rfl/json/Writer.hpp> must not fail due to
// rfl::json::internal shadowing rfl::internal.

#include <rfl/json/internal/stream_io.hpp>
#include <rfl/json/save.hpp>
#include <rfl/json/Writer.hpp>
#include <rfl/json/read.hpp>

#include <cstddef>
#include <iostream>
#include <rfl/Bytestring.hpp>
#include <string>

struct Payload {
  int id = 0;
  rfl::Bytestring raw;
};

int main() {
  Payload p;
  p.id = 7;
  p.raw.push_back(std::byte{0x41});
  p.raw.push_back(std::byte{0x42});
  const std::string js = rfl::json::write(p);
  const auto back = rfl::json::read<Payload>(js);
  if (!back || back->id != 7 || back->raw.size() != 2u) {
    std::cerr << "W3C-6 roundtrip failed: " << js << "\n";
    return 1;
  }
  return 0;
}
