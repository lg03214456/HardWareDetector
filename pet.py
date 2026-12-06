"""
硬體小管家（小晶 / 豆豆）—— 桌面小人物 + 系統匣圖示

  ・CPU 越忙跑越快，滿載或溫度高會流汗；記憶體快滿會喘氣；閒置太久會睡覺
  ・左鍵點一下：開心跳一下 + 分頁資訊卡（總覽 / 排行 / 硬碟 / 紀錄 / 裝置）
  ・左鍵拖曳：移動位置
  ・右鍵：報告、測速、延遲測試、錯誤紀錄、走動、大小、角色、隱藏、離開
  ・主動通報：吃資源的程式、USB 插拔、耳機孔 / 麥克風插拔、網路斷線、錯誤紀錄
  ・夥伴：右鍵 →「夥伴一起出來」，小晶和豆豆走到彼此附近會停下來打招呼聊天

只讀取硬體資訊，不會更改任何硬體或系統設定。
執行：pythonw pet.py（或雙擊 run_pet.bat）
"""
import json
import os
import platform
import queue
import random
import subprocess
import sys
import threading
import time
import traceback
import tkinter as tk

import psutil
from PIL import ImageTk

import advice
import dialogue
import disktest
from critter import CHARACTERS, CritterArt, FRAMES
from pals import PalsLink
from paths import BASE, DATA_DIR, FROZEN, data_path
from security import SecurityMonitor
from monitor import Monitor, check_error_log, fmt_bytes, fmt_speed, gb, tcp_latency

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
            "meet": "普通", "same_app_min": 45}
TABS = [("overview", "總覽"), ("advice", "建議"), ("security", "資安"), ("rank", "排行"), ("disk", "硬碟"),
        ("log", "紀錄"), ("device", "裝置")]

# pythonw 沒有主控台，把錯誤寫進記錄檔方便除錯
LOG_PATH = data_path("pet_error.log")
try:  # 錯誤記錄超過 1 MB 就換新檔，舊的留一份 pet_error.old.log
    if os.path.getsize(LOG_PATH) > 1024 * 1024:
        os.replace(LOG_PATH, data_path("pet_error.old.log"))
except OSError:
    pass
if sys.stderr is None or not hasattr(sys.stderr, "write"):
    sys.stderr = open(LOG_PATH, "a", encoding="utf-8")
if sys.stdout is None:
    sys.stdout = sys.stderr


def set_dpi_aware():
    if not IS_WIN:
        return
    import ctypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


_MON_CACHE = [0.0, None]


def monitors(root):
    """所有螢幕的可用範圍 [(左, 上, 右, 下), ...]（扣掉各自的工作列），每 3 秒重新讀一次"""
    now = time.time()
    if _MON_CACHE[1] and now - _MON_CACHE[0] < 3:
        return _MON_CACHE[1]
    res = []
    if IS_WIN:
        try:
            import ctypes
            from ctypes import wintypes

            class MONITORINFO(ctypes.Structure):
                _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                            ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

            proto = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HANDLE, wintypes.HDC,
                                       ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

            def cb(hmon, hdc, rect, lp):
                mi = MONITORINFO()
                mi.cbSize = ctypes.sizeof(MONITORINFO)
                if ctypes.windll.user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                    w = mi.rcWork
                    res.append((w.left, w.top, w.right, w.bottom))
                return 1
            ctypes.windll.user32.EnumDisplayMonitors(None, None, proto(cb), 0)
        except Exception:
            traceback.print_exc()
    if not res:
        res = [(0, 0, root.winfo_screenwidth(), root.winfo_screenheight() - 40)]
    _MON_CACHE[:] = [now, res]
    return res


def monitor_at(root, x, y):
    """點 (x, y) 所在的螢幕；不在任何螢幕上時回傳最近的那一個"""
    mons = monitors(root)
    for m in mons:
        if m[0] <= x < m[2] and m[1] <= y < m[3]:
            return m
    return min(mons, key=lambda m: max(m[0] - x, 0, x - m[2] + 1) + max(m[1] - y, 0, y - m[3] + 1))


def monitor_for_x(root, x, foot):
    """左右走到 x 時會踩在哪個螢幕；那裡沒有螢幕就回傳 None（要轉身）"""
    cands = [m for m in monitors(root) if m[0] <= x < m[2]]
    if not cands:
        return None
    return min(cands, key=lambda m: abs(m[3] - foot))


def foreground_app():
    """目前正在前景使用的程式名稱（只支援 Windows）"""
    if not IS_WIN:
        return None
    import ctypes
    from ctypes import wintypes
    hwnd = ctypes.windll.user32.GetForegroundWindow()
    if not hwnd:
        return None
    pid = wintypes.DWORD()
    ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    try:
        name = psutil.Process(pid.value).name()
    except (psutil.Error, ValueError):
        return None
    return name[:-4] if name.lower().endswith(".exe") else name


# --------------------------------------------------------------------------- 只允許開一隻
SHOW_FLAG = data_path("show.request")  # 第二隻啟動時留下這個檔案，請第一隻跳出來
_MUTEX = []


def acquire_single_instance(wait=False):
    """用 Windows 的具名 Mutex 確保同時只有一隻小晶；重新開啟時最多等 10 秒讓舊的關掉"""
    if not IS_WIN:
        return True
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = wintypes.HANDLE
    k32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    deadline = time.time() + (10 if wait else 0)
    while True:
        h = k32.CreateMutexW(None, False, "Local\\HardwareBuddySingleton")
        already = ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS
        if h and not already:
            _MUTEX.append(h)  # 程式結束前都要留著
            return True
        if h:
            k32.CloseHandle(h)
        if time.time() >= deadline:
            return False
        time.sleep(0.3)


# --------------------------------------------------------------------------- 開機自動啟動
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "HardwareBuddy"


def autostart_command():
    """開機時要執行的指令（原始碼版用 pythonw，不會跳黑色視窗）"""
    if FROZEN:
        return f'"{sys.executable}"'
    exe = sys.executable
    if exe.lower().endswith("python.exe"):
        alt = exe[:-len("python.exe")] + "pythonw.exe"
        if os.path.exists(alt):
            exe = alt
    return f'"{exe}" "{os.path.join(BASE, "pet.py")}"'


def autostart_enabled():
    if not IS_WIN:
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return bool(winreg.QueryValueEx(k, RUN_NAME)[0])
    except OSError:
        return False


def set_autostart(on):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except FileNotFoundError:
                pass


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


def short(text, n=20):
    return text if len(text) <= n else text[:n - 1] + "…"


def fmt_duration(sec):
    sec = int(sec)
    if sec < 60:
        return f"{sec} 秒"
    if sec < 3600:
        return f"{sec // 60} 分 {sec % 60} 秒"
    return f"{sec // 3600} 小時 {sec % 3600 // 60} 分"


# --------------------------------------------------------------------------- 分頁資訊卡
class InfoCard:
    def __init__(self, pet):
        self.pet = pet
        self.win = None
        self.tab = "overview"
        self.rows = {}
        self.names = {}
        self.built_version = None

    # ---------------------------------------------------------------- 外框
    def toggle(self):
        self.close() if self.win else self.open()

    def open(self, tab=None):
        if tab:
            self.tab = tab
        if self.win:
            self.switch(self.tab)
            return
        w = tk.Toplevel(self.pet.root)
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        w.configure(bg=CARD_BG)
        outer = tk.Frame(w, bg=CARD_BG, padx=12, pady=10, highlightthickness=1, highlightbackground="#3a4152")
        outer.pack()
        top = tk.Frame(outer, bg=CARD_BG)
        top.pack(fill="x")
        self.title = tk.Label(top, fg=ACCENT, bg=CARD_BG, font=(FONT, 11, "bold"))
        self.title.pack(side="left")
        x = tk.Label(top, text="✕", fg=MUTED, bg=CARD_BG, font=(FONT, 10), cursor="hand2")
        x.pack(side="right")
        x.bind("<Button-1>", lambda e: self.close())
        bar = tk.Frame(outer, bg=CARD_BG)
        bar.pack(fill="x", pady=(6, 8))
        self.tab_btns = {}
        for key, name in TABS:
            b = tk.Label(bar, text=name, font=(FONT, 10), padx=9, pady=3, cursor="hand2")
            b.pack(side="left", padx=(0, 4))
            b.bind("<Button-1>", lambda e, k=key: self.switch(k))
            self.tab_btns[key] = b
        self.body = tk.Frame(outer, bg=CARD_BG)
        self.body.pack(fill="both")
        self.win = w
        self.switch(self.tab)
        self.loop()

    def close(self):
        self.pet.monitor.fast_rank = False
        if self.win:
            self.win.destroy()
            self.win = None

    def switch(self, key):
        self.tab = key
        self.pet.monitor.fast_rank = key == "rank"
        for k, b in self.tab_btns.items():
            on = k == key
            b.configure(bg=ACCENT if on else CARD_BG2, fg="#1f2430" if on else "white")
        self.title.configure(text=f"{self.pet.art.name}的健康檢查")
        self.built_version = None
        self.refresh()

    def loop(self):
        if not self.win:
            return
        try:
            self.refresh()
        except Exception:
            traceback.print_exc()
        self.win.after(1000, self.loop)

    # ---------------------------------------------------------------- 小元件
    def clear(self):
        for c in self.body.winfo_children():
            c.destroy()
        self.rows, self.names = {}, {}

    def label(self, parent, text, fg="white", size=10, bold=False, **grid):
        lb = tk.Label(parent, text=text, fg=fg, bg=CARD_BG, font=(FONT, size, "bold" if bold else "normal"),
                      justify="left", anchor="w")
        lb.grid(sticky="w", **grid)
        return lb

    def button(self, parent, text, cmd, **grid):
        b = tk.Label(parent, text=text, fg="#1f2430", bg=ACCENT, font=(FONT, 9, "bold"), padx=8, pady=2,
                     cursor="hand2")
        b.grid(**grid)
        b.bind("<Button-1>", lambda e: cmd())
        return b

    def bar_row(self, key, r, name, width=110):
        self.names[key] = self.label(self.body, name, MUTED, row=r, column=0, padx=(0, 10))
        c = tk.Canvas(self.body, width=width, height=8, bg="#2d3343", highlightthickness=0)
        c.grid(row=r, column=1, padx=(0, 10), pady=2)
        v = self.label(self.body, "…", row=r, column=2)
        self.rows[key] = (c, v, width)

    def set_bar(self, key, pct, text):
        c, v, width = self.rows[key]
        c.delete("all")
        if pct is not None:
            color = "#4ade80" if pct < 60 else "#facc15" if pct < 85 else "#f87171"
            c.create_rectangle(0, 0, width * max(0, min(pct, 100)) / 100, 8, fill=color, width=0)
        v.configure(text=text)

    # ---------------------------------------------------------------- 分頁切換與更新
    def refresh(self):
        if not self.win:
            return
        p, s = self.pet, self.pet.monitor.snapshot()
        log = p.monitor.device_log
        if self.tab == "advice":
            self.advice_items = advice.build(s, p.monitor, p.errlog, p.battery_health, p.security.checks)
        version = {
            "overview": "o", "rank": "r",
            "advice": tuple(a["title"] for a in getattr(self, "advice_items", [])),
            "disk": (tuple(s["disks"]), p.speedtest_drive, tuple(sorted(p.speed_results.items()))),
            "log": (p.errlog_checked, p.errlog_running),
            "security": (p.security.checked_at, p.security.running, len(p.security.changes),
                         p.security.changes[0] if p.security.changes else None, p.security.learning),
            "device": (tuple(s["usb"]), tuple(s["audio"]), len(log), log[0] if log else None),
        }[self.tab]
        if version != self.built_version:
            self.clear()
            getattr(self, "build_" + self.tab)(s)
            self.built_version = version
        upd = getattr(self, "update_" + self.tab, None)
        if upd:
            upd(s)
        p.place_near(self.win, above=True)

    # 總覽
    def build_overview(self, s):
        for i, (k, n) in enumerate([("cpu", "CPU"), ("mem", "記憶體"), ("gpu", "GPU"), ("temp", "溫度"),
                                    ("net", "網路"), ("bat", "電池"), ("disk", "磁碟")]):
            self.bar_row(k, i, n, 90)

    def update_overview(self, s):
        self.set_bar("cpu", s["cpu"], f"{s['cpu']:.0f}%")
        self.set_bar("mem", s["mem"], f"{s['mem']:.0f}%（{gb(s['mem_used'])} / {gb(s['mem_total'])} GB）")
        g, t = s["gpu"], s["temp"]
        self.set_bar("gpu", g, f"{g:.0f}%" if g is not None else "讀取中或不支援")
        self.set_bar("temp", t, f"{t:.0f}°C" if t is not None else "需開啟 LibreHardwareMonitor")
        if s["online"]:
            self.set_bar("net", None, f"↓ {fmt_speed(s['down'])}   ↑ {fmt_speed(s['up'])}")
        else:
            self.set_bar("net", None, "⚠ 網路斷線中")
        b = s["battery"]
        self.set_bar("bat", None if b is None else 100 - b,
                     "沒有電池" if b is None else f"{b:.0f}%" + ("（充電中）" if s["plugged"] else ""))
        if s["disks"]:
            m, pct, free, _ = max(s["disks"], key=lambda d: d[1])
            self.set_bar("disk", pct, f"{m} 用了 {pct:.0f}%（剩 {free} GB）")
        else:
            self.set_bar("disk", None, "讀取中…")

    # 建議
    def build_advice(self, s):
        items = getattr(self, "advice_items", [])
        if not items:
            self.label(self.body, "✔ 目前沒有需要改善的地方，電腦狀態很好！", "#4ade80", row=0, column=0)
            self.label(self.body, "記憶體、CPU、溫度、磁碟、錯誤紀錄、電池都在正常範圍。", "#6b7387", 8, row=1, column=0,
                       pady=(4, 0))
            return
        r = 0
        for a in items[:5]:
            color = "#f87171" if a["level"] == "warn" else "#facc15"
            f = tk.Frame(self.body, bg=CARD_BG2, padx=10, pady=7)
            f.grid(row=r, column=0, sticky="we", pady=3)
            tk.Label(f, text=("⚠ " if a["level"] == "warn" else "💡 ") + a["title"], fg=color, bg=CARD_BG2,
                     font=(FONT, 10, "bold"), wraplength=330, justify="left").pack(anchor="w")
            tk.Label(f, text=a["why"], fg=MUTED, bg=CARD_BG2, font=(FONT, 9), wraplength=330,
                     justify="left").pack(anchor="w", pady=(2, 3))
            for i, st in enumerate(a["steps"], 1):
                tk.Label(f, text=f"{i}. {st}", fg="white", bg=CARD_BG2, font=(FONT, 9), wraplength=320,
                         justify="left").pack(anchor="w")
            r += 1
        if len(items) > 5:
            self.label(self.body, f"……還有 {len(items) - 5} 則，先處理上面的吧", MUTED, 9, row=r, column=0)
            r += 1
        self.label(self.body, "小晶只提供建議，不會自動幫你關程式或改設定", "#6b7387", 8, row=r, column=0, pady=(4, 0))

    # 資安
    def build_security(self, s):
        sec, p = self.pet.security, self.pet
        if not IS_WIN:
            self.label(self.body, "資安檢查只支援 Windows", row=0, column=0)
            return
        r = 0
        self.label(self.body, "基本防護", ACCENT, 10, True, row=r, column=0, columnspan=3)
        r += 1
        if sec.running and not sec.checks:
            self.label(self.body, "檢查中，請稍候……", MUTED, 9, row=r, column=0, columnspan=3)
            r += 1
        elif not sec.checks:
            self.label(self.body, "還沒檢查過", MUTED, 9, row=r, column=0, columnspan=3)
            r += 1
        for c in sec.checks:
            icon, color = {True: ("✔", "#4ade80"), False: ("✘", "#f87171")}.get(c["ok"], ("–", MUTED))
            self.label(self.body, f"{icon} {c['name']}", color, 9, True, row=r, column=0, padx=(0, 10))
            self.label(self.body, c["detail"], "white", 9, row=r, column=1, columnspan=2)
            r += 1
        self.label(self.body, "變化監控", ACCENT, 10, True, row=r, column=0, columnspan=3, pady=(8, 0))
        r += 1
        if sec.learning:
            left = int((sec.base["created"] + 1800 - time.time()) / 60) + 1
            self.label(self.body, f"學習中（還要約 {left} 分鐘）：先記住目前的開機程式和連網程式，\n學完之後有新東西出現才會通知你。",
                       MUTED, 9, row=r, column=0, columnspan=3)
            r += 1
        if not sec.net_ok:
            self.label(self.body, "讀不到網路連線資訊（可能需要系統管理員權限）", MUTED, 8, row=r, column=0, columnspan=3)
            r += 1
        if not sec.changes and not sec.learning:
            self.label(self.body, "✔ 沒有發現新的開機程式、連網程式或開放連線埠", "#4ade80", 9, row=r, column=0,
                       columnspan=3)
            r += 1
        for t, text in sec.changes[:6]:
            self.label(self.body, t, MUTED, 9, row=r, column=0, padx=(0, 8))
            self.label(self.body, short(text, 30), "white", 9, row=r, column=1, columnspan=2)
            r += 1
        bar = tk.Frame(self.body, bg=CARD_BG)
        bar.grid(row=r, column=0, columnspan=3, sticky="w", pady=(8, 0))
        for text, cmd in (("重新檢查", p.run_security_check), ("目前狀態都是正常的", p.reset_security_baseline)):
            b = tk.Label(bar, text=text, fg="#1f2430", bg=ACCENT, font=(FONT, 9, "bold"), padx=8, pady=2,
                         cursor="hand2")
            b.pack(side="left", padx=(0, 6))
            b.bind("<Button-1>", lambda e, f=cmd: f())
        if sec.checked_at:
            self.label(self.body, f"上次檢查：{time.strftime('%m/%d %H:%M', time.localtime(sec.checked_at))}"
                       "　小晶只會提醒，不會幫你改任何設定", "#6b7387", 8, row=r + 1, column=0, columnspan=3,
                       pady=(4, 0))

    # 排行
    def build_rank(self, s):
        self.label(self.body, "最耗 CPU", ACCENT, 10, True, row=0, column=0, columnspan=3)
        for i in range(5):
            self.bar_row(f"c{i}", 1 + i, "", 90)
        self.label(self.body, "最耗記憶體", ACCENT, 10, True, row=6, column=0, columnspan=3, pady=(8, 0))
        for i in range(5):
            self.bar_row(f"m{i}", 7 + i, "", 90)
        self.label(self.body, "連網最多的程式", ACCENT, 10, True, row=12, column=0, columnspan=3, pady=(8, 0))
        for i in range(5):
            self.bar_row(f"n{i}", 13 + i, "", 90)
        self.label(self.body, "打開這頁時每 3 秒更新；同名程式會合併計算\n連網只看連線數和對方位址，不看傳輸內容", "#6b7387", 8,
                   row=18, column=0, columnspan=3, pady=(6, 0))

    def update_rank(self, s):
        total = s["mem_total"] or 1
        for prefix, items, fmt in (("c", s["top_cpu"], lambda v: (v, f"{v:.1f}%")),
                                   ("m", s["top_mem"], lambda v: (v / total * 100, fmt_bytes(v)))):
            for i in range(5):
                key = f"{prefix}{i}"
                if i < len(items):
                    name, val = items[i]
                    pct, text = fmt(val)
                    self.names[key].configure(text=short(name, 18), fg="white")
                    self.set_bar(key, pct, text)
                else:
                    self.names[key].configure(text="")
                    self.set_bar(key, None, "")
        nets = s.get("top_net") or []
        top = max((k for _, k, _ in nets), default=1)
        for i in range(5):
            key = f"n{i}"
            if i < len(nets):
                name, k, ip = nets[i]
                self.names[key].configure(text=short(name, 18), fg="white")
                self.set_bar(key, k / top * 100, f"{k} 條連線（{ip}）")
            else:
                self.names[key].configure(text="（沒有）" if i == 0 else "", fg=MUTED)
                self.set_bar(key, None, "")

    # 硬碟
    def build_disk(self, s):
        p = self.pet
        if not s["disks"]:
            self.label(self.body, "讀取中…", row=0, column=0)
            return
        r = 0
        for m, pct, free, removable in s["disks"]:
            f = tk.Frame(self.body, bg=CARD_BG2, padx=8, pady=6)
            f.grid(row=r, column=0, columnspan=3, sticky="we", pady=3)
            tk.Label(f, text=f"{m}{'（卸除式）' if removable else ''}", fg="white", bg=CARD_BG2,
                     font=(FONT, 10, "bold")).grid(row=0, column=0, sticky="w")
            c = tk.Canvas(f, width=120, height=8, bg="#1f2430", highlightthickness=0)
            c.grid(row=0, column=1, padx=8)
            color = "#4ade80" if pct < 60 else "#facc15" if pct < 90 else "#f87171"
            c.create_rectangle(0, 0, 120 * pct / 100, 8, fill=color, width=0)
            tk.Label(f, text=f"剩 {free} GB", fg=MUTED, bg=CARD_BG2, font=(FONT, 9)).grid(row=0, column=2, sticky="w")
            if p.speedtest_drive == m:
                lb = tk.Label(f, text=f"測速中… {p.speedtest_pct}%", fg=ACCENT, bg=CARD_BG2, font=(FONT, 9))
                lb.grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))
                self.rows["progress"] = lb
            else:
                res = p.speed_results.get(m)
                txt = f"寫入 {res[0]:,.0f} MB/s ・ 讀取 {res[1]:,.0f} MB/s" if res else "尚未測速"
                tk.Label(f, text=txt, fg=MUTED, bg=CARD_BG2, font=(FONT, 9)).grid(row=1, column=0, columnspan=2,
                                                                                   sticky="w", pady=(4, 0))
                if not p.speedtest_drive:
                    b = tk.Label(f, text="測速", fg="#1f2430", bg=ACCENT, font=(FONT, 9, "bold"), padx=8,
                                 cursor="hand2")
                    b.grid(row=1, column=2, sticky="e", pady=(4, 0))
                    b.bind("<Button-1>", lambda e, mm=m: p.start_speedtest(mm))
            r += 1
        self.label(self.body, "測速會寫入再讀取 512 MB 暫存檔，測完自動刪除", "#6b7387", 8, row=r, column=0,
                   columnspan=3, pady=(4, 0))

    def update_disk(self, s):
        lbl = self.rows.get("progress")
        if lbl and self.pet.speedtest_drive:
            lbl.configure(text=f"測速中… {self.pet.speedtest_pct}%")

    # 紀錄
    def build_log(self, s):
        p = self.pet
        if not IS_WIN:
            self.label(self.body, "錯誤紀錄檢查只支援 Windows", row=0, column=0)
            return
        if p.errlog_running:
            self.label(self.body, "檢查中，請稍候……", row=0, column=0)
            return
        ev = p.errlog or []
        if p.errlog is None:
            self.label(self.body, "還沒檢查過", MUTED, row=0, column=0)
        elif not ev:
            self.label(self.body, "✔ 最近 7 天沒有藍屏、意外關機或硬碟錯誤", "#4ade80", row=0, column=0, columnspan=2)
        else:
            self.label(self.body, f"最近 7 天有 {len(ev)} 筆需要注意的紀錄：", "#f87171", 10, True, row=0, column=0,
                       columnspan=2)
            for i, (t, what) in enumerate(ev[:8]):
                self.label(self.body, t, MUTED, 9, row=1 + i, column=0, padx=(0, 10))
                self.label(self.body, what, "white", 9, row=1 + i, column=1)
            if len(ev) > 8:
                self.label(self.body, f"……還有 {len(ev) - 8} 筆", MUTED, 9, row=9, column=0, columnspan=2)
            self.label(self.body, "偶爾一次可能是停電或強制關機；\n經常出現就要檢查電源、散熱或硬碟。", "#6b7387", 8,
                       row=10, column=0, columnspan=2, pady=(6, 0))
        if p.errlog_checked:
            self.label(self.body, f"上次檢查：{time.strftime('%m/%d %H:%M', time.localtime(p.errlog_checked))}",
                       "#6b7387", 8, row=11, column=0, pady=(6, 0))
        self.button(self.body, "重新檢查", p.run_errlog_check, row=11, column=1, sticky="e", pady=(6, 0))

    # 裝置
    def build_device(self, s):
        r = 0
        self.label(self.body, "USB 裝置", ACCENT, 10, True, row=r, column=0, columnspan=2)
        r += 1
        usb = s["usb"] if IS_WIN else []
        if not IS_WIN:
            self.label(self.body, "只支援 Windows", MUTED, 9, row=r, column=0)
            r += 1
        for n in usb[:8]:
            self.label(self.body, "・" + short(n, 34), "white", 9, row=r, column=0, columnspan=2)
            r += 1
        if IS_WIN and not usb:
            self.label(self.body, "（讀取中或沒有）", MUTED, 9, row=r, column=0)
            r += 1
        if len(usb) > 8:
            self.label(self.body, f"……共 {len(usb)} 個", MUTED, 9, row=r, column=0)
            r += 1
        self.label(self.body, "音訊裝置（已接上）", ACCENT, 10, True, row=r, column=0, columnspan=2, pady=(8, 0))
        r += 1
        for typ, n in (s["audio"] or [])[:6]:
            self.label(self.body, f"・[{typ}] " + short(n, 30), "white", 9, row=r, column=0, columnspan=2)
            r += 1
        if not s["audio"]:
            self.label(self.body, "（讀取中或沒有）", MUTED, 9, row=r, column=0)
            r += 1
        self.label(self.body, "最近插拔", ACCENT, 10, True, row=r, column=0, columnspan=2, pady=(8, 0))
        r += 1
        log = self.pet.monitor.device_log[:6]
        if not log:
            self.label(self.body, "（程式開啟後還沒有插拔紀錄）", MUTED, 9, row=r, column=0, columnspan=2)
        for t, act, typ, n in log:
            self.label(self.body, f"{t} {act}", "#4ade80" if act == "插入" else "#f87171", 9, row=r, column=0,
                       padx=(0, 8))
            self.label(self.body, f"{typ}：{short(n, 24)}", "white", 9, row=r, column=1)
            r += 1


# --------------------------------------------------------------------------- 角色共用的行為
class Actor:
    """一個會動的角色視窗：動作決定、繪圖、走動、拖曳、對話泡泡。主角和夥伴共用。"""

    def init_actor(self, win, art, size, x, y):
        self.win, self.art, self.size, self.x, self.y = win, art, size, x, y
        win.overrideredirect(True)
        win.configure(bg=KEY)
        if IS_WIN:
            win.attributes("-transparentcolor", KEY)
        self.label = tk.Label(win, bd=0, bg=KEY, highlightthickness=0, cursor="hand2")
        self.label.pack()
        self.state, self.prop, self.phase, self.dir = "walk", None, 0, -1
        self.behavior_until = self.happy_until = 0.0
        self.action, self.action_prop, self.action_until = None, None, 0.0
        self.low_since = None
        self.blink = False
        self.dragging = self.drag_moved = False
        self.bubble, self.bubble_lbl, self.bubble_token, self.bubble_click = None, None, 0, None
        self.speedtest_drive = None
        self.target_x, self.on_arrive, self.speed_boost = None, None, 0
        self._hover_job, self._click_n, self._click_job = None, 0, None
        self.label.bind("<Enter>", self.on_enter)
        self.label.bind("<Leave>", self.on_leave)
        self.label.bind("<ButtonPress-1>", self.on_press)
        self.label.bind("<B1-Motion>", self.on_drag)
        self.label.bind("<ButtonRelease-1>", self.on_release)
        self._move()

    # 子類別可以覆寫
    def can_wander(self):
        return True

    def bubble_above(self):
        return True

    def on_click(self):
        pass

    def on_drag_end(self):
        pass

    # ----------------------------------------------------------------- 位置
    def _move(self):
        self.win.geometry(f"{self.size}x{self.size}+{int(self.x)}+{int(self.y)}")

    def place_near(self, win, above=True):
        """把資訊卡 / 泡泡放在角色旁邊，不超出螢幕"""
        win.update_idletasks()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
        wa = monitor_at(self.root, self.x + self.size / 2, self.y + self.size / 2)
        if above:
            x = self.x + self.size / 2 - w / 2
            y = self.y - h - 6
            if y < wa[1]:
                y = self.y + self.size + 6
        else:  # 資訊卡打開時，泡泡改放旁邊
            x = self.x - w - 6
            if x < wa[0]:
                x = self.x + self.size + 6
            y = self.y + self.size - h
        x = max(wa[0], min(x, wa[2] - w))
        y = max(wa[1], min(y, wa[3] - h))
        win.geometry(f"+{int(x)}+{int(y)}")

    def walk_step(self, step):
        """左右走一步；可以走到相鄰的螢幕，走到沒有螢幕的地方就轉身"""
        foot = self.y + self.size
        cur = monitor_at(self.root, self.x + self.size / 2, foot - 1)
        nx = self.x + step * self.dir
        lead = nx + (self.size if self.dir > 0 else 0)  # 前進方向那一側的邊緣
        nxt = monitor_for_x(self.root, lead - (1 if self.dir > 0 else 0), foot)
        if nxt is None:
            self.dir *= -1
            return
        self.x = nx
        center = monitor_for_x(self.root, self.x + self.size / 2, foot)
        if center and center != cur and abs(foot - cur[3]) < 40:  # 原本踩在工作列上，換螢幕後也踩在工作列上
            self.y = center[3] - self.size
        if center:
            self.y = max(center[1], min(self.y, center[3] - self.size))
        self._move()

    def do_action(self, state, seconds, prop=None):
        """暫時做某個動作（揮手、拿放大鏡……）"""
        self.action, self.action_prop, self.action_until = state, prop, time.time() + seconds
        self.low_since = None

    # ----------------------------------------------------------------- 動作決定
    def decide_state(self, s):
        now = time.time()
        cpu, mem = s["cpu"], s["mem"]
        self.low_since = (self.low_since or now) if cpu < 8 else None
        if now < self.happy_until:
            return "happy"
        if self.state in ("sleep", "yawn") and cpu >= 15:
            self.say("嗯？有事要忙了嗎！", 2500)
            self.state, self.behavior_until = "walk", now + 4
        if cpu >= 50:
            return "run"
        if mem >= 85:
            return "pant"
        if self.low_since and now - self.low_since > 90:
            if self.state == "sleep":
                return "sleep"
            if self.state == "yawn":
                return "sleep" if now >= self.behavior_until else "yawn"
            self.behavior_until = now + 2.2
            return "yawn"
        if self.state not in ("walk", "stand") or now >= self.behavior_until:
            self.behavior_until = now + random.uniform(3, 8)
            nxt = random.choice(["walk", "walk", "stand"])
            if nxt == "walk" and random.random() < 0.4:
                self.dir *= -1
            return nxt
        return self.state

    def decide(self, s):
        """回傳 (動作, 道具)；優先順序：被點 > 暫時動作 > 測速 > 斷線 > 一般狀態"""
        now = time.time()
        if now < self.happy_until:
            return "happy", None
        if self.action and now < self.action_until:
            return self.action, self.action_prop
        self.action = None
        if self.speedtest_drive:
            return "run", "disk"
        if not s["online"]:
            return "worried", "question"
        return self.decide_state(s), None

    def is_free(self):
        """沒有在做特別的事（可以跟夥伴打招呼）"""
        return (not self.dragging and not self.prop and not self.action and time.time() >= self.happy_until
                and self.state in ("walk", "stand", "run", "pant"))

    # ----------------------------------------------------------------- 一格動畫
    def render(self, s):
        """決定動作、走動、換圖；回傳 (下一格的間隔毫秒, 流汗, 髮夾亮度)"""
        new, prop = self.decide(s)
        if new != self.state or prop != self.prop:
            self.state, self.prop, self.phase = new, prop, 0
        else:
            self.phase = (self.phase + 1) % FRAMES
        cpu, temp = s["cpu"], s["temp"]
        sweat = cpu >= 85 or (temp is not None and temp >= 80)
        self.blink = self.state in ("stand", "worried") and random.random() < 0.08

        interval = {"happy": 140, "wave": 180, "walk": 170, "stand": 260, "worried": 300, "pant": 150,
                    "yawn": 550, "sleep": 600}.get(self.state, 200)
        if self.state == "run":
            interval = 90 if self.prop == "disk" else int(max(55, 200 - (cpu - 50) * 2.9))

        if self.target_x is not None and not self.dragging:  # 走向指定位置
            if abs(self.target_x - self.x) <= 4:
                self.target_x, cb = None, self.on_arrive
                self.on_arrive = None
                if cb:
                    cb()
            else:
                self.dir = 1 if self.target_x > self.x else -1
                self.x += min(3, abs(self.target_x - self.x)) * self.dir
                self._move()
        elif self.visible and not self.dragging and self.can_wander() and not self.prop:
            step = {"walk": 2, "pant": 1, "run": 3 + cpu / 20 + self.speed_boost}.get(self.state, 0)
            if step:
                self.walk_step(step)

        glow = 0 if cpu < 30 else 1 if cpu < 70 else 2  # 小晶的 CPU 髮夾亮度
        img = self.art.pet_frame(self.state, self.phase, sweat, self.blink, self.dir < 0, self.size, glow,
                                 self.prop)
        self._photo = ImageTk.PhotoImage(img)
        self.label.configure(image=self._photo)
        if self.bubble:
            self.place_near(self.bubble, above=self.bubble_above())
        return interval, sweat, glow

    # ----------------------------------------------------------------- 對話泡泡
    def say(self, text, ms=5000, on_click=None):
        """顯示對話泡泡；已有泡泡時直接換文字"""
        self.bubble_token += 1
        token = self.bubble_token
        self.bubble_click = on_click
        if self.bubble is None:
            b = tk.Toplevel(self.root)
            b.overrideredirect(True)
            b.attributes("-topmost", True)
            self.bubble_lbl = tk.Label(b, bg="#fffbea", fg="#3b2f1e", font=(FONT, 10), padx=10, pady=6,
                                       wraplength=260, justify="left", highlightthickness=1,
                                       highlightbackground="#e0c98a", cursor="hand2")
            self.bubble_lbl.pack()
            self.bubble_lbl.bind("<Button-1>", lambda e: self._bubble_clicked())
            self.bubble = b
        self.bubble_lbl.configure(text=text + ("\n（點這裡看詳細）" if on_click else ""))
        self.place_near(self.bubble, above=self.bubble_above())
        if not self.visible:
            self.bubble.withdraw()
        self.root.after(ms, lambda: self._close_bubble(token))

    def _bubble_clicked(self):
        cb = self.bubble_click
        self._close_bubble(self.bubble_token)
        if cb:
            cb()

    def _close_bubble(self, token):
        if token != self.bubble_token or not self.bubble:
            return
        try:
            self.bubble.destroy()
        except tk.TclError:
            pass
        self.bubble = self.bubble_lbl = None

    # ----------------------------------------------------------------- 你跟角色的互動
    def on_enter(self, e):
        """滑鼠停在角色身上 1.2 秒 = 摸頭"""
        if self._hover_job is None:
            self._hover_job = self.win.after(1200, self._petted)

    def on_leave(self, e):
        if self._hover_job is not None:
            self.win.after_cancel(self._hover_job)
            self._hover_job = None

    def _petted(self):
        self._hover_job = None
        if self.dragging or self.state == "sleep":
            return
        self.happy_until = time.time() + 1.6
        self.low_since = None
        self.say(random.choice(dialogue.PET_LINES), 2500)

    def poked(self):
        """連點 3 下 = 戳她"""
        self.happy_until = 0
        self.do_action("worried", 2.5)
        self.say(random.choice(dialogue.POKE_LINES), 2500)

    def turn_around(self):
        """雙擊 = 轉身往反方向走"""
        self.dir *= -1
        self.action = None
        self.low_since = None
        if self.state in ("sleep", "yawn"):
            self.state = "stand"
        self.behavior_until = time.time() + 5  # 5 秒內不會又隨機轉回來
        if random.random() < 0.4:
            self.say(random.choice(dialogue.TURN_LINES), 1500)

    def _resolve_clicks(self):
        n, self._click_n, self._click_job = self._click_n, 0, None
        if n >= 3:
            self.poked()
        elif n == 2:
            self.turn_around()
        else:
            self.happy_until = time.time() + 1.2
            self.low_since = None
            self.on_click()

    # ----------------------------------------------------------------- 滑鼠
    def on_press(self, e):
        self.dragging, self.drag_moved = True, False
        self._off = (e.x_root - self.x, e.y_root - self.y)
        self._start = (e.x_root, e.y_root)

    def on_drag(self, e):
        if abs(e.x_root - self._start[0]) + abs(e.y_root - self._start[1]) > 4:
            self.drag_moved = True
        if self.drag_moved:
            self.x, self.y = e.x_root - self._off[0], e.y_root - self._off[1]
            self._move()

    def on_release(self, e):
        self.dragging = False
        if self.drag_moved:
            self.on_drag_end()
        else:  # 等一下看是單擊、雙擊還是連點三下
            self._click_n += 1
            if self._click_job:
                self.win.after_cancel(self._click_job)
            self._click_job = self.win.after(280, self._resolve_clicks)


# --------------------------------------------------------------------------- 夥伴
class Buddy(Actor):
    """跟主角一起在桌面上走動的夥伴"""

    def __init__(self, pet, character):
        self.pet, self.root = pet, pet.root
        wa = monitor_at(pet.root, pet.x + pet.size / 2, pet.y + pet.size - 1)
        x = pet.x - 260 if pet.x - 260 > wa[0] else pet.x + 260
        win = tk.Toplevel(pet.root)
        win.attributes("-topmost", pet.var_top.get())
        self.init_actor(win, CritterArt(BASE, KEY_RGB, character), pet.size, x, pet.y)
        self.dir = 1 if x < pet.x else -1
        self.label.bind("<Button-3>", self.on_menu)
        self.menu = tk.Menu(self.root, tearoff=0, font=(FONT, 10))
        self.menu.add_command(label="打招呼", command=lambda: self.pet.meet(force=True))
        self.menu.add_command(label="請夥伴先回去", command=lambda: self.pet.set_buddy(False))
        self.alive = True
        self.root.after(900, lambda: self.say(f"我是{self.art.name}，我也來幫忙了！", 4000))
        self.loop()

    @property
    def visible(self):
        return self.pet.visible

    def can_wander(self):
        return self.pet.var_wander.get()

    def on_click(self):
        if self.pet.buddy is self and abs(self.x - self.pet.x) < self.size * 1.4 \
                and abs(self.y - self.pet.y) < self.size * 0.7:
            self.happy_until = 0
            self.pet.meet(force=True)  # 主角就在旁邊：直接打招呼
            return
        s = self.pet.monitor.snapshot()
        self.say(dialogue.fill(random.choice(dialogue.BUDDY_CLICK), s), 4000)

    def on_drag_end(self):
        self.pet.check_meeting()

    def on_menu(self, e):
        try:
            self.menu.tk_popup(e.x_root, e.y_root)
        finally:
            self.menu.grab_release()

    def loop(self):
        if not self.alive:
            return
        interval = 200
        try:
            interval, _, _ = self.render(self.pet.monitor.snapshot())
        except Exception:
            traceback.print_exc()
        self.win.after(interval, self.loop)

    def buddy_alive_say(self, text, ms=3500):
        if self.alive:
            self.say(text, ms)

    def destroy(self):
        self.alive = False
        self._close_bubble(self.bubble_token)
        self.win.destroy()


# --------------------------------------------------------------------------- 主角
class Pet(Actor):
    def __init__(self):
        set_dpi_aware()
        self.root = tk.Tk()
        self.root.title("硬體小管家")
        self.settings = load_settings()
        self.size = int(self.settings["size"])
        self.monitor = Monitor()
        self.monitor.start()
        self.q = queue.Queue()  # 背景執行緒要改畫面時，丟進這裡由主執行緒執行
        r = self.root
        r.attributes("-topmost", bool(self.settings["topmost"]))
        sx, sy = self.settings["x"], self.settings["y"]
        if sx is None or sy is None:  # 第一次執行：主螢幕右下角
            wa = monitors(r)[0]
            x, y = wa[2] - self.size - 160, wa[3] - self.size
        else:  # 回到上次的位置；那個螢幕不見了就放到最近的螢幕
            wa = monitor_at(r, sx + self.size / 2, sy + self.size / 2)
            x, y = sx, sy
        x = max(wa[0], min(x, wa[2] - self.size))
        y = max(wa[1], min(y, wa[3] - self.size))
        self.init_actor(r, CritterArt(BASE, KEY_RGB, self.settings.get("character", "xiaojing")), self.size, x, y)

        self.visible = True
        self.alert_last = {}
        self.last_alert_check = self.last_tray = self.last_title = 0.0
        self.up_high_since = None  # 閒置時上傳量一直很高的開始時間
        # 測速 / 錯誤紀錄狀態
        self.speedtest_pct, self.speed_results = 0, {}
        self.errlog, self.errlog_checked, self.errlog_running = None, 0.0, False
        self.battery_health = None
        self.card = InfoCard(self)
        self.buddy, self.meet_cooldown, self.last_bump = None, time.time() + 5, 0.0
        # 其他程式的桌面小人物（例如 UsageBuddy 的小額）
        self.pals, self.pal_cooldown, self.pal_bump = PalsLink(self.art.name), {}, 0.0
        self.security = SecurityMonitor(DATA_DIR)
        if IS_WIN:
            threading.Thread(target=self.security_loop, daemon=True).start()

        self.label.bind("<Button-3>", self.on_menu)
        self.build_menu()

        self.tray = None
        self.setup_tray()
        threading.Thread(target=self.check_battery_health, daemon=True).start()

        r.after(50, self.tick)
        r.after(100, self.poll_queue)
        r.after(1000, self.check_show_request)
        r.after(900, lambda: self.say(dialogue.greeting(self.art.name) + "\n點我看狀態，右鍵有更多功能。", 7000))
        self.timed_done, self.active_since, self.last_time_check = set(), time.time(), 0.0
        self.fg_app, self.fg_since, self.fg_seen = None, time.time(), time.time()  # 同一個程式用多久
        if IS_WIN:
            r.after(20000, lambda: self.run_errlog_check(auto=True))
        r.after(600, self.pals_step)
        # 程式更新偵測（原始碼版才需要；exe 版要重新打包）
        self.code_mtime, self.code_pending, self.code_notified = self.code_version(), None, None
        if not FROZEN:
            r.after(60000, self.check_code_update)
        if self.settings.get("buddy"):
            r.after(1500, lambda: self.set_buddy(True))

    # ----------------------------------------------------------------- 基本
    def save_settings(self):
        self.settings.update(size=self.size, x=int(self.x), y=int(self.y), wander=self.var_wander.get(),
                             topmost=self.var_top.get(), character=self.art.character,
                             buddy=self.buddy is not None, meet=self.var_meet.get(),
                             same_app_min=int(self.var_same_app.get()))
        try:
            with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
                json.dump(self.settings, f, ensure_ascii=False, indent=2)
        except OSError:
            pass

    def poll_queue(self):
        try:
            while True:
                self.q.get_nowait()()
        except queue.Empty:
            pass
        except Exception:
            traceback.print_exc()
        self.root.after(100, self.poll_queue)

    # ----------------------------------------------------------------- 動畫主迴圈
    def tick(self):
        interval = 200
        try:
            s = self.monitor.snapshot()
            for ev in self.monitor.pop_events():
                self.handle_event(ev, s)
            interval, sweat, glow = self.render(s)
            self.check_meeting()

            now = time.time()
            if self.tray:
                if now - self.last_tray >= interval / 1000:
                    self.tray.icon = self.art.tray_frame(self.state, self.phase, sweat, glow, self.prop)
                    self.last_tray = now
                if now - self.last_title >= 2:
                    net = "" if s["online"] else "｜網路斷線"
                    self.tray.title = f"{self.art.name}｜CPU {s['cpu']:.0f}%｜RAM {s['mem']:.0f}%{net}"
                    self.last_title = now
            if now - self.last_alert_check >= 5:
                self.check_alerts(s)
                self.last_alert_check = now
            if now - self.last_time_check >= 30:
                self.check_time(s)
                self.last_time_check = now
        except Exception:
            traceback.print_exc()
        self.root.after(interval, self.tick)

    # ----------------------------------------------------------------- 時間相關
    @staticmethod
    def idle_seconds():
        """使用者多久沒碰鍵盤滑鼠（只支援 Windows）"""
        if not IS_WIN:
            return 0
        import ctypes

        class LII(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
        li = LII()
        li.cbSize = ctypes.sizeof(LII)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li)):
            return 0
        return (ctypes.windll.kernel32.GetTickCount() - li.dwTime) / 1000

    def check_same_app(self, s):
        """同一個程式連續用太久 → 提醒休息。短暫切到別的視窗（2 分鐘內）不會重新計算"""
        limit = int(self.var_same_app.get())
        now = time.time()
        if limit <= 0 or not IS_WIN:
            return
        if self.idle_seconds() > 300:  # 離開電腦超過 5 分鐘，重新計算
            self.fg_app, self.fg_since, self.fg_seen = None, now, now
            return
        app = foreground_app()
        if not app or app.lower() in dialogue.IGNORE_APPS:
            return
        if app == self.fg_app:
            self.fg_seen = now
        elif self.fg_app is None or now - self.fg_seen > 120:
            self.fg_app, self.fg_since, self.fg_seen = app, now, now
        if self.fg_app and now - self.fg_since >= limit * 60:
            mins = int((now - self.fg_since) / 60)
            name = dialogue.APP_NAMES.get(self.fg_app, self.fg_app)
            self.fg_since = now  # 再過同樣時間才會再提醒
            self.active_since = now  # 避免緊接著又跳「連續用電腦」的提醒
            self.do_action("wave", 3)
            self.notify(random.choice(dialogue.SAME_APP_LINES).format(app=name, mins=mins), 12000)
            self.buddy_reply(["我陪你一起休息～", "對呀，眼睛要休息！"])

    def check_time(self, s):
        lt = time.localtime()
        for h, m, text in dialogue.TIMED:  # 定時提醒，每天一次
            key = (lt.tm_yday, h, m)
            if key not in self.timed_done and (lt.tm_hour, lt.tm_min) >= (h, m) and lt.tm_hour == h:
                self.timed_done.add(key)
                self.happy_until = time.time() + 1.2
                self.notify(text, 8000)
        # 連續使用太久提醒休息（離開超過 5 分鐘就重新計算）
        if self.idle_seconds() > 300:
            self.active_since = time.time()
        self.check_same_app(s)
        mins = (time.time() - self.active_since) / 60
        if mins >= dialogue.REST_MINUTES:
            self.active_since = time.time()
            self.do_action("wave", 3)
            self.notify(dialogue.fill(random.choice(dialogue.REST_LINES), dict(s, mins=int(mins))), 10000)
            self.buddy_reply(["一起伸個懶腰～", "我也要休息一下！"])

    # Actor 的覆寫
    def can_wander(self):
        return self.var_wander.get()

    def bubble_above(self):
        return not self.card.win

    def on_click(self):
        if not self.greet_nearby():
            self.card.toggle()

    def on_drag_end(self):
        self.save_settings()
        self.check_meeting()
        self.pals_tick()  # 放開的瞬間就檢查有沒有碰到其他小人物

    def greet_nearby(self):
        """點她時，旁邊如果有朋友就馬上打招呼（不用等冷卻）；有打招呼回傳 True"""
        b = self.buddy
        if b and abs(self.x - b.x) < self.size * 1.4 and abs(self.y - b.y) < self.size * 0.7:
            self.happy_until = 0
            self.meet(force=True)
            return True
        s = self.monitor.snapshot()
        for o in self.pals.others():
            ow = float(o["w"])
            ocx = float(o["x"]) + ow / 2
            near = abs(ocx - (self.x + self.size / 2)) < (self.size + ow) / 2 * 1.4
            same_row = abs((float(o["y"]) + float(o["h"])) - (self.y + self.size)) < self.size * 0.7
            if near and same_row:
                self.happy_until = 0
                self.greet_pal(o, s, ocx)
                return True
        return False

    # ----------------------------------------------------------------- 夥伴
    def set_buddy(self, on):
        if on and not self.buddy:
            other = next(k for k in CHARACTERS if k != self.art.character)
            self.buddy = Buddy(self, other)
            if not self.visible:
                self.buddy.win.withdraw()
        elif not on and self.buddy:
            b = self.buddy
            b.do_action("wave", 1.5)
            b.say("那我先回去囉，掰掰～", 1500)
            self.buddy = None
            self.root.after(1600, b.destroy)
        self.var_buddy.set(self.buddy is not None)
        self.save_settings()

    def check_meeting(self):
        b = self.buddy
        if not b or not self.visible:
            return
        # 主角睡著了，夥伴走過來一起睡
        if (self.state == "sleep" and b.target_x is None and not b.dragging and b.state != "sleep"
                and abs(self.x - b.x) > self.size * 0.9):
            side = -1 if b.x < self.x else 1
            b.target_x = self.x + side * self.size * 0.75
            b.on_arrive = lambda: self._sleep_beside(b)
            return
        if abs(self.y - b.y) >= self.size * 0.7:  # 不在同一個高度，不會碰到
            return
        gap = abs(self.x - b.x)
        dist = MEET_LEVELS.get(self.var_meet.get(), MEET_LEVELS["普通"])[1]
        if time.time() >= self.meet_cooldown and gap < self.size * dist and self.is_free() and b.is_free():
            self.meet()
            return
        # 不能打招呼的時候（冷卻中、其中一隻在忙）：碰到就各自轉身，不會穿過去
        if gap < self.size * 0.75 and b.target_x is None and not self.dragging and not b.dragging:
            bumped = False
            for a, o in ((self, b), (b, self)):
                away = 1 if a.x >= o.x else -1
                if a.action is None and a.state in ("walk", "run", "pant") and a.dir != away:
                    a.dir = away
                    bumped = True
            now = time.time()
            if bumped and now - self.last_bump > 15 and random.random() < 0.35:
                self.last_bump = now
                who = random.choice((self, b))
                who.say(random.choice(dialogue.BUMP_LINES), 1800)

    def _sleep_beside(self, b):
        if self.buddy is not b:
            return
        b.dir = 1 if self.x > b.x else -1
        b.low_since = time.time() - 100  # 馬上打哈欠、睡覺
        b.say(dialogue.script(dialogue.SLEEP_TOGETHER, self.monitor.snapshot(), self.art.name, b.art.name)[0][1], 3000)

    def play_script(self, lines, gap=1600, ms=None):
        """依序讓主角(0)和夥伴(1)說台詞"""
        b = self.buddy
        for i, (who, text) in enumerate(lines):
            def speak(w=who, t=text):
                if self.buddy is not b:
                    return
                (self if w == 0 else b).say(t, ms or gap + 1200)
            self.root.after(i * gap, speak)
        return len(lines) * gap

    def meet(self, force=False):
        """相遇：聊天 / 擊掌 / 追逐，然後各自走開"""
        b = self.buddy
        if not b:
            return
        s = self.monitor.snapshot()
        cool = MEET_LEVELS.get(self.var_meet.get(), MEET_LEVELS["普通"])[0]
        self.meet_cooldown = time.time() + (min(20, cool) if force else cool)
        self.dir = 1 if b.x >= self.x else -1
        b.dir = -self.dir
        if abs(self.x - b.x) < self.size * 0.7:  # 靠太近就拉開一點，不要疊在一起
            b.x = self.x + self.dir * self.size * 0.8
            b._move()
        topic, conv = dialogue.pick_conversation(s, self.art.name, b.art.name)
        kind = "talk" if (force or topic != "日常") else dialogue.pick_action(self.var_wander.get())

        if kind == "highfive":  # 靠近、一起跳起來擊掌
            b.x = self.x + self.dir * self.size * 0.55
            b._move()
            for a in (self, b):
                a.happy_until = time.time() + 1.6
            dur = self.play_script(dialogue.script(dialogue.HIGHFIVE, s, self.art.name, b.art.name), 500, 2000)
        elif kind == "chase":  # 主角跑走，夥伴在後面追
            self.dir = -self.dir
            b.dir = self.dir
            for a in (self, b):
                a.do_action("run", 4)
            b.speed_boost = 1.5
            self.play_script(dialogue.script(dialogue.CHASE, s, self.art.name, b.art.name), 900, 2000)

            def end_chase():
                if self.buddy is not b:
                    return
                b.speed_boost = 0
                for a in (self, b):
                    a.do_action("pant", 2.5)
                self.play_script(dialogue.script(dialogue.CHASE_END, s, self.art.name, b.art.name), 1100, 2000)
            self.root.after(4000, end_chase)
            return
        else:  # 聊天
            dur = len(conv) * 1600 + 400
            for a in (self, b):
                a.do_action("wave" if a is self else "stand", 1.5)
                a.action_until = time.time() + dur / 1000
            self.play_script(conv)

        def part():
            if self.buddy is not b:
                return
            for a in (self, b):
                a.action = None
                a.dir *= -1  # 轉身各自走開
                a.state, a.behavior_until = "walk", time.time() + 6
        self.root.after(dur, part)

    # ----------------------------------------------------------------- 其他程式的小人物
    def pals_step(self):
        """每 0.2 秒：報自己的位置、看有沒有其他小人物在附近"""
        self.pals_tick()
        self.root.after(200, self.pals_step)

    def pals_tick(self):
        try:
            if self.visible:
                s = self.monitor.snapshot()
                free = self.is_free() and not self.card.win
                self.pals.write(self.x, self.y, self.size, self.size, free, self.state)
                others = self.pals.others()
                g = self.pals.poll_greeting(others)
                if g:  # 對方先跟我打招呼
                    reply, _, cx = g
                    self.dir = 1 if cx > self.x + self.size / 2 else -1
                    self.do_action("wave", 3)
                    self.root.after(1300, lambda: self.say(reply, 3500))
                for o in others:
                    self.check_pal(o, s)
        except Exception:
            traceback.print_exc()

    def check_pal(self, o, s):
        ow, oh = float(o["w"]), float(o["h"])
        ocx, my_cx = float(o["x"]) + ow / 2, self.x + self.size / 2
        # 腳底差不多同一個高度才算碰得到
        if abs((float(o["y"]) + oh) - (self.y + self.size)) > self.size * 0.7:
            return
        reach = (self.size + ow) / 2
        dist = abs(ocx - my_cx)
        level = MEET_LEVELS.get(self.var_meet.get(), MEET_LEVELS["普通"])[1]
        now = time.time()
        pid = o.get("id", "?")
        if (dist < reach * level and now >= self.pal_cooldown.get(pid, 0) and o.get("free", True)
                and self.is_free() and not self.card.win):
            self.greet_pal(o, s, ocx)
            return
        # 冷卻中或其中一個在忙：碰到就轉身，不穿過去
        toward = 1 if ocx > my_cx else -1
        if (dist < reach * 0.85 and not self.dragging and self.action is None and self.target_x is None
                and self.state in ("walk", "run", "pant") and self.dir == toward):
            self.dir = -toward
            if now - self.pal_bump > 20 and random.random() < 0.35:
                self.pal_bump = now
                self.say(random.choice(dialogue.BUMP_LINES), 1800)

    def greet_pal(self, o, s, ocx):
        """走到其他小人物旁邊：停下來、先開口，再請對方回話"""
        pid = o.get("id", "?")
        self.pal_cooldown[pid] = time.time() + dialogue.PAL_COOLDOWN
        self.dir = 1 if ocx > self.x + self.size / 2 else -1
        self.do_action("wave", 4.5)
        _, mine, reply = dialogue.pick_pal_talk(s, o, self.art.name)
        self.say(mine, 3500)
        self.pals.say_to(pid, reply)  # 對方大約 1.3 秒後會跳一下回話

        def walk_away():
            self.action = None
            self.dir = -1 if ocx > self.x + self.size / 2 else 1
            self.state, self.behavior_until = "walk", time.time() + 6
        self.root.after(4500, walk_away)

    # ----------------------------------------------------------------- 資安
    def security_loop(self):
        """背景：開啟 15 秒後先檢查一次；之後變化每 60 秒、基本防護每 30 分鐘"""
        time.sleep(15)
        last_basic = 0.0
        while True:
            try:
                if time.time() - last_basic >= 1800:
                    last_basic = time.time()
                    checks = self.security.run_basic()
                    self.q.put(lambda c=checks: self.security_basic_done(c, manual=False))
                for ev in self.security.check_changes():
                    self.q.put(lambda e=ev: self.security_event(e))
            except Exception:
                traceback.print_exc()
            time.sleep(60)

    def run_security_check(self):
        if self.security.running:
            return
        self.say("幫你檢查防火牆、防毒和更新……", 3000)

        def work():
            try:
                checks = self.security.run_basic()
                self.q.put(lambda: self.security_basic_done(checks, manual=True))
            except Exception:
                traceback.print_exc()
        threading.Thread(target=work, daemon=True).start()

    def security_basic_done(self, checks, manual):
        bad = [c for c in checks if c["ok"] is False]
        if not bad:
            if manual:
                self.happy_until = time.time() + 1.4
                self.say("防火牆、防毒、更新都正常，很安全！", 5000, on_click=lambda: self.open_card("security"))
            return
        shown = False
        for c in bad:
            if manual or self.alert("sec_" + c["key"], f"{c['alert']}！\n點這裡看怎麼處理。", cooldown=6 * 3600,
                                    tab="advice"):
                shown = True
                if manual:
                    break
        if manual:
            self.notify("發現 " + "、".join(c["name"] for c in bad) + " 需要注意。\n點這裡看怎麼處理。", 9000,
                        tab="advice")
        if shown:
            self.do_action("stand", 5, "shield")

    def security_event(self, ev):
        k, n, d = ev["kind"], ev["name"], ev["detail"]
        if k == "startup":
            text = f"多了一個開機自動啟動的程式：\n{n}\n是你剛裝的嗎？不認得的話要小心喔。"
        elif k == "net":
            text = f"第一次看到「{n}」連上網路\n（連到 {d}）。是你認得的程式嗎？"
        else:
            text = f"「{n}」開放了連接埠 {d}，\n在等外部連進來。是你認得的程式嗎？"
        self.do_action("stand", 5, "shield")
        self.notify(text, 12000, tab="security")
        self.buddy_reply(["我也幫你盯著！", "小心一點比較好～"], 2500)

    def reset_security_baseline(self):
        def work():
            self.security.reset_baseline()
            self.q.put(lambda: self.say("好！現在的開機程式和連網程式都當成正常的，\n之後有新的出現我再告訴你。", 5000))
        threading.Thread(target=work, daemon=True).start()

    def buddy_reply(self, lines, delay=1500):
        b = self.buddy
        if b and lines:
            text = random.choice(lines)
            self.root.after(delay, lambda: b.buddy_alive_say(text, 3000) if self.buddy is b else None)
            self.root.after(delay, lambda: b.do_action("happy" if "!" in text or "！" in text else "stand", 1.2)
                            if self.buddy is b else None)

    # ----------------------------------------------------------------- 事件（插拔、網路）
    def handle_event(self, ev, s):
        k = ev["kind"]
        key = f"audio_in_{'out' if ev.get('io') == '輸出' else 'in'}" if k == "audio_in" else k
        self.buddy_reply(dialogue.EVENT_REPLIES.get(key))
        if k == "usb_in":
            self.do_action("happy", 2.2, "usb")
            self.notify(f"插入了：{ev['name']}", 5000, tab="device")
        elif k == "usb_out":
            self.do_action("wave", 2.5)
            self.notify(f"{ev['name']} 拔掉囉，掰掰～", 4000, tab="device")
        elif k == "audio_in":
            if ev["io"] == "輸出":
                self.do_action("happy", 3, "headphones")
                self.notify(f"耳機／喇叭接上了：\n{ev['name']}", 5000, tab="device")
            else:
                self.do_action("happy", 3, "mic")
                self.notify(f"麥克風接上了：\n{ev['name']}", 5000, tab="device")
        elif k == "audio_out":
            self.do_action("wave", 2.5)
            what = "耳機／喇叭" if ev["io"] == "輸出" else "麥克風"
            self.notify(f"{what}拔掉了：\n{ev['name']}", 4000, tab="device")
        elif k == "net_down":
            self.notify("網路斷線了……\n我會在這裡等它回來。", 8000)
        elif k == "net_up":
            self.happy_until = time.time() + 1.6
            self.notify(f"網路回來了！剛剛斷了 {fmt_duration(ev['seconds'])}。", 6000)

    # ----------------------------------------------------------------- 說話與提醒
    def notify(self, text, ms=6000, tab=None):
        """說話；如果角色藏在系統匣，改用 Windows 通知"""
        if self.tray and not self.visible:
            try:
                self.tray.notify(text.replace("\n", " "), f"{self.art.name}提醒你")
            except Exception:
                pass
        self.say(text, ms, on_click=(lambda: self.open_card(tab)) if tab else None)

    def alert(self, key, text, cooldown=1800, tab=None):
        now = time.time()
        if now - self.alert_last.get(key, 0) < cooldown:
            return False
        self.alert_last[key] = now
        self.notify(text, 9000, tab)
        return True

    def check_alerts(self, s):
        if s["mem"] >= 90:
            top = s["top_mem"][0] if s["top_mem"] else None
            who = f"\n最佔記憶體的是「{top[0]}」（{fmt_bytes(top[1])}）。" if top else ""
            if self.alert("mem", f"記憶體用了 {s['mem']:.0f}%……我快喘不過氣了。{who}\n我整理了幾個改善方法。",
                          tab="advice"):
                self.do_action("stand", 5, "magnify")
        # 你沒在用電腦（閒置 5 分鐘以上），上傳卻一直很大 → 可能有程式在偷偷傳資料
        if IS_WIN and s["up"] >= IDLE_UPLOAD_BPS and self.idle_seconds() >= 300:
            self.up_high_since = self.up_high_since or time.time()
            if time.time() - self.up_high_since >= 60:
                nets = s.get("top_net") or []
                who = "、".join(n for n, _, _ in nets[:3]) or "（看不出來）"
                if self.alert("idle_upload", f"你不在的時候，電腦一直在上傳資料（{fmt_speed(s['up'])}）！\n"
                              f"連網最多的是：{who}\n如果是雲端備份或更新就沒關係，不認得的話要小心。",
                              cooldown=3600, tab="rank"):
                    self.do_action("stand", 6, "shield")
        else:
            self.up_high_since = None
        if self.monitor.avg_cpu(30) >= 90:
            top = s["top_cpu"][0] if s["top_cpu"] else None
            who = f"是「{top[0]}」在吃 CPU！（{top[1]:.0f}%）" if top else "CPU 已經全速跑了 30 秒。"
            if self.alert("cpu", f"抓到了！{who}\n我整理了幾個改善方法。", tab="advice"):
                self.do_action("stand", 5, "magnify")
                self.buddy_reply(dialogue.EVENT_REPLIES["culprit"], 2000)
        for name, first, last, hours in self.monitor.leak_suspects()[:1]:
            if self.alert("leak_" + name, f"「{name}」最近 {hours:.0f} 小時從 {fmt_bytes(first)} 漲到 {fmt_bytes(last)}，\n"
                          "一直沒降下來，可能有記憶體洩漏。\n點這裡看怎麼處理。", cooldown=3 * 3600, tab="advice"):
                self.do_action("stand", 5, "magnify")
        t = s["temp"]
        if t is not None and t >= 85:
            self.alert("temp", f"好熱！CPU 已經 {t:.0f}°C 了，\n檢查一下散熱或通風吧。", tab="advice")
        for m, pct, free, _ in s["disks"]:
            if pct >= 90:
                self.alert("disk" + m, f"{m} 只剩 {free} GB 了（用了 {pct:.0f}%），\n該清一下空間囉。",
                           cooldown=3600 * 6, tab="advice")
        if s["battery"] is not None and not s["plugged"] and s["battery"] <= 20:
            self.alert("bat", f"電池只剩 {s['battery']:.0f}%，記得插電！", cooldown=900)

    def check_battery_health(self):
        try:
            if not IS_WIN:
                return
            from hwdetect import ps_json
            d = ps_json("Get-CimInstance -Namespace root\\wmi -ClassName BatteryStaticData | Select-Object DesignedCapacity")
            f = ps_json("Get-CimInstance -Namespace root\\wmi -ClassName BatteryFullChargedCapacity | Select-Object FullChargedCapacity")
            dc = (d[0].get("DesignedCapacity") or 0) if d else 0
            fc = (f[0].get("FullChargedCapacity") or 0) if f else 0
            if dc > 0 and fc > 0:
                self.battery_health = fc / dc * 100
            if dc > 0 and fc > 0 and fc / dc < 0.8:
                h = fc / dc * 100
                time.sleep(12)
                self.q.put(lambda: self.alert("bathealth", f"電池健康度剩 {h:.0f}%，續航會比新的時候短喔。",
                                              cooldown=10 ** 9))
        except Exception:
            traceback.print_exc()

    # ----------------------------------------------------------------- 錯誤紀錄
    def run_errlog_check(self, auto=False):
        if self.errlog_running:
            return
        self.errlog_running = True
        if not auto:
            self.say("翻一下系統紀錄……", 3000)

        def work():
            try:
                res = check_error_log()
            except Exception:
                traceback.print_exc()
                res = None
            self.q.put(lambda: self._errlog_done(res, auto))

        threading.Thread(target=work, daemon=True).start()
        if auto:  # 之後每天檢查一次
            self.root.after(24 * 3600 * 1000, lambda: self.run_errlog_check(auto=True))

    def _errlog_done(self, res, auto):
        self.errlog_running = False
        self.errlog_checked = time.time()
        self.errlog = res
        if res is None:
            if not auto:
                self.say("讀不到系統紀錄。", 4000)
            return
        if res:
            kinds = {}
            for _, w in res:
                kinds[w] = kinds.get(w, 0) + 1
            summary = "、".join(f"{k} {v} 次" for k, v in kinds.items())
            self.do_action("worried", 5)
            self.notify(f"最近 7 天的紀錄裡有：\n{summary}", 10000, tab="log")
            self.buddy_reply(dialogue.EVENT_REPLIES["errlog"], 2500)
        elif not auto:
            self.happy_until = time.time() + 1.2
            self.say("最近 7 天沒有藍屏、意外關機或硬碟錯誤，很健康！", 5000)

    # ----------------------------------------------------------------- 硬碟測速
    def start_speedtest(self, mount=None):
        if self.speedtest_drive:
            self.say("正在測速中，等我一下～", 2500)
            return
        if not mount:
            mount = (os.path.splitdrive(BASE)[0] + "\\") if IS_WIN else "/"
        self.speedtest_drive, self.speedtest_pct = mount, 0
        self.say(f"開始幫 {mount} 測速！\n要寫入再讀取 512 MB，大約 5～30 秒……", 4000)

        def prog(pct):
            self.speedtest_pct = pct

        def work():
            try:
                w, r = disktest.run(mount, BASE, prog)
                msg = f"{mount} 測速完成！\n寫入 {w:,.0f} MB/s ・ 讀取 {r:,.0f} MB/s\n{disktest.rating(r)}"
                self.q.put(lambda: self._speedtest_done(mount, (w, r), msg))
            except Exception as ex:
                err = str(ex)
                self.q.put(lambda: self._speedtest_done(mount, None, err))

        threading.Thread(target=work, daemon=True).start()

    def _speedtest_done(self, mount, res, msg):
        self.speedtest_drive = None
        if res:
            self.speed_results[mount] = res
            self.happy_until = time.time() + 1.4
        else:
            self.do_action("worried", 3)
        self.monitor.refresh_disks()
        self.say(msg, 9000, on_click=lambda: self.open_card("disk"))

    def open_card(self, tab=None):
        self.show()
        self.card.open(tab)

    # ----------------------------------------------------------------- 右鍵選單
    def build_menu(self):
        self.var_wander = tk.BooleanVar(value=bool(self.settings["wander"]))
        self.var_top = tk.BooleanVar(value=bool(self.settings["topmost"]))
        self.var_size = tk.IntVar(value=self.size)
        self.var_char = tk.StringVar(value=self.art.character)
        self.var_buddy = tk.BooleanVar(value=False)
        self.var_meet = tk.StringVar(value=self.settings.get("meet", "普通"))
        self.var_same_app = tk.IntVar(value=int(self.settings.get("same_app_min", 45)))
        self.var_autostart = tk.BooleanVar(value=autostart_enabled())
        F = (FONT, 10)
        m = tk.Menu(self.root, tearoff=0, font=F)
        m.add_command(label="資訊卡", command=self.card.toggle)
        m.add_command(label="改善建議", command=lambda: self.open_card("advice"))
        m.add_command(label="資安檢查", command=lambda: (self.run_security_check(), self.open_card("security")))
        m.add_command(label="吃資源排行", command=lambda: self.open_card("rank"))
        m.add_command(label="裝置與插拔紀錄", command=lambda: self.open_card("device"))
        m.add_separator()
        m.add_command(label="硬碟測速……", command=lambda: self.open_card("disk"))
        m.add_command(label="檢查錯誤紀錄", command=lambda: (self.run_errlog_check(), self.open_card("log")))
        m.add_command(label="網路延遲測試", command=self.latency_test)
        m.add_command(label="產生完整硬體報告", command=self.make_report)
        m.add_command(label="產生完整硬體報告（隱藏個人資訊）", command=lambda: self.make_report(anonymize=True))
        m.add_separator()
        m.add_checkbutton(label="自由走動", variable=self.var_wander, command=self.save_settings)
        m.add_checkbutton(label="永遠在最上層", variable=self.var_top, command=self.apply_topmost)
        sm = tk.Menu(m, tearoff=0, font=F)
        for name, px in SIZES.items():
            sm.add_radiobutton(label=name, value=px, variable=self.var_size, command=self.apply_size)
        m.add_cascade(label="大小", menu=sm)
        cm = tk.Menu(m, tearoff=0, font=F)
        for key, name in CHARACTERS.items():
            cm.add_radiobutton(label=name, value=key, variable=self.var_char, command=self.apply_character)
        m.add_cascade(label="角色", menu=cm)
        m.add_checkbutton(label="夥伴一起出來", variable=self.var_buddy,
                          command=lambda: self.set_buddy(self.var_buddy.get()))
        mm = tk.Menu(m, tearoff=0, font=F)
        for name, (cool, _) in MEET_LEVELS.items():
            mm.add_radiobutton(label=f"{name}（每 {cool} 秒最多一次）", value=name, variable=self.var_meet,
                               command=self.save_settings)
        m.add_cascade(label="相遇頻率", menu=mm)
        rm = tk.Menu(m, tearoff=0, font=F)
        for mins in dialogue.SAME_APP_CHOICES:
            rm.add_radiobutton(label=f"同一個程式用 {mins} 分鐘提醒", value=mins, variable=self.var_same_app,
                               command=self.reset_same_app)
        rm.add_radiobutton(label="關閉", value=0, variable=self.var_same_app, command=self.reset_same_app)
        m.add_cascade(label="休息提醒", menu=rm)
        if IS_WIN:
            m.add_checkbutton(label="開機自動啟動", variable=self.var_autostart, command=self.toggle_autostart)
        m.add_separator()
        m.add_command(label="打開設定資料夾", command=self.open_data_dir)
        m.add_command(label="重新開啟", command=self.restart)
        m.add_command(label="隱藏到系統匣", command=self.hide)
        m.add_command(label="離開", command=self.quit)
        self.menu = m

    def on_menu(self, e):
        try:
            self.menu.tk_popup(e.x_root, e.y_root)
        finally:
            self.menu.grab_release()

    def reset_same_app(self):
        self.fg_app, self.fg_since, self.fg_seen = None, time.time(), time.time()
        self.save_settings()
        mins = self.var_same_app.get()
        self.say(f"好！同一個程式用 {mins} 分鐘我就提醒你休息。" if mins else "好，不提醒同一個程式用太久了。", 3500)

    def apply_topmost(self):
        self.root.attributes("-topmost", self.var_top.get())
        if self.buddy:
            self.buddy.win.attributes("-topmost", self.var_top.get())
        self.save_settings()

    def apply_size(self):
        old = self.size
        self.size = self.var_size.get()
        self.y += old - self.size  # 保持腳踩在同一個高度
        self._move()
        if self.buddy:
            self.buddy.y += old - self.size
            self.buddy.size = self.size
            self.buddy._move()
        self.save_settings()

    def apply_character(self):
        self.art = CritterArt(BASE, KEY_RGB, self.var_char.get())
        self.pals.name = self.art.name
        if self.buddy and self.buddy.art.character == self.art.character:  # 夥伴換成另一個角色
            other = next(k for k in CHARACTERS if k != self.art.character)
            self.buddy.art = CritterArt(BASE, KEY_RGB, other)
        self.save_settings()
        if self.card.win:
            self.card.switch(self.card.tab)
        self.say(f"換我上場了！我是{self.art.name}。", 4000)

    def make_report(self, anonymize=False):
        self.say("報告產生中，大約 10～20 秒……", 4000)

        def work():
            try:
                import hwdetect
                hwdetect.write_html_report(open_after=True, anonymize=anonymize)
                self.q.put(lambda: self.say("報告做好了！已經幫你打開，\n檔案在 reports 資料夾。", 6000))
            except Exception as ex:
                err = str(ex)
                self.q.put(lambda: self.say(f"報告產生失敗：{err}", 6000))

        threading.Thread(target=work, daemon=True).start()

    def latency_test(self):
        self.say("測試網路延遲中……", 3000)

        def work():
            res = tcp_latency()
            if not res:
                msg = "連不上外部網路，檢查一下網路連線吧。"
            else:
                avg = sum(res) / len(res)
                feel = "很順！" if avg < 30 else "還不錯。" if avg < 80 else "有點慢喔。"
                msg = f"網路延遲：平均 {avg:.0f} ms（最快 {min(res):.0f}／最慢 {max(res):.0f}）\n{feel}"
                if len(res) < 5:
                    msg += f"\n有 {5 - len(res)} 次連線失敗。"
            self.q.put(lambda: self.say(msg, 8000))

        threading.Thread(target=work, daemon=True).start()

    # ----------------------------------------------------------------- 顯示 / 隱藏 / 系統匣
    def hide(self):
        if not self.tray:  # 沒有系統匣就叫不回來，不隱藏
            self.say("沒有系統匣圖示，不能躲起來喔。", 3000)
            return
        self.visible = False
        self.card.close()
        for a in (self, self.buddy):
            if a:
                if a.bubble:
                    a.bubble.withdraw()
                if a is not self:
                    a.win.withdraw()
        self.root.withdraw()

    def show(self):
        if self.visible:
            return
        self.visible = True
        for w in (self.root, self.buddy.win if self.buddy else None):
            if w:
                w.deiconify()
                w.attributes("-topmost", self.var_top.get())
                if IS_WIN:
                    w.attributes("-transparentcolor", KEY)

    def toggle_visible(self):
        self.hide() if self.visible else self.show()

    def setup_tray(self):
        try:
            import pystray
        except ImportError:
            print("沒有安裝 pystray，略過系統匣圖示", file=sys.stderr)
            return
        put = self.q.put
        menu = pystray.Menu(
            pystray.MenuItem("顯示 / 隱藏小管家", lambda: put(self.toggle_visible), default=True),
            pystray.MenuItem("資訊卡", lambda: put(lambda: self.open_card())),
            pystray.MenuItem("改善建議", lambda: put(lambda: self.open_card("advice"))),
            pystray.MenuItem("資安檢查", lambda: put(lambda: (self.run_security_check(), self.open_card("security")))),
            pystray.MenuItem("吃資源排行", lambda: put(lambda: self.open_card("rank"))),
            pystray.MenuItem("硬碟測速……", lambda: put(lambda: self.open_card("disk"))),
            pystray.MenuItem("檢查錯誤紀錄", lambda: put(lambda: (self.run_errlog_check(), self.open_card("log")))),
            pystray.MenuItem("產生完整硬體報告", lambda: put(self.make_report)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("重新開啟", lambda: put(self.restart)),
            pystray.MenuItem("離開", lambda: put(self.quit)),
        )
        try:
            self.tray = pystray.Icon("HardWareDetector", self.art.tray_frame("walk", 0, False), "硬體小管家", menu)
            self.tray.run_detached()
        except Exception:
            traceback.print_exc()
            self.tray = None

    # ----------------------------------------------------------------- 更新偵測與重新開啟
    @staticmethod
    def code_version():
        """程式資料夾裡所有 .py 檔最新的修改時間"""
        try:
            return max(os.path.getmtime(os.path.join(BASE, f)) for f in os.listdir(BASE) if f.endswith(".py"))
        except (OSError, ValueError):
            return 0.0

    def check_code_update(self):
        """每分鐘檢查一次程式有沒有被改過；連續兩次一樣（檔案寫完了）才通知，每次更新只通知一次"""
        try:
            v = self.code_version()
            if v > self.code_mtime:
                if self.code_pending == v and self.code_notified != v:
                    self.code_notified = v
                    self.notify("我的程式更新了，要重新開啟嗎？\n不重開的話，我會繼續用舊版。", 30000)
                    self.bubble_click = self.restart
                    if self.bubble_lbl:
                        self.bubble_lbl.configure(text="我的程式更新了，要重新開啟嗎？\n（點這裡重新開啟）")
                self.code_pending = v
        except Exception:
            traceback.print_exc()
        self.root.after(60000, self.check_code_update)

    def restart(self):
        """存好設定，開一個新的自己，再關掉現在這個"""
        self.save_settings()
        try:
            flags = (getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                     if IS_WIN else 0)
            cmd = [sys.executable] if FROZEN else [sys.executable, os.path.join(BASE, "pet.py")]
            cmd.append("--restart")  # 新的會等舊的關掉再接手
            subprocess.Popen(cmd, cwd=BASE, creationflags=flags, close_fds=True)
        except Exception as ex:
            traceback.print_exc()
            self.say(f"重新開啟失敗：{ex}\n請手動用 run_pet.bat 開啟。", 6000)
            return
        self.quit()

    def check_show_request(self):
        """有人又開了一次小晶：第二隻會自己結束，這隻跳出來打招呼"""
        try:
            if os.path.exists(SHOW_FLAG):
                os.remove(SHOW_FLAG)
                self.show()
                self.happy_until = time.time() + 1.4
                self.say("我已經在這裡囉！", 3000)
        except OSError:
            pass
        self.root.after(1000, self.check_show_request)

    def toggle_autostart(self):
        on = self.var_autostart.get()
        try:
            set_autostart(on)
        except OSError as ex:
            self.var_autostart.set(not on)
            self.say(f"設定開機自動啟動失敗：{ex}", 5000)
            return
        self.say("好！以後開機我就會自動出現。" if on else "好，開機時不會自動出現了。", 3500)

    def open_data_dir(self):
        if IS_WIN:
            os.startfile(DATA_DIR)
        else:
            self.say(f"設定資料夾在：\n{DATA_DIR}", 6000)

    def quit(self):
        self.save_settings()
        self.pals.remove()
        self.monitor.stop()
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.root.destroy()

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    if not acquire_single_instance(wait="--restart" in sys.argv):
        try:  # 已經有一隻了：請它跳出來，這隻直接結束
            open(SHOW_FLAG, "w").close()
        except OSError:
            pass
        sys.exit(0)
    # 開機自動啟動的路徑跟現在不同（例如專案搬家了）就自動更新
    if IS_WIN and autostart_enabled():
        try:
            set_autostart(True)
        except OSError:
            pass
    Pet().run()
