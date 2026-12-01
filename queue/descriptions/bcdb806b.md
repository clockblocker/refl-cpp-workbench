**Problem:** `reflect-cpp` vendors three third-party libraries under `include/rfl/thirdparty/` and `src/yyjson.c` without a root license manifest, forcing enterprise users to scrape headers and `CMakeLists.txt` manually for `NOTICE` files.

| Component | Version | SPDX License | Included when |
| :--- | :--- | :--- | :--- |
| **yyjson** | `0.12.0` | `MIT` | Bundled deps ON + JSON/Avro/CBOR/UBJSON enabled |
| **CTRE** | `3.10.0` | `Apache-2.0 WITH LLVM-exception` | Header-only; always included by `<rfl.hpp>` & format headers |
| **enchantum** | PR `#441` | `MIT` | Header-only; C++20 enum reflection (skipped in C++26) |

- Adds root `THIRD_PARTY_NOTICES.md` (linked from `README.md`) with composite SPDX (`MIT AND Apache-2.0 WITH LLVM-exception`), verbatim license texts, and exact CMake/install conditions.

**OSS consumers**

| Consumer | Location | Pain point solved |
| :--- | :--- | :--- |
| `NVIDIA/cuda-quantum` | [`LICENSES/README.md#L15-L18`](https://github.com/NVIDIA/cuda-quantum/blob/90e4aa08bc016395e03f45ca1e22a437bc8bcadc/LICENSES/README.md#L15-L18) | Manually tracks attribution for `reflect-cpp` and its vendored deps in `NOTICE`. |
| `nvidia-holoscan/holoscan-sdk` | [`NOTICE.txt#L323-L326`](https://github.com/nvidia-holoscan/holoscan-sdk/blob/358c772f2d2e88d117651a961d6f6bf9b650cf8d/NOTICE.txt#L323-L326) | Hand-curates `reflect-cpp` third-party license notices for enterprise redistribution. |
