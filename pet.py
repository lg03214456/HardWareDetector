"""
硬體小管家（小晶 / 豆豆）—— 桌面小人物 + 系統匣圖示（主程式）

  ・CPU 越忙跑越快，滿載或溫度高會流汗；記憶體快滿會喘氣；閒置太久會睡覺
  ・左鍵點一下：開心跳一下 + 分頁資訊卡（總覽 / 建議 / 資安 / 排行 / 硬碟 / 紀錄 / 裝置）
  ・左鍵拖曳：移動位置；雙擊轉身；連點三下戳她；滑鼠停在身上摸頭
  ・右鍵：報告、測速、延遲測試、錯誤紀錄、硬體健康檢查、走動、大小、角色、隱藏、離開
  ・主動通報：吃資源的程式、USB 插拔、耳機孔 / 麥克風插拔、網路斷線、錯誤紀錄、硬碟健康
  ・夥伴：右鍵 →「夥伴一起出來」，小晶和豆豆走到彼此附近會停下來打招呼聊天

程式分成這幾個檔案：
  pet.py         主程式：啟動、動畫主迴圈、時間提醒、右鍵選單、系統匣、更新與重新開啟
  pet_social.py  跟夥伴、其他程式小人物的互動
  pet_checks.py  資安、資源警示、硬體健康、錯誤紀錄、測速、報告
  actor.py       角色視窗共用的行為（主角和夥伴）
  infocard.py    分頁資訊卡
  winsys.py      Windows 系統功能（多螢幕、前景程式、閒置時間、單一實例、開機啟動）
  common.py      顏色、字型、設定檔

只讀取硬體資訊，不會更改任何硬體或系統設定。
執行：pythonw pet.py（或雙擊 run_pet.bat）
"""
import os
import queue
import random
import subprocess
import sys
import threading
import time
import traceback
import tkinter as tk

import dialogue
from actor import Actor
from common import FONT, IS_WIN, KEY, KEY_RGB, MEET_LEVELS, SIZES, fmt_duration, load_settings, \
    save_settings_file
from critter import CHARACTERS, CritterArt
from infocard import InfoCard
from monitor import Monitor
from pals import PalsLink
from paths import BASE, DATA_DIR, FROZEN, data_path
from pet_checks import ChecksMixin
from pet_social import SocialMixin
from security import SecurityMonitor
from history import History
from settings_window import SettingsWindow
from winsys import SHOW_FLAG, ScrubbedLog, acquire_single_instance, autostart_enabled, foreground_app, \
    fullscreen_busy, idle_seconds, monitor_at, monitors, set_autostart, set_dpi_aware

# pythonw 沒有主控台，把錯誤寫進記錄檔方便除錯
LOG_PATH = data_path("pet_error.log")
try:  # 錯誤記錄超過 1 MB 就換新檔，舊的留一份 pet_error.old.log
    if os.path.getsize(LOG_PATH) > 1024 * 1024:
        os.replace(LOG_PATH, data_path("pet_error.old.log"))
except OSError:
    pass
if sys.stderr is None or not hasattr(sys.stderr, "write"):
    sys.stderr = ScrubbedLog(open(LOG_PATH, "a", encoding="utf-8"))  # 使用者名稱、電腦名稱不會寫進紀錄
if sys.stdout is None:
    sys.stdout = sys.stderr


# --------------------------------------------------------------------------- 主角
class Pet(SocialMixin, ChecksMixin, Actor):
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
        self._shown, self.fs_hidden, self.fs_override = True, False, False  # 全螢幕時自動躲起來；使用者手動叫出來就不再躲
        self.quiet_queue, self.last_quiet_check = [], 0.0
        self.init_actor(r, CritterArt(BASE, KEY_RGB, self.settings.get("character", "xiaojing")), self.size, x, y)

        self.visible = True
        self.history, self.last_hist = History(data_path("history.json")), 0.0
        self.bluetooth = []  # 藍牙裝置電量
        self.settings_win = SettingsWindow(self)
        self.alert_last = {}
        self.last_alert_check = self.last_tray = self.last_title = 0.0
        self.up_high_since = None  # 閒置時上傳量一直很高的開始時間
        # 測速 / 錯誤紀錄狀態
        self.speedtest_pct, self.speed_results = 0, {}
        self.errlog, self.errlog_checked, self.errlog_running = None, 0.0, False
        self.battery_health = None
        self.hw_health, self.health_running = None, False  # 硬碟 / 螢幕 / 記憶體健康檢查結果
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
        if IS_WIN:
            threading.Thread(target=self.health_loop, daemon=True).start()
            threading.Thread(target=self.bluetooth_loop, daemon=True).start()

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
    @property
    def visible(self):
        """畫面上看得到（沒有被藏到系統匣，也沒有因為全螢幕自動躲起來）"""
        return self._shown and not self.fs_hidden

    @visible.setter
    def visible(self, v):
        self._shown = v

    def save_settings(self):
        self.settings.update(size=self.size, x=int(self.x), y=int(self.y), wander=self.var_wander.get(),
                             topmost=self.var_top.get(), character=self.art.character,
                             buddy=self.buddy is not None, meet=self.var_meet.get(),
                             same_app_min=int(self.var_same_app.get()), auto_quiet=self.var_auto_quiet.get())
        save_settings_file(self.settings)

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
            now = time.time()
            if now - self.last_hist >= 1:
                self.history.add(s)
                self.last_hist = now
            if now - self.last_quiet_check >= 2:
                self.last_quiet_check = now
                self.update_quiet()
            for ev in self.monitor.pop_events():
                self.handle_event(ev, s)
            if self.visible:
                interval, sweat, glow = self.render(s)
                self.check_meeting()
            else:  # 藏起來的時候不畫角色，只每秒更新一次系統匣圖示，省 CPU
                interval, sweat = 1000, s["cpu"] >= 85 or (s["temp"] is not None and s["temp"] >= 80)
                glow = 0 if s["cpu"] < 30 else 1 if s["cpu"] < 70 else 2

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
    def check_same_app(self, s):
        """同一個程式連續用太久 → 提醒休息。短暫切到別的視窗（2 分鐘內）不會重新計算"""
        limit = int(self.var_same_app.get())
        now = time.time()
        if limit <= 0 or not IS_WIN:
            return
        if idle_seconds() > 300:  # 離開電腦超過 5 分鐘，重新計算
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
        if idle_seconds() > 300:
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

    # ----------------------------------------------------------------- 勿擾模式
    def dnd_active(self):
        until = float(self.settings.get("dnd_until") or 0)
        return until < 0 or until > time.time()

    def is_quiet(self):
        return self.dnd_active() or self.fs_hidden

    def set_dnd(self, minutes):
        """minutes：0 = 關閉、-1 = 直到手動關閉、其他 = 幾分鐘"""
        self.settings["dnd_until"] = -1 if minutes < 0 else (time.time() + minutes * 60 if minutes else 0)
        self.save_settings()
        if minutes:
            self.say("好，我先安靜，有通知會等你忙完再說。" if minutes < 0 else
                     f"好，接下來 {minutes // 60 if minutes >= 60 else minutes} {'小時' if minutes >= 60 else '分鐘'}我會安靜。",
                     3500)
        else:
            self.update_quiet()
            if not self.quiet_queue:
                self.say("勿擾模式關掉了！", 3000)

    def update_quiet(self):
        """每 2 秒檢查：全螢幕程式開著就躲起來；勿擾結束時把累積的通知一次說完"""
        auto = bool(self.settings.get("auto_quiet", True))
        busy = auto and fullscreen_busy()
        if not busy:
            self.fs_override = False
        want_hidden = busy and not self.fs_override and self._shown
        if want_hidden and not self.fs_hidden:
            self.fs_hidden = True
            self.card.close()
            for a in (self, self.buddy):
                if a and a.bubble:
                    a.bubble.withdraw()
            if self.buddy:
                self.buddy.win.withdraw()
            self.root.withdraw()
        elif not want_hidden and self.fs_hidden:
            self.fs_hidden = False
            if self._shown:
                self._restore_windows()
        quiet = self.is_quiet()
        if not quiet and self.quiet_queue:
            q, self.quiet_queue = self.quiet_queue, []
            first_text, first_tab = q[0]
            more = f"\n（另外還有 {len(q) - 1} 則，點「建議」分頁看看）" if len(q) > 1 else ""
            self.root.after(1500, lambda: self.say(f"剛剛你在忙，我先幫你記下來：\n{first_text}{more}", 12000,
                                                   on_click=lambda: self.open_card(first_tab or "advice")))

    # ----------------------------------------------------------------- 說話與提醒
    def notify(self, text, ms=6000, tab=None):
        """說話；如果角色藏在系統匣，改用 Windows 通知；勿擾中先記下來，忙完再說"""
        if self.is_quiet():
            if all(t != text for t, _ in self.quiet_queue):
                self.quiet_queue.append((text, tab))
                del self.quiet_queue[:-5]
            return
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
        self.var_auto_quiet = tk.BooleanVar(value=bool(self.settings.get("auto_quiet", True)))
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
        m.add_command(label="硬體健康檢查", command=lambda: (self.run_health_check(), self.open_card("disk")))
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
        dm = tk.Menu(m, tearoff=0, font=F)
        dm.add_command(label="安靜 1 小時", command=lambda: self.set_dnd(60))
        dm.add_command(label="安靜到我關掉為止", command=lambda: self.set_dnd(-1))
        dm.add_command(label="關閉勿擾", command=lambda: self.set_dnd(0))
        dm.add_separator()
        dm.add_checkbutton(label="全螢幕（遊戲、影片、簡報）時自動躲起來", variable=self.var_auto_quiet,
                           command=self.save_settings)
        m.add_cascade(label="勿擾模式", menu=dm)
        m.add_command(label="設定……", command=self.settings_win.open)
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
        if self.fs_hidden:  # 全螢幕時被叫出來：這次全螢幕就不再自動躲
            self.fs_override, self.fs_hidden = True, False
            self._shown = True
            self._restore_windows()
            return
        if self.visible:
            return
        self.visible = True
        self._restore_windows()

    def _restore_windows(self):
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
            pystray.MenuItem("硬體健康檢查", lambda: put(lambda: (self.run_health_check(), self.open_card("disk")))),
            pystray.MenuItem("產生完整硬體報告", lambda: put(self.make_report)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("勿擾 1 小時", lambda: put(lambda: self.set_dnd(60))),
            pystray.MenuItem("關閉勿擾", lambda: put(lambda: self.set_dnd(0))),
            pystray.MenuItem("設定……", lambda: put(self.settings_win.open)),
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
        self.history.save()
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
