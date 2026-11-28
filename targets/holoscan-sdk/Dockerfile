# Tier 3: NVIDIA Holoscan SDK targeted A/B container
#
# Strategy: reuse the official Holoscan build environment and inject reflect-cpp
# via -DCPM_reflectcpp_SOURCE=<path> with ccache enabled so A/B runs only
# recompile targets touching reflect-cpp.
#
# Usage:
#   docker build -t refl-wb-holoscan targets/holoscan-sdk
#   docker run --rm -v "$PWD:/workspace" -w /workspace refl-wb-holoscan \
#     python3 wb.py ab --target holoscan-sdk --baseline main --candidate <rev-or-path>

FROM nvcr.io/nvidia/clara-holoscan/holoscan:v3.0.0-dgpu

RUN apt-get update && apt-get install -y --no-install-recommends \
      ccache ninja-build python3 \
    && rm -rf /var/lib/apt/lists/*

ENV CCACHE_DIR=/workspace/.work/caches/ccache-holoscan
