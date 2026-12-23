# Chinese forum and Base64 replays

These opt-in workloads use the JSON benchmark runner and public reflect-cpp APIs.
They leave the historical suite and its scores unchanged. Use Linux with a C++20
compiler (Clang by default), CMake, Ninja, Python 3.10+ and taskset. Supply paths
to two reflect-cpp checkouts and run on an idle host from the workbench root.

## V2EX forum

```bash
python3 benchmarks/json-forum/fetch.py
python3 benchmarks/json-maxxing/run_bench.py --suite forum \
  --variants base=/path/to/baseline next=/path/to/candidate \
  --rounds 20 --out .work/forum.json
```

[fetch.py](fetch.py) fetches public topics [1266813](https://www.v2ex.com/t/1266813),
[1266877](https://www.v2ex.com/t/1266877), [1266945](https://www.v2ex.com/t/1266945)
and their replies in API order. These active V2EX discussions are a convenience
sample. Only the explicit fetch step uses the V2EX network API. It reuses the
ignored local snapshot at `.work/caches/json-forum/messages.json`. Keep that
file private. Message bodies may contain personal information. To reuse an
existing capture, skip the fetch and pass `--forum-snapshot /path/to/messages.json`.
Live discussions change, so compare results only for the same snapshot SHA-256.

[replay.cpp](replay.cpp) times `rfl::json::write` on decoded UTF-8 bodies, individual
messages and whole discussion arrays. Each message contains only `topic_id`,
`created` and `content`. A separate synthetic control repeats `中文测试😀` 256 times.
The driver checks every output byte against Python compact JSON with literal UTF-8
before timing. Fetching, input parsing and verification are outside the timed loop.

## Base64

```bash
python3 benchmarks/json-maxxing/run_bench.py --suite base64 \
  --variants base=/path/to/baseline next=/path/to/candidate \
  --rounds 20 --out .work/base64.json
```

[base64_replay.cpp](../json-maxxing/base64_replay.cpp) measures JSON writes and
reads of `rfl::Bytestring` separately. The input cycles through byte values 0–255
at lengths 1, 2, 3, 32, 3072 and 1048576. The first three cover all padding
lengths. Python's standard Base64 encoder supplies the quoted JSON strings.
Each binary checks the encoded text and decoded bytes before timing. These cases
measure valid, padded standard Base64 with fresh outputs. No forum data is needed.

## Reading the results

Each sample runs in a separate process pinned to CPU 0 by default. Change it with
`--core N` or use `--core -1` to disable pinning. Requested rounds round up to
complete blocks of cyclic rotations in both directions. Each receipt records
execution order, aggregate input metadata, counts and raw elapsed nanoseconds.
The reported median in ns/item uses total loop time divided by passes and items
per pass for each round. It describes throughput across a fixed corpus. Use a
fresh output path for each run. The runner refuses to overwrite a receipt.
