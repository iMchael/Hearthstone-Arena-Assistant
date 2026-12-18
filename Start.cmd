@echo off
setlocal
set "ARENA_EXE=%~dp0release\ArenaDraftCompanion-3.21.7.exe"
if not exist "%ARENA_EXE%" (
    echo Local executable not found. See README.md for source and build instructions.
    exit /b 1
)
start "" "%ARENA_EXE%" %*
