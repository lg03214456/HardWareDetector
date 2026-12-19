"""
設定視窗：把右鍵選單裡的設定集中在一個視窗（右鍵 →「設定……」，或系統匣 →「設定……」）

跟右鍵選單用同一組變數，在哪邊改都會同步，改完立刻生效並存檔。
"""
import time
import tkinter as tk

import dialogue
from common import ACCENT, CARD_BG, CARD_BG2, FONT, IS_WIN, MEET_LEVELS, MUTED, SIZES
from critter import CHARACTERS


class SettingsWindow:
    def __init__(self, pet):
        self.pet = pet
        self.win = None

    def open(self):
        p = self.pet
        p.show()
        if self.win:
            self.win.deiconify()
            self.win.lift()
            return
        w = tk.Toplevel(p.root)
        w.title("硬體小管家：設定")
        w.configure(bg=CARD_BG)
        w.resizable(False, False)
        w.attributes("-topmost", True)
        w.protocol("WM_DELETE_WINDOW", self.close)
        self.win = w
        body = tk.Frame(w, bg=CARD_BG, padx=18, pady=14)
        body.pack()
        self.row = 0

        self.section(body, "角色")
        self.radios(body, "角色", p.var_char, [(n, k) for k, n in CHARACTERS.items()], p.apply_character)
        self.radios(body, "大小", p.var_size, [(n, px) for n, px in SIZES.items()], p.apply_size)
        self.check(body, "夥伴一起出來", p.var_buddy, lambda: p.set_buddy(p.var_buddy.get()))
        self.check(body, "自由走動（可以跨螢幕）", p.var_wander, p.save_settings)
        self.check(body, "永遠在最上層", p.var_top, p.apply_topmost)

        self.section(body, "互動與提醒")
        self.radios(body, "相遇頻率", p.var_meet, [(n, n) for n in MEET_LEVELS], p.save_settings)
        self.radios(body, "休息提醒", p.var_same_app,
                    [(f"{m} 分", m) for m in dialogue.SAME_APP_CHOICES] + [("關閉", 0)], p.reset_same_app)

        self.section(body, "勿擾模式")
        self.check(body, "全螢幕（遊戲、影片、簡報）時自動躲起來，通知等你結束再說", p.var_auto_quiet,
                   p.save_settings)
        f = tk.Frame(body, bg=CARD_BG)
        f.grid(row=self.row, column=0, columnspan=2, sticky="w", pady=(2, 0))
        self.row += 1
        self.dnd_lbl = tk.Label(f, fg=MUTED, bg=CARD_BG, font=(FONT, 9))
        self.dnd_lbl.pack(side="left", padx=(0, 10))
        for text, mins in (("安靜 1 小時", 60), ("安靜到我關掉", -1), ("關閉勿擾", 0)):
            self.button(f, text, lambda m=mins: (p.set_dnd(m), self.update_dnd())).pack(side="left", padx=(0, 6))

        self.section(body, "系統")
        if IS_WIN:
            self.check(body, "開機自動啟動（不需要系統管理員權限）", p.var_autostart, p.toggle_autostart)
        f = tk.Frame(body, bg=CARD_BG)
        f.grid(row=self.row, column=0, columnspan=2, sticky="w", pady=(4, 0))
        self.row += 1
        self.button(f, "打開設定資料夾", p.open_data_dir).pack(side="left", padx=(0, 6))
        self.button(f, "重新開啟小管家", p.restart).pack(side="left", padx=(0, 6))
        tk.Label(body, text="設定會自動儲存在 %APPDATA%\\HardwareBuddy\\settings.json", fg="#6b7387", bg=CARD_BG,
                 font=(FONT, 8)).grid(row=self.row, column=0, columnspan=2, sticky="w", pady=(10, 0))
        self._dnd_loop()
        w.update_idletasks()
        x = min(max(int(p.x) - w.winfo_width() // 2, 0), w.winfo_screenwidth() - w.winfo_width())
        y = max(int(p.y) - w.winfo_height() - 20, 0)
        w.geometry(f"+{x}+{y}")

    def close(self):
        if self.win:
            self.win.destroy()
            self.win = None

    def update_dnd(self):
        if not self.win:
            return
        until = float(self.pet.settings.get("dnd_until") or 0)
        if until < 0:
            text = "目前：安靜中（直到你關掉）"
        elif until > time.time():
            text = f"目前：安靜中（到 {time.strftime('%H:%M', time.localtime(until))}）"
        else:
            text = "目前：沒有開啟"
        self.dnd_lbl.configure(text=text)

    def _dnd_loop(self):
        if self.win:
            self.update_dnd()
            self.win.after(30000, self._dnd_loop)

    # ---------------------------------------------------------------- 小元件
    def section(self, parent, text):
        tk.Label(parent, text=text, fg=ACCENT, bg=CARD_BG, font=(FONT, 11, "bold")).grid(
            row=self.row, column=0, columnspan=2, sticky="w", pady=(10 if self.row else 0, 4))
        self.row += 1

    def check(self, parent, text, var, cmd):
        tk.Checkbutton(parent, text=text, variable=var, command=cmd, fg="white", bg=CARD_BG, font=(FONT, 10),
                       selectcolor=CARD_BG2, activebackground=CARD_BG, activeforeground="white",
                       highlightthickness=0, anchor="w").grid(row=self.row, column=0, columnspan=2, sticky="w")
        self.row += 1

    def radios(self, parent, label, var, choices, cmd):
        tk.Label(parent, text=label, fg=MUTED, bg=CARD_BG, font=(FONT, 10)).grid(row=self.row, column=0, sticky="w",
                                                                                padx=(0, 12))
        f = tk.Frame(parent, bg=CARD_BG)
        f.grid(row=self.row, column=1, sticky="w")
        for text, value in choices:
            tk.Radiobutton(f, text=text, value=value, variable=var, command=cmd, fg="white", bg=CARD_BG,
                           font=(FONT, 10), selectcolor=CARD_BG2, activebackground=CARD_BG,
                           activeforeground="white", highlightthickness=0).pack(side="left", padx=(0, 6))
        self.row += 1

    @staticmethod
    def button(parent, text, cmd):
        b = tk.Label(parent, text=text, fg="#1f2430", bg=ACCENT, font=(FONT, 9, "bold"), padx=8, pady=2,
                     cursor="hand2")
        b.bind("<Button-1>", lambda e: cmd())
        return b
