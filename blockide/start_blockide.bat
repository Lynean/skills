@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
if "%~1"=="" (
    python "%SCRIPT_DIR%ide\server.py" --browser
) else (
    python "%SCRIPT_DIR%ide\server.py" --browser --open "%~1"
)
