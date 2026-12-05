@echo off
cd /d "%~dp0"

REM Load environment variables from .env if present
if exist ".env" (
    for /f "usebackq eol=# tokens=1,* delims==" %%A in (".env") do (
        if not "%%A"=="" set "%%A=%%B"
    )
)

REM Priority 1: Use windowless pythonw.exe inside suite .venv (no console window)
set "PYTHONW_EXE="
if exist ".venv\Scripts\pythonw.exe" (
    set "PYTHONW_EXE=.venv\Scripts\pythonw.exe"
) else if exist "..\ai-subtitle-studio\.venv\Scripts\pythonw.exe" (
    set "PYTHONW_EXE=..\ai-subtitle-studio\.venv\Scripts\pythonw.exe"
) else (
    for /f "delims=" %%I in ('where pythonw.exe 2^>nul') do (
        if not defined PYTHONW_EXE set "PYTHONW_EXE=%%I"
    )
)

if not defined PYTHONW_EXE (
    echo.
    echo =======================================================================
    echo  [ENVIRONMENT ERROR]
    echo  Could not find pythonw.exe for AI Subtitle Suite.
    echo.
    echo  Resolution:
    echo  1. Ensure .venv exists at: %~dp0.venv
    echo  2. Or run: pip install -r requirements.txt
    echo =======================================================================
    echo.
    pause
    exit /b 1
)

start "" "%PYTHONW_EXE%" "%~dp0main.py" %*
exit /b 0
