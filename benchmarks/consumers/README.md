# OBS and qBittorrent regression suites

Start with the standalone tests when changing reflect-cpp. Use the application
drivers to check whether a change survives dispatch, Qt conversions, and I/O.
Keep new consumer cases here with their correctness checks and a command that
replays them. Store generated binaries and measurements outside the source tree.

| Question | Command | What it covers |
| --- | --- | --- |
| Did the wire format or workload change? | `check` | OBS opcode variants and RPC batches, 240 preferences, 8 of 241 patch fields, full and sparse sync |
| How much does compiling that code cost? | `compile` | Ordinary C++20 compiles, wall time, compiler RSS, object and stripped sizes |
| How fast is the library in isolation? | `bench` | The same eight workloads, with per-process samples in both orders |
| How much rebuilds after an edit? | `rebuild` | OBS handlers and protocol, qBittorrent controllers, DTOs and exporter |
| Do complete OBS requests agree? | `obs-frames` | JSON and MessagePack decode, dispatch, mock libobs and response encoding |
| What do the qBittorrent codecs cost? | `qbt-build`, `qbt-inproc` | Production codec objects, parity probes, timings and separate allocation runs |
| What does the real server return? | `qbt-resync`, `qbt-http` | Stale retries and removals, preferences, full sync, idle and mutation deltas over loopback |
| What does the WebUI cost to ship? | `qbt-webui` | Recompile WebUI, archive, relink, check binary identity and size |

## Start without application checkouts

Run from the workbench root. The tested host uses Linux, Python 3.10+, Clang,
CMake and Ninja. Supply a local reflect-cpp checkout as `RFL`. One tested
reference is `clockblocker/reflect-cpp@c4474acc0957e76d991baf7f7572047d4e57def6`.
Use a fresh output directory for each run.

```bash
suite=benchmarks/consumers/run.py
out=$(mktemp -d)
base="$out/base"
cmake -G Ninja -S "$RFL" -B "$out/build" \
  -DCMAKE_CXX_COMPILER=clang++ -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_INSTALL_PREFIX="$base" -DCMAKE_INSTALL_LIBDIR=lib \
  -DREFLECTCPP_JSON=ON -DREFLECTCPP_USE_BUNDLED_DEPENDENCIES=ON \
  -DREFLECTCPP_BUILD_SHARED=OFF -DREFLECTCPP_USE_VCPKG=OFF -DREFLECTCPP_INSTALL=ON
cmake --build "$out/build" --target install -j 1
python3 -m unittest discover -s tests -p test_consumer_benchmarks.py
python3 "$suite" check --base "$base"
```

For A/B, repeat the install with a second build directory and set `candidate`
to its install prefix. Omit `--candidate` for one build. The runtime driver
links each prefix in a separate executable. Fixture construction, round trips
and checks on field presence, variant selection and invalid types run before
timing. Every sample must agree on case inventory, wire fingerprints, byte
counts and result checksums. A byte difference requires inspection even when
the decoded objects are equivalent.

```bash
python3 "$suite" bench --base "$base" --candidate "$candidate" \
  --rounds 3 --iterations 100 --scale 500 --out "$out/runtime.json"
python3 "$suite" compile --base "$base" --candidate "$candidate" \
  --rounds 3 --out "$out/compile"
```

The [OBS extract](../json-guinea-pigs/suite_obs_ws.cpp) uses nine opcode
alternatives and validator-heavy RPC structs. The [preferences probe](qbt/preferences.cpp)
uses the same field list as the Qt fixture, with strings for enums and optional
patch fields. The [sync probe](qbt/sync.cpp) uses a reduced torrent record.
These measure library costs. Use the live tests for HTTP policy and persistence.
`--scale` must be at least two for the standalone removal case. Keep application
versions, compiler flags and machine load fixed. Smoke runs establish coverage only.

## Compile and edit replay

Install native `bssan` (tested with 0.2.0) and GNU `strip`. The compile command
accepts header roots with an `include/` directory. Add any of these options
to the preceding compile command when the corresponding code is available.

- `--flatten` compares a flat 240-field type with 12 sections. Both libraries
  must provide `rfl::Omittable`, `Flatten` and `comparisons.hpp`.
- `--obs "$OBS"` adds five sources from the plugin fork. The tested compile
  checkout is `de4f45fb9587a3aa2310388cb70e98809dbad3c5`.
- `--qbt "$QBT_SRC" --qt "$QT"` adds the C8 preference writer, update decoder
  and sync codec. Use the same Qt 6 prefix as the consumer build.

Each group gets a separate matrix so mock Qt headers stay out of real Qt
translation units. Use `prefixes.json` for header identities. A Git revision
in a native matrix can belong to the parent of an installed prefix. Collect
compiler traces separately from ordinary compiles.

```bash
python3 "$suite" rebuild obs "$OBS_BUILD" --dry-run --out "$out/obs-plan"
python3 "$suite" rebuild qbt "$QBT_BUILD" --dry-run --out "$out/qbt-plan"
python3 "$suite" rebuild qbt "$QBT_BUILD" --only sync_dto.h --out "$out/sync-edit"
```

Dry runs predict dependency fanout. Without `--dry-run`, bssan configures
a disposable copy and warms the target for each edit. This can take several
minutes per file. Use out-of-tree Ninja builds and locally available dependencies.
Only measured exporter edits enforce zero runtime recompiles and relinks.
Static prediction can include the exporter object even for a server-only target.

## OBS request replay

Supply two frame executables or build them with the included adapters. Use the
OBS fork with the upstream and mock commits in [original-loopback.sh](obs/original-loopback.sh).
The original build needs the nlohmann single-include root in `NLOHMANN`.
For the port, use `clockblocker/obs-websocket@473abb072e66aea16e69994000128340c70a5e47`
and a matching reflect-cpp source tree in `OBS_RFL` (tested with `bb2c100c`).
Use a separate checkout for each consumer revision.

```bash
h=benchmarks/consumers/obs
bash "$h/original-loopback.sh" "$OBS" "$NLOHMANN" "$out/original"
bash "$h/build-frame.sh" "$out/original" "$out/original/build" "$NLOHMANN" "$out/before"
OBS_BUILD="$out/obs-build"
cmake -G Ninja -S "$OBS/tests/protocol" -B "$OBS_BUILD" \
  -DCMAKE_CXX_COMPILER=clang++ -DCMAKE_BUILD_TYPE=RelWithDebInfo \
  -DFETCHCONTENT_SOURCE_DIR_REFLECTCPP="$OBS_RFL" \
  -DOBS_WS_BUILD_PLUGIN_SMOKE=ON -DOBS_WS_REQUEST_HANDLER_PCH=OFF
cmake --build "$OBS_BUILD" --target obs-ws-loopback-server -j 1
bash "$h/build-frame.sh" "$OBS" "$OBS_BUILD" "$OBS_RFL" "$out/after"
npm install --prefix "$out/js" --ignore-scripts @msgpack/msgpack@3.1.3
export NODE_PATH="$out/js/node_modules"
ROUNDS=3 ITERATIONS=1000 python3 "$suite" obs-frames "$out/before" "$out/after" \
  --out "$out/frames.json"
```

The four groups exercise ordinary requests, scene transforms, dynamic settings
and ten targeted handlers. Responses and status codes are checked outside
the timed loop. Set `REVERSE_FIELDS=1` to change object key order. The frame
driver excludes network transport, WebSocket framing and the OBS desktop.

## qBittorrent replay

The optional drivers use supplied local artifacts. The workbench contains
synthetic data and test drivers only. The qBittorrent migration patch, profiles,
application binaries and captured responses stay local. The HTTP probes accept
other compatible server builds. The in-process tests need the C8 API and object
layout. Reference inputs were upstream `06b83d49`, local consumer `510f64f8`,
local reflect-cpp `0a311332`, Qt 6.8.3, and Linux glibc with Clang and LLD.

### Production codecs

Set `QBT_SRC` to the port checkout, `QBT_BUILD` to its Release Ninja build,
`QT` to the Qt prefix, and `QBT_RFL` to the matching static library install.
The build step runs both C++ parity tests with assertions enabled, including
the 599, 600 and 601 torrent boundary and escaped strings.

```bash
python3 "$suite" qbt-build --src "$QBT_SRC" --build "$QBT_BUILD" \
  --qt "$QT" --rfl "$QBT_RFL" --out "$out/codecs"
python3 "$suite" qbt-inproc --bin-dir "$out/codecs" --scales 1,50,500,5000 \
  --mirror-blocks 2 --out "$out/inproc.json"
```

The Qt reference mirrors the original handlers. The port links the production
objects. Both run on identical synthetic snapshots. The runner compares payloads
and patch digests before timing. A prepared snapshot excludes construction.
In-process updates exclude disk persistence. Separate binaries count heap
events, cumulative requests and peak live usable bytes. These differ from RSS.

### Isolated live server

Use Python with `requests`, Linux `ip`, `/proc`, and permission to create
a network namespace. The runner refuses to launch without a loopback-only
namespace. It creates a new temporary profile for each process, disables
discovery and GeoIP, and uses stopped private torrents. Do not use Python
optimization flags. Set `ORIG_BUILD` to the baseline Ninja directory.

```bash
export QBT_QT_LIB="$QT/lib"
before="$ORIG_BUILD/qbittorrent-nox"
after="$QBT_BUILD/qbittorrent-nox"
python3 "$suite" qbt-resync "$before" "$after" --out "$out/resync.json"
python3 "$suite" qbt-http --binary orig="$before" --binary port="$after" \
  --scales 1,50,500,5000 --mirror-blocks 2 --out "$out/http.json"
```

Use `--quick` and one mirrored block for a smoke run. The state test checks
unacknowledged retries, mutations, removals and stale-ID resync. The HTTP
timer includes transport, with JSON checks after each timed request.

### WebUI build and link

Use trusted Linux Clang Release builds with `compile_commands.json` and the
CMake Ninja layout from the reference. Run on a quiet host. This replays
the WebUI translation units in a temporary directory, preserves archive order,
reuses non-WebUI inputs and verifies the relinked and stripped binary hashes.
It measures only the WebUI target and server link.

```bash
python3 "$suite" qbt-webui --build orig="$ORIG_BUILD" --build port="$QBT_BUILD" \
  --rounds 4 --jobs 3 --out "$out/webui.json"
```

### Source notes

The original Qt reference adapts qBittorrent's app, sync and torrent
serialization code. See [bench_orig.cpp](qbt/bench_orig.cpp) and
[GPL version 2](qbt/COPYING.GPLv2). The OBS adapter patch applies to the
fork's test mocks in a new directory. No installed application is modified.
