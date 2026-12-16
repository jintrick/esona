@echo off
rem 開発用 Access 複製を作成する。worktree から実行しても本体 workspace の .venv/.env/MDB を使う。
chcp 65001 >nul
setlocal
set "PYTHONUTF8=1"

for %%I in ("%~dp0..") do set "BATCH_DIR=%%~fI"
set "MAIN_WORKSPACE=%BATCH_DIR%"
if not exist "%MAIN_WORKSPACE%\.venv\Scripts\python.exe" goto find_main_workspace
if not exist "%MAIN_WORKSPACE%\.env" goto find_main_workspace
goto workspace_ready

:find_main_workspace
for %%I in ("%BATCH_DIR%\..\..\..") do set "MAIN_WORKSPACE=%%~fI"

:workspace_ready
set "PYTHON=%MAIN_WORKSPACE%\.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
  echo [エラー] 本体 workspace の仮想環境が見つかりません: %PYTHON%
  echo         scripts\app_start.bat と同じ .venv を用意してください。
  pause
  exit /b 1
)
if not exist "%MAIN_WORKSPACE%\.env" (
  echo [エラー] 本体 workspace の .env が見つかりません: %MAIN_WORKSPACE%\.env
  pause
  exit /b 1
)
if not exist "%BATCH_DIR%\requirements.txt" (
  echo [エラー] requirements.txt が見つかりません: %BATCH_DIR%\requirements.txt
  pause
  exit /b 1
)

"%PYTHON%" --version >nul 2>nul
if errorlevel 1 (
  echo [エラー] 仮想環境の Python を起動できません。
  pause
  exit /b 1
)
"%PYTHON%" -c "import pyodbc" >nul 2>nul
if errorlevel 1 (
  echo pyodbc が .venv にないため、requirements.txt から開発用依存を導入します。
  "%PYTHON%" -m pip install -r "%BATCH_DIR%\requirements.txt"
  if errorlevel 1 (
    echo [エラー] requirements.txt から依存を導入できませんでした。
    pause
    exit /b 1
  )
)

cd /d "%MAIN_WORKSPACE%"
set "GH_MAESTRO_WORKTREE=%BATCH_DIR%"
set "GH_MAESTRO_MAIN_WORKSPACE=%MAIN_WORKSPACE%"
echo 仮想環境と本体 workspace を確認しました。Access ファイルを選択してください。
"%PYTHON%" -u -c "import os, sys; from pathlib import Path; from dotenv import load_dotenv; sys.path.insert(0, os.environ['GH_MAESTRO_WORKTREE']); load_dotenv(Path(os.environ['GH_MAESTRO_MAIN_WORKSPACE']) / '.env', override=False); from app.access_anonymize import main; raise SystemExit(main(sys.argv[1:]))" %*
if errorlevel 1 (
  echo.
  echo [エラー] 匿名化を完了できませんでした。上の表示を開発担当に伝えてください。
)
pause
