@echo off
rem Open the esona menu in the browser.
chcp 65001 >nul
setlocal
set "PYTHONUTF8=1"
set "LAUNCHER=%~dp0system\launcher\launcher.py"
if not exist "%LAUNCHER%" set "LAUNCHER=%~dp0launcher\launcher.py"
py -3.12 "%LAUNCHER%"
if errorlevel 1 pause
