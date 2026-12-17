@echo off
rem Find the current i-MEDIC database and compare its IDs with the destination. Read-only.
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
set "SCRIPT=%BASE_DIR%imedic_check.py"
if not exist "%SCRIPT%" set "SCRIPT=%~dp0imedic_check.py"
call py -3.12 --version >nul 2>nul
if not errorlevel 1 goto :run
"%PS_EXE%" -NoProfile -ExecutionPolicy Bypass -File "%BASE_DIR%app\batch_message.ps1" -Action missing_python -Batch imedic_check -LogPath "%LOG_FILE%"
pause
exit /b 1

:run
py -3.12 -u "%SCRIPT%"
set "EXIT_CODE=%errorlevel%"
"%PS_EXE%" -NoProfile -ExecutionPolicy Bypass -File "%BASE_DIR%app\batch_message.ps1" -Action finish -Batch imedic_check -LogPath "%LOG_FILE%" -ExitCode %EXIT_CODE%
pause
exit /b %EXIT_CODE%
