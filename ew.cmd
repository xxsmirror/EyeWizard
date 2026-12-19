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
if "%CMD%"=="start" goto :cmd_start
if "%CMD%"=="stop" goto :cmd_stop
if "%CMD%"=="ps" goto :cmd_ps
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

:cmd_start
"%PYTHON%" "%ROOT%tools\daemon.py" start
exit /b

:cmd_stop
"%PYTHON%" "%ROOT%tools\daemon.py" stop
exit /b

:cmd_ps
"%PYTHON%" "%ROOT%tools\daemon.py" ps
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
echo   start    - Start background daemon (no window)
echo   stop     - Stop background daemon
echo   ps       - Check background daemon status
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
echo   start    - Start background daemon (no window)
echo   stop     - Stop background daemon
echo   ps       - Check background daemon status
echo   help     - Show this help message
exit /b 0
