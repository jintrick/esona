@echo off
rem ============================================================================
rem  帳票アプリ（開発用）の起動
rem    1. 開発用 PostgreSQL が止まっていれば起動する
rem    2. アプリを起動する（プログラムの変更を自動で読み直す設定）
rem    3. ブラウザで開く
rem  止めるときは、この窓で Ctrl+C を押すか、窓を閉じる。
rem  PostgreSQL は止めない（止めるときは scripts\postgre_stop.bat）。
rem ============================================================================
chcp 65001 >nul
setlocal
cd /d "%~dp0.."

set "PG_BIN=C:\PostgreSQL\13\bin"
set "PG_DATA=P:\PostgreSQL\data"
set "PG_LOG=P:\PostgreSQL\server.log"
set "APP_URL=http://127.0.0.1:8000/"
set "PYTHON=%~dp0..\.venv\Scripts\python.exe"

if not exist "%PYTHON%" (
  echo [エラー] 仮想環境が見つかりません: %PYTHON%
  echo         python -m venv .venv  と  .venv\Scripts\python -m pip install -r requirements.txt  を実行してください。
  pause
  exit /b 1
)

rem --- 1. PostgreSQL -----------------------------------------------------------
"%PG_BIN%\pg_isready.exe" -h 127.0.0.1 -p 5432 -q
if errorlevel 1 (
  if not exist "%PG_DATA%" (
    echo [エラー] PostgreSQL のデータフォルダが見つかりません: %PG_DATA%
    echo         P: ドライブが接続されているか確認してください。
    pause
    exit /b 1
  )
  echo PostgreSQL を起動しています（1分ほどかかることがあります）...
  "%PG_BIN%\pg_ctl.exe" -D "%PG_DATA%" -l "%PG_LOG%" -w -t 120 start
  if errorlevel 1 (
    echo [エラー] PostgreSQL を起動できませんでした。ログ: %PG_LOG%
    pause
    exit /b 1
  )
) else (
  echo PostgreSQL は起動済みです。
)

rem --- 2. すでにアプリが動いていれば、ブラウザだけ開く ------------------------
netstat -ano | findstr /r /c:":8000 .*LISTENING" >nul
if not errorlevel 1 (
  echo アプリはすでに起動しています。ブラウザを開きます。
  start "" "%APP_URL%"
  exit /b 0
)

rem --- 3. 数秒後にブラウザを開く（アプリの起動を待つ） ------------------------
start "" /min cmd /c "timeout /t 5 /nobreak >nul & start "" "%APP_URL%""

rem --- 4. アプリを起動（この窓にログが出る。Ctrl+C で止まる） -----------------
echo.
echo アプリを起動します: %APP_URL%
echo 止めるときは Ctrl+C を押してください。
echo.
"%PYTHON%" -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload --reload-dir app --reload-dir sql

echo.
echo アプリが止まりました。
pause
endlocal
