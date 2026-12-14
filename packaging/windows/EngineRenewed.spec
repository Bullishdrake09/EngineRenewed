# Two entry points share one set of DLLs, model options and CPU workers.
from pathlib import Path

here = Path(SPECPATH)
root = here.parents[1]
app = root / 'app'
cpu = root / 'cpu/bin'
sources = [
    (app / 'icon.png', '.'),
    (app / 'basalt_config.schema.json', '.'),
    (app / 'check.svg', '.'),
    (app / 'fonts', 'fonts'),
    (here / 'licenses', 'licenses'),
    (root / 'LICENSE-Opal.txt', 'licenses'),
    (cpu / 'renewed-fast.exe', 'cpu'),
    (cpu / 'renewed.exe', 'cpu'),
    (cpu / 'vcomp140.dll', 'cpu'),
]
analysis = Analysis(
    [str(app / 'main.py')],
    pathex=[str(app), str(root / 'work/deps')],
    datas=[(str(path), destination) for path, destination in sources],
    hiddenimports=['service', 'options', 'dashboard'],
)
pyz = PYZ(analysis.pure)


def launcher(name, console):
    return EXE(
        pyz, analysis.scripts, [], exclude_binaries=True, name=name,
        icon=str(app / 'icon.ico'), version=str(here / 'version.txt'),
        strip=False, upx=False, console=console,
    )


gui = launcher('EngineRenewed', False)
cli = launcher('EngineRenewed-CLI', True)
bundle = COLLECT(gui, cli, analysis.binaries, analysis.datas, strip=False, upx=False, name='EngineRenewed')
