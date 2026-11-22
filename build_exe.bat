@echo off
rem Builds studio_render.exe (the window) and studio_render_cli.exe (the console) in out\<version>\studio_render\,
rem zipped in out\<version>\studio_render.zip (see tools\build_exe.py; --out FOLDER builds elsewhere)
setlocal
cd /d "%~dp0"
python -m PyInstaller --version >nul 2>&1
if errorlevel 1 (
    echo PyInstaller is missing: pip install pyinstaller
    exit /b 1
)
python tools\build_exe.py %*
if errorlevel 1 (
    echo The build failed.
    exit /b 1
)
endlocal
