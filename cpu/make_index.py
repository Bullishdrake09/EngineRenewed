"""Regenerate the CPU tensor directory for the original unmodified GQ artifact.

Input is always opened read-only. Uses only Python's standard library. The C++
loader compares the exact Basalt directory (including all section checksums)
and file length against the compiled-in copy before using any offset.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct

HEADER = struct.Struct("<8sIIQ40x")
ENTRY = struct.Struct("<64sQQ32s16x")


def generate(path):
    with path.open("rb") as f:
        header = f.read(HEADER.size)
        magic, version, count, size = HEADER.unpack(header)
        if (magic, version, count, size) != (b"BASALTMF", 2, 16, 62656026269) or size != path.stat().st_size:
            raise ValueError("Expected Opal-35B-A3B-GQ.kryonix v2")
        entries = f.read(ENTRY.size * count)
        sections = {}
        for raw, base, n, digest in ENTRY.iter_unpack(entries):
            name = raw.rstrip(b"\0").decode()
            if base < 65536 or base + n > size or name in sections:
                raise ValueError("Invalid section " + name)
            sections[name] = (base, n, digest)

        def read(name):
            base, n, digest = sections[name]
            if n > 16 << 20:
                raise ValueError("Invalid metadata length")
            f.seek(base)
            data = f.read(n)
            if hashlib.sha256(data).digest() != digest:
                raise ValueError("Checksum failure in " + name)
            return data

        meta = json.loads(read("meta"))
        # Names stored inside the unmodified model file.
        if meta["name"] != "Qwen4-35B-A3B-GQ" or meta["gguf_kv"]["general.architecture"] != "qwen4exp":
            raise ValueError("Unexpected model")
        lines = [
            "// Generated with make_index.py. Tensor shapes are (input width, output rows).",
            f"inline constexpr uint64_t model_bytes = {size}ULL;",
            "inline constexpr uint8_t directory[] = {",
        ]
        for chunk in range(0, len(header + entries), 24):
            lines.append("    " + ", ".join(map(str, (header + entries)[chunk:chunk + 24])) + ",")
        lines += ["};", "inline constexpr Tensor tensors[] = {"]

        def add(name, kind, section, offset, nbytes, cols, rows=1, stride=0):
            unit, n = {"F32": (1, 4), "F16": (1, 2), "BF16": (1, 2), "Q8_0": (32, 34), "Q4_G64": (128, 68)}[kind]
            base, capacity, _ = sections[section]
            if (not name.isascii() or not name.replace(".", "").replace("_", "").isalnum()
                    or cols % unit or cols // unit * n * rows != nbytes or offset < 0
                    or offset + nbytes + stride * 255 > capacity or min(cols, rows) <= 0):
                raise ValueError(name)
            lines.append(f'    {{"{name}", Kind::{kind}, {cols}, {rows}, {base + offset}ULL, {stride}}},')

        for name, spec in sorted(meta["tensors"].items()):
            add(name, spec["type"], spec.get("section", "gguf"), spec["offset"], spec["bytes"], *spec["shape"])
        experts = read("experts.layout").decode().splitlines()[1:]
        if len(experts) != 40:
            raise ValueError("Expert count")
        for i, line in enumerate(experts):
            layer, gu, down, offset, stride = map(int, line.split())
            if (layer, gu, down, offset, stride) != (i, 47, 47, i * 256 * 1671168, 1671168):
                raise ValueError("Expert layout")
            for part, c, r in [("gate", 2048, 512), ("up", 2048, 512), ("down", 512, 2048)]:
                add(f"blk.{layer}.ffn_{part}_exps.weight", "Q4_G64", "experts", offset, stride // 3, c, r, stride)
                offset += stride // 3
        lines.append("};")
        return "\n".join(lines) + "\n"


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("model", type=Path)
    args = cli.parse_args()
    Path(__file__).with_name("weights_index.inc").write_text(generate(args.model), encoding="ascii")
