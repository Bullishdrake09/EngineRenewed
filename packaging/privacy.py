"""Refuse to package files that contain the builder's username, home folder or private terms.

Private terms are read from work/private-terms.txt (one per line, never committed). The current
username and home folder are always checked. Matching ignores case.
"""
from __future__ import annotations

import getpass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def terms() -> list[bytes]:
    words = {getpass.getuser(), str(Path.home()), str(Path.home()).replace('\\', '/')}
    extra = ROOT / 'work' / 'private-terms.txt'
    if extra.is_file():
        words.update(line.strip() for line in extra.read_text(encoding='utf-8-sig').splitlines())
    # Short or generic words would match unrelated binaries.
    return sorted({w.lower().encode('utf-8') for w in words if len(w.strip()) >= 5 and w.lower() not in {'root', 'admin', 'build', 'user', '/root', '/home'}})


def check(files) -> None:
    """files: iterable of (name shown in the error, source path)."""
    needles = terms()
    found = []
    for name, path in files:
        data = Path(path).read_bytes().lower()
        # Also catch UTF-16 strings, as Windows binaries store many paths that way.
        wide = data.replace(b'\x00', b'')
        hits = [n.decode() for n in needles if n in data or n in wide]
        if hits:
            found.append(f'{name}: {", ".join(hits)}')
    if found:
        raise SystemExit('Private data found in the package. Nothing was written.\n' + '\n'.join(found[:40]))
    print(f'Privacy check passed: {len(needles)} private terms, no matches.', flush=True)


def scrub_build_path(file: Path, source: Path) -> int:
    """Replace a compiler's record of the source folder (e.g. __FILE__ paths) with a neutral path
    of the same length, so the binary's layout is unchanged. Returns the number of replacements."""
    data = Path(file).read_bytes()
    count = 0
    for sep in ('\\', '/'):
        old = str(Path(source)).replace('\\', sep).encode()
        head, tail = f'C:{sep}build'.encode(), f'{sep}{Path(source).name}'.encode()
        pad = len(old) - len(head) - len(tail)
        if pad < 0 or pad % 2:
            raise SystemExit(f'Cannot neutralize the build path {old!r} in {file}')
        new = head + (sep + '.').encode() * (pad // 2) + tail
        count += data.count(old)
        data = data.replace(old, new)
    Path(file).write_bytes(data)
    return count
