"""
分頁資訊卡：點小晶時跳出來的視窗（總覽 / 建議 / 資安 / 排行 / 歷史 / 硬碟 / 紀錄 / 裝置）

每個分頁有 build_xxx（內容改變時重畫）和 update_xxx（每秒更新數字，可省略）。
"""
import time
import tkinter as tk
import traceback

import advice
import history
import hwhealth
from common import ACCENT, CARD_BG, CARD_BG2, FONT, IS_WIN, MUTED, short
from monitor import fmt_bytes, fmt_speed, gb

TABS = [("overview", "總覽"), ("advice", "建議"), ("security", "資安"), ("rank", "排行"), ("history", "歷史"),
        ("disk", "硬碟"), ("log", "紀錄"), ("device", "裝置")]
# 歷史圖的兩條線（已用色盲模擬檢查過，在深色背景上分得開）
LINE_A, LINE_B = "#338ced", "#e76624"
GRID, AXIS, INK2 = "#303644", "#474e5e", "#9c9c9c"
RANGES = [(1, "1 小時"), (6, "6 小時"), (24, "24 小時")]


class InfoCard:
    def __init__(self, pet):
        self.pet = pet
        self.win = None
        self.tab = "overview"
        self.rows = {}
        self.names = {}
        self.built_version = None
        self.hist_hours = 6
        self.advice_open = 0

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
        hw = (p.hw_health or {}).get("checked"), p.health_running
        if self.tab == "advice":
            extra = history.forecast_problem(p.history.disk_forecast()) + \
                hwhealth.bluetooth_problems(p.bluetooth)
            self.advice_items = advice.build(s, p.monitor, p.errlog, p.battery_health, p.security.checks,
                                             p.hw_health, extra)
        version = {
            "overview": "o", "rank": "r",
            "advice": tuple(a["title"] for a in getattr(self, "advice_items", [])),
            "disk": (tuple(s["disks"]), p.speedtest_drive, tuple(sorted(p.speed_results.items())), hw),
            "log": (p.errlog_checked, p.errlog_running, hw),
            "history": (self.hist_hours, len(p.history.points), int(time.time() // 60)),
            "security": (p.security.checked_at, p.security.running, len(p.security.changes),
                         p.security.changes[0] if p.security.changes else None, p.security.learning),
            "device": (tuple(s["usb"]), tuple(s["audio"]), len(log), log[0] if log else None, hw,
                       tuple(s.get("links") or []), (s.get("wifi") or {}).get("signal"),
                       tuple((d["name"], d["battery"]) for d in p.bluetooth)),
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
        for i, (k, n) in enumerate([("cpu", "CPU"), ("mem", "記憶體"), ("gpu", "GPU"), ("temp", "CPU 溫度"),
                                    ("gtemp", "GPU 溫度"), ("fan", "風扇"), ("net", "網路"), ("bat", "電池"),
                                    ("disk", "磁碟")]):
            self.bar_row(k, i, n, 90)

    def update_overview(self, s):
        perf = s.get("cpu_perf")
        self.set_bar("cpu", s["cpu"], f"{s['cpu']:.0f}%" + (f"（時脈 {perf:.0f}%）" if perf else ""))
        gt = s.get("gpu_temp")
        self.set_bar("gtemp", gt, f"{gt:.0f}°C" if gt is not None else "需開啟 LibreHardwareMonitor")
        fans = s.get("fans") or []
        self.set_bar("fan", None, "、".join(f"{short(n, 10)} {rpm} RPM" for n, rpm in fans[:2]) if fans
                     else "需開啟 LibreHardwareMonitor")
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

    # 歷史
    def build_history(self, s):
        top = tk.Frame(self.body, bg=CARD_BG)
        top.grid(row=0, column=0, sticky="w")
        for hours, name in RANGES:
            on = hours == self.hist_hours
            b = tk.Label(top, text=name, font=(FONT, 9), padx=8, pady=2, cursor="hand2",
                         bg=ACCENT if on else CARD_BG2, fg="#1f2430" if on else "white")
            b.pack(side="left", padx=(0, 4))
            b.bind("<Button-1>", lambda e, h=hours: self.set_hist(h))
        pts = self.pet.history.recent(self.hist_hours)
        if len(pts) < 2:
            self.label(self.body, "還在收集資料，每分鐘記一筆，過幾分鐘再來看。", MUTED, 9, row=1, column=0, pady=(8, 0))
            return
        self.chart(2, pts, "使用率（%）", [("CPU", 1, LINE_A), ("記憶體", 2, LINE_B)], 0, 100)
        temps = [v for p in pts for v in (p[3], p[4]) if v is not None]
        if temps:
            hi = max(100, (int(max(temps)) // 10 + 1) * 10)
            self.chart(3, pts, "溫度（°C）", [("CPU", 3, LINE_A), ("GPU", 4, LINE_B)], 20, hi)
        else:
            self.label(self.body, "溫度：開啟 LibreHardwareMonitor 後才有紀錄", MUTED, 9, row=3, column=0, pady=(6, 0))
        self.label(self.body, "滑鼠移到圖上可以看那個時間的數值 ・ 每分鐘一筆，保留 24 小時", "#6b7387", 8, row=4,
                   column=0, pady=(4, 0))

    def set_hist(self, hours):
        self.hist_hours = hours
        self.built_version = None
        self.refresh()

    def chart(self, row, pts, title, series, lo, hi):
        """一張折線圖：同一個單位的兩條線，滑鼠移上去顯示那個時間的數值"""
        W, H, L, R, T, B = 360, 112, 30, 8, 8, 18
        f = tk.Frame(self.body, bg=CARD_BG)
        f.grid(row=row, column=0, sticky="w", pady=(8, 0))
        head = tk.Frame(f, bg=CARD_BG)
        head.pack(fill="x")
        tk.Label(head, text=title, fg="white", bg=CARD_BG, font=(FONT, 9, "bold")).pack(side="left")
        for name, idx, color in series:  # 圖例：色塊 + 名稱 + 平均 / 最高
            vals = [p[idx] for p in pts if p[idx] is not None]
            if not vals:
                continue
            sw = tk.Canvas(head, width=12, height=4, bg=CARD_BG, highlightthickness=0)
            sw.create_rectangle(0, 0, 12, 4, fill=color, width=0)
            sw.pack(side="left", padx=(10, 3))
            tk.Label(head, text=f"{name} 平均 {sum(vals) / len(vals):.0f} ・ 最高 {max(vals):.0f}", fg=INK2,
                     bg=CARD_BG, font=(FONT, 8)).pack(side="left")
        c = tk.Canvas(f, width=W, height=H, bg=CARD_BG, highlightthickness=0)
        c.pack()
        t0, t1 = pts[0][0], pts[-1][0]
        span = max(t1 - t0, 60)
        X = lambda t: L + (t - t0) / span * (W - L - R)  # noqa: E731
        Y = lambda v: T + (1 - (min(max(v, lo), hi) - lo) / (hi - lo)) * (H - T - B)  # noqa: E731
        for k in range(5):  # 淡淡的格線和刻度
            v = lo + (hi - lo) * k / 4
            c.create_line(L, Y(v), W - R, Y(v), fill=AXIS if k == 0 else GRID)
            c.create_text(L - 4, Y(v), text=f"{v:.0f}", anchor="e", fill=INK2, font=(FONT, 7))
        for frac, anchor in ((0, "w"), (1, "e")):
            tt = t1 if frac else t0
            c.create_text(X(tt), H - 2, text=time.strftime("%H:%M", time.localtime(tt)), anchor="s" + anchor,
                          fill=INK2, font=(FONT, 7))
        for name, idx, color in series:
            seg = []
            for p in pts + [None]:  # 中間沒開電腦的時段（超過 3 分鐘沒資料）斷開不連線
                if p is None or p[idx] is None or (seg and p[0] - seg[-1][0] > 180):
                    if len(seg) >= 2:
                        c.create_line(*[xy for q in seg for xy in (X(q[0]), Y(q[1]))], fill=color, width=2,
                                      capstyle="round", joinstyle="round")
                    seg = [] if p is None or p[idx] is None else [(p[0], p[idx])]
                else:
                    seg.append((p[0], p[idx]))
        tip = c.create_text(0, 0, text="", anchor="nw", fill="white", font=(FONT, 8))
        tip_bg = c.create_rectangle(0, 0, 0, 0, fill="#2d3343", outline="#3a4152")
        cross = c.create_line(0, 0, 0, 0, fill=INK2, dash=(2, 2))
        c.tag_raise(tip)

        def hover(e):
            if e.x < L:
                return leave(e)
            t = t0 + (e.x - L) / (W - L - R) * span
            p = min(pts, key=lambda q: abs(q[0] - t))
            parts = [time.strftime("%H:%M", time.localtime(p[0]))] + \
                    [f"{n} {p[i]:.0f}" for n, i, _ in series if p[i] is not None]
            x = X(p[0])
            c.coords(cross, x, T, x, H - B)
            c.itemconfigure(tip, text="  ".join(parts))
            tx = x + 6 if x < W - 140 else x - 6
            c.itemconfigure(tip, anchor="nw" if x < W - 140 else "ne")
            c.coords(tip, tx, T + 2)
            bx = c.bbox(tip)
            c.coords(tip_bg, bx[0] - 3, bx[1] - 1, bx[2] + 3, bx[3] + 1)

        def leave(e):
            c.coords(cross, 0, 0, 0, 0)
            c.itemconfigure(tip, text="")
            c.coords(tip_bg, 0, 0, 0, 0)
        c.bind("<Motion>", hover)
        c.bind("<Leave>", leave)

    # 建議
    def open_advice(self, k):
        self.advice_open = k
        self.built_version = None
        self.refresh()

    def build_advice(self, s):
        items = getattr(self, "advice_items", [])
        if not items:
            self.label(self.body, "✔ 目前沒有需要改善的地方，電腦狀態很好！", "#4ade80", row=0, column=0)
            self.label(self.body, "記憶體、CPU、溫度、磁碟、錯誤紀錄、電池都在正常範圍。", "#6b7387", 8, row=1, column=0,
                       pady=(4, 0))
            return
        items = sorted(items, key=lambda a: a["level"] != "warn")  # 需要注意的排前面
        if self.advice_open >= len(items):
            self.advice_open = 0
        r = 0
        for n, a in enumerate(items[:8]):
            color = "#f87171" if a["level"] == "warn" else "#facc15"
            f = tk.Frame(self.body, bg=CARD_BG2, padx=10, pady=7 if n == self.advice_open else 4, cursor="hand2")
            f.grid(row=r, column=0, sticky="we", pady=2)
            title = tk.Label(f, text=("⚠ " if a["level"] == "warn" else "💡 ") + a["title"], fg=color, bg=CARD_BG2,
                             font=(FONT, 10, "bold"), wraplength=330, justify="left", cursor="hand2")
            title.pack(anchor="w")
            if n == self.advice_open:  # 一次只展開一則，其他只顯示標題，點標題就換展開那一則
                tk.Label(f, text=a["why"], fg=MUTED, bg=CARD_BG2, font=(FONT, 9), wraplength=330,
                         justify="left").pack(anchor="w", pady=(2, 3))
                for i, st in enumerate(a["steps"], 1):
                    tk.Label(f, text=f"{i}.\u00a0{st}", fg="white", bg=CARD_BG2, font=(FONT, 9), wraplength=320,
                             justify="left").pack(anchor="w")
            for wdg in (f, title):
                wdg.bind("<Button-1>", lambda e, k=n: self.open_advice(k))
            r += 1
        if len(items) > 8:
            self.label(self.body, f"……還有 {len(items) - 8} 則，先處理上面的吧", MUTED, 9, row=r, column=0)
            r += 1
        if len(items) > 1:
            self.label(self.body, "點標題可以展開其他建議", "#6b7387", 8, row=r, column=0, pady=(4, 0))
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
        r = self.build_disk_health(r)
        self.label(self.body, "測速會寫入再讀取 512 MB 暫存檔，測完自動刪除", "#6b7387", 8, row=r, column=0,
                   columnspan=3, pady=(4, 0))

    def build_disk_health(self, r):
        """實體硬碟的健康狀態（一顆硬碟可能有好幾個磁碟代號，所以分開列）"""
        p = self.pet
        if not IS_WIN:
            return r
        self.label(self.body, "硬碟健康度", ACCENT, 10, True, row=r, column=0, columnspan=3, pady=(8, 0))
        r += 1
        disks = (p.hw_health or {}).get("disks") or []
        if not disks:
            text = "檢查中，請稍候……" if p.health_running or p.hw_health is None else "讀不到硬碟健康資訊"
            self.label(self.body, text, MUTED, 9, row=r, column=0, columnspan=3)
            return r + 1
        for d in disks:
            icon, color, word = {"ok": ("✔", "#4ade80", "健康"), "warn": ("⚠", "#facc15", "警告"),
                                 "bad": ("✘", "#f87171", "故障")}.get(d["health"], ("–", MUTED, "未知"))
            kind = " ".join(x for x in (d["bus"], d["media"]) if x)
            self.label(self.body, f"{icon} {short(d['name'], 22)}", color, 9, True, row=r, column=0,
                       columnspan=3)
            parts = [word] + ([kind] if kind else []) + ([f"{d['size_gb']} GB"] if d["size_gb"] else [])
            if d["wear"] is not None:
                parts.append(f"壽命用了 {d['wear']:.0f}%")
            if d["temp"] is not None:
                parts.append(f"{d['temp']:.0f}°C")
            if d["hours"]:
                parts.append(f"通電 {d['hours']:,.0f} 小時")
            self.label(self.body, "　" + " ・ ".join(parts), MUTED, 9, row=r + 1, column=0, columnspan=3)
            r += 2
        if all(d["wear"] is None for d in disks):
            self.label(self.body, "壽命、溫度等詳細資料需要系統管理員權限才讀得到", "#6b7387", 8, row=r, column=0,
                       columnspan=3)
            r += 1
        return r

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
        boot = (p.hw_health or {}).get("boot") or {}
        if p.hw_health is None:
            return
        self.label(self.body, "開機時間", ACCENT, 10, True, row=12, column=0, columnspan=2, pady=(10, 0))
        boots = boot.get("boots") or []
        if not boots:
            self.label(self.body, "讀不到開機紀錄（有些電腦要系統管理員權限才看得到）", MUTED, 9, row=13, column=0,
                       columnspan=2)
            return
        for i, (t, sec) in enumerate(boots[:4]):
            self.label(self.body, t, MUTED, 9, row=13 + i, column=0, padx=(0, 10))
            self.label(self.body, f"{sec} 秒", "white", 9, row=13 + i, column=1)
        if boot.get("slow"):
            self.label(self.body, "最近拖慢開機的：" + "、".join(short(n, 16) for n, _ in boot["slow"]), MUTED, 9,
                       row=18, column=0, columnspan=2, pady=(4, 0))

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
            r += 1
        for t, act, typ, n in log:
            self.label(self.body, f"{t} {act}", "#4ade80" if act == "插入" else "#f87171", 9, row=r, column=0,
                       padx=(0, 8))
            self.label(self.body, f"{typ}：{short(n, 24)}", "white", 9, row=r, column=1)
            r += 1
        r = self.build_network_bt(r)
        self.build_display_memory(r)

    def build_network_bt(self, r):
        """網路卡速度、Wi-Fi 訊號、驅動程式有問題的裝置、藍牙裝置電量"""
        s, p = self.pet.monitor.snapshot(), self.pet
        links = s.get("links") or []
        if links:
            self.label(self.body, "網路連線", ACCENT, 10, True, row=r, column=0, columnspan=2, pady=(8, 0))
            r += 1
            for name, kind, speed in links:
                text = f"{speed} Mbps" if speed else "速度不明"
                w = s.get("wifi")
                if kind == "wifi" and w:
                    text = f"訊號 {w['signal']}%" + (f" ・ {w['rate']:.0f} Mbps" if w.get("rate") else "")
                warn = (kind == "wired" and 0 < speed <= advice.SLOW_LINK) or \
                       (kind == "wifi" and w and w["signal"] < advice.WEAK_WIFI)
                self.label(self.body, ("⚠ " if warn else "・") + short(name, 16), "#facc15" if warn else "white", 9,
                           row=r, column=0, padx=(0, 8))
                self.label(self.body, text, "white", 9, row=r, column=1)
                r += 1
        drivers = (p.hw_health or {}).get("drivers") or []
        if drivers:
            self.label(self.body, "驅動程式有問題的裝置", "#f87171", 10, True, row=r, column=0, columnspan=2,
                       pady=(8, 0))
            r += 1
            for d in drivers[:4]:
                self.label(self.body, "⚠ " + short(d["name"], 18), "#facc15", 9, row=r, column=0, padx=(0, 8))
                self.label(self.body, d["why"], "white", 9, row=r, column=1)
                r += 1
        if p.bluetooth:
            self.label(self.body, "藍牙裝置電量", ACCENT, 10, True, row=r, column=0, columnspan=2, pady=(8, 0))
            r += 1
            for d in p.bluetooth[:5]:
                low = d["battery"] <= hwhealth.BT_LOW
                self.label(self.body, ("⚠ " if low else "・") + short(d["name"], 18), "#facc15" if low else "white", 9,
                           row=r, column=0, padx=(0, 8))
                self.label(self.body, f"{d['battery']}%", "white", 9, row=r, column=1)
                r += 1
        return r

    def build_display_memory(self, r):
        """螢幕更新率、記憶體速度"""
        h = self.pet.hw_health
        if not IS_WIN or h is None:
            return
        self.label(self.body, "螢幕", ACCENT, 10, True, row=r, column=0, columnspan=2, pady=(8, 0))
        r += 1
        for m in h.get("displays") or []:
            low = m["max_hz"] - m["hz"] >= hwhealth.REFRESH_GAP
            text = f"{m['width']}×{m['height']} ・ {m['hz']} Hz" + (f"（最高 {m['max_hz']} Hz）" if low else "")
            self.label(self.body, ("⚠ " if low else "・") + short(m["name"], 18), "#facc15" if low else "white", 9,
                       row=r, column=0, padx=(0, 8))
            self.label(self.body, text, "white", 9, row=r, column=1)
            r += 1
        mem = h.get("memory") or {}
        mods = mem.get("modules") or []
        if mods:
            self.label(self.body, "記憶體", ACCENT, 10, True, row=r, column=0, columnspan=2, pady=(8, 0))
            r += 1
            for md in mods:
                speed = f"{md['now']} MT/s" if md["now"] else "速度不明"
                if md["rated"] and md["now"] and md["now"] < md["rated"] * hwhealth.MEM_GAP:
                    speed += f"（可跑 {md['rated']}）"
                desc = " ".join(x for x in (f"{md['size_gb']} GB", md["type"], speed) if x)
                self.label(self.body, "・" + (md["slot"] or "記憶體"), "white", 9, row=r, column=0, padx=(0, 8))
                self.label(self.body, desc, "white", 9, row=r, column=1)
                r += 1
