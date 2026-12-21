@echo off
chcp 65001 >nul
rem site\facility.env の出力先（未指定時は ..\esona_bundle）へ日付付きで作る。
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

set "OPEN_OPTION="
if /i "%~1"=="--no-open" set "OPEN_OPTION=--no-open"
echo 配布バンドルを作成しています。
"%PYTHON%" "%REPO_ROOT%\scripts\build_bundle.py" --dated --main-workspace "%MAIN_WORKSPACE%" %OPEN_OPTION%
if errorlevel 1 (
  echo.
  echo [エラー] 配布バンドルを作成できませんでした。
  pause
  exit /b 1
)

exit /b 0
