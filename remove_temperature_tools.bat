@echo off
rem Remove LibreHardwareMonitor, PawnIO and their leftover settings (asks before deleting)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\remove_temperature_tools.ps1"
