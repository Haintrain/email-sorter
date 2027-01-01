@echo off
rem Installs or updates Email Sorter. Double-click this file.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\install.ps1"
if errorlevel 1 pause
