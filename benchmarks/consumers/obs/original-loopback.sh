#!/usr/bin/env bash
# Build the original nlohmann-based handler, event and protocol translation units.
# The port's Qt, libobs and transport mocks supply the same test environment.
set -euo pipefail
repo=$(realpath "${1:?Pass OBS fork with both revisions}")
json=$(realpath "${2:?Pass nlohmann single_include directory}")
dest=${3:?Pass a new directory}
here=$(cd "$(dirname "$0")" && pwd)
test -r "$json/nlohmann/json.hpp"
mkdir "$dest"
git -C "$repo" archive 4469b0b6fe64913d79ff909fc30420bc6c7c2159 src lib docs/generated | tar -xf - -C "$dest"
git -C "$repo" archive c04cd5e2dcc20eff0664388a205176d1abe49b9f tests/plugin_smoke | tar -xf - -C "$dest"
patch --batch -d "$dest" -p1 <"$here/original-loopback.patch"
cmake -S "$dest/tests/plugin_smoke" -B "$dest/build" -G Ninja \
  -DCMAKE_CXX_COMPILER="${CXX:-clang++}" -DCMAKE_BUILD_TYPE=RelWithDebInfo \
  -DNLOHMANN_INCLUDE="$json"
ninja -C "$dest/build" -j1 obs-ws-loopback-server
