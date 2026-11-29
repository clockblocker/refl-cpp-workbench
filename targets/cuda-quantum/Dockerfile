# Tier 3: NVIDIA CUDA-Q targeted A/B container (optional)
#
# Note: `cudaq/lib/Target` supports standalone builds directly on Linux/macOS
# with only CMake >= 3.30, a C++20 compiler, `lit`, and `FileCheck` (no LLVM/MLIR/CUDA).
# This Dockerfile is only needed if you want a self-contained container image.
#
# Usage:
#   docker build -t refl-wb-cudaq targets/cuda-quantum
#   docker run --rm -v "$PWD:/workspace" -v "$HOME/.cache/refl-cpp-workbench:/work" -w /workspace refl-wb-cudaq \
#     python3 wb.py --work-dir /work ab --target cuda-quantum --baseline main --candidate <rev-or-path>

FROM ghcr.io/nvidia/cuda-quantum-devcontainer:cu12.6-gcc12-main

RUN apt-get update && apt-get install -y --no-install-recommends \
      ccache ninja-build python3 \
    && rm -rf /var/lib/apt/lists/*

ENV CCACHE_DIR=/work/caches/ccache-cudaq
