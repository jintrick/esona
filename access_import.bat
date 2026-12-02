@echo off
rem Accessの受診予定を一度だけアプリへ取り込む。事前確認で承認するまでDBへ書き込まない。
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONPATH=%~dp0lib;%~dp0"
py -3.12 --version >nul 2>nul
if errorlevel 1 (
  echo [エラー] Python 3.12 が見つかりません。
  pause
  exit /b 1
)
py -3.12 -u -m app.access_import %*
if errorlevel 1 (
  echo.
  echo [エラー] 取り込みを完了できませんでした。上の表示を開発担当に伝えてください。
)
pause
