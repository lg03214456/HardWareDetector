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
rem 照 requirements.lock 安裝：版本固定，而且每個檔案都要符合官方的雜湊值（指紋），不符就拒絕安裝
%PY% -m pip install --require-hashes -r requirements.lock -q --disable-pip-version-check
if errorlevel 1 (
  echo 套件安裝失敗。可能原因：網路連線問題，或下載的檔案跟官方雜湊值不符（可能被竄改）。
  echo 請把上面的錯誤訊息貼給 Claude。
  pause
  exit /b
)
%PY% hwdetect.py --html
echo.
pause
