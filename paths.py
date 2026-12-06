"""
檔案位置集中管理

  BASE      程式所在的資料夾（打包成 exe 時是 exe 所在的資料夾）
  DATA_DIR  設定、資安基準、錯誤記錄存放的位置：%APPDATA%\\HardwareBuddy\\
            放在這裡，重新打包 exe、更新程式版本都不會被刪掉。
  REPORT_DIR 完整硬體報告：原始碼版放在專案的 reports\\，exe 版放在 DATA_DIR\\reports\\

第一次執行新版時，會把舊版放在專案資料夾裡的 settings.json、security_baseline.json
複製到 DATA_DIR（舊檔案保留不動，不會被加進 Git）。
"""
import os
import shutil
import sys

FROZEN = getattr(sys, "frozen", False)
BASE = os.path.dirname(sys.executable) if FROZEN else os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config"),
                        "HardwareBuddy")
REPORT_DIR = os.path.join(DATA_DIR, "reports") if FROZEN else os.path.join(BASE, "reports")

try:
    os.makedirs(DATA_DIR, exist_ok=True)
except OSError:
    DATA_DIR = BASE  # 建不出來就退回程式資料夾


def data_path(name):
    return os.path.join(DATA_DIR, name)


def skin_dirs():
    """自訂角色圖可以放在 DATA_DIR\\skins\\custom（不會被重新打包刪掉）或專案的 skins\\custom"""
    return [os.path.join(DATA_DIR, "skins", "custom"), os.path.join(BASE, "skins", "custom")]


def _migrate():
    for name in ("settings.json", "security_baseline.json"):
        old, new = os.path.join(BASE, name), data_path(name)
        if old != new and os.path.exists(old) and not os.path.exists(new):
            try:
                shutil.copy2(old, new)
            except OSError:
                pass


_migrate()
