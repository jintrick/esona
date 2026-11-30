@echo off
rem 本番試用の準備。中身は trial_setup.py。何をするかは trial_setup.py の先頭に書いてある。
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
py -3.12 --version >nul 2>nul
if errorlevel 1 (
  echo [エラー] Python 3.12 が見つかりません。
  pause
  exit /b 1
)
py -3.12 -u trial_setup.py
pause
