"""
共用設定：顏色、字型、角色大小、使用者設定檔的讀寫，以及幾個小工具函式
"""
import json
import platform

from paths import data_path

IS_WIN = platform.system() == "Windows"
SETTINGS_PATH = data_path("settings.json")
KEY = "#ff00fe"  # 這個顏色在視窗上會變透明
KEY_RGB = (255, 0, 254)
FONT = "Microsoft JhengHei UI" if IS_WIN else "Noto Sans CJK TC"
CARD_BG = "#1f2430"
CARD_BG2 = "#2a3040"
MUTED = "#9aa4b8"
ACCENT = "#ffd27a"
SIZES = {"小": 100, "中": 130, "大": 170}
IDLE_UPLOAD_BPS = 1024 * 1024  # 閒置時上傳超過每秒 1 MB、持續 1 分鐘就提醒
# 相遇頻率：(冷卻秒數, 距離倍數)。距離倍數 × 角色寬度以內就算相遇
MEET_LEVELS = {"少": (120, 0.9), "普通": (45, 1.1), "多": (20, 1.4)}
DEFAULTS = {"size": 130, "wander": True, "topmost": True, "x": None, "y": None, "character": "xiaojing",
            "meet": "普通", "same_app_min": 45, "auto_quiet": True, "dnd_until": 0}


def load_settings():
    s = dict(DEFAULTS)
    try:
        with open(SETTINGS_PATH, encoding="utf-8") as f:
            s.update(json.load(f))
    except (OSError, ValueError):
        pass
    if s.get("size") not in SIZES.values():  # 舊版的大小選項，換成新的「中」
        s["size"] = SIZES["中"]
    return s


def save_settings_file(settings):
    try:
        with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(settings, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def short(text, n=20):
    return text if len(text) <= n else text[:n - 1] + "…"


def fmt_duration(sec):
    sec = int(sec)
    if sec < 60:
        return f"{sec} 秒"
    if sec < 3600:
        return f"{sec // 60} 分 {sec % 60} 秒"
    return f"{sec // 3600} 小時 {sec % 3600 // 60} 分"
