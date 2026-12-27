@echo off
setlocal EnableExtensions DisableDelayedExpansion
title Mi Fitness - QR login
if not defined LOCALAPPDATA goto missing
set "APP=%LOCALAPPDATA%\MiFitnessTaskbarWidget"
set "PYW=%APP%\.venv\Scripts\pythonw.exe"
if not exist "%PYW%" goto missing
if not exist "%APP%\login_helper.py" goto missing
if not exist "%APP%\widget_account.py" goto missing
echo Opening Mi Fitness. After scanning, choose to use the key in this browser.
start "" /D "%APP%" "%PYW%" "%APP%\login_helper.py"
exit /b %errorlevel%

:missing
echo Mi Fitness login files are missing. Run install.bat in the extracted folder.
pause
exit /b 1
