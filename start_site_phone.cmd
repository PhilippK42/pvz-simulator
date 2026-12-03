@echo off
set "PVZ_HOST=0.0.0.0"
set "PVZ_NO_BROWSER=1"
echo Phone mode: open the address "From phone" shown below on your phone (same Wi-Fi).
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONDONTWRITEBYTECODE=1"
set "PATH=%~dp0.postgres\pgsql\bin;%PATH%"
set "PSYCOPG_IMPL=python"

".venv\Scripts\python.exe" -c "import sys" >nul 2>nul
if errorlevel 1 (
    echo Creating Python environment...
    where py >nul 2>nul
    if errorlevel 1 (
        python -m venv .venv
    ) else (
        py -3 -m venv .venv
    )
    if errorlevel 1 goto failed
)

".venv\Scripts\python.exe" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"
if errorlevel 1 (
    echo Python 3.10 or newer is required.
    goto failed
)

".venv\Scripts\python.exe" -c "import psycopg" >nul 2>nul
if errorlevel 1 (
    echo Installing PostgreSQL Python library from this folder...
    ".venv\Scripts\python.exe" -m pip install --no-index --find-links=wheelhouse --disable-pip-version-check -r requirements.txt
    if errorlevel 1 goto failed
)

".venv\Scripts\python.exe" site_server.py
if errorlevel 1 goto failed
echo.
echo Server stopped. Press any key to close this window.
pause >nul
exit /b 0

:failed
echo.
echo Launch failed. See the message above.
pause
exit /b 1
