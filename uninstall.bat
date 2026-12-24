@echo off
setlocal EnableExtensions
title Mi Fitness taskbar widget - uninstall
if not defined LOCALAPPDATA exit /b 1
if not defined APPDATA exit /b 1
set "APP=%LOCALAPPDATA%\MiFitnessTaskbarWidget"
set "AUTOSTART=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\MiFitnessTaskbarWidget.bat"
echo Exit the widget using its tray menu before continuing.
choice /m "Remove the widget autostart entry"
if errorlevel 2 exit /b 0
if exist "%AUTOSTART%" del /Q "%AUTOSTART%"
if not exist "%APP%\widget.py" goto done
if not exist "%APP%\login_helper.py" goto done
echo This folder also contains your local widget settings: "%APP%"
choice /m "Delete this installation folder and its contents"
if errorlevel 2 goto done
rmdir /S /Q "%APP%"
if exist "%APP%\" echo Some files could not be removed. Exit the widget and try again.
:done
echo Upstream account credentials and health data are unchanged.
pause
