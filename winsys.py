"""
Windows 系統功能（都只讀取，或只改自己的開機啟動設定）

  ・螢幕：所有螢幕的範圍（支援多螢幕）、某個點在哪個螢幕上
  ・前景程式：你現在正在用哪個程式（休息提醒用）
  ・閒置時間：多久沒碰鍵盤滑鼠
  ・只允許開一隻：用具名 Mutex 防止重複開啟
  ・開機自動啟動：寫在 目前使用者 的 Run 登錄機碼（不需要系統管理員權限）
"""
import os
import sys
import time
import traceback

import psutil

from common import IS_WIN
from paths import BASE, FROZEN, data_path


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



# --------------------------------------------------------------------------- 全螢幕 / 簡報偵測（勿擾）
def fullscreen_busy():
    """有全螢幕程式（遊戲、影片、簡報）在前景時回傳 True。
    用的是 Windows 決定「要不要跳通知」的同一個判斷（SHQueryUserNotificationState）"""
    if not IS_WIN:
        return False
    import ctypes
    state = ctypes.c_int(0)
    try:
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) != 0:
            return False
    except (AttributeError, OSError):
        return False
    # 2 = 全螢幕程式或簡報設定、3 = 全螢幕 Direct3D（遊戲）、4 = 簡報模式
    return state.value in (2, 3, 4)


# --------------------------------------------------------------------------- 錯誤紀錄去識別化
class ScrubbedLog:
    """寫進 pet_error.log 之前，把使用者資料夾換成 %USERPROFILE%、電腦名稱換成 %COMPUTERNAME%，
    分享紀錄檔給別人時才不會洩漏你的帳號名稱"""

    def __init__(self, stream):
        import re
        self.stream = stream
        pairs = []
        home = os.path.expanduser("~")
        if home and home not in ("~", "/"):
            pairs.append((home, "%USERPROFILE%"))
        for var, label in (("USERNAME", "%USERNAME%"), ("COMPUTERNAME", "%COMPUTERNAME%")):
            v = os.environ.get(var, "")
            if len(v) >= 3:
                pairs.append((v, label))
        self._subs = [(re.compile(re.escape(a), re.I), b) for a, b in pairs]

    def scrub(self, text):
        for rx, label in self._subs:
            text = rx.sub(label.replace("\\", "\\\\"), text)
        return text

    def write(self, text):
        return self.stream.write(self.scrub(text))

    def flush(self):
        self.stream.flush()

    def __getattr__(self, name):
        return getattr(self.stream, name)
