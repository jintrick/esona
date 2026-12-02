@echo off
rem Accessの入所記録を入所連絡票へ一度だけ移行する。確認入力なしで実行し、結果を esona.log に残す。
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "ESONA_LOG_DIR=%~dp0"
set "BASE_DIR=%~dp0"
if exist "%~dp0system\app\__init__.py" set "BASE_DIR=%~dp0system\"
set "PYTHONPATH=%BASE_DIR%lib;%BASE_DIR%"
py -3.12 --version >nul 2>nul
if errorlevel 1 (
  echo [エラー] Python 3.12 が見つかりません。
  pause
  exit /b 1
)
py -3.12 -u -m app.access_admission_import %*
set "EXIT_CODE=%errorlevel%"
if not "%EXIT_CODE%"=="0" (
  echo.
  echo [エラー] 移行を完了できませんでした。記録ファイルを開発担当に渡してください。
)
echo.
echo 記録ファイル: %~dp0esona.log
pause
exit /b %EXIT_CODE%
