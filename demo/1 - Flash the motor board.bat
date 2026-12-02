@echo off
rem Step 1 of the tutorial: flashes the B-G473E-ZEST1S motor board
rem (firmware_validation, with the NanoEdge AI model).
title Demo - Flash the motor board
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0firmware\flash_board.ps1"
echo.
pause
