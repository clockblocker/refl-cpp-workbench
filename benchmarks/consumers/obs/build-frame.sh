#!/usr/bin/env bash
# Usage: build-frame.sh OBS_SOURCE BUILD NLOHMANN_INCLUDE_OR_RFL_SOURCE OUT [--placements|--reader-placements]
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
source_tree=${1:?OBS source tree}
build=${2:?matching Ninja build with loopback}
dep=${3:?nlohmann include directory or matching reflect-cpp sources}
out=${4:?output executable}
args=()
if [[ -f $build/libobs-ws-core.a ]]; then
  args+=(-DOBS_ORIGINAL -fno-access-control -isystem "$dep")
  libs=("$build/libobs-ws-core.a")
else
  if [[ -f $source_tree/src/protocol/MsgPack.h ]]; then args+=(-DOBS_JSON_BRIDGE); fi
  args+=(-isystem "$dep/include" -isystem "$dep/include/rfl/thirdparty")
  libs=("$build/plugin_smoke/libobs-ws-core.a" "$build/libobs-websocket-protocol.a"
        "$build/_deps/reflectcpp-build/libreflectcpp.a")
fi
compiler=("${CXX:-clang++}" -std=c++20 -O2 -g -DNDEBUG -Wall -Wextra -Wno-unused-parameter
  -I"$source_tree/tests/plugin_smoke" -I"$source_tree/tests/plugin_smoke/mocks"
  -I"$source_tree/lib" -I"$source_tree/src" "${args[@]}" "$here/frame.cpp")
if [[ $# == 4 ]]; then
  exec "${compiler[@]}" "${libs[@]}" -lpthread -o "$out"
fi
if [[ $# != 5 || ( $5 != --placements && $5 != --reader-placements ) ||
      ${#libs[@]} != 3 || ! -f $source_tree/src/protocol/MsgPack.h ||
      ! -f $build/libobs-websocket-protocol.a || $(uname -sm) != "Linux x86_64" ]]; then
  echo 'Use --placements or --reader-placements with a Linux x86-64 OBS JSON bridge build.' >&2
  exit 2
fi

# Split 48 bytes of unused text around the chosen object or archive.
# Check that the request codec stays in place within each set of builds.
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
"${compiler[@]}" -c -o "$tmp/main.o"
if [[ $5 == --reader-placements ]]; then
  before=("${libs[0]}" "${libs[1]}")
  target=${libs[2]}
  after=()
  symbol='::read_direct_root_struct_driver('
else
  ar p "${libs[1]}" MsgPack.cpp.o > "$tmp/mp.o"
  ar p "${libs[1]}" RequestCodec.cpp.o > "$tmp/codec.o"
  before=("${libs[0]}")
  target=$tmp/mp.o
  after=("$tmp/codec.o" "${libs[2]}")
  # GCC's standard library may add [abi:cxx11] before the parameter list.
  symbol='::MsgPack::DecodeToJson'
fi
fixed_codec=
for n in 0 16 32 48; do
  printf '.text\n.fill %s,1,0x90\n.section .note.GNU-stack,"",@progbits\n' "$n" |
    "${CXX:-clang++}" -x assembler -c -o "$tmp/pad$n.o" -
done
for n in 0 16 32 48; do
  "${CXX:-clang++}" "$tmp/main.o" "${before[@]}" "$tmp/pad$n.o" "$target" \
    "$tmp/pad$((48-n)).o" "${after[@]}" -lpthread -o "$tmp/link"
  nm -C "$tmp/link" > "$tmp/symbols"
  address=$(awk -v target="$symbol" '$2=="T" && index($0, target) {print $1}' "$tmp/symbols")
  codec=$(awk '$2=="T" && /::FormatIssuePath\(/ {print $1}' "$tmp/symbols")
  if [[ ! $address =~ ^[[:xdigit:]]+$ || ! $codec =~ ^[[:xdigit:]]+$ ||
        $codec != "${fixed_codec:-$codec}" ]]; then
    echo "Missing or ambiguous symbols, or request codec moved at padding $n" >&2
    exit 1
  fi
  fixed_codec=$codec
  offset=$((16#$address % 64))
  strip -o "$tmp/at-$offset" "$tmp/link"
done
for n in 0 16 32 48; do
  test -s "$tmp/at-$n" || { echo "Missing offset $n for $symbol" >&2; exit 1; }
done
for n in 0 16 32 48; do cp "$tmp/at-$n" "$out.$n"; done
