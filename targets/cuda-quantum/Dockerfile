# Tier 3: NVIDIA CUDA-Q targeted A/B container
#
# Strategy: build LLVM/MLIR + CUDAQ once in the base layer so A/B runs only
# recompile the CUDAQ target catalog (`cudaq/lib/Target`) against reflect-cpp A vs B.
#
# Usage:
#   docker build -t refl-wb-cudaq targets/cuda-quantum
#   docker run --rm -v "$PWD:/workspace" -w /workspace refl-wb-cudaq \
#     python3 wb.py ab --target cuda-quantum --baseline main --candidate <rev-or-path>

FROM ghcr.io/nvidia/cudaq-dev:latest

RUN apt-get update && apt-get install -y --no-install-recommends \
      ccache ninja-build python3 \
    && rm -rf /var/lib/apt/lists/*

ENV CCACHE_DIR=/workspace/.work/caches/ccache-cudaq
