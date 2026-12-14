# EngineRenewed

EngineRenewed is a local inference server for the **Opal-35B-A3B-GQ** model (`Opal-35B-A3B-GQ.kryonix`).
It has no chat window. It loads the model, serves an OpenAI-compatible HTTP API on your computer,
and lets you choose the device that runs inference.

Model weights are not part of this repository. The app reads the `.kryonix` file read-only and checks
its SHA-256 before first use.

## Devices

| Route | Hardware | Engine |
|---|---|---|
| Blackwell | NVIDIA GPUs with compute capability 12.0 | Basalt (CUDA), unchanged configuration, 262,144-token context |
| OpenCL | Other GPUs with OpenCL 1.2 or newer (NVIDIA, AMD, Intel) | `cpu/` engine, GPU-accelerated |
| CPU | Any x86-64 CPU (AVX2 build plus a baseline build) | `cpu/` engine |

**Automatic** picks the first route that fits. Every route computes with the original weights.

## Using the server

The control panel starts and stops the server, shows its address and logs, and has quick settings
for context length (default 262,144), output length, temperature, top P, top K and thinking. The
settings window exposes every option. The same options exist on the command line:

```
EngineRenewed-CLI.exe --help                         (Windows)
engine-renewed --serve --model /path/to/Opal-35B-A3B-GQ.kryonix    (Linux)
```

```
curl http://127.0.0.1:8081/v1/chat/completions -H "Content-Type: application/json" \
  -d '{"model":"opal","messages":[{"role":"user","content":"Hello"}],"max_tokens":64}'
```

Default address: `http://127.0.0.1:8081/v1`. Endpoints: `/v1/models`, `/v1/chat/completions`, `/v1/completions`, `/v1/responses`, `/v1/messages` (streaming supported), `/health`, `/metrics`.

## Layout

| Folder | Contents |
|---|---|
| `app` | PySide6 control panel, command-line options, HTTP API, model verification, device selection, tokenizer and prompt template |
| `cpu` | C++ CPU/OpenCL engine that reads the model file directly |
| `packaging` | Windows installer (PyInstaller + NSIS) and Linux archive plus `install.sh` |
| `tests` | Offline, API, GUI and packaged-app tests |
| `runtime` | Prebuilt Basalt runtime for the Blackwell route (not in git, see `runtime/README.md`) |

## Building

Windows (Visual Studio Build Tools, Python 3.12+, NSIS):

```
packaging\build-cpu.cmd
pwsh packaging\windows\gui.ps1
python -B packaging\windows\build.py
```

Linux (GCC with OpenMP):

```
bash packaging/linux/build-cpu.sh
python3 -B packaging/linux/package.py
```

Both packagers refuse to write a package that contains the builder's username or home folder, or any
term listed in `work/private-terms.txt` (one per line; `work/` is never committed).

## Tests

Place the model at `release/Opal-35B-A3B-GQ.kryonix`, then:

```
python -B tests/offline.py
python -B tests/api.py cpu        # also: cl:0, mock
python -B tests/gui.py cpu
```

## Licenses

- Opal-35B-A3B-GQ is derived from Qwen model weights released under the Apache License 2.0
  (`LICENSE-Opal.txt`). `app/opal_encoding.py` is derived from the Qwen team's prompt encoder under the
  same license.
- Basalt: MIT (`LICENSE-Basalt`); its third-party notices are in `LICENSE-ThirdParty`.
- Manrope font: SIL Open Font License 1.1 (`app/fonts/OFL.txt`).
- The installer bundles Python, PySide6/Qt (LGPL-3.0) and regex; their notices are in `packaging/windows/licenses`.
