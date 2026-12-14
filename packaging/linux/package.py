"""Build the per-user Linux archive and its checksum-pinned bootstrapper."""
from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path
import tarfile

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
NAME = "EngineRenewed-linux-x86_64.tar.gz"
NATIVE = {"runtime/linux/uv", "runtime/linux/bin/basalt", "cpu/bin/renewed", "cpu/bin/renewed-fast"}
EXECUTABLE = NATIVE | {"runtime/linux/launch.sh", "start.sh", "uninstall.sh"}


def checksum(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def sources():
    files = {"app/main.py": PROJECT / "app/main.py", "app/icon.png": PROJECT / "app/icon.png"}
    for pattern in ("LICENSE*", "app/*.py", "app/basalt_config.schema.json", "app/check.svg", "app/fonts/*", "runtime/linux/**/*"):
        for path in PROJECT.glob(pattern):
            relative = path.relative_to(PROJECT)
            if not path.is_file() or {"__pycache__", ".venv", ".cache"} & set(relative.parts) or path.suffix == ".pyc":
                continue
            if relative.as_posix().startswith(("runtime/linux/serve/web/", "runtime/linux/docs/")) or relative.as_posix() == "runtime/linux/bin/basalt-bench":
                continue
            files[relative.as_posix()] = path
    # The private Basalt listener reads this file for its root endpoint.
    files["runtime/linux/serve/web/index.html"] = HERE / "backend.html"
    for name in NATIVE:
        files[name] = PROJECT / name
    for name in ("start.sh", "uninstall.sh"):
        files[name] = HERE / name
    return files


def verify_cpu_build() -> None:
    manifest = PROJECT / "work/linuxcpu/build.sha256"
    if not manifest.exists():
        raise SystemExit("First run bash packaging/linux/build-cpu.sh on Linux x86-64.")
    for line in manifest.read_text(encoding="ascii").splitlines():
        expected, relative = line.split("  ", 1)
        if checksum(PROJECT / relative) != expected:
            raise SystemExit(f"{relative} has changed. Run bash packaging/linux/build-cpu.sh again.")


def package(files: dict[str, Path], output: Path) -> None:
    required = EXECUTABLE | {
        "app/main.py", "app/icon.png", "app/engine.py", "app/service.py",
        "app/options.py", "app/dashboard.py", "app/basalt_config.schema.json",
        "app/opal_encoding.py", "app/tokenizer.py", "app/check.svg", "app/fonts/Manrope.ttf", "app/fonts/OFL.txt", "runtime/linux/requirements.txt",
        "runtime/linux/requirements-cuda.txt", "runtime/linux/uv.lock", "runtime/linux/serve/server.py",
        "runtime/linux/serve/web/index.html",
    }
    missing = required - set(files)
    if missing:
        raise SystemExit(f"Missing files: {sorted(missing)}")
    for name, path in files.items():
        if not path.is_file() or path.is_symlink() or path.stat().st_size == 0 and not name.endswith("__init__.py"):
            raise SystemExit(f"Invalid file: {name}")
        if path.suffix.lower() in {".exe", ".dll", ".kryonix", ".basalt", ".part"}:
            raise SystemExit(f"Unexpected file in Linux archive: {name}")
        if name in NATIVE:
            with path.open("rb") as stream:
                header = stream.read(20)
            if header[:6] != b"\x7fELF\x02\x01" or header[18:20] != b"\x3e\x00":
                raise SystemExit(f"{name} is not a Linux x86-64 executable.")
        elif name.startswith("app/") and name.endswith(".py"):
            compile(path.read_bytes(), name, "exec")
        elif name == "app/basalt_config.schema.json":
            json.loads(path.read_bytes())
    import sys
    sys.path.insert(0, str(HERE.parent))
    import privacy
    privacy.check(files.items())
    output.mkdir(exist_ok=True, parents=True)
    target = output / NAME
    temporary = output / (NAME + ".tmp")
    with temporary.open("wb") as stream, gzip.GzipFile(
        filename="", mode="wb", fileobj=stream, compresslevel=5, mtime=0
    ) as compressed, tarfile.open(fileobj=compressed, mode="w|") as archive:
        for name, path in sorted(files.items()):
            info = tarfile.TarInfo(name)
            info.mode = 0o755 if name in EXECUTABLE else 0o644
            info.size = path.stat().st_size
            with path.open("rb") as data:
                archive.addfile(info, data)
    digest = checksum(temporary)
    script = (HERE / "install.sh.in").read_text(encoding="utf-8").replace("@SHA256@", digest)
    installer = output / "install.sh"
    pending = output / "install.sh.tmp"
    pending.write_bytes(script.encode("utf-8"))
    pending.chmod(0o755)
    temporary.replace(target)
    pending.replace(installer)
    print(f"{target.name}  {target.stat().st_size:,} bytes  SHA-256 {digest}")
    print(f"{installer.name}  SHA-256 {checksum(installer)}")


if __name__ == "__main__":
    verify_cpu_build()
    package(sources(), PROJECT / "release")
