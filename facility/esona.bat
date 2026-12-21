@echo off
rem Open the esona menu in the browser.
chcp 65001 >nul
setlocal
set "PYTHONUTF8=1"
set "LAUNCHER=%~dp0system\launcher\launcher.py"
if not exist "%LAUNCHER%" if not exist "%~dp0app\__init__.py" set "LAUNCHER=%~dp0launcher\launcher.py"
py -3.12 "%LAUNCHER%"
if not errorlevel 1 exit /b 0
>> "%~dp0esona.log" echo %date% %time% esona.bat: the menu could not start
pause
exit /b 1
