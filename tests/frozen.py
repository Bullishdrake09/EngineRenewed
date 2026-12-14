from pathlib import Path
import tempfile, os, shutil, subprocess as sp, time
root=Path(__file__).resolve().parents[1]
(root/'work').mkdir(exist_ok=True)
env=dict(os.environ,QT_QPA_PLATFORM='offscreen', TEMP=str(root/'work'), TMP=str(root/'work'),
         USERPROFILE=str(root/'work'),HOME=str(root/'work'),CUDA_CACHE_PATH=str(root/'work'))
env.pop('PYTHONPATH',None)
with tempfile.TemporaryDirectory(prefix='App test ',dir=root/'work') as folder:
    app=Path(folder)
    shutil.copytree(root/'work/gui/EngineRenewed',app,dirs_exist_ok=True)
    (app/'model.txt').write_text(str(root/'release'/'Opal-35B-A3B-GQ.kryonix'),encoding='utf-8')
    p=sp.Popen([app/'EngineRenewed.exe'],cwd=app,env=env,creationflags=sp.CREATE_NO_WINDOW)
    try:
        time.sleep(4)
        assert p.poll() is None, p.returncode
        assert (app/'userdata/server.lock').is_file()
        assert (app/'userdata/cache').is_dir()
        print('Frozen control panel initialized, started device detection and acquired its single-instance lock.')
    finally:
        if p.poll() is None: p.terminate()
        p.wait(timeout=10)
