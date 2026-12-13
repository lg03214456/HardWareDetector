"""
硬體健康檢查（只讀取，不會更改任何設定）

  1. 硬碟健康度：Windows 儲存空間管理的健康狀態（不需系統管理員權限）；
     有權限時再加上 SSD 壽命用量、溫度、通電時數、無法修正的讀取錯誤
  2. 螢幕更新率：目前的更新率 vs. 同解析度下螢幕支援的最高更新率
  3. 記憶體速度：記憶體條標示可跑的速度 vs. 目前實際跑的速度

開機後約 30 秒檢查一次，之後每 6 小時一次（這些東西不太會變，不需要常常查）。
單獨執行 `python hwhealth.py` 會把讀到的資料印出來，方便確認你的電腦讀不讀得到。
"""
import json
import platform
import sys

IS_WIN = platform.system() == "Windows"

# 門檻
SSD_WEAR_WARN = 80   # SSD 壽命用掉 % 以上 → 警告
SSD_WEAR_TIP = 60    # SSD 壽命用掉 % 以上 → 提醒
DISK_TEMP_HOT = 60   # 硬碟溫度 °C 以上
REFRESH_GAP = 10     # 最高更新率比現在高出幾 Hz 以上才提醒（避免 59/60 Hz 這種誤差）
MEM_GAP = 0.9        # 實際速度低於標示速度的 90% 才提醒

DISK_PS = r"""
Get-PhysicalDisk | ForEach-Object {
  $r = $null
  try { $r = $_ | Get-StorageReliabilityCounter -ErrorAction Stop } catch { }
  [pscustomobject]@{
    name = $_.FriendlyName; media = [string]$_.MediaType; bus = [string]$_.BusType
    health = [string]$_.HealthStatus; op = [string]($_.OperationalStatus -join ',')
    size = $_.Size
    wear = $(if ($r) { $r.Wear } else { $null })
    temp = $(if ($r) { $r.Temperature } else { $null })
    hours = $(if ($r) { $r.PowerOnHours } else { $null })
    readerr = $(if ($r) { $r.ReadErrorsUncorrected } else { $null })
  }
}
"""

MEM_PS = r"""
Get-CimInstance Win32_PhysicalMemory |
  Select-Object Capacity, Speed, ConfiguredClockSpeed, Manufacturer, PartNumber, DeviceLocator, SMBIOSMemoryType
"""

# Get-PhysicalDisk 有時給文字、有時給數字，兩種都認得
HEALTH = {"0": "ok", "healthy": "ok", "1": "warn", "warning": "warn", "2": "bad", "unhealthy": "bad"}
MEDIA = {"3": "HDD", "hdd": "HDD", "4": "SSD", "ssd": "SSD", "5": "SCM", "scm": "SCM"}
BUS = {"17": "NVMe", "nvme": "NVMe", "11": "SATA", "sata": "SATA", "7": "USB", "usb": "USB",
       "8": "RAID", "raid": "RAID", "10": "SAS", "sas": "SAS", "12": "SD", "sd": "SD"}
MEM_TYPE = {20: "DDR", 21: "DDR2", 24: "DDR3", 26: "DDR4", 34: "DDR5", 35: "LPDDR5"}


def _num(v):
    try:
        return None if v is None or v == "" else float(v)
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------- 硬碟
def parse_disks(rows):
    out = []
    for r in rows or []:
        wear = _num(r.get("wear"))
        temp = _num(r.get("temp"))
        out.append(dict(
            name=str(r.get("name") or "硬碟").strip(),
            media=MEDIA.get(str(r.get("media") or "").lower(), ""),
            bus=BUS.get(str(r.get("bus") or "").lower(), ""),
            health=HEALTH.get(str(r.get("health") or "").lower(), "unknown"),
            op="" if str(r.get("op") or "").replace(",", "").isdigit() or str(r.get("op")) == "OK"
            else str(r.get("op") or ""),  # 只留看得懂的文字狀態
            size_gb=round((_num(r.get("size")) or 0) / 1000 ** 3),
            wear=wear if wear is not None and 0 <= wear <= 100 else None,
            temp=temp if temp is not None and 0 < temp < 120 else None,
            hours=_num(r.get("hours")),
            readerr=_num(r.get("readerr")),
        ))
    return out


def read_disks():
    from hwdetect import ps_json
    return parse_disks(ps_json("@(" + DISK_PS + ")"))


# --------------------------------------------------------------------------- 記憶體
def parse_memory(rows):
    mods = []
    for r in rows or []:
        rated, now = _num(r.get("Speed")), _num(r.get("ConfiguredClockSpeed"))
        # 舊版 Windows 的 ConfiguredClockSpeed 有時是「時脈」（實際速度的一半），換算回來
        if rated and now and abs(now * 2 - rated) <= rated * 0.05:
            now *= 2
        mods.append(dict(
            slot=str(r.get("DeviceLocator") or "").strip(),
            size_gb=round((_num(r.get("Capacity")) or 0) / 1024 ** 3),
            rated=int(rated) if rated else None,
            now=int(now) if now else None,
            maker=str(r.get("Manufacturer") or "").strip(),
            part=str(r.get("PartNumber") or "").strip(),
            type=MEM_TYPE.get(int(_num(r.get("SMBIOSMemoryType")) or 0), ""),
        ))
    rated = [m["rated"] for m in mods if m["rated"]]
    now = [m["now"] for m in mods if m["now"]]
    return dict(modules=mods, rated=min(rated) if rated else None, now=min(now) if now else None)


def read_memory():
    from hwdetect import ps_json
    return parse_memory(ps_json("@(" + MEM_PS + ")"))


# --------------------------------------------------------------------------- 螢幕
def read_displays():
    """每個螢幕目前的解析度、更新率，以及同解析度下支援的最高更新率"""
    if not IS_WIN:
        return []
    import ctypes
    from ctypes import wintypes

    class DISPLAY_DEVICEW(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("DeviceName", wintypes.WCHAR * 32),
                    ("DeviceString", wintypes.WCHAR * 128), ("StateFlags", wintypes.DWORD),
                    ("DeviceID", wintypes.WCHAR * 128), ("DeviceKey", wintypes.WCHAR * 128)]

    class DEVMODEW(ctypes.Structure):
        _fields_ = [("dmDeviceName", wintypes.WCHAR * 32), ("dmSpecVersion", wintypes.WORD),
                    ("dmDriverVersion", wintypes.WORD), ("dmSize", wintypes.WORD),
                    ("dmDriverExtra", wintypes.WORD), ("dmFields", wintypes.DWORD),
                    ("dmPositionX", wintypes.LONG), ("dmPositionY", wintypes.LONG),
                    ("dmDisplayOrientation", wintypes.DWORD), ("dmDisplayFixedOutput", wintypes.DWORD),
                    ("dmColor", ctypes.c_short), ("dmDuplex", ctypes.c_short),
                    ("dmYResolution", ctypes.c_short), ("dmTTOption", ctypes.c_short),
                    ("dmCollate", ctypes.c_short), ("dmFormName", wintypes.WCHAR * 32),
                    ("dmLogPixels", wintypes.WORD), ("dmBitsPerPel", wintypes.DWORD),
                    ("dmPelsWidth", wintypes.DWORD), ("dmPelsHeight", wintypes.DWORD),
                    ("dmDisplayFlags", wintypes.DWORD), ("dmDisplayFrequency", wintypes.DWORD),
                    ("dmICMMethod", wintypes.DWORD), ("dmICMIntent", wintypes.DWORD),
                    ("dmMediaType", wintypes.DWORD), ("dmDitherType", wintypes.DWORD),
                    ("dmReserved1", wintypes.DWORD), ("dmReserved2", wintypes.DWORD),
                    ("dmPanningWidth", wintypes.DWORD), ("dmPanningHeight", wintypes.DWORD)]

    u32 = ctypes.windll.user32
    ATTACHED, PRIMARY, CURRENT = 0x1, 0x4, -1
    out, i = [], 0
    while True:
        dd = DISPLAY_DEVICEW()
        dd.cb = ctypes.sizeof(dd)
        if not u32.EnumDisplayDevicesW(None, i, ctypes.byref(dd), 0):
            break
        i += 1
        if not dd.StateFlags & ATTACHED:
            continue
        cur = DEVMODEW()
        cur.dmSize = ctypes.sizeof(cur)
        if not u32.EnumDisplaySettingsW(dd.DeviceName, CURRENT, ctypes.byref(cur)):
            continue
        best, j = cur.dmDisplayFrequency, 0
        while True:
            m = DEVMODEW()
            m.dmSize = ctypes.sizeof(m)
            if not u32.EnumDisplaySettingsW(dd.DeviceName, j, ctypes.byref(m)):
                break
            j += 1
            if (m.dmPelsWidth, m.dmPelsHeight) == (cur.dmPelsWidth, cur.dmPelsHeight) \
                    and m.dmDisplayFrequency < 1000:
                best = max(best, m.dmDisplayFrequency)
        mon = DISPLAY_DEVICEW()  # 這張顯示卡輸出接的螢幕名稱
        mon.cb = ctypes.sizeof(mon)
        name = mon.DeviceString if u32.EnumDisplayDevicesW(dd.DeviceName, 0, ctypes.byref(mon), 0) else ""
        out.append(dict(name=name or dd.DeviceName.replace("\\\\.\\", ""), primary=bool(dd.StateFlags & PRIMARY),
                        width=cur.dmPelsWidth, height=cur.dmPelsHeight,
                        hz=cur.dmDisplayFrequency, max_hz=best))
    return out


# --------------------------------------------------------------------------- 全部一起
def check_all():
    """回傳 {disks, memory, displays, checked}；任何一項失敗都只會是空的，不會讓程式當掉"""
    import time
    res = dict(disks=[], memory=dict(modules=[], rated=None, now=None), displays=[], checked=time.time())
    if not IS_WIN:
        return res
    for key, fn in (("disks", read_disks), ("memory", read_memory), ("displays", read_displays)):
        try:
            res[key] = fn()
        except Exception:
            import traceback
            traceback.print_exc()
    return res


def problems(h):
    """把檢查結果整理成 [(代號, 等級, 標題, 原因, 步驟)]，給建議分頁和小晶提醒用"""
    out = []
    if not h:
        return out
    for d in h.get("disks") or []:
        label = d["name"]
        if d["health"] in ("warn", "bad"):
            bad = d["health"] == "bad"
            out.append((f"disk_health_{label}", "warn",
                        f"硬碟「{label}」健康狀態：{'故障' if bad else '警告'}",
                        "Windows 偵測到這顆硬碟可能快壞了" + (f"（{d['op']}）" if d["op"] else "") + "。",
                        ["馬上把重要資料備份到另一顆硬碟或雲端", "備份完再考慮更換這顆硬碟",
                         "可以用硬碟廠商的工具或 CrystalDiskInfo 看更詳細的狀態"]))
        if d["wear"] is not None and d["wear"] >= SSD_WEAR_TIP:
            warn = d["wear"] >= SSD_WEAR_WARN
            out.append((f"disk_wear_{label}", "warn" if warn else "tip",
                        f"SSD「{label}」壽命已用掉 {d['wear']:.0f}%",
                        "SSD 的寫入次數有上限，用到 100% 之後隨時可能壞掉。",
                        ["定期備份重要資料", "開始留意替換用的 SSD" if warn else "目前還能用，之後每隔一陣子再看一次"]))
        if d["readerr"]:
            out.append((f"disk_readerr_{label}", "warn", f"硬碟「{label}」有 {d['readerr']:.0f} 次無法修正的讀取錯誤",
                        "代表有些資料已經讀不出來，硬碟可能正在損壞。",
                        ["先備份重要資料", "用硬碟廠商的工具做完整檢測"]))
        if d["temp"] is not None and d["temp"] >= DISK_TEMP_HOT:
            out.append((f"disk_temp_{label}", "tip", f"硬碟「{label}」溫度 {d['temp']:.0f}°C，偏高",
                        "硬碟長時間高溫會降速、縮短壽命。",
                        ["確認機殼通風、風扇有在轉", "M.2 SSD 可以加裝散熱片"]))
    for m in h.get("displays") or []:
        if m["max_hz"] - m["hz"] >= REFRESH_GAP:
            out.append((f"refresh_{m['width']}x{m['height']}_{m['max_hz']}", "tip",
                        f"螢幕支援 {m['max_hz']} Hz，現在只跑 {m['hz']} Hz",
                        f"「{m['name']}」（{m['width']}×{m['height']}）可以更流暢，"
                        "游標、捲動、遊戲都會更順。",
                        ["「設定」→「系統」→「螢幕」→「進階顯示器」",
                         f"「選擇重新整理頻率」改成 {m['max_hz']} Hz",
                         "如果選不到：確認用的是 DisplayPort 或規格夠的 HDMI 線，筆電要接上電源"]))
    mem = h.get("memory") or {}
    if mem.get("rated") and mem.get("now") and mem["now"] < mem["rated"] * MEM_GAP:
        out.append(("mem_speed", "tip", f"記憶體標示可跑 {mem['rated']} MT/s，現在只跑 {mem['now']} MT/s",
                    "記憶體跑得比它能跑的慢，會稍微影響效能（內顯和遊戲最明顯）。",
                    ["有些 CPU 或筆電本來就有速度上限，這種情況是正常的",
                     "桌機：進 BIOS 開啟 XMP（Intel）或 EXPO（AMD）",
                     "插了不同規格的記憶體條時，會一起降到最慢的那條"]))
    return out


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    r = check_all()
    print(json.dumps(r, ensure_ascii=False, indent=2))
    print("\n=== 小晶會給的建議 ===")
    for p in problems(r) or [("", "", "（沒有，硬體都很健康）", "", [])]:
        print(f"・{p[2]}")
