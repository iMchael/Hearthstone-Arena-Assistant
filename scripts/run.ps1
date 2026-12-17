[CmdletBinding()]
param(
    [string]$Python,
    [switch]$StartInTray,
    [switch]$Manual
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$app = Join-Path $root 'app'
if (-not $Python) { $Python = Join-Path $root '.venv\Scripts\python.exe' }
$Python = (Get-Item -LiteralPath $Python).FullName
if (-not (Test-Path -LiteralPath (Join-Path $app 'data\catalog.sqlite3') -PathType Leaf) -and
    -not (Test-Path -LiteralPath (Join-Path $app 'data\snapshot.json.gz') -PathType Leaf)) {
    throw 'No local catalog. See docs/DATA_SOURCES.md for supplying assets.'
}
if ($Manual -and $StartInTray) { throw '-StartInTray is only available for the full application.' }
$entry = if ($Manual) { 'main.py' } else { 'arena_live.py' }
$options = @()
if ($StartInTray) { $options += '--start-in-tray' }
& $Python (Join-Path $app $entry) @options
exit $LASTEXITCODE
