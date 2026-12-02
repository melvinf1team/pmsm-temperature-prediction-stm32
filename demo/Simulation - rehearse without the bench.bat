@echo off
rem Starts the demo with a simulated motor: no board is needed.
rem To rehearse a presentation. The values shown are not real.
if exist "%~dp0dist\ST_Virtual_Temperature_Sensor.exe" (
    start "" "%~dp0dist\ST_Virtual_Temperature_Sensor.exe" --simulate
) else (
    echo The demo program is missing:
    echo   %~dp0dist\ST_Virtual_Temperature_Sensor.exe
    echo Get the complete repository, or rebuild it with build_exe.bat ^(Python required^).
    pause
)
