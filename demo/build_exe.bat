@echo off
rem Build demo\dist\ST_Virtual_Temperature_Sensor.exe with PyInstaller.
rem Creates the project .venv (requirements.txt) and installs PyInstaller when
rem they are missing, so a double-click is enough.
cd /d "%~dp0.."
set "PY=.venv\Scripts\python.exe"

if not exist "%PY%" (
    echo Creating the project environment .venv...
    python -m venv .venv
    if errorlevel 1 goto :error
    "%PY%" -m pip install --upgrade pip
    if errorlevel 1 goto :error
    "%PY%" -m pip install -r requirements.txt
    if errorlevel 1 goto :error
)

"%PY%" -m PyInstaller --version >nul 2>&1
if errorlevel 1 (
    echo Installing PyInstaller...
    "%PY%" -m pip install pyinstaller
    if errorlevel 1 goto :error
)

"%PY%" -m PyInstaller --noconfirm --clean --distpath demo\dist --workpath demo\build demo\virtual_sensor_demo.spec
if errorlevel 1 goto :error
rmdir /s /q demo\build
echo.
echo Built: demo\dist\ST_Virtual_Temperature_Sensor.exe
pause
exit /b 0

:error
echo.
echo The build failed: see the messages above.
pause
exit /b 1
