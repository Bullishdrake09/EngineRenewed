"""Build the English Windows installer for the current user. Run with Python 3.10+ and NSIS 3."""
from __future__ import annotations

import argparse
import dis
import hashlib
import marshal
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import CodeType

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
WORK = ROOT / 'work' / 'wincuda'
GUI = ROOT / 'work' / 'gui' / 'EngineRenewed'
RUNTIME = ROOT / 'runtime' / 'windows'
WEB = Path('runtime/windows/serve/web')
LANDING = HERE.parent / 'linux' / 'backend.html'
# Not shipped: Basalt's project docs (only its web chat reads them) and its benchmark tool.
OMIT = (Path('runtime/windows/docs'), Path('runtime/windows/bin/basalt-bench.exe'))
ICON = ROOT / 'app' / 'icon.ico'
MODEL = 'Opal-35B-A3B-GQ.kryonix'
TARGET = ROOT / 'release' / 'EngineRenewed-Setup.exe'


def nsis() -> Path:
    choices = [os.getenv('MAKENSIS'), shutil.which('makensis.exe')]
    choices.extend(Path(os.environ[v]) / 'NSIS' / 'makensis.exe'
                   for v in ('ProgramFiles(x86)', 'ProgramFiles') if v in os.environ)
    cache = Path(os.environ['LOCALAPPDATA']) / 'electron-builder' / 'Cache'
    choices.extend(sorted(cache.glob('nsis-*/**/makensis.exe'), reverse=True))
    for value in choices:
        if value and Path(value).is_file():
            return Path(value).resolve()
    raise SystemExit('Install NSIS 3 or set MAKENSIS to the path to makensis.exe.')


def check_gui():
    """Reject the previous GUI and stale engine binaries before packaging."""
    from PyInstaller.archive.readers import CArchiveReader
    archive = CArchiveReader(str(GUI / 'EngineRenewed.exe'))
    cli = CArchiveReader(str(GUI / 'EngineRenewed-CLI.exe'))
    if cli.extract('main') != archive.extract('main') or cli.extract('PYZ.pyz') != archive.extract('PYZ.pyz'):
        raise SystemExit('The console launcher and GUI do not have matching application code.')
    modules = archive.open_embedded_archive('PYZ.pyz').toc
    def dependencies(code):
        names = {op.argval for op in dis.get_instructions(code) if op.opname == 'IMPORT_NAME'}
        for part in code.co_consts:
            if isinstance(part, CodeType):
                names.update(dependencies(part))
        return names
    imports = dependencies(marshal.loads(archive.extract('main')))
    missing = {'service', 'options', 'dashboard'} - imports
    expected = {'engine', 'service', 'options', 'dashboard', 'http.server', 'regex', 'tokenizer', 'opal_encoding'}
    missing |= expected - modules.keys()
    if missing:
        raise SystemExit(f'Build the server GUI first. Missing imports: {sorted(missing)}')
    assets = GUI / '_internal'
    for name in ('icon.png', 'basalt_config.schema.json', 'check.svg', 'fonts/Manrope.ttf', 'fonts/OFL.txt'):
        if digest(assets / name) != digest(ROOT / 'app' / name):
            raise SystemExit(f'GUI asset is stale: {name}')
    for name in ('renewed.exe', 'renewed-fast.exe', 'vcomp140.dll'):
        if digest(assets / 'cpu' / name) != digest(ROOT / 'cpu/bin' / name):
            raise SystemExit(f'CPU binary is stale: {name}')
    if not any((assets / 'regex').glob('_regex*.pyd')):
        raise SystemExit('Missing native regex extension')
    print('Verified GUI imports, settings schema, icon, regex and CPU binaries.', flush=True)


def payload(fixture: bool) -> dict[Path, Path]:
    if fixture:
        return {Path('EngineRenewed.exe'): RUNTIME / 'bin' / 'basalt-device.exe',
                Path('runtime/windows/.venv/Scripts/python.exe'): RUNTIME / '.venv/Scripts/python.exe'}
    check_gui()
    result = {WEB / 'index.html': LANDING}
    for folder, target in [(GUI, Path('.')), (RUNTIME, Path('runtime/windows'))]:
        for src in sorted(folder.rglob('*')):
            dst = target / src.relative_to(folder)
            if not src.is_file() or '__pycache__' in dst.parts:
                continue
            if dst.is_relative_to(WEB) or any(dst == o or dst.is_relative_to(o) for o in OMIT):
                continue
            if 'userdata' in dst.parts or src.suffix.lower() == '.kryonix' or src.is_symlink() or dst in result:
                raise ValueError(f'Unexpected file or duplicate: {src}')
            result[dst] = src
    for name in ('EngineRenewed.exe', 'runtime/windows/bin/basalt.exe',
                 'runtime/windows/.venv/Scripts/python.exe', 'runtime/windows/bin/cublasLt64_13.dll'):
        if Path(name) not in result:
            raise SystemExit(f'Build the GUI and runtime first. Missing {name}')
    if not any('_internal' in d.parts for d in result):
        raise SystemExit('PyInstaller onedir payload incomplete')
    sys.path.insert(0, str(HERE.parent))
    import privacy
    privacy.check((str(dst), src) for dst, src in result.items())
    return result


def quote(path: Path) -> str:
    return str(path).replace('$', '$$')


def manifests(directory: Path, files: dict[Path, Path]):
    install, uninstall, parents = [], [], set()
    folder = None
    size = 0
    for dst, src in sorted(files.items(), key=lambda e: (e[0].parent, e[0].name)):
        if folder != dst.parent:
            folder = dst.parent
            if folder == Path('.'):
                install.append('SetOutPath "$INSTDIR"')
            else:
                install.append(f'SetOutPath "$INSTDIR\\{quote(folder)}"')
        install.append(f'File "/oname={quote(dst.name)}" "{quote(src)}"')
        size += src.stat().st_size
        if dst != Path('EngineRenewed.exe'):
            uninstall.append(f'Delete "$INSTDIR\\{quote(dst)}"')
        parents.update(p for p in dst.parents if p != Path('.'))
    for folder in sorted(parents, key=lambda p: (len(p.parts), p), reverse=True):
        uninstall.append(f'RMDir "$INSTDIR\\{quote(folder)}"')
    # When updating 1.0, retire only known files from the original browser interface.
    upgrade = []
    for src in sorted((ROOT / WEB).rglob('*')):
        if src.is_file() and src.name != 'index.html' and (
            src.suffix in {'.js', '.css', '.svg', '.png', '.webp', '.woff2'} or src.name == 'OFL.txt'
        ):
            upgrade.append(f'Delete "$INSTDIR\\{quote(src.relative_to(ROOT))}"')
    upgrade.append(f'RMDir "$INSTDIR\\{quote(WEB / "fonts")}"')
    # Earlier versions shipped these; remove them on upgrade.
    upgrade.append(f'RMDir /r "$INSTDIR\\{quote(OMIT[0])}"')
    upgrade.append(f'Delete "$INSTDIR\\{quote(OMIT[1])}"')
    for fname, lines in [('install.nsh', install), ('uninstall.nsh', uninstall), ('upgrade.nsh', upgrade)]:
        (directory / fname).write_text('\n'.join(lines) + '\n', encoding='utf-8-sig')
    return (size + 1023) // 1024


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(4 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def verify(exe: Path, expected: dict[Path, Path], env: dict[str, str]):
    # The test build redirects the app and shortcuts to the test folder and skips registry changes.
    root = exe.parent.parent
    install = root / 'Installed'
    assert root.is_relative_to(WORK)
    sidecar = exe.parent / MODEL
    sidecar.write_bytes(b'installer fixture')
    def run(*args):
        subprocess.run(args, cwd=root, env=env, check=True, timeout=300,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    from check_install import check_upgrade, check_backend
    run(exe, '/S')
    assert (install / 'model.txt').read_text('utf-8') == str(sidecar)
    for folder in ('Start', 'Shortcuts'):
        assert (root / folder / 'EngineRenewed.lnk').is_file()
    full = WEB / 'index.html' in expected
    kept = check_upgrade(exe, install, env, full)
    for path, source in expected.items():
        assert digest(install / path) == digest(source), path
    if full:
        check_backend(install, env, LANDING)
    private = install / 'other.kryonix'
    private.write_bytes(b'unrelated file')
    remover = root / 'Remove.exe'
    shutil.copyfile(install / 'Uninstall.exe', remover)
    subprocess.run(f'"{remover}" /S _?={install}', cwd=root, env=env, check=True, timeout=300,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    assert sidecar.read_bytes() == b'installer fixture'
    assert private.read_bytes() == b'unrelated file'
    assert not list(root.rglob('*.lnk')), list(root.rglob('*'))[:20]
    assert all(path.read_bytes() == data for path, data in kept.items())
    left = {p for p in install.rglob('*') if p.is_file()}
    assert left == {private, *kept}, sorted(str(p.relative_to(install)) for p in left ^ {private, *kept})[:30]
    print('Installation, UTF-8 model path, shortcuts and safe uninstall passed.', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    test = parser.add_mutually_exclusive_group()
    test.add_argument('--check-gui', action='store_true', help='Verify the packaged GUI without compiling an installer.')
    test.add_argument('--smoke', action='store_true', help='Test in work using tiny stand-in files.')
    test.add_argument('--verify', action='store_true', help='Test the full payload with all writes redirected to work.')
    args = parser.parse_args()
    if args.check_gui:
        check_gui()
        return
    testing = args.verify or args.smoke
    WORK.mkdir(exist_ok=True, parents=True)
    env = dict(os.environ, TEMP=str(WORK), TMP=str(WORK))
    files = payload(args.smoke)
    builder = nsis()
    with tempfile.TemporaryDirectory(prefix='nsis ', dir=WORK) as tmp:
        stage = Path(tmp)
        size = manifests(stage, files)
        exe = stage / TARGET.name
        cmd = [builder, '/V2', '/INPUTCHARSET', 'UTF8', f'/DTARGET={exe}',
               f'/DGENERATED={stage}', f'/DSIZE_KIB={size}']
        if testing:
            cmd.append(f'/DTEST_ROOT={stage}')
        if ICON.is_file():
            cmd.append(f'/DICO={ICON}')
        cmd.append(HERE / 'setup.nsi')
        print(f'Packing {len(files)} files ({size / 1024:.1f} MiB) with {builder}', flush=True)
        subprocess.run(cmd, check=True, cwd=stage, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
        if testing:
            # Check that the model path preserves Unicode characters regardless of the compiler code page.
            output = stage / 'Modèle Ω'
            output.mkdir()
            moved = output / exe.name
            exe.rename(moved)
            # The test installer uses a fixed destination and looks for the model next to the installer.
            verify(moved, files, env)
        else:
            TARGET.parent.mkdir(exist_ok=True)
            os.replace(exe, TARGET)
            print(TARGET, TARGET.stat().st_size, digest(TARGET), flush=True)


if __name__ == '__main__':
    main()


