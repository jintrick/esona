@echo off
rem 起動設定は trial_setup.py が .env から読み込みます。
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
py -3.12 -u trial_setup.py --start
if errorlevel 1 (
  pause
  exit /b 1
)
pause
