@echo off
setlocal
cd /d "%~dp0"
if exist "%~dp0.venv\Scripts\pythonw.exe" (
    start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0app.py"
    exit /b
)
set "MARKETDATA_PY=%USERPROFILE%\AppData\Local\Python\pythoncore-3.14-64"
if exist "%MARKETDATA_PY%\pythonw.exe" (
    "%MARKETDATA_PY%\python.exe" -c "import importlib.metadata as m; assert m.version('yfinance') == '1.8.0'" >nul 2>&1
    if not errorlevel 1 (
        start "" "%MARKETDATA_PY%\pythonw.exe" "%~dp0app.py"
        exit /b
    )
)
echo Follow the Python setup steps in README.md, then open this launcher again.
pause
