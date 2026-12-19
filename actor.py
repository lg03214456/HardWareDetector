"""
角色視窗：主角（Pet）和夥伴（Buddy）共用的行為

  Actor  動作決定、繪圖、走動（可跨螢幕）、拖曳、對話泡泡、摸頭 / 點擊 / 雙擊 / 連點
  Buddy  跟主角一起出來的夥伴
"""
import random
import time
import tkinter as tk
import traceback

from PIL import ImageTk

import dialogue
from common import FONT, IS_WIN, KEY, KEY_RGB
from critter import CritterArt, FRAMES
from paths import BASE
from winsys import monitor_at, monitor_for_x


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
            if self.pet.visible:
                interval, _, _ = self.render(self.pet.monitor.snapshot())
            else:  # 主角藏起來時夥伴也一起休息，不畫圖
                interval = 1000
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
