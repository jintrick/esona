@echo off
rem Install the facility esona installation from this bundle.
chcp 65001 >nul
setlocal
pushd "%~dp0"
if errorlevel 1 goto :pushd_failed
cls
set "BUNDLE_DIR=%CD%"
set "PYTHONUTF8=1"
set "BASE_DIR=%BUNDLE_DIR%\"
if exist "%BUNDLE_DIR%\system\app\__init__.py" (
  set "BASE_DIR=%BUNDLE_DIR%\system\"
) else if exist "%BUNDLE_DIR%\..\app\__init__.py" (
  set "BASE_DIR=%BUNDLE_DIR%\..\"
)
set "PYTHONPATH=%BASE_DIR%lib;%BASE_DIR%"
set "PS_EXE=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
set "SCRIPT=%BASE_DIR%update.py"
if not exist "%SCRIPT%" set "SCRIPT=%BUNDLE_DIR%\update.py"
call py -3.12 --version >nul 2>nul
if not errorlevel 1 goto :run
"%PS_EXE%" -NoProfile -ExecutionPolicy Bypass -File "%BASE_DIR%app\batch_message.ps1" -Action missing_python -Batch install -LogPath ""
pause
set "EXIT_CODE=1"
goto :finish

:run
py -3.12 -u "%SCRIPT%" --install %*
set "EXIT_CODE=%errorlevel%"
"%PS_EXE%" -NoProfile -ExecutionPolicy Bypass -File "%BASE_DIR%app\batch_message.ps1" -Action finish -Batch install -LogPath "" -ExitCode %EXIT_CODE%
pause
goto :finish

:finish
popd
exit /b %EXIT_CODE%

:pushd_failed
echo [STOP] Could not open the bundle folder. Check the USB drive or network share, then try again.
exit /b 1
