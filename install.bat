@echo off
chcp 65001 >nul
setlocal EnableExtensions
title Mi Fitness taskbar widget - install

set "HERE=%~dp0"
set "APP=%LOCALAPPDATA%\MiFitnessTaskbarWidget"
set "VENV=%APP%\.venv"
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
set "AUTOSTART=%STARTUP%\MiFitnessTaskbarWidget.bat"
set "REPO_URL=https://github.com/HUAYUE1024/mi-fitness-mcp-cn.git"

echo.
echo === Mi Fitness taskbar widget installer ===
echo Install folder: %APP%
echo.

echo [1/7] Checking Python ...
set "PY="
python --version >nul 2>&1 && set "PY=python"
if not defined PY (
  py -3 --version >nul 2>&1 && set "PY=py -3"
)
if not defined PY (
  echo Python was not found. Trying to install it with winget ...
  winget install -e --id Python.Python.3.13 --silent --accept-source-agreements --accept-package-agreements
  echo.
  echo Python installed. Please run install.bat again so PATH is refreshed.
  pause
  exit /b 1
)

echo [2/7] Checking Git ...
where git >nul 2>&1
if errorlevel 1 (
  echo Git was not found. Trying to install it with winget ...
  winget install -e --id Git.Git --silent --accept-source-agreements --accept-package-agreements
  echo.
  echo Git installed. Please run install.bat again so PATH is refreshed.
  pause
  exit /b 1
)

echo [3/7] Preparing install folder ...
if not exist "%APP%" mkdir "%APP%"

echo [4/7] Creating virtual environment ...
%PY% -m venv "%VENV%"
if errorlevel 1 (
  echo Failed to create virtual environment.
  pause
  exit /b 1
)
set "VPY=%VENV%\Scripts\python.exe"
"%VPY%" -m pip install --upgrade pip
if errorlevel 1 (
  echo Failed to upgrade pip.
  pause
  exit /b 1
)

echo [5/7] Installing mi-fitness-mcp (upstream data sync) ...
if not exist "%APP%\mi-fitness-mcp-cn\.git" (
  git clone --depth 1 --branch v0.6.5 "%REPO_URL%" "%APP%\mi-fitness-mcp-cn"
) else (
  git -C "%APP%\mi-fitness-mcp-cn" checkout v0.6.5
)
if errorlevel 1 (
  echo Failed to fetch upstream repository.
  pause
  exit /b 1
)
"%VPY%" -m pip install "%APP%\mi-fitness-mcp-cn[all]" PySide6-Essentials pywin32
if errorlevel 1 (
  echo Failed to install Python packages.
  pause
  exit /b 1
)

echo [6/7] Installing widget files and autostart ...
copy /Y "%HERE%widget.py" "%APP%\widget.py" >nul
copy /Y "%HERE%login.bat" "%APP%\login.bat" >nul
copy /Y "%HERE%login_helper.py" "%APP%\login_helper.py" >nul
if exist "%HERE%widget.ini" copy /Y "%HERE%widget.ini" "%APP%\widget.ini" >nul
> "%AUTOSTART%" echo @echo off
>> "%AUTOSTART%" echo start "" "%VENV%\Scripts\pythonw.exe" "%APP%\widget.py"

echo [7/7] Starting widget ...
start "" "%VENV%\Scripts\pythonw.exe" "%APP%\widget.py"

echo.
echo === Installed ===
echo Opening the login page. Scan the QR code in the browser with the
echo Mi Fitness app. The login server runs without a console window and
echo closes itself after login; the widget refreshes independently of it.
echo.
start "" "%VENV%\Scripts\pythonw.exe" "%APP%\login_helper.py"
pause
