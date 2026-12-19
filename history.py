"""
歷史紀錄：畫「歷史」分頁的走勢圖、預估 C 槽什麼時候會滿

  ・每分鐘記一筆：CPU、記憶體、CPU 溫度、GPU 溫度（各取這一分鐘的平均），保留 24 小時
  ・每天記一筆系統磁碟（C 槽）的剩餘空間，保留 90 天
  ・存在 %APPDATA%\\HardwareBuddy\\history.json，每 10 分鐘和關閉時存一次，重開後接著畫
"""
import json
import os
import shutil
import threading
import time

KEEP_MINUTES = 24 * 60
KEEP_DAYS = 90
FORECAST_MIN_DAYS = 7      # 至少要有 7 天的紀錄才預估
FORECAST_WARN_DAYS = 30    # 預估 30 天內會滿才提醒
FIELDS = ("cpu", "mem", "temp", "gpu_temp")


def system_drive():
    return os.environ.get("SystemDrive", "C:") + "\\" if os.name == "nt" else "/"


class History:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.points = []     # [(時間, cpu, mem, temp, gpu_temp)]，每分鐘一筆
        self.disk = []       # [(日期 'YYYY-MM-DD', 剩餘 bytes, 總容量 bytes)]，每天一筆
        self._acc, self._acc_start, self._last_save = [], time.time(), time.time()
        self._load()

    # ---------------------------------------------------------------- 存取檔案
    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            cut = time.time() - KEEP_MINUTES * 60
            self.points = [tuple(p) for p in d.get("points", []) if len(p) == 5 and p[0] >= cut]
            self.disk = [tuple(x) for x in d.get("disk", []) if len(x) == 3][-KEEP_DAYS:]
        except (OSError, ValueError, TypeError):
            pass

    def save(self):
        with self.lock:
            d = dict(points=self.points, disk=self.disk)
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(d, f)
            os.replace(tmp, self.path)
        except OSError:
            pass
        self._last_save = time.time()

    # ---------------------------------------------------------------- 記錄
    def add(self, s):
        """每秒呼叫一次，傳入 monitor.snapshot()；滿一分鐘就存成一筆平均值"""
        self._acc.append(tuple(s.get(k) for k in FIELDS))
        now = time.time()
        if now - self._acc_start < 60:
            return
        avg = []
        for i in range(len(FIELDS)):
            vals = [a[i] for a in self._acc if a[i] is not None]
            avg.append(round(sum(vals) / len(vals), 1) if vals else None)
        self._acc, self._acc_start = [], now
        with self.lock:
            self.points.append((int(now), *avg))
            cut = now - KEEP_MINUTES * 60
            while self.points and self.points[0][0] < cut:
                self.points.pop(0)
        self._record_disk()
        if now - self._last_save >= 600:
            threading.Thread(target=self.save, daemon=True).start()

    def _record_disk(self):
        today = time.strftime("%Y-%m-%d")
        with self.lock:
            if self.disk and self.disk[-1][0] == today:
                return
        try:
            u = shutil.disk_usage(system_drive())
        except OSError:
            return
        with self.lock:
            self.disk.append((today, u.free, u.total))
            del self.disk[:-KEEP_DAYS]

    def recent(self, hours):
        cut = time.time() - hours * 3600
        with self.lock:
            return [p for p in self.points if p[0] >= cut]

    # ---------------------------------------------------------------- 預估磁碟什麼時候會滿
    def disk_forecast(self):
        """用最近的每日剩餘空間算趨勢（最小平方法）。
        回傳 dict(days=預估幾天後滿, per_day=每天少多少 bytes, free=目前剩餘, span=用了幾天的資料)；
        資料不夠或空間沒有在減少就回傳 None"""
        with self.lock:
            pts = list(self.disk[-30:])
        if len(pts) < FORECAST_MIN_DAYS:
            return None
        import datetime
        d0 = datetime.date.fromisoformat(pts[0][0])
        xs = [(datetime.date.fromisoformat(p[0]) - d0).days for p in pts]
        ys = [p[1] for p in pts]
        n = len(xs)
        mx, my = sum(xs) / n, sum(ys) / n
        var = sum((x - mx) ** 2 for x in xs)
        if var == 0:
            return None
        slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / var  # 每天增加多少剩餘空間（負數 = 在變少）
        if slope >= 0:
            return None
        free = ys[-1]
        return dict(days=int(free / -slope), per_day=-slope, free=free, span=xs[-1] - xs[0] + 1)


def forecast_problem(fc, drive="C 槽"):
    """C 槽預估 → [(代號, 等級, 標題, 原因, 步驟)]"""
    if not fc or fc["days"] > FORECAST_WARN_DAYS:
        return []
    gb = lambda b: f"{b / 1024 ** 3:.1f} GB"  # noqa: E731
    level = "warn" if fc["days"] <= 7 else "tip"
    return [("disk_forecast", level, f"照目前的速度，{drive}大約 {max(fc['days'], 1)} 天後會滿",
             f"最近 {fc['span']} 天平均每天少 {gb(fc['per_day'])}，現在剩 {gb(fc['free'])}。",
             ["「設定」→「系統」→「儲存體」→「暫存檔案」，清掉不需要的檔案",
              "開啟「儲存空間感知器」讓 Windows 自動清理",
              "看看「下載」資料夾和資源回收筒有沒有大檔案"])]
