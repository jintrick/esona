@echo off
rem 必要なときだけ部品を用意し、DB接続確認と表の更新を行ってからアプリを起動する。
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "ESONA_LOG_DIR=%~dp0"
set "BASE_DIR=%~dp0"
if exist "%~dp0system\trial_setup.py" set "BASE_DIR=%~dp0system\"
set "PYTHONPATH=%BASE_DIR%lib;%BASE_DIR%"
py -3.12 --version >nul 2>nul
if errorlevel 1 (
  echo [エラー] Python 3.12 が見つかりません。
  pause
  exit /b 1
)
py -3.12 -u "%BASE_DIR%trial_setup.py" --start
set "EXIT_CODE=%errorlevel%"
if not "%EXIT_CODE%"=="0" (
  echo.
  echo [エラー] アプリを起動できませんでした。記録ファイルを開発担当に渡してください。
)
echo.
echo 記録ファイル: %~dp0esona.log
pause
exit /b %EXIT_CODE%
