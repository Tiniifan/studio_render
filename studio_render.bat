@echo off
rem Starts the window of studio_render from the sources (python gui\main.py); files given (or dropped on this file)
rem are opened, the options of gui\main.py apply (--help)
setlocal
where python >nul 2>&1
if errorlevel 1 (
    echo Python is missing: install Python 3.10 or newer, then pip install -r requirements.txt
    pause
    exit /b 1
)
python "%~dp0gui\main.py" %*
if errorlevel 1 pause
endlocal
