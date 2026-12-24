@echo off
setlocal
set "ARENA_EXE=%~dp0release\ArenaDraftCompanion-3.25.0.exe"
if /I "%PROCESSOR_ARCHITECTURE%"=="x86" if not defined PROCESSOR_ARCHITEW6432 set "ARENA_EXE=%~dp0release\ArenaDraftCompanion-3.25.0-x86.exe"
if not exist "%ARENA_EXE%" (
    echo Local executable not found. See README.md for source and build instructions.
    exit /b 1
)
start "" "%ARENA_EXE%" %*
