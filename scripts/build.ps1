[CmdletBinding()]
param([string]$Python)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$app = Join-Path $root 'app'
$releaseName = 'ArenaDraftCompanion-3.27.0'
if (-not $Python) { $Python = Join-Path $root '.venv\Scripts\python.exe' }
$Python = (Get-Item -LiteralPath $Python).FullName
if ([Environment]::OSVersion.Platform -ne 'Win32NT') { throw 'Build the Windows EXE on Windows.' }

$bits = & $Python -B -c 'import struct; print(8 * struct.calcsize("P"))'
if ($LASTEXITCODE -ne 0 -or $bits -notin @('32','64')) { throw 'Cannot determine Python architecture.' }
if ($bits -eq '32') { $releaseName += '-x86' }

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
    '--hidden-import', '_cffi_backend',
    '--exclude-module', 'numpy'
)
if ($bits -eq '32') {
    & $Python -B -c 'from nacl.signing import VerifyKey'
    $arguments += @('--hidden-import', 'nacl.signing', '--hidden-import', 'nacl._sodium', '--exclude-module', 'cryptography')
} else {
    & $Python -B -c 'from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey'
    $arguments += @('--hidden-import', 'cryptography.hazmat.primitives.asymmetric.ed25519',
                    '--hidden-import', 'cryptography.hazmat.bindings._rust', '--exclude-module', 'nacl')
}
if ($LASTEXITCODE -ne 0) { throw 'Install the requirements matching this Python architecture.' }
$arguments += @('--exclude-module', 'arena_apple_capture')
$icon = Join-Path $root 'assets\arena-app.ico'
if (Test-Path -LiteralPath $icon -PathType Leaf) { $arguments += @('--icon', $icon) }
$dataFiles = @($catalog, 'data\opening-stats.json', 'data\pool-260747.json', 'data\card-strips.sqlite3', 'data\battle-card-labels.json.gz', 'data\ranked-meta.json', 'data\counter-rules.json', 'data\counter-features.json.gz')
foreach ($file in $dataFiles) {
    $path = Join-Path $app $file
    if (Test-Path -LiteralPath $path -PathType Leaf) { $arguments += @('--add-data', "$path;data") }
}
foreach ($name in @('vision_winrt.ps1', 'ocr_clipboard.ps1')) {
    $script = Join-Path $app $name
    if (-not (Test-Path -LiteralPath $script -PathType Leaf)) { throw "Missing Windows helper $name" }
    $arguments += @('--add-data', "$script;.")
}
# Include runtime-specific TLS data beside ssl.py without changing certificate checks.
$tlsDir = & $Python -B -c 'from pathlib import Path; import ssl; print(Path(ssl.__file__).resolve().parent)'
if ($LASTEXITCODE -ne 0 -or -not $tlsDir) { throw 'Cannot locate Python ssl module.' }
$tlsFile = Join-Path $tlsDir 'codex-rejected-cas.pem'
if (Test-Path -LiteralPath $tlsFile -PathType Leaf) {
    $arguments += @('--add-data', ($tlsFile + ';.'))
} elseif ((Test-Path -LiteralPath (Join-Path $tlsDir 'ssl.py') -PathType Leaf) -and
          (Select-String -LiteralPath (Join-Path $tlsDir 'ssl.py') -SimpleMatch 'codex-rejected-cas.pem' -Quiet)) {
    throw 'This Python ssl module requires codex-rejected-cas.pem.'
}
$arguments += (Join-Path $app 'arena_live.py')
& $Python @arguments
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Get-FileHash -LiteralPath (Join-Path $root "dist\$releaseName.exe") -Algorithm SHA256
