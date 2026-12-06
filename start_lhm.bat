@echo off
rem Start LibreHardwareMonitor (installed by winget) as administrator so Xiaojing can read CPU temperature
powershell -NoProfile -ExecutionPolicy Bypass -Command "$e = Get-ChildItem (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages') -Recurse -Filter LibreHardwareMonitor.exe -ErrorAction SilentlyContinue | Select-Object -First 1; if ($e) { Start-Process $e.FullName -Verb RunAs } else { Write-Host 'LibreHardwareMonitor not found. Please run: winget install LibreHardwareMonitor.LibreHardwareMonitor'; Read-Host 'Press Enter to close' }"
