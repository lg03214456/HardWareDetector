@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PY="
set "PYW="
where py >nul 2>nul && (set "PY=py" & set "PYW=pyw")
if not defined PY (
  python --version >nul 2>nul && (set "PY=python" & set "PYW=pythonw")
)
if not defined PY (
  echo 找不到 Python！
  echo 請到 https://www.python.org/downloads/ 下載安裝，
  echo 安裝時務必勾選「Add python.exe to PATH」，裝好後再執行一次。
  pause
  exit /b
)
echo 檢查套件中...
%PY% -m pip install -r requirements.txt -q --disable-pip-version-check
if errorlevel 1 (
  echo 套件安裝失敗，請檢查網路連線後再試一次。
  pause
  exit /b
)
%PY% hwdetect.py --html
echo.
pause
