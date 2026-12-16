@echo off
rem 施設へ持ち込む一式を本体リポジトリ隣の ..\esona_bundle\esona に作り直し、エクスプローラーで開く。
chcp 65001 >nul
setlocal
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

for %%I in ("%~dp0..") do set "REPO_ROOT=%%~fI"
set "MAIN_WORKSPACE="
for /f "usebackq delims=" %%G in (`git -C "%REPO_ROOT%" rev-parse --path-format=absolute --git-common-dir 2^>nul`) do (
  for %%P in ("%%~G\..") do set "MAIN_WORKSPACE=%%~fP"
)
if not defined MAIN_WORKSPACE set "MAIN_WORKSPACE=%REPO_ROOT%"
if not exist "%MAIN_WORKSPACE%\.venv\Scripts\python.exe" (
  for %%I in ("%REPO_ROOT%\..\..\..") do (
    if exist "%%~fI\.venv\Scripts\python.exe" set "MAIN_WORKSPACE=%%~fI"
  )
)

set "PYTHON=%MAIN_WORKSPACE%\.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
  echo [エラー] 仮想環境が見つかりません: %PYTHON%
  echo         scripts\app_start.bat と同じ .venv を用意してください。
  pause
  exit /b 1
)

if defined ESONA_BUNDLE_OUTPUT (
  for %%I in ("%ESONA_BUNDLE_OUTPUT%") do set "OUTPUT_DIR=%%~fI"
) else (
  for %%I in ("%MAIN_WORKSPACE%\..\esona_bundle\esona") do set "OUTPUT_DIR=%%~fI"
)

echo 施設へ持ち込む一式を作成しています: %OUTPUT_DIR%
"%PYTHON%" "%REPO_ROOT%\scripts\build_bundle.py" --output "%OUTPUT_DIR%" --clean
if errorlevel 1 (
  echo.
  echo [エラー] 持ち込む一式を作成できませんでした。
  pause
  exit /b 1
)

if not "%ESONA_BUNDLE_NO_OPEN%"=="1" (
  start "" explorer.exe "%OUTPUT_DIR%"
)
exit /b 0
