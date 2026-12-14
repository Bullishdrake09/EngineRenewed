# Basalt runtime (not in git)

The Blackwell route runs the prebuilt Basalt server (MIT, see `LICENSE-Basalt` and `LICENSE-ThirdParty`)
as a private worker on 127.0.0.1. Its binaries, NVIDIA CUDA libraries and Python environment are about
1 GB, so they are not stored in this repository.

- `runtime/windows`: run `python packaging/windows/stage_backend.py <path to a basalt-gq build>`.
- `runtime/linux`: place a Linux build of the same Basalt release here.

Without a runtime the app still works: it offers OpenCL and CPU only.
