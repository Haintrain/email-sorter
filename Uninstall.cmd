@echo off
rem Stops Email Sorter and removes it from the Start menu. Your settings stay.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\install.ps1" -Uninstall
pause
