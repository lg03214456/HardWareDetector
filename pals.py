"""
桌面好朋友連線（跟 UsageBuddy 的小額等其他桌面小人物互相打招呼）

做法（跟 UsageBuddy\\PalsLink.cs 同一套約定）：
  ・每個小人物每 0.5 秒把自己的位置寫到 %APPDATA%\\DesktopPals\\<id>.json
      { id, name, x, y, w, h（螢幕實際像素）, ts（毫秒）, free（有空可以聊天）, mood, ... }
  ・要跟某人打招呼時，在自己的檔案加上
      greet = { to: 對方 id, ts: 毫秒, reply: 對方要回的話 }
    對方讀到後會停下來、跳一下、說出 reply。
  ・超過 5 秒沒更新的檔案視為已離線。
  ・檔案內容只用 ASCII（中文寫成 \\uXXXX），任何程式讀都不會亂碼。
只在本機資料夾交換資料，不會連網路。
"""
import json
import os
import time

MY_ID = "hardware"
DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~/.config"), "DesktopPals")


MAX_FILE = 64 * 1024   # 其他小人物的檔案超過這個大小就不讀
MAX_TEXT = 60          # 對方傳來的名字、台詞最多幾個字


def _clean(text, default):
    """對方傳來的文字：去掉控制字元、限制長度（資料夾任何程式都能寫，不能完全信任）"""
    t = "".join(ch for ch in str(text or "") if ch.isprintable() or ch == "\n").strip()
    t = "\n".join(t.splitlines()[:3])
    return (t[:MAX_TEXT] + "…" if len(t) > MAX_TEXT else t) or default


def _ms():
    return int(time.time() * 1000)


class PalsLink:
    def __init__(self, name):
        self.name = name
        self.greet = None
        self.last_greet_in = _ms()
        self.path = os.path.join(DIR, MY_ID + ".json")

    def write(self, x, y, w, h, free, mood, **extra):
        try:
            os.makedirs(DIR, exist_ok=True)
            obj = dict(id=MY_ID, name=self.name, x=int(x), y=int(y), w=int(w), h=int(h), ts=_ms(),
                       free=bool(free), mood=mood, **extra)
            if self.greet and _ms() - self.greet["ts"] < 10000:
                obj["greet"] = self.greet
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(obj, f)  # 預設 ensure_ascii=True：中文寫成 \uXXXX
            os.replace(tmp, self.path)
        except OSError:
            pass

    def others(self):
        """其他還在線上的小人物"""
        out, now = [], _ms()
        try:
            names = os.listdir(DIR)
        except OSError:
            return out
        for fn in names:
            if not fn.lower().endswith(".json") or fn.lower() == MY_ID + ".json":
                continue
            try:
                if os.path.getsize(os.path.join(DIR, fn)) > MAX_FILE:
                    continue
                with open(os.path.join(DIR, fn), encoding="utf-8-sig") as f:
                    o = json.load(f)
                if now - float(o.get("ts") or 0) > 5000:
                    continue
                if all(k in o for k in ("x", "y", "w", "h")):
                    o.setdefault("id", fn[:-5])
                    out.append(o)
            except (OSError, ValueError):
                continue
        return out

    def say_to(self, pal_id, reply):
        """請對方說 reply（對方下次讀檔時就會回話）"""
        self.greet = {"to": pal_id, "ts": _ms(), "reply": reply}

    def poll_greeting(self, others):
        """有沒有人跟我打招呼？回傳 (要說的話, 對方名字, 對方中心 x) 或 None"""
        now = _ms()
        for o in others:
            g = o.get("greet")
            if not isinstance(g, dict) or g.get("to") != MY_ID:
                continue
            ts = float(g.get("ts") or 0)
            if ts <= self.last_greet_in or now - ts > 10000:
                continue
            self.last_greet_in = ts
            return _clean(g.get("reply"), "嗨～"), _clean(o.get("name"), "朋友"), float(o["x"]) + float(o["w"]) / 2
        return None

    def remove(self):
        try:
            os.remove(self.path)
        except OSError:
            pass
