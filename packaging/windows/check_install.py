"""Isolated Windows setup tests. Never run the public installer or touch a user's shortcuts."""
from __future__ import annotations

import ctypes
import http.client
import json
from pathlib import Path
import shutil
import socket
import subprocess as sp
import time

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / 'work' / 'wincuda'
WEB = Path('runtime/windows/serve/web')


def check_upgrade(exe: Path, install: Path, env: dict[str, str], full: bool):
    assert install.resolve().is_relative_to(WORK.resolve()) and install.name == 'Installed'
    root = install.parent
    app = install / 'EngineRenewed.exe'
    link = install / 'model.txt'
    data = install / 'userdata'
    data.mkdir()
    model = data / 'Opal-35B-A3B-GQ.kryonix'
    kept = {model: b'user model fixture', data / 'model.txt': str(model).encode('utf-8'),
            data / 'preferences.json': b'{"language":"en"}'}
    for path, contents in kept.items():
        path.write_bytes(contents)
    link.write_text(str(model), encoding='utf-8')
    prior = WORK / 'upgrade-from-1.0'
    if full and (prior / 'EngineRenewed.exe').is_file():
        # Restore the previous executable and libraries in the sandbox before upgrading.
        shutil.copytree(prior, install, dirs_exist_ok=True)
    else:
        app.write_bytes(b'old executable')
    shutil.copytree(ROOT / WEB, install / WEB, dirs_exist_ok=True)
    assert (install / WEB / 'chat.js').is_file()

    # Simulate the old executable still being in use. Setup must abort before writing.
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p,
                                   ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p]
    kernel.CreateFileW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    old = app.read_bytes()
    handle = kernel.CreateFileW(str(app), 0x80000000, 0, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    def upgrade():
        return sp.run([exe, '/S'], env=env, cwd=root, timeout=300, creationflags=sp.CREATE_NO_WINDOW)
    try:
        assert upgrade().returncode != 0
    finally:
        kernel.CloseHandle(handle)
    assert app.read_bytes() == old
    upgrade().check_returncode()
    assert app.read_bytes() != old
    assert link.read_text('utf-8') == str(model)
    assert all(path.read_bytes() == contents for path, contents in kept.items())
    assert not (install / WEB / 'chat.js').exists()
    if full:
        assert list((install / WEB).rglob('*')) == [install / WEB / 'index.html']
    print('Upgrade, busy-app guard, model and settings retention passed.', flush=True)
    return kept


def check_backend(install: Path, env: dict[str, str], landing: Path):
    """Check the installed Basalt runtime with its mock engine on a private ephemeral port."""
    root = install.parent
    assert root.resolve().is_relative_to(WORK.resolve())
    runtime = install / 'runtime/windows'
    exe = runtime / 'bin/basalt.exe'
    env = dict(env, USERPROFILE=str(root), HOME=str(root), TMP=str(root), TEMP=str(root),
               PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1', CUDA_CACHE_PATH=str(root / 'cuda-cache'),
               PATH=f"{exe.parent};{env['SYSTEMROOT']}\\System32;{env['SYSTEMROOT']}")
    public = sp.run([install / 'EngineRenewed-CLI.exe', '--help'], cwd=root, env=env, timeout=60, check=True,
                    stdout=sp.PIPE, stderr=sp.STDOUT, creationflags=sp.CREATE_NO_WINDOW)
    for flag in (b'--serve', b'--port', b'--list-devices', b'--threads', b'--config', b'--kv'):
        assert flag in public.stdout, (flag, public.stdout[:400])
    cli = sp.run([exe, 'serve', '--help'], cwd=runtime, env=env, timeout=60, check=True,
                 stdout=sp.PIPE, stderr=sp.STDOUT, creationflags=sp.CREATE_NO_WINDOW)
    assert b'--config' in cli.stdout and b'--port' in cli.stdout
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    def get(path: str):
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
        try:
            conn.request('GET', path)
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    with (root / 'private-server.log').open('wb') as log:
        proc = sp.Popen([exe, 'serve', '--mock-engine', '--host', '127.0.0.1', '--port', str(port)],
                        cwd=runtime, env=env, stdout=log, stderr=sp.STDOUT, creationflags=sp.CREATE_NO_WINDOW)
        try:
            deadline = time.monotonic() + 60
            while proc.poll() is None and time.monotonic() < deadline:
                try:
                    code, body = get('/health')
                    if code == 200 and json.loads(body).get('loaded'):
                        break
                except OSError:
                    pass
                time.sleep(.1)
            else:
                raise RuntimeError((root / 'private-server.log').read_text('utf-8', errors='replace'))
            assert get('/') == (200, landing.read_bytes())
            assert get('/web/chat.js')[0] == 404
            assert get('/v1/models')[0] == 200
            # The Basalt docs are not shipped, so the docs API must not serve anything.
            assert get('/api/docs/read?path=configuration/gpus.md')[0] != 200
        finally:
            if proc.poll() is None:
                sp.run(['taskkill', '/PID', str(proc.pid), '/T', '/F'], env=env,
                       creationflags=sp.CREATE_NO_WINDOW, check=True)
            proc.wait(timeout=10)
    print('Installed server CLI, health, static page, absent docs and model list passed.', flush=True)
