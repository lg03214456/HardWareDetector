@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PY="
where py >nul 2>nul && set "PY=py"
if not defined PY (
  python --version >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo 找不到 Python，請先安裝 Python 再執行。
  pause
  exit /b
)
echo [1/3] 安裝打包工具...
rem 照 lock 檔安裝：版本固定，而且每個檔案都要符合官方的雜湊值（指紋），不符就拒絕安裝
rem requirements-dev.lock 是打包工具 PyInstaller（工具本身也鎖定，避免打包出被汙染的 exe）
%PY% -m pip install --require-hashes -r requirements-dev.lock -q --disable-pip-version-check && %PY% -m pip install --require-hashes -r requirements.lock -q --disable-pip-version-check
if errorlevel 1 (
  echo 安裝失敗，請檢查網路連線後再試一次。
  pause
  exit /b
)
echo [2/3] 產生程式圖示...
%PY% -c "from critter import CritterArt; CritterArt('.', (0,0,0)).tray_frame('stand',0,False).resize((256,256)).save('icon.ico', sizes=[(16,16),(32,32),(48,48),(64,64),(128,128),(256,256)])"
echo 關閉正在執行的 HardwareBuddy.exe（避免檔案被佔用）...
taskkill /im HardwareBuddy.exe >nul 2>&1
timeout /t 3 /nobreak >nul
taskkill /im HardwareBuddy.exe /f >nul 2>&1
echo [3/3] 打包中，大約 1～3 分鐘...
%PY% -m PyInstaller --noconfirm --clean --windowed --name HardwareBuddy --icon icon.ico pet.py
if errorlevel 1 (
  echo 打包失敗，請把上面的錯誤訊息貼給 Claude。
  pause
  exit /b
)
if not exist "dist\HardwareBuddy\skins\custom" mkdir "dist\HardwareBuddy\skins\custom"
copy /y "skins\custom\README.txt" "dist\HardwareBuddy\skins\custom\" >nul
echo.
echo 完成！程式在 dist\HardwareBuddy\HardwareBuddy.exe
echo 要給別人用的話，把整個 dist\HardwareBuddy 資料夾壓縮起來傳過去即可。
echo 正在啟動新版小晶...
start "" "dist\HardwareBuddy\HardwareBuddy.exe"
pause
