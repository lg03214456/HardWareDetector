"""
主角的社交行為：跟夥伴相遇（聊天 / 擊掌 / 追逐 / 一起睡）、
跟其他程式的桌面小人物（例如 UsageBuddy 的小額）打招呼

做成 Mixin，由 pet.py 的 Pet 類別繼承；這裡用到的 self.xxx 都在 Pet 裡初始化。
"""
import random
import time
import traceback

import dialogue
from actor import Buddy
from common import MEET_LEVELS
from critter import CHARACTERS


class SocialMixin:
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
        if not b or not self.visible or self.dnd_active():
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
                free = self.is_free() and not self.card.win and not self.dnd_active()
                self.pals.write(self.x, self.y, self.size, self.size, free, self.state)
                others = self.pals.others()
                g = self.pals.poll_greeting(others)
                if g and not self.dnd_active():  # 對方先跟我打招呼
                    reply, _, cx = g
                    self.dir = 1 if cx > self.x + self.size / 2 else -1
                    self.do_action("wave", 3)
                    self.root.after(1300, lambda: self.say(reply, 3500))
                for o in others if not self.dnd_active() else []:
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
