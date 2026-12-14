"""Rebuild runtime/windows from a working Basalt tree plus its local Python 3.13 environment.

The distributed runtime is already assembled. Only maintainers who replace the native
engine or its locked environment need this script.
"""
import hashlib
import pathlib
import shutil
import sys
import zipfile
import os
import subprocess

Path = pathlib.Path
base = Path(__file__).resolve().parents[2]
work = base / 'work/wincuda'
out = base / 'runtime/windows'
if not (base / 'app' / 'engine.py').is_file() or out.resolve() != out:
    raise SystemExit('Unexpected deployment root')
work.mkdir(parents=True,exist_ok=True)
py = out / '.venv/Scripts'

# Let the exact embedded interpreter produce the bytecode format it will use.
if sys.argv[1:] == ['--bytecode']:
    import importlib.util
    from importlib import _bootstrap_external
    if sys.version_info[:2] != (3, 13):
        raise SystemExit('The bundled interpreter must be Python 3.13')
    with zipfile.ZipFile(py/'python313.zip') as inp, zipfile.ZipFile(
        work/'precompiled.zip', 'w', zipfile.ZIP_DEFLATED
    ) as archive:
        for name in inp.namelist():
            data = inp.read(name)
            archive.writestr(name, data)
            if name.endswith('.py'):
                code = compile(data, name, 'exec', dont_inherit=True, optimize=0)
                cache = _bootstrap_external._code_to_hash_pyc(
                    code, importlib.util.source_hash(data), checked=False
                )
                archive.writestr(name + 'c', cache)
    sys.exit(0)

if len(sys.argv) != 2:
    raise SystemExit('Pass the original basalt-gq directory')
src = Path(sys.argv[1]).resolve()
if src.name != 'basalt-gq' or not (src / 'bin/basalt.exe').is_file():
    raise SystemExit('Pass the original basalt-gq directory')
out.mkdir(parents=True,exist_ok=True)
venv = src / '.venv'
interp = Path(dict(line.partition(' = ')[::2] for line in (venv / 'pyvenv.cfg').read_text().splitlines())['home'])
redist = Path(r'C:\Program Files\Microsoft Visual Studio\18\Community\VC\Redist\MSVC')
crt = max(p for p in redist.glob('14.*/x64/Microsoft.VC*.CRT'))

cuda = src.parent / 'tools/cuda'
def copy(a,b):
    b.parent.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(a,b)
def tree(a,b,exclude=()):
    for p in sorted(a.rglob('*')):
        r=p.relative_to(a)
        if p.is_file() and p.suffix != '.pyc' and not set(r.parts).intersection({'__pycache__', *exclude}):
            copy(p,b/r)
def digest(file):
    h=hashlib.sha256()
    with file.open('rb') as f:
        for chunk in iter(lambda: f.read(4<<20), b''):
            h.update(chunk)
    return h.hexdigest()
for rel in ['bin/basalt.exe','bin/basalt-vision.exe','bin/basalt-device.exe','LICENSE','THIRD_PARTY_LICENSES','pyproject.toml','uv.lock','tools/tokenizer.py','tools/model_file.py','tools/migrations/config_v1_to_v2.py']:
    copy(src/rel,out/rel)
for rel in ('data','serve'):
    tree(src/rel,out/rel,('tests','img','community','assets'))
for lib in ['cublas64_13.dll','cublasLt64_13.dll','cudart64_13.dll']:
    copy(cuda/'bin/x64'/lib,out/'bin'/lib)
copy(cuda/'LICENSE',out/'NVIDIA-CUDA-LICENSE.txt')
for f in ['python.exe','python3.dll','python313.dll','LICENSE.txt']:
    copy(interp/f,py/f)
for lib in ('msvcp140.dll','msvcp140_atomic_wait.dll','vcruntime140.dll','vcruntime140_1.dll'):
    copy(crt/lib,out/'bin'/lib)
    copy(crt/lib,py/lib)
for p in (interp/'DLLs').iterdir():
    if p.suffix in ('.pyd','.dll') and 'test' not in p.name and not p.name.startswith(('_tk','tcl','tk')):
        copy(p,py/'DLLs'/p.name)
# Private Python path. No activated environment, system Python, pip, user site or registry required.
(py/'python313._pth').write_text('python313.zip\nDLLs\n.\n..\\Lib\\site-packages\n..\\..\n',encoding='ascii')
exclude={'site-packages','ensurepip','tkinter','idlelib','turtledemo','venv','__pycache__','test'}
with zipfile.ZipFile(py/'python313.zip','w',zipfile.ZIP_DEFLATED) as z:
    for p in sorted((interp/'Lib').rglob('*')):
        rel=p.relative_to(interp/'Lib')
        if p.is_file() and not exclude.intersection(rel.parts):
            z.write(p,str(rel))
env = dict(os.environ, TEMP=str(work), TMP=str(work), PYTHONDONTWRITEBYTECODE='1')
subprocess.run([py / 'python.exe', '-B', Path(__file__).resolve(), '--bytecode'],
               env=env, cwd=work, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
os.replace(work/'precompiled.zip',py/'python313.zip')
tree(venv/'Lib/site-packages',out/'.venv/Lib/site-packages',('tests','_virtualenv.pth','_virtualenv.py'))
# Compilers record the source folder; replace it so the build machine's paths do not ship.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import privacy
for exe in ('basalt.exe', 'basalt-vision.exe', 'basalt-device.exe'):
    print(exe, 'build paths neutralized:', privacy.scrub_build_path(out/'bin'/exe, src))
for f in ['serve/server.py','tools/tokenizer.py']:
    assert digest(out/f) == digest(src/f)
    print(f,digest(out/f))
print('bytes',sum(p.stat().st_size for p in out.rglob('*') if p.is_file()))

