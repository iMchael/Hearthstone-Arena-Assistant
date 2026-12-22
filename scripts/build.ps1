[CmdletBinding()]
param([string]$Python)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$app = Join-Path $root 'app'
$releaseName = 'ArenaDraftCompanion-3.23.0'
if (-not $Python) { $Python = Join-Path $root '.venv\Scripts\python.exe' }
$Python = (Get-Item -LiteralPath $Python).FullName
if ([Environment]::OSVersion.Platform -ne 'Win32NT') { throw 'Build the Windows EXE on Windows.' }

$catalog = 'data\catalog.sqlite3'
if (-not (Test-Path -LiteralPath (Join-Path $app $catalog) -PathType Leaf)) {
    $catalog = 'data\snapshot.json.gz'
    if (-not (Test-Path -LiteralPath (Join-Path $app $catalog) -PathType Leaf)) {
        throw 'No local catalog. See docs/DATA_SOURCES.md for supplying assets.'
    }
}

$specDir = Join-Path $root 'build\spec'
New-Item -Path $specDir -ItemType Directory -Force | Out-Null
$arguments = @(
    '-m', 'PyInstaller', '--noconfirm', '--onefile', '--windowed',
    '--name', $releaseName,
    '--specpath', $specDir,
    '--workpath', (Join-Path $root 'build\pyinstaller'),
    '--distpath', (Join-Path $root 'dist'),
    '--hidden-import', 'pystray._win32',
    '--copy-metadata', 'xlrd',
    '--copy-metadata', 'openpyxl',
    '--copy-metadata', 'XlsxWriter',
    '--hidden-import', 'cryptography.hazmat.primitives.asymmetric.ed25519',
    '--hidden-import', 'cryptography.hazmat.bindings._rust',
    '--hidden-import', '_cffi_backend',
    '--exclude-module', 'numpy'
)
$icon = Join-Path $root 'assets\arena-app.ico'
if (Test-Path -LiteralPath $icon -PathType Leaf) { $arguments += @('--icon', $icon) }
$dataFiles = @($catalog, 'data\opening-stats.json', 'data\card-strips.sqlite3', 'data\battle-card-labels.json.gz', 'data\ranked-meta.json', 'data\counter-rules.json', 'data\counter-features.json.gz')
foreach ($file in $dataFiles) {
    $path = Join-Path $app $file
    if (Test-Path -LiteralPath $path -PathType Leaf) { $arguments += @('--add-data', "$path;data") }
}
foreach ($name in @('vision_winrt.ps1', 'ocr_clipboard.ps1')) {
    $script = Join-Path $app $name
    if (-not (Test-Path -LiteralPath $script -PathType Leaf)) { throw "Missing Windows helper $name" }
    $arguments += @('--add-data', "$script;.")
}
$arguments += (Join-Path $app 'arena_live.py')
& $Python @arguments
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Get-FileHash -LiteralPath (Join-Path $root "dist\$releaseName.exe") -Algorithm SHA256
