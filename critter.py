"""
角色動畫：用 Pillow 即時畫出每一格（全部是原創角色）。

角色（character）：
    xiaojing  小晶：Q 版硬體精靈女孩，頭上的 CPU 晶片髮夾會隨 CPU 使用率發光
    doudou    豆豆：圓滾滾的小動物

狀態（state）：
    stand  站著（會眨眼）
    walk   走路
    run    跑步（CPU 忙的時候）
    pant   喘氣（記憶體快滿的時候）
    yawn   打哈欠（快睡著）
    sleep  睡覺（電腦很閒的時候）
    happy  開心跳起來（被點的時候）
    worried  擔心（網路斷線、發現錯誤紀錄）
    wave   揮手（裝置拔掉時說掰掰）
道具（prop）：magnify 放大鏡、disk 硬碟、usb 隨身碟、question 問號、headphones 耳機、mic 麥克風
另外可疊加 sweat（流汗：CPU 滿載或溫度高）、glow（髮夾亮度 0~2）。

想換成自己的圖：在 skins/custom/ 放 PNG（透明背景、角色面向右邊），
檔名為 <狀態>_<編號>.png，例如 walk_0.png ~ walk_3.png、run_0.png ...
至少要有 walk_0.png；缺少的狀態會用 walk 代替。
"""
import glob
import math
import os
from functools import lru_cache

from PIL import Image, ImageDraw, ImageOps

STATES = ["stand", "walk", "run", "pant", "yawn", "sleep", "happy", "worried", "wave"]
PROPS = [None, "magnify", "disk", "usb", "question", "headphones", "mic", "shield"]
FRAMES = 4
CHARACTERS = {"xiaojing": "小晶", "doudou": "豆豆"}
# 角色在視窗裡的相對大小（人物比寵物高一點）
CHAR_SCALE = {"xiaojing": 1.0, "doudou": 0.85}

OUT = (70, 48, 40, 255)
WHITE = (255, 255, 255, 255)
MOUTH_IN = (150, 52, 52, 255)
TONGUE = (255, 128, 138, 255)
SWEAT = (140, 200, 255, 255)
SWEAT_OUT = (60, 120, 200, 255)
LINE = (160, 140, 130, 255)


class _Ctx:
    """把 0~100 的座標換算成實際像素的小幫手"""

    def __init__(self, size, K=4):
        self.S = size * K
        self.img = Image.new("RGBA", (self.S, self.S), (0, 0, 0, 0))
        self.d = ImageDraw.Draw(self.img)
        self.u = self.S / 100.0

    def E(self, cx, cy, rx, ry, fill, outline=OUT, w=2.0):
        u = self.u
        box = [(cx - rx) * u, (cy - ry) * u, (cx + rx) * u, (cy + ry) * u]
        if outline:
            self.d.ellipse(box, fill=fill, outline=outline, width=max(1, int(w * u)))
        else:
            self.d.ellipse(box, fill=fill)

    def R(self, x0, y0, x1, y1, r, fill, outline=OUT, w=2.0):
        u = self.u
        self.d.rounded_rectangle([x0 * u, y0 * u, x1 * u, y1 * u], radius=r * u, fill=fill,
                                 outline=outline, width=max(1, int(w * u)) if outline else 0)

    def P(self, pts, fill, outline=None, w=2.0):
        u = self.u
        self.d.polygon([(x * u, y * u) for x, y in pts], fill=fill)
        if outline:
            self.L(pts + [pts[0]], outline, w)

    def L(self, pts, fill=OUT, w=2.0):
        u = self.u
        self.d.line([(x * u, y * u) for x, y in pts], fill=fill, width=max(1, int(w * u)), joint="curve")

    def A(self, cx, cy, rx, ry, start, end, fill=OUT, w=2.0):
        u = self.u
        self.d.arc([(cx - rx) * u, (cy - ry) * u, (cx + rx) * u, (cy + ry) * u], start, end,
                   fill=fill, width=max(1, int(w * u)))

    def done(self, size):
        return self.img.resize((size, size), Image.LANCZOS)


def _eyes_closed(c, xs, y, color, w=2.0):
    for x in xs:
        c.A(x, y, 4, 3, 20, 160, color, w)


def _effects(c, state, p, sweat, head_cx, head_top, mouth_x, mouth_y):
    """速度線、汗滴、喘氣白煙、睡覺的 Z（兩個角色共用）"""
    if state == "run":
        for i, y in enumerate((50, 62, 74)):
            off = ((p + i) % 2) * 3
            c.L([(3 + off, y), (15 + off, y)], LINE, 2)
    if state == "pant":
        for i in range(2):
            k = (p + i * 2) % FRAMES
            c.E(mouth_x + 12 + k * 2.2, mouth_y - k * 2, 1.8 + k * 0.5, 1.8 + k * 0.5, WHITE, (190, 190, 190, 255), 1)
    if sweat:
        for sx, sy in ((head_cx + 25, head_top + 10 + (p % 2)), (head_cx - 24, head_top + 14 + ((p + 1) % 2))):
            c.P([(sx, sy - 6), (sx - 3, sy), (sx + 3, sy)], SWEAT)
            c.E(sx, sy + 0.5, 3, 3, SWEAT, SWEAT_OUT, 1)
    if state == "sleep":
        for i, (zx, zy, zs) in enumerate(((76, 22, 6), (86, 10, 8))):
            if i <= p % 3:
                c.L([(zx, zy), (zx + zs, zy), (zx, zy + zs), (zx + zs, zy + zs)], OUT, 1.8)


# --------------------------------------------------------------------------- 小晶
HAIR = (120, 214, 190, 255)
HAIR_DARK = (78, 168, 148, 255)
HAIR_OUT = (40, 105, 95, 255)
SKIN = (255, 228, 210, 255)
SKIN_OUT = (150, 100, 85, 255)
HOOD = (92, 108, 160, 255)
HOOD_DARK = (68, 80, 125, 255)
CIRCUIT = (140, 235, 210, 255)
LEGS = (58, 62, 84, 255)
SHOE = (245, 245, 250, 255)
IRIS = (46, 128, 140, 255)
IRIS_LIGHT = (110, 205, 200, 255)
PUPIL = (22, 60, 72, 255)
PCB = (30, 70, 52, 255)
GOLD = (230, 190, 80, 255)
GLOW = [(95, 130, 115, 255), (120, 240, 200, 255), (200, 255, 245, 255)]
RAM_PCB = (40, 120, 70, 255)
RAM_CHIP = (30, 30, 36, 255)


def _heart(c, x, y, s, fill=(255, 120, 150, 255)):
    c.E(x - s * 0.5, y, s * 0.6, s * 0.6, fill, None)
    c.E(x + s * 0.5, y, s * 0.6, s * 0.6, fill, None)
    c.P([(x - s * 1.08, y + s * 0.15), (x + s * 1.08, y + s * 0.15), (x, y + s * 1.4)], fill)


def _sparkle(c, x, y, s, fill=(255, 225, 120, 255)):
    c.P([(x, y - s), (x + s * 0.28, y - s * 0.28), (x + s, y), (x + s * 0.28, y + s * 0.28),
         (x, y + s), (x - s * 0.28, y + s * 0.28), (x - s, y), (x - s * 0.28, y - s * 0.28)], fill)


def _prop(c, prop, hand, body, head, p):
    """畫道具。hand / body：手和身體前方的座標；head：(頭中心 x, 頭中心 y, 頭頂 y, 頭半寬)"""
    hx_, hy_ = hand or (0, 0)
    if prop == "magnify":
        lx, ly = hx_ + 5, hy_ - 7
        c.L([(hx_, hy_), (lx - 3, ly + 3)], (120, 80, 50, 255), 2.6)
        c.E(lx, ly, 5.5, 5.5, (205, 235, 255, 255), OUT, 1.8)
        c.A(lx - 1, ly - 1, 3, 3, 200, 260, WHITE, 1.2)
    elif prop == "shield":  # 資安提醒：舉起盾牌
        x, y = hx_ + 3, hy_ - 6
        pts = [(x - 7, y - 8), (x + 7, y - 8), (x + 7, y + 1), (x, y + 9), (x - 7, y + 1)]
        c.P(pts, (80, 140, 230, 255), OUT, 1.6)
        c.P([(x - 4.5, y - 5.5), (x + 4.5, y - 5.5), (x + 4.5, y + 0.5), (x, y + 6), (x - 4.5, y + 0.5)],
            (130, 185, 250, 255))
        c.L([(x - 3, y - 1), (x - 0.5, y + 1.8), (x + 3.5, y - 3.5)], WHITE, 1.6)
        if p % 2:
            _sparkle(c, x + 9, y - 9, 2)
    elif prop == "disk":
        bx_, by_ = body
        c.R(bx_ - 9, by_ - 6, bx_ + 9, by_ + 6, 1.5, (160, 168, 185, 255), OUT, 1.6)
        c.R(bx_ - 6, by_ - 4, bx_ + 6, by_ + 1, 0.8, (110, 120, 140, 255), None)
        c.E(bx_ + 6, by_ + 3.5, 1, 1, (90, 220, 140, 255), None)
        for sx in (-1, 1):
            c.E(bx_ + sx * 9.5, by_ + 1, 3, 3, SKIN, SKIN_OUT, 1.3)
    elif prop == "usb":
        x, y = hx_, hy_ - 7
        c.R(x - 2.5, y - 3, x + 2.5, y + 6, 1, (70, 130, 230, 255), OUT, 1.3)
        c.R(x - 1.8, y - 7, x + 1.8, y - 3, 0.4, (210, 215, 225, 255), OUT, 1.1)
        _sparkle(c, x + 6, y - 6, 2 + (p % 2))
    elif prop == "mic":
        x, y = hx_, hy_ - 4
        c.L([(x, y + 4), (x + 1.5, y - 3)], (60, 60, 70, 255), 2.4)
        c.E(x + 2, y - 5.5, 3.2, 3.2, (190, 195, 205, 255), OUT, 1.3)
        c.L([(x + 0.4, y - 6), (x + 3.6, y - 6)], (140, 145, 155, 255), 0.9)
        for i in range(2):  # 音符
            nx, ny = x + 8 + i * 6, y - 10 - ((p + i) % 2) * 3
            c.E(nx, ny + 3, 1.6, 1.2, OUT, None)
            c.L([(nx + 1.4, ny + 3), (nx + 1.4, ny - 2)], OUT, 1)
    elif prop == "headphones":
        cx_, cy_, top, w = head
        c.A(cx_, cy_ + 2, w + 1, cy_ + 2 - top + 2, 185, 355, (60, 64, 80, 255), 3.2)
        for sx in (-1, 1):
            x = cx_ + sx * (w - 1)
            c.R(x - 4, cy_ - 1, x + 4, cy_ + 12, 3, (235, 110, 140, 255), OUT, 1.5)
            c.R(x - 2, cy_ + 1, x + 2, cy_ + 10, 1.5, (255, 190, 205, 255), None)
        for i in range(2):  # 音符
            nx, ny = cx_ + w + 6 + i * 5, cy_ - 14 - ((p + i) % 2) * 3
            c.E(nx, ny + 3, 1.6, 1.2, OUT, None)
            c.L([(nx + 1.4, ny + 3), (nx + 1.4, ny - 2)], OUT, 1)
    elif prop == "question":
        cx_, cy_, top, w = head
        x, y = cx_ - w + 2, top - 2 + (p % 2)
        c.A(x, y, 3.2, 3.2, 180, 30, (90, 140, 230, 255), 2)
        c.L([(x + 2.6, y + 1.8), (x, y + 4), (x, y + 6)], (90, 140, 230, 255), 2)
        c.E(x, y + 9, 1.2, 1.2, (90, 140, 230, 255), None)


def _draw_xiaojing(state, phase, sweat, blink, glow, size, prop=None):
    c = _Ctx(size)
    p = phase % FRAMES
    a = p * math.pi / 2
    bob = {"walk": [0, -1.2, 0, -1.2], "run": [0, -2.5, -1, -2.5], "pant": [0, -1, 0, -1],
           "stand": [0, -0.6, -0.9, -0.6], "yawn": [0, -0.4, -0.8, -0.4], "sleep": [0, 0.5, 0.8, 0.5],
           "happy": [0, -6, -9, -6], "worried": [0, 0, 0, 0], "wave": [0, -0.5, 0, -0.5]}[state][p]
    lean = 2.5 if state == "run" else 0
    sit = 6 if state == "sleep" else 0
    hx, hy = 50 + lean, 34 + bob + sit          # 頭的中心（Q 版：頭大身體小）
    bx, by = 50 + lean * 0.5, 71 + bob * 0.8 + sit
    fx = hx + 2                                  # 臉朝右稍微偏移
    foot_lift = min(0, bob) if state == "happy" else 0

    # 腳
    if state != "sleep":
        if state in ("walk", "pant", "run"):
            ax, ay = {"walk": (2.5, 1.8), "pant": (1.8, 1.2), "run": (5, 3)}[state]
            l = (45 + lean + ax * math.cos(a), -ay * max(0.0, math.sin(a)))
            r = (55 + lean - ax * math.cos(a), -ay * max(0.0, -math.sin(a)))
        else:
            l, r = (45, foot_lift), (55, foot_lift)
        for lx, dy in (l, r):
            c.R(lx - 3, 78 + dy, lx + 3, 86 + dy, 3, LEGS, OUT, 1.5)
            c.E(lx + 0.8, 87 + dy, 4.3, 2.8, SHOE, OUT, 1.5)

    # 手
    swing = {"walk": 3, "pant": 2, "run": 5}.get(state, 0) * math.cos(a)
    if state == "happy":  # 開心舉手
        for sx in (-1, 1):
            c.E(bx + sx * 13, by - 9, 3.2, 5.5, HOOD if sx > 0 else HOOD_DARK, OUT, 1.5)
            c.E(bx + sx * 14, by - 14, 2.8, 2.8, SKIN, SKIN_OUT, 1.3)
    elif state != "sleep" and prop != "disk":
        c.E(bx - 12 - swing * 0.5, by + 1 + swing * 0.3, 3.5, 6, HOOD_DARK, OUT, 1.5)

    # 身體（連帽外套）
    c.R(bx - 12, by - 8, bx + 12, by + 9, 7, HOOD, OUT, 1.8)
    c.L([(bx - 7, by - 1), (bx - 7, by + 4), (bx - 3, by + 4)], CIRCUIT, 1.3)
    c.E(bx - 3, by + 4, 1.2, 1.2, CIRCUIT, None)
    c.L([(bx + 5, by - 3), (bx + 5, by + 2), (bx + 8.5, by + 2)], CIRCUIT, 1.3)
    c.E(bx + 8.5, by + 2, 1.2, 1.2, CIRCUIT, None)
    c.E(bx, by - 8, 8.5, 3, HOOD_DARK, OUT, 1.5)       # 帽子領口
    for sx in (-2.5, 2.5):                               # 帽繩
        c.L([(bx + sx, by - 6), (bx + sx, by - 1)], WHITE, 1.2)
        c.E(bx + sx, by - 0.5, 0.9, 0.9, WHITE, None)

    if state == "sleep":  # 抱著記憶體抱枕
        c.R(bx - 17, by - 3, bx + 17, by + 6, 2, RAM_PCB, OUT, 1.6)
        for i in range(4):
            c.R(bx - 14 + i * 7.5, by - 1, bx - 9.5 + i * 7.5, by + 2.5, 0.8, RAM_CHIP, None)
        for i in range(8):
            c.R(bx - 15 + i * 3.8, by + 3.6, bx - 13.4 + i * 3.8, by + 5.4, 0.2, GOLD, None)
        c.E(bx - 16, by + 1, 3.5, 3.5, SKIN, SKIN_OUT, 1.3)
        c.E(bx + 16, by + 1, 3.5, 3.5, SKIN, SKIN_OUT, 1.3)
    elif state == "yawn":
        c.E(fx + 3, hy + 15, 3.2, 3.2, SKIN, SKIN_OUT, 1.3)  # 小手遮嘴
    elif state == "wave":  # 揮手
        wv = 2 if p % 2 else -1
        c.E(bx + 15 + wv * 0.4, by - 7, 3.2, 6, HOOD, OUT, 1.5)
        c.E(bx + 20 + wv, by - 14, 3, 3, SKIN, SKIN_OUT, 1.3)
        for k in (0, 1):
            c.A(bx + 20 + wv, by - 14, 5 + k * 2.5, 5 + k * 2.5, 290, 350, LINE, 1)
    elif prop == "disk":
        _prop(c, "disk", None, (bx, by + 1), None, p)
    elif state != "happy":
        hand_y = by + 1 - swing * 0.3
        c.E(bx + 12 + swing * 0.5, hand_y, 3.5, 6, HOOD, OUT, 1.5)
        c.E(bx + 12.5 + swing * 0.7, hand_y + 5, 2.7, 2.7, SKIN, SKIN_OUT, 1.3)

    # 後髮（圓圓的鮑伯頭）
    c.E(hx, hy + 2, 28, 27, HAIR_DARK, HAIR_OUT, 2)
    c.R(hx - 28, hy + 2, hx + 28, hy + 20, 11, HAIR_DARK, HAIR_OUT, 2)

    # 臉（圓臉）
    c.E(hx + 1, hy + 6, 23, 20, SKIN, SKIN_OUT, 1.5)

    # 呆毛（會跟著晃）
    sway = [0, 1.5, 0, -1.5][p] + (2 if state == "run" else 0)
    tip = [(hx + 1, hy - 24), (hx + 3 + sway * 0.5, hy - 31), (hx + 8 + sway, hy - 33)]
    c.L(tip, HAIR_OUT, 3.4)
    c.L(tip, HAIR, 1.8)

    # 瀏海與頭頂
    c.d.chord([(hx - 27) * c.u, (hy - 26) * c.u, (hx + 27) * c.u, (hy + 24) * c.u], 180, 360,
              fill=HAIR, outline=HAIR_OUT, width=int(2 * c.u))
    bangs = [(hx - 25, hy), (hx - 19, hy + 7), (hx - 13, hy), (hx - 6, hy + 6.5),
             (hx + 1, hy - 1), (hx + 8, hy + 6.5), (hx + 14, hy), (hx + 20, hy + 6), (hx + 25, hy)]
    c.P(bangs + [(hx + 25, hy - 3), (hx - 25, hy - 3)], HAIR)
    c.L(bangs, HAIR_OUT, 1.5)
    for sx in (hx - 24, hx + 25):  # 兩側髮束，尾端微微內捲
        c.R(sx - 4.5, hy - 1, sx + 4.5, hy + 20, 4.5, HAIR, HAIR_OUT, 1.5)
    c.A(hx - 7, hy - 14, 10, 5, 200, 300, (205, 252, 240, 255), 1.6)  # 光澤

    # CPU 晶片髮夾（隨 CPU 使用率發光）
    cx_, cy_ = hx + 17, hy - 16
    if glow >= 2:
        for ang in range(0, 360, 45):
            r0, r1 = 6.5, 9.5 + (p % 2)
            ra = math.radians(ang)
            c.L([(cx_ + r0 * math.cos(ra), cy_ + r0 * math.sin(ra)),
                 (cx_ + r1 * math.cos(ra), cy_ + r1 * math.sin(ra))], GLOW[1], 1.3)
    for i in (-2.2, 0, 2.2):
        c.L([(cx_ - 6, cy_ + i), (cx_ - 4.2, cy_ + i)], GOLD, 1.0)
        c.L([(cx_ + 4.2, cy_ + i), (cx_ + 6, cy_ + i)], GOLD, 1.0)
        c.L([(cx_ + i, cy_ - 6), (cx_ + i, cy_ - 4.2)], GOLD, 1.0)
        c.L([(cx_ + i, cy_ + 4.2), (cx_ + i, cy_ + 6)], GOLD, 1.0)
    c.R(cx_ - 4.4, cy_ - 4.4, cx_ + 4.4, cy_ + 4.4, 1, PCB, OUT, 1.1)
    c.R(cx_ - 2.2, cy_ - 2.2, cx_ + 2.2, cy_ + 2.2, 0.6, GLOW[glow], None)

    # 大眼睛
    ey = hy + 9
    if state == "happy":
        for x in (fx - 8.5, fx + 8.5):       # ^ ^
            c.A(x, ey + 2, 4, 3.6, 200, 340, OUT, 2)
    elif blink or state in ("sleep", "yawn"):
        _eyes_closed(c, (fx - 8.5, fx + 8.5), ey, OUT, 1.8)
    else:
        for x in (fx - 8.5, fx + 8.5):
            c.E(x, ey, 4.6, 5.8, IRIS, None)
            c.E(x, ey + 2.2, 3.4, 2.8, IRIS_LIGHT, None)
            c.E(x, ey + 0.3, 2.1, 2.8, PUPIL, None)
            c.A(x, ey - 0.3, 5, 6.2, 195, 345, OUT, 1.9)        # 上眼線
            c.L([(x + 4.2, ey - 3.6), (x + 6, ey - 5)], OUT, 1.2)  # 小睫毛
            c.E(x + 1.6, ey - 2.3, 1.9, 1.9, WHITE, None)
            c.E(x - 1.7, ey + 2.8, 0.9, 0.9, WHITE, None)

    if state == "worried":  # 八字眉
        c.L([(fx - 12.5, ey - 7.5), (fx - 5.5, ey - 9.5)], HAIR_OUT, 1.5)
        c.L([(fx + 5.5, ey - 9.5), (fx + 12.5, ey - 7.5)], HAIR_OUT, 1.5)

    # 臉紅（腮紅 + 斜線）
    blush = (255, 110, 120, 255) if sweat else (255, 172, 175, 255)
    for x in (fx - 14, fx + 14):
        c.E(x, ey + 6.5, 4 if sweat else 3.4, 2, blush, None)
        for k in (-1.5, 0, 1.5):
            c.L([(x + k - 0.6, ey + 7.3), (x + k + 0.6, ey + 5.7)], (240, 120, 130, 255), 0.8)

    # 嘴巴
    my = hy + 17
    if state == "yawn":
        pass
    elif state == "happy":
        c.d.chord([(fx - 3) * c.u, (my - 3) * c.u, (fx + 3) * c.u, (my + 3) * c.u], 0, 180,
                  fill=MOUTH_IN, outline=OUT, width=int(1.2 * c.u))
        c.E(fx, my + 1.6, 1.5, 0.9, TONGUE, None)
    elif state == "pant" or (state == "run" and sweat):
        c.E(fx, my, 2.4, 2.1, MOUTH_IN, OUT, 1.1)
        c.E(fx, my + 1.2, 1.5, 0.9, TONGUE, None)
    elif state == "worried":
        c.A(fx, my + 1.2, 2.2, 1.6, 200, 340, OUT, 1.3)
    elif state == "sleep":
        c.A(fx, my - 1, 1.8, 1.3, 20, 160, SKIN_OUT, 1.3)
        c.E(fx + 4, my + 1, 1.1, 1.4, (190, 230, 255, 255), None)  # 小泡泡
    else:  # ω 貓嘴
        for mx in (fx - 1.6, fx + 1.6):
            c.A(mx, my - 1, 1.6, 1.6, 10, 170, OUT, 1.3)

    # 開心時的愛心與星星
    if state == "happy":
        _heart(c, hx + 25, hy - 18 - p * 1.5, 3.2)
        _sparkle(c, hx - 25, hy - 14 + (p % 2) * 2, 3 + (p % 2))
        _sparkle(c, hx + 30, hy + 2, 2 + ((p + 1) % 2))

    if prop in ("magnify", "mic", "usb", "shield"):
        hand = (bx + 18, by - 14) if state == "happy" else (bx + 13, by + 6)
        _prop(c, prop, hand, (bx, by), (hx, hy, hy - 26, 27), p)
    elif prop in ("headphones", "question"):
        _prop(c, prop, None, None, (hx, hy, hy - 26, 27), p)

    _effects(c, state, p, sweat, hx, hy - 26, fx, my)
    return c.done(size)


# --------------------------------------------------------------------------- 豆豆
D_OUT = (92, 58, 36, 255)
D_BODY = (242, 172, 96, 255)
D_BELLY = (255, 238, 210, 255)
D_EAR_IN = (255, 176, 168, 255)
D_EYE = (45, 32, 30, 255)


def _draw_doudou(state, phase, sweat, blink, glow, size, prop=None):
    c = _Ctx(size)
    p = phase % FRAMES
    a = p * math.pi / 2
    bob = {"walk": [0, -1.5, 0, -1.5], "run": [0, -3, -1, -3], "pant": [0, -1, 0, -1],
           "stand": [0, 0, 0, 0], "yawn": [0, -0.5, -1, -0.5], "sleep": [0, 0.6, 1, 0.6],
           "happy": [0, -6, -9, -6], "worried": [0, 0, 0, 0], "wave": [0, -3, 0, -3]}[state][p]
    lean = 3 if state == "run" else 0
    cx, cy, ry = 50 + lean, 58 + bob, 27
    if state == "sleep":
        cy, ry = 62 + bob, 24

    c.E(cx - 29, cy + 9, 5, 5, D_BODY, D_OUT, 2.2)
    for ex in (cx - 16, cx + 18):
        c.E(ex, cy - ry + 3, 8, 8, D_BODY, D_OUT, 2.2)
        c.E(ex, cy - ry + 3, 4.2, 4.2, D_EAR_IN, None)
    if state in ("walk", "pant", "run"):
        ax, ay = {"walk": (3, 2), "pant": (2, 1.5), "run": (8, 3.5)}[state]
        lx, ly = 41 + lean + ax * math.cos(a), 85 - ay * max(0.0, math.sin(a))
        rx, ry2 = 59 + lean - ax * math.cos(a), 85 - ay * max(0.0, -math.sin(a))
    else:
        lx, ly, rx, ry2 = 41, 85.5, 59, 85.5
    if state != "sleep":
        c.E(lx, ly, 6, 4, D_BODY, D_OUT, 2.2)
        c.E(rx, ry2, 6, 4, D_BODY, D_OUT, 2.2)
    c.E(cx, cy, 30, ry, D_BODY, D_OUT, 2.2)
    c.E(cx + 3, cy + 8, 17, 13 if state != "sleep" else 11, D_BELLY, None)

    fx, ey = cx + 5, cy - 5
    if state in ("happy", "wave"):
        for x in (fx - 10, fx + 10):
            c.A(x, ey + 2, 4, 3.6, 200, 340, D_EYE, 2.2)
    elif blink or state in ("sleep", "yawn"):
        _eyes_closed(c, (fx - 10, fx + 10), ey, D_EYE, 2.2)
    else:
        for x in (fx - 10, fx + 10):
            c.E(x, ey, 3.6, 4.2, D_EYE, None)
            c.E(x + 1.2, ey - 1.6, 1.3, 1.3, WHITE, None)
    for x in (fx - 17, fx + 17):
        c.E(x, cy + 3, 5 if sweat else 4.3, 2.8 if sweat else 2.4,
            (255, 95, 95, 255) if sweat else (255, 150, 140, 255), None)
    c.E(fx, cy - 0.5, 1.7, 1.2, D_OUT, None)
    if state == "yawn":
        r = [2.0, 3.8, 5.0, 3.8][p]
        c.E(fx, cy + 4 + r * 0.4, r * 0.9, r, MOUTH_IN, D_OUT, 1.4)
    elif state == "pant" or (state == "run" and sweat):
        c.E(fx, cy + 4.5, 3.4, 3.0, MOUTH_IN, D_OUT, 1.3)
        c.E(fx, cy + 6.3, 2.2, 1.5, TONGUE, None)
    elif state == "sleep":
        c.L([(fx - 2, cy + 3), (fx + 2, cy + 3)], D_OUT, 1.6)
    elif state == "worried":
        c.A(fx, cy + 5, 2.4, 1.8, 200, 340, D_OUT, 1.6)
        c.L([(fx - 14, ey - 7), (fx - 7, ey - 9)], D_OUT, 1.6)
        c.L([(fx + 7, ey - 9), (fx + 14, ey - 7)], D_OUT, 1.6)
    else:
        for mx in (fx - 2.2, fx + 2.2):
            c.A(mx, cy + 2.3, 2.2, 2.1, 0, 180, D_OUT, 1.6)
    if state == "happy":
        _heart(c, cx + 26, cy - 30 - p * 1.5, 3.4)
        _sparkle(c, cx - 26, cy - 26 + (p % 2) * 2, 3 + (p % 2))
    if prop:
        _prop(c, prop, (cx + 26, cy + 10), (cx + 3, cy + 10), (cx, cy - 4, cy - ry - 2, 29), p)
    _effects(c, state, p, sweat, cx, cy - ry, fx, cy + 4)
    return c.done(size)


DRAWERS = {"xiaojing": _draw_xiaojing, "doudou": _draw_doudou}


class CritterArt:
    """提供每一格動畫圖：pet_frame() 給桌面視窗（去背成指定顏色），tray_frame() 給系統匣"""

    def __init__(self, base_dir, key_rgb, character="xiaojing"):
        self.key_rgb = key_rgb
        self.character = character if character in DRAWERS else "xiaojing"
        self.custom = {}
        dirs = [os.path.join(base_dir, "skins", "custom")]
        try:
            import paths
            dirs = paths.skin_dirs() + dirs
        except ImportError:
            pass
        skin = next((d for d in dirs if os.path.isfile(os.path.join(d, "walk_0.png"))), None)
        if skin:
            for st in STATES:
                files = sorted(glob.glob(os.path.join(skin, f"{st}_*.png")))
                if files:
                    self.custom[st] = [Image.open(f).convert("RGBA") for f in files]

    @property
    def name(self):
        return "小幫手" if self.custom else CHARACTERS[self.character]

    def _raw(self, state, phase, sweat, blink, glow, size, prop=None):
        if self.custom:
            frames = self.custom.get(state) or self.custom.get("stand") or self.custom["walk"]
            im = frames[phase % len(frames)]
            scale = size / max(im.size)
            im = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.LANCZOS)
            canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            canvas.paste(im, ((size - im.width) // 2, size - im.height), im)
            return canvas
        return DRAWERS[self.character](state, phase, sweat, blink, glow, size, prop)

    @lru_cache(maxsize=1024)
    def pet_frame(self, state, phase, sweat, blink, flip, size, glow=0, prop=None):
        scale = 1.0 if self.custom else CHAR_SCALE.get(self.character, 1.0)
        inner = max(16, int(size * scale))
        im = self._raw(state, phase, sweat, blink, glow, inner, prop)
        if inner != size:  # 縮小的角色放在視窗底部中間，腳跟另一隻對齊
            canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            canvas.paste(im, ((size - inner) // 2, size - inner), im)
            im = canvas
        if flip:
            im = ImageOps.mirror(im)
        # 透明度二值化，避免邊緣出現去背色的毛邊
        mask = im.getchannel("A").point(lambda v: 255 if v >= 110 else 0)
        bg = Image.new("RGB", im.size, self.key_rgb)
        bg.paste(im.convert("RGB"), (0, 0), mask)
        return bg

    @lru_cache(maxsize=128)
    def tray_frame(self, state, phase, sweat, glow=0, prop=None):
        return self._raw(state, phase, sweat, False, glow, 64, prop)


def sprite_sheet(path, character="xiaojing", size=110):
    """輸出所有動畫格的預覽圖（測試用）"""
    art = CritterArt(os.path.dirname(os.path.abspath(__file__)), (255, 255, 255), character)
    rows = [(st, False, 0, None) for st in STATES] + [
        ("run", True, 2, None), ("stand", False, 0, "magnify"), ("run", False, 1, "disk"),
        ("happy", False, 0, "usb"), ("happy", False, 0, "headphones"), ("happy", False, 0, "mic"),
        ("worried", False, 0, "question"), ("stand", False, 0, "shield")]
    sheet = Image.new("RGB", (size * FRAMES, size * len(rows)), (255, 255, 255))
    for r, (st, sw, gl, pr) in enumerate(rows):
        for f in range(FRAMES):
            g = gl if st == "run" and sw else (1 if st == "run" else 0)
            sheet.paste(art.pet_frame(st, f, sw, False, False, size, g, pr), (f * size, r * size))
    sheet.save(path)


if __name__ == "__main__":
    for ch in CHARACTERS:
        sprite_sheet(f"sprite_preview_{ch}.png", ch)
        print(f"已輸出 sprite_preview_{ch}.png")
