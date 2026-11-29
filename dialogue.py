"""
台詞與對話規則 —— 想改台詞、加話題，改這個檔案就好。

【相遇時的話題怎麼決定】
  1. 由上往下檢查 MEETING_TOPICS，第一個「條件」成立的話題就被選中
     （所以越上面優先度越高，例如網路斷線比 CPU 忙更優先）。
  2. 都不成立時，用 DAILY（日常閒聊）。
  3. 選中話題後，從它的幾組對話裡隨機挑一組，避免每次都一樣。

【對話格式】
  每組對話是一個 list，每一句是 ("A" 或 "B", "台詞")：
    A = 主角（先開口的那個）、B = 夥伴
  台詞裡可以用這些變數，會自動換成實際數值：
    {A} {B}       兩個角色的名字
    {cpu} {mem}   CPU、記憶體使用率（%）
    {free}        記憶體剩餘百分比
    {temp}        CPU 溫度
    {hour}        現在幾點
"""
import random
import time


def _hour():
    return time.localtime().tm_hour


# (話題名稱, 條件, [對話1, 對話2, ...])
MEETING_TOPICS = [
    ("網路斷線", lambda s: not s["online"], [
        [("A", "{B}，網路斷了耶……"), ("B", "嗯，我們一起在這裡等它回來吧。")],
        [("A", "網路不見了……"), ("B", "別擔心，我會一直盯著的！"), ("A", "嗯，謝謝你。")],
    ]),
    ("溫度高", lambda s: s["temp"] is not None and s["temp"] >= 75, [
        [("A", "好熱喔……{temp}°C 了。"), ("B", "{A}撐著點，我幫你搧搧風！")],
        [("B", "{A}，你的臉好紅！"), ("A", "因為 CPU 好燙啦……"), ("B", "要提醒主人檢查散熱喔。")],
    ]),
    ("CPU 很忙", lambda s: s["cpu"] >= 70, [
        [("A", "呼……CPU {cpu}%，跑得好累。"), ("B", "加油！記憶體那邊我幫你顧著！")],
        [("B", "主人在做什麼大工程嗎？"), ("A", "CPU 都 {cpu}% 了，應該是！"), ("B", "那我們別吵他～")],
    ]),
    ("記憶體快滿", lambda s: s["mem"] >= 85, [
        [("A", "記憶體用了 {mem}%，好擠喔……"), ("B", "要不要提醒主人關掉幾個程式？")],
        [("B", "我剛剛差點擠不進記憶體裡……"), ("A", "只剩 {free}% 了，大家擠一擠吧！")],
    ]),
    ("半夜", lambda s: _hour() >= 23 or _hour() < 5, [
        [("A", "已經 {hour} 點了，主人還在用電腦耶。"), ("B", "我們提醒他早點休息吧～")],
        [("B", "好睏喔……"), ("A", "主人不睡，我們也不能睡！"), ("B", "那……我偷偷閉一下眼睛。")],
    ]),
    ("早上", lambda s: 5 <= _hour() < 10, [
        [("A", "早安，{B}！"), ("B", "早安～今天也一起加油！")],
        [("B", "早上的 CPU 好清爽喔。"), ("A", "才 {cpu}%，很適合做事！")],
    ]),
    ("午餐時間", lambda s: 11 <= _hour() < 14, [
        [("A", "{B}，主人吃午餐了嗎？"), ("B", "不知道耶，我們提醒他一下好了！")],
    ]),
]

# 都不符合時的日常閒聊
DAILY = [
    [("A", "嗨，{B}！今天還好嗎？"), ("B", "很好！CPU 才 {cpu}%，很輕鬆～")],
    [("A", "一起巡邏電腦吧！"), ("B", "好！我去看看硬碟有沒有乖乖的。")],
    [("A", "{B}，你剛剛跑去哪了？"), ("B", "我在數有幾個程式開著，好多喔！"), ("A", "數完了嗎？"), ("B", "……數到一半忘了。")],
    [("A", "主人的電腦今天很健康呢。"), ("B", "嗯！我們繼續保持～")],
    [("A", "記憶體還有 {free}% 空間耶。"), ("B", "太好了，夠我們在裡面跳舞了！")],
    [("B", "{A}，你的髮夾在發光耶。"), ("A", "因為 CPU 在動呀！")],
]

# 相遇時除了聊天，還可能做的互動（權重越大越常出現）
MEET_ACTIONS = {"talk": 5, "highfive": 2, "chase": 2}
HIGHFIVE = [("A", "擊掌！"), ("B", "耶！")]
CHASE = [("A", "來追我呀～"), ("B", "等等我！")]
CHASE_END = [("A", "呼……好累。"), ("B", "下次換我跑！")]
SLEEP_TOGETHER = [("B", "{A}睡著了……我也要一起睡。")]
# 不能打招呼時（剛打過招呼、其中一隻在忙）碰到對方，偶爾會說
BUMP_LINES = ["哎呀，撞到了！", "借過～", "對不起對不起！", "嘿，看路啦～"]

# ---------------------------------------------------------------------------
# 跟「其他程式」的桌面小人物相遇（例如 UsageBuddy 的小額）
#   由上往下檢查，第一個條件成立的話題被選中；每組是 (小晶說的話, 對方回的話)
#   可用變數：{A} 自己名字、{P} 對方名字、{low} 對方回報的最低剩餘額度 %、{cpu} {mem}
#   條件函式拿到 s（電腦狀態）和 p（對方資料：mood、lowest……）
PAL_TALKS = [
    ("我很忙", lambda s, p: s["cpu"] >= 70, [
        ("{P}，我這邊 CPU {cpu}%，好忙！", "我也在幫主人顧額度，一起加油！"),
    ]),
    ("對方在等資料", lambda s, p: p.get("lowest") is None, [
        ("{P}，今天有幫主人看額度嗎？", "還在等資料喔～主人用一下 Claude 我就知道了！"),
        ("嗨，{P}！在忙什麼？", "在等主人用 Claude 或 Codex，才看得到額度～"),
    ]),
    ("額度快用完", lambda s, p: p["lowest"] <= 10, [
        ("{P}，你看起來好睏……", "額度只剩 {low}%，我快撐不住了……zzZ"),
        ("額度還好嗎？", "只剩 {low}%……要提醒主人省著點用。"),
    ]),
    ("額度偏低", lambda s, p: p["lowest"] <= 50, [
        ("{P}，額度還夠用嗎？", "還有 {low}%，再撐一下！"),
        ("主人今天用很多 Claude 耶。", "對呀，剩 {low}% 了，我會盯著的。"),
    ]),
    ("額度充足", lambda s, p: True, [
        ("{P}～今天額度很充足耶！", "對呀，還有 {low}%，可以放心用！"),
        ("嗨，{P}！電腦這邊一切正常～", "太好了！額度這邊也還有 {low}%！"),
        ("{P}，記憶體還有 {free}% 空間喔。", "我這邊額度還有 {low}%，我們都很健康！"),
    ]),
]
PAL_COOLDOWN = 90  # 跟同一個小人物多久最多聊一次（秒）

# 主角通報事件後，夥伴接的話
EVENT_REPLIES = {
    "usb_in": ["我幫你記下來了！", "新朋友來了～"],
    "usb_out": ["掰掰～", "下次再來玩喔！"],
    "audio_in_out": ["在聽什麼？我也要聽～", "音樂時間！"],
    "audio_in_in": ["要開會了嗎？我會安靜的。", "測試、測試～"],
    "audio_out": ["收工了嗎？"],
    "net_down": ["我陪你一起等。", "別緊張，應該很快就好了。"],
    "net_up": ["太好了！", "網路回來了，耶！"],
    "culprit": ["我去跟它說小聲一點！", "原來是它！"],
    "errlog": ["我們要多注意一點。", "我會幫忙盯著的。"],
}

# 你跟角色的互動
PET_LINES = ["嘿嘿～好舒服。", "摸頭會長高嗎？", "再摸一下下～", "最喜歡被摸頭了！"]
TURN_LINES = ["轉身～", "往這邊走！", "好，換個方向！", "咦？要回去嗎？"]
POKE_LINES = ["不要一直戳我啦！", "唔……好痛喔。", "我在認真工作耶～", "再戳我就要生氣囉！"]
BUDDY_CLICK = ["CPU {cpu}%、記憶體 {mem}%，\n我這邊看起來一切正常！", "我在幫忙巡邏！\n目前記憶體還有 {free}% 空間。"]

# 開啟時依時段打招呼
GREETINGS = [
    (5, 11, "早安！我是{A}，今天也會幫你看著電腦。"),
    (11, 14, "午安！我是{A}，記得吃午餐喔。"),
    (14, 18, "午安！我是{A}，下午也一起加油。"),
    (18, 23, "晚安！我是{A}，今天辛苦了。"),
    (23, 29, "這麼晚了還在用電腦呀？我是{A}，陪你一下。"),
]

# 定時提醒：(時, 分, 台詞)
TIMED = [
    (12, 0, "中午 12 點了，該吃午餐囉！"),
    (18, 30, "晚餐時間到了～"),
    (23, 30, "已經 11 點半了，早點休息吧！"),
]
REST_MINUTES = 60  # 連續使用電腦多久提醒休息

# 同一個程式連續用太久提醒休息（分鐘數在右鍵 →「休息提醒」裡選，預設 45）
SAME_APP_CHOICES = [30, 45, 60, 90]
SAME_APP_LINES = [
    "你已經盯著 {app} {mins} 分鐘了，\n休息一下眼睛、起來走走吧！",
    "{app} 連續用 {mins} 分鐘囉～\n看看遠方 20 秒，讓眼睛放鬆一下。",
    "在 {app} 待好久了喔（{mins} 分鐘），\n喝口水、伸個懶腰再繼續吧！",
]
# 程式名稱 → 顯示名稱（沒列到的就用原本的程式名稱）
APP_NAMES = {
    "chrome": "Chrome", "msedge": "Edge", "firefox": "Firefox", "Code": "VS Code", "devenv": "Visual Studio",
    "WINWORD": "Word", "EXCEL": "Excel", "POWERPNT": "PowerPoint", "OUTLOOK": "Outlook", "Teams": "Teams",
    "ms-teams": "Teams", "LINE": "LINE", "Discord": "Discord", "Spotify": "Spotify", "Claude": "Claude",
    "League of Legends": "英雄聯盟", "LeagueClientUx": "英雄聯盟", "steam": "Steam", "notepad": "記事本",
}
# 不計算的程式（桌面、工作列、鎖定畫面、小晶自己……）
IGNORE_APPS = {"explorer", "pythonw", "python", "lockapp", "shellexperiencehost", "searchhost", "searchapp",
               "startmenuexperiencehost", "applicationframehost", "textinputhost", "systemsettings"}
REST_LINES = ["已經連續用電腦 {mins} 分鐘了，\n起來動一動、看看遠方吧！", "眼睛累了嗎？休息 5 分鐘再回來吧～"]


# --------------------------------------------------------------------------- 工具函式
def fill(text, s, a="", b=""):
    temp = s.get("temp")
    return text.format(A=a, B=b, cpu=f"{s['cpu']:.0f}", mem=f"{s['mem']:.0f}", free=f"{100 - s['mem']:.0f}",
                       temp=f"{temp:.0f}" if temp is not None else "?", hour=_hour(), mins=s.get("mins", ""))


def pick_conversation(s, a, b):
    """回傳 (話題名稱, [(0 或 1, 台詞), ...])，0 = 主角、1 = 夥伴"""
    for name, cond, convs in MEETING_TOPICS:
        try:
            if cond(s):
                return name, _render(random.choice(convs), s, a, b)
        except Exception:
            continue
    return "日常", _render(random.choice(DAILY), s, a, b)


def script(lines, s, a, b):
    return _render(lines, s, a, b)


def _render(conv, s, a, b):
    return [(0 if who == "A" else 1, fill(t, s, a, b)) for who, t in conv]


def pick_action(chase_ok):
    acts = {k: w for k, w in MEET_ACTIONS.items() if chase_ok or k != "chase"}
    return random.choices(list(acts), weights=list(acts.values()))[0]


def greeting(name):
    h = _hour()
    h2 = h + 24 if h < 5 else h
    for lo, hi, text in GREETINGS:
        if lo <= h2 < hi:
            return text.format(A=name)
    return f"嗨！我是{name}。"


def pick_pal_talk(s, pal, my_name):
    """跟其他程式的小人物相遇：回傳 (話題, 我說的話, 對方回的話)"""
    low = pal.get("lowest")
    for name, cond, pairs in PAL_TALKS:
        try:
            if cond(s, pal):
                mine, reply = random.choice(pairs)
                vals = dict(A=my_name, P=pal.get("name") or "朋友", low="?" if low is None else f"{float(low):.0f}",
                            cpu=f"{s['cpu']:.0f}", mem=f"{s['mem']:.0f}", free=f"{100 - s['mem']:.0f}")

                def f(x):
                    return x.format(**vals)
                return name, f(mine), f(reply)
        except Exception:
            continue
    return "日常", f"嗨，{pal.get('name') or '朋友'}！", "嗨～"
