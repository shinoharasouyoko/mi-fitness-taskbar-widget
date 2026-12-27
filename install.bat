@echo off
setlocal EnableExtensions
title Mi Fitness taskbar widget - install
set "HERE=%~dp0"
set "APP=%LOCALAPPDATA%\MiFitnessTaskbarWidget"
set "VENV=%APP%\.venv"
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
set "AUTOSTART=%STARTUP%\MiFitnessTaskbarWidget.bat"
if not defined LOCALAPPDATA goto fail
if not defined APPDATA goto fail
echo Install folder: "%APP%"
echo Exit the previous version from the tray before upgrading.
set "PY="
for %%V in (3.13 3.12 3.11) do (
  if not defined PY py -%%V -c "import struct; assert struct.calcsize('P') == 8" >nul 2>&1 && if not defined PY set "PY=py -%%V"
)
if not defined PY (
  python -c "import sys,struct; assert (3,11) <= sys.version_info[:2] <= (3,13) and struct.calcsize('P') == 8" >nul 2>&1 && set "PY=python"
)
if not defined PY (
  echo Python 3.11 to 3.13 x64 is required.
  if /i "%~1"=="--check" goto fail
  choice /m "Install Python 3.13 using winget"
  if errorlevel 2 goto fail
  winget install -e --id Python.Python.3.13 || goto fail
  echo Please open install.bat again after Python finishes installing.
  pause
  exit /b 0
)
if not exist "%APP%\" mkdir "%APP%" || goto fail
if not exist "%STARTUP%\" mkdir "%STARTUP%" || goto fail
set "VPY=%VENV%\Scripts\python.exe"
if not exist "%VPY%" %PY% -m venv "%VENV%" || goto fail
"%VPY%" -m pip install --disable-pip-version-check -r "%HERE%requirements.txt" || goto fail
"%VPY%" -m pip check || goto fail
for %%F in (widget.py watch_data.py widget_account.py login.bat login_helper.py) do (
  copy /Y "%HERE%%%F" "%APP%\%%F" >nul || goto fail
)
pushd "%APP%" || goto fail
"%VPY%" -B -c "import widget,watch_data,widget_account,bleak,login_helper,mi_fitness_mcp.main" || goto fail
popd
> "%AUTOSTART%" echo @echo off
>> "%AUTOSTART%" echo start "" "%VENV%\Scripts\pythonw.exe" "%APP%\widget.py"
if errorlevel 1 goto fail
echo Installed successfully.
if /i "%~1"=="--check" exit /b 0
start "" "%VENV%\Scripts\pythonw.exe" "%APP%\widget.py"
start "" "%VENV%\Scripts\pythonw.exe" "%APP%\login_helper.py" --if-needed
echo Scan the QR code, then choose to use the key in this browser.
pause
exit /b 0
:fail
echo Installation failed. Check the output above.
if /i not "%~1"=="--check" pause
exit /b 1
