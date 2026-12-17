@echo off
rem Prepare dependencies if needed, check DBs, update schema, and start app.
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "ESONA_LOG_DIR=%~dp0"
if exist "%~dp0..\..\esona.bat" for %%I in ("%~dp0..\..") do set "ESONA_LOG_DIR=%%~fI\"
set "BASE_DIR=%~dp0"
if exist "%~dp0system\app\__init__.py" (
  set "BASE_DIR=%~dp0system\"
) else if exist "%~dp0..\app\__init__.py" (
  set "BASE_DIR=%~dp0..\"
)
set "PYTHONPATH=%BASE_DIR%lib;%BASE_DIR%"
set "PS_EXE=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
set "LOG_FILE=%ESONA_LOG_DIR%esona.log"
set "SETUP_SCRIPT=%BASE_DIR%trial_setup.py"
if not exist "%SETUP_SCRIPT%" set "SETUP_SCRIPT=%~dp0trial_setup.py"
call py -3.12 --version >nul 2>nul
if not errorlevel 1 goto :run
"%PS_EXE%" -NoProfile -ExecutionPolicy Bypass -File "%BASE_DIR%app\batch_message.ps1" -Action missing_python -Batch production_start -LogPath "%LOG_FILE%"
pause
exit /b 1

:run
py -3.12 -u "%SETUP_SCRIPT%" --start --production
set "EXIT_CODE=%errorlevel%"
"%PS_EXE%" -NoProfile -ExecutionPolicy Bypass -File "%BASE_DIR%app\batch_message.ps1" -Action finish -Batch production_start -LogPath "%LOG_FILE%" -ExitCode %EXIT_CODE%
pause
exit /b %EXIT_CODE%
