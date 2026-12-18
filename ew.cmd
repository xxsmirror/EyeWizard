@echo off
chcp 65001 >nul 2>&1
setlocal

set "PYTHON=E:\PythonEnvironment\conda\envs\EyeWizard\python.exe"
set "ROOT=%~dp0"

if "%~1"=="" goto :usage_error

set "CMD=%~1"

if "%CMD%"=="price" goto :cmd_price
if "%CMD%"=="once" goto :cmd_once
if "%CMD%"=="loop" goto :cmd_loop
if "%CMD%"=="list" goto :cmd_list
if "%CMD%"=="test" goto :cmd_test
if "%CMD%"=="fetch" goto :cmd_fetch
if "%CMD%"=="sync-zh" goto :cmd_sync_zh
if "%CMD%"=="help" goto :usage_ok

goto :usage_error

:cmd_price
"%PYTHON%" -m src.analysis.poe_ninja %2 %3 %4 %5 %6 %7 %8 %9
exit /b

:cmd_once
"%PYTHON%" -m src.main --once %2 %3 %4 %5 %6 %7 %8 %9
exit /b

:cmd_loop
"%PYTHON%" -m src.main --loop %2 %3 %4 %5 %6 %7 %8 %9
exit /b

:cmd_list
"%PYTHON%" -m src.main --list %2 %3 %4 %5 %6 %7 %8 %9
exit /b

:cmd_test
"%PYTHON%" -m pytest %2 %3 %4 %5 %6 %7 %8 %9
exit /b

:cmd_fetch
"%PYTHON%" "%ROOT%tools\fetch_sample.py" %2 %3 %4 %5 %6 %7 %8 %9
exit /b

:cmd_sync_zh
"%PYTHON%" "%ROOT%tools\sync_poe2db_zh.py" %2 %3 %4 %5 %6 %7 %8 %9
exit /b

:usage_error
echo Usage: ew ^<command^> [args...]
echo.
echo Available commands:
echo   price    - Run PoE Ninja price analysis
echo   once     - Run single collection
echo   loop     - Run loop collection
echo   list     - List registered site plugins
echo   test     - Run unit tests
echo   fetch    - Fetch sample data
echo   sync-zh  - Sync PoE2 Chinese currency dictionary
echo   help     - Show this help message
exit /b 1

:usage_ok
echo Usage: ew ^<command^> [args...]
echo.
echo Available commands:
echo   price    - Run PoE Ninja price analysis
echo   once     - Run single collection
echo   loop     - Run loop collection
echo   list     - List registered site plugins
echo   test     - Run unit tests
echo   fetch    - Fetch sample data
echo   sync-zh  - Sync PoE2 Chinese currency dictionary
echo   help     - Show this help message
exit /b 0
