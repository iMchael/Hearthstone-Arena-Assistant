[CmdletBinding()]
param(
    [string]$Python,
    [switch]$SourceOnly
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
if (-not $Python) { $Python = Join-Path $root '.venv\Scripts\python.exe' }
$Python = (Get-Item -LiteralPath $Python).FullName
Push-Location (Join-Path $root 'app')
try {
    if ($SourceOnly) {
        $result = 0
        foreach ($name in @('test_arena_battle.py', 'test_arena_battle_strategy.py', 'test_arena_battle_threat.py', 'test_arena_battle_win.py')) {
            & $Python -m unittest discover -s tests -p $name
            $result = $LASTEXITCODE
            if ($result -ne 0) { break }
        }
    } else {
        & $Python -m unittest discover -s tests
        $result = $LASTEXITCODE
    }
} finally {
    Pop-Location
}
exit $result
