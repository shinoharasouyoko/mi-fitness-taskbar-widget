@echo off
chcp 65001 >nul
title Mi Fitness - QR login
echo Opening the QR login page.
echo A browser tab will open; scan the QR code with the Mi Fitness app.
echo The temporary login server has no console window and closes itself
echo as soon as login succeeds. You can close this window at any time -
echo the taskbar widget refreshes independently of the login server.
echo.
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0login_helper.py"
