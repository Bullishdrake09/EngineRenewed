$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Resolve-Path "$PSScriptRoot\..\..")
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONUTF8 = '1'
$env:TEMP = $env:TMP = "$PWD\work\wincuda"
$env:PYINSTALLER_CONFIG_DIR = "$env:TEMP\pyinstaller-cache"
$env:PYTHONPATH = "$PWD\work\deps"
New-Item -ItemType Directory -Force -Path $env:PYINSTALLER_CONFIG_DIR | Out-Null
if (-not (Test-Path -LiteralPath "$PWD\work\deps\regex")) {
    python -B -m pip install --no-cache-dir --disable-pip-version-check --target work\deps regex==2026.9.29
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
}
foreach ($file in 'main.py','dashboard.py','engine.py','options.py','service.py','basalt_config.schema.json') {
    if (-not (Test-Path -LiteralPath "$PWD\app\$file" -PathType Leaf)) {
        throw "Missing application source or asset: $file"
    }
}

# The console launcher shares the GUI's private dependencies and settings schema.
python -B -m PyInstaller --noconfirm --clean --workpath work\pybuild --distpath work\gui "$PSScriptRoot\EngineRenewed.spec"
if ($LASTEXITCODE) { exit $LASTEXITCODE }
python -B "$PSScriptRoot\build.py" --check-gui
if ($LASTEXITCODE) { exit $LASTEXITCODE }
