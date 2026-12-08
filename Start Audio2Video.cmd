@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-audio2video.ps1"
if errorlevel 1 (
  echo.
  echo Audio2Video could not start. The message above explains what to fix.
  pause
)
