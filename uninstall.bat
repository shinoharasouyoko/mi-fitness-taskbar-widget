@echo off
chcp 65001 >nul
setlocal EnableExtensions
title Mi Fitness taskbar widget - uninstall

set "APP=%LOCALAPPDATA%\MiFitnessTaskbarWidget"
set "AUTOSTART=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\MiFitnessTaskbarWidget.bat"

echo Stopping widget ...
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*MiFitnessTaskbarWidget*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"

if exist "%AUTOSTART%" del /F /Q "%AUTOSTART%"
echo Removed autostart entry.

choice /c YN /m "Also delete the installed files and local database? [Y/N] "
if errorlevel 2 goto keepdata
if exist "%APP%" rmdir /S /Q "%APP%"
echo Removed install folder.
goto done

:keepdata
echo Kept install folder; you can delete it manually later.

:done
echo Your Mi Fitness data stays in the upstream app data folder; uninstall does not touch it.
pause
