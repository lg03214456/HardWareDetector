"""
HardWareDetector - 硬體檢測小工具

用法：
    python hwdetect.py            # 在終端機顯示檢測結果
    python hwdetect.py --html     # 另外輸出 HTML 報告並自動打開
    python hwdetect.py --json     # 另外輸出 JSON（方便給其他程式用）

主要針對 Windows 設計（部分資訊透過 PowerShell / WMI 取得），
在 macOS / Linux 上也能跑，只是主機板、顯卡、硬碟健康等項目會略過。
"""
import argparse
import datetime
import html
import json
import os
import platform
import socket
import subprocess
import sys

try:
    import psutil
except ImportError:
    print("缺少 psutil 套件，請先執行：pip install -r requirements.txt")
    sys.exit(1)

IS_WIN = platform.system() == "Windows"
try:  # 報告位置：原始碼版在專案的 reports\，exe 版在 %APPDATA%\HardwareBuddy\reports\
    from paths import REPORT_DIR
except ImportError:
    REPORT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reports")
WARNINGS = []  # 檢測過程中發現的問題


# ---------------------------------------------------------------- 工具函式
def gb(n):
    return round((n or 0) / 1024 ** 3, 1)


def ps_json(cmd):
    """(Windows) 執行 PowerShell 指令，回傳 list[dict]；失敗或非 Windows 回傳 []"""
    if not IS_WIN:
        return []
    full = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; $j = " + cmd + " | ConvertTo-Json -Depth 3; "
            "[regex]::Replace($j, '[^\\x00-\\x7F]', { param($m) '\\u{0:x4}' -f [int][char]$m.Value })")
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", full],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if out.returncode != 0 or not out.stdout.strip():
            return []
        data = json.loads(out.stdout)
        return data if isinstance(data, list) else [data]
    except Exception:
        return []


def section(title, items=None, tables=None):
    """一個檢測區塊：items 是「名稱: 值」，tables 是 [(標題, 欄位, 資料列)]"""
    return {"title": title, "items": items or {}, "tables": tables or []}


def s(v):
    return str(v).strip() if v is not None else ""


# ---------------------------------------------------------------- 各項檢測
def collect_system():
    sysname, release, version = platform.system(), platform.release(), platform.version()
    if IS_WIN:  # Python 常把 Win11 回報成 10，用 build 號判斷
        try:
            if int(version.split(".")[2]) >= 22000:
                release = "11"
        except (IndexError, ValueError):
            pass
    boot = datetime.datetime.fromtimestamp(psutil.boot_time())
    up = datetime.datetime.now() - boot
    items = {
        "作業系統": f"{sysname} {release}（{version}）",
        "電腦名稱": socket.gethostname(),
        "架構": platform.machine(),
        "開機時間": boot.strftime("%Y-%m-%d %H:%M"),
        "已連續開機": f"{up.days} 天 {up.seconds // 3600} 小時 {(up.seconds % 3600) // 60} 分",
    }
    board = ps_json("Get-CimInstance Win32_BaseBoard | Select-Object Manufacturer,Product")
    if board:
        items["主機板"] = f"{s(board[0].get('Manufacturer'))} {s(board[0].get('Product'))}".strip()
    bios = ps_json("Get-CimInstance Win32_BIOS | Select-Object Manufacturer,SMBIOSBIOSVersion")
    if bios:
        items["BIOS"] = f"{s(bios[0].get('Manufacturer'))} {s(bios[0].get('SMBIOSBIOSVersion'))}".strip()
    if up.days >= 14:
        WARNINGS.append(f"電腦已連續開機 {up.days} 天，建議找時間重新開機")
    return section("系統", items)


def collect_cpu():
    name = platform.processor()
    info = ps_json("Get-CimInstance Win32_Processor | Select-Object Name")
    if info:
        name = s(info[0].get("Name")) or name
    usage = psutil.cpu_percent(interval=1)
    items = {
        "型號": name or "未知",
        "實體核心": psutil.cpu_count(logical=False),
        "邏輯處理器": psutil.cpu_count(logical=True),
        "目前使用率": f"{usage}%",
    }
    freq = psutil.cpu_freq()
    if freq and freq.max:
        items["最高時脈"] = f"{freq.max / 1000:.2f} GHz"
    if usage >= 90:
        WARNINGS.append(f"CPU 使用率 {usage}%，可能有程式佔用過多資源")
    return section("處理器 CPU", items)


def collect_memory():
    vm = psutil.virtual_memory()
    items = {
        "總容量": f"{gb(vm.total)} GB",
        "已使用": f"{gb(vm.used)} GB（{vm.percent}%）",
        "可用": f"{gb(vm.available)} GB",
    }
    if vm.percent >= 90:
        WARNINGS.append(f"記憶體使用率 {vm.percent}%，偏高")
    mods = ps_json(
        "Get-CimInstance Win32_PhysicalMemory | "
        "Select-Object DeviceLocator,Capacity,Speed,ConfiguredClockSpeed,Manufacturer,PartNumber"
    )
    rows = [[
        s(m.get("DeviceLocator")),
        f"{gb(int(m.get('Capacity') or 0))} GB",
        f"{m.get('ConfiguredClockSpeed') or m.get('Speed') or '?'} MT/s",
        s(m.get("Manufacturer")),
        s(m.get("PartNumber")),
    ] for m in mods]
    return section("記憶體 RAM", items, [("記憶體模組", ["插槽", "容量", "速度", "廠牌", "型號"], rows)])


def collect_gpu():
    gpus = ps_json(
        "Get-CimInstance Win32_VideoController | Select-Object Name,AdapterRAM,DriverVersion,"
        "CurrentHorizontalResolution,CurrentVerticalResolution,CurrentRefreshRate"
    )
    rows = []
    for g in gpus:
        ram = g.get("AdapterRAM") or 0
        w, h = g.get("CurrentHorizontalResolution"), g.get("CurrentVerticalResolution")
        rows.append([
            s(g.get("Name")),
            f"{gb(ram)} GB" if ram and ram > 0 else "?",
            s(g.get("DriverVersion")),
            f"{w}x{h} @ {g.get('CurrentRefreshRate')}Hz" if w else "-",
        ])
    items = ({"備註": "Windows 回報的顯示記憶體上限是 4 GB，超過 4 GB 的顯卡數字會不準"}
             if rows else {"狀態": "無法取得（非 Windows 或查詢失敗）"})
    return section("顯示卡 GPU", items, [("", ["名稱", "顯示記憶體", "驅動版本", "目前解析度"], rows)])


def collect_disks():
    phys = ps_json(
        "Get-PhysicalDisk | Select-Object FriendlyName,"
        "@{n='MediaType';e={\"$($_.MediaType)\"}},@{n='BusType';e={\"$($_.BusType)\"}},"
        "Size,@{n='HealthStatus';e={\"$($_.HealthStatus)\"}}"
    )
    phys_rows = []
    for d in phys:
        health = s(d.get("HealthStatus"))
        phys_rows.append([s(d.get("FriendlyName")), s(d.get("MediaType")), s(d.get("BusType")),
                          f"{gb(d.get('Size') or 0)} GB", health or "?"])
        if health and health != "Healthy":
            WARNINGS.append(f"硬碟「{s(d.get('FriendlyName'))}」健康狀態為 {health}，請盡快備份資料")

    part_rows = []
    for p in psutil.disk_partitions(all=False):
        if "cdrom" in p.opts or not p.fstype:
            continue
        try:
            u = psutil.disk_usage(p.mountpoint)
        except (PermissionError, OSError):
            continue
        if u.total < 1024 ** 3:  # 略過 1 GB 以下的系統/唯讀小分割區
            continue
        part_rows.append([p.mountpoint, p.fstype, f"{gb(u.total)} GB", f"{gb(u.free)} GB", f"{u.percent}%"])
        if u.percent >= 90:
            WARNINGS.append(f"磁碟 {p.mountpoint} 已使用 {u.percent}%，空間快不夠了")

    return section("儲存裝置", tables=[
        ("實體硬碟", ["名稱", "類型", "介面", "容量", "健康狀態"], phys_rows),
        ("磁碟分割區", ["位置", "檔案系統", "容量", "剩餘", "使用率"], part_rows),
    ])


def collect_battery():
    b = psutil.sensors_battery()
    if b is None:
        return section("電池", {"狀態": "沒有偵測到電池（桌機屬正常）"})
    items = {"目前電量": f"{b.percent:.0f}%", "是否插電": "是" if b.power_plugged else "否"}
    if (not b.power_plugged and b.secsleft not in (psutil.POWER_TIME_UNLIMITED, psutil.POWER_TIME_UNKNOWN)
            and b.secsleft > 0):
        items["預估剩餘時間"] = f"{b.secsleft // 3600} 小時 {(b.secsleft % 3600) // 60} 分"

    design = ps_json("Get-CimInstance -Namespace root\\wmi -ClassName BatteryStaticData | Select-Object DesignedCapacity")
    full = ps_json("Get-CimInstance -Namespace root\\wmi -ClassName BatteryFullChargedCapacity | Select-Object FullChargedCapacity")
    dc = (design[0].get("DesignedCapacity") or 0) if design else 0
    fc = (full[0].get("FullChargedCapacity") or 0) if full else 0
    if dc > 0 and fc > 0:
        health = fc / dc * 100
        items["設計容量"] = f"{dc:,} mWh"
        items["目前滿充容量"] = f"{fc:,} mWh"
        items["電池健康度"] = f"{health:.0f}%"
        if health < 80:
            WARNINGS.append(f"電池健康度只剩 {health:.0f}%，續航會明顯變短，可考慮更換")
    elif IS_WIN:
        items["電池健康度"] = "讀不到（可用系統管理員執行，或改用 powercfg /batteryreport）"
    return section("電池", items)


def collect_network():
    stats, addrs = psutil.net_if_stats(), psutil.net_if_addrs()
    rows = []
    for name, st in stats.items():
        if not st.isup:
            continue
        ipv4 = [a.address for a in addrs.get(name, []) if a.family == socket.AF_INET]
        if not ipv4 or all(ip.startswith("127.") for ip in ipv4):
            continue
        mac = next((a.address for a in addrs.get(name, []) if a.family == psutil.AF_LINK), "")
        rows.append([name, ", ".join(ipv4), mac, f"{st.speed} Mbps" if st.speed else "-"])
    return section("網路介面", tables=[("", ["介面", "IPv4", "MAC", "連線速度"], rows)])


COLLECTORS = [collect_system, collect_cpu, collect_memory, collect_gpu,
              collect_disks, collect_battery, collect_network]


def run_all():
    results = []
    for fn in COLLECTORS:
        try:
            results.append(fn())
        except Exception as e:  # 單一項目失敗不影響其他項目
            results.append(section(fn.__name__.replace("collect_", ""), {"錯誤": str(e)}))
    return results


# ---------------------------------------------------------------- 輸出
def print_report(sections):
    for sec in sections:
        print(f"\n===== {sec['title']} =====")
        for k, v in sec["items"].items():
            print(f"  {k}：{v}")
        for caption, headers, rows in sec["tables"]:
            if not rows:
                continue
            if caption:
                print(f"  【{caption}】")
            for r in rows:
                print("   ・" + "  |  ".join(f"{h} {c}" for h, c in zip(headers, r)))
    print("\n===== 檢查結果 =====")
    if WARNINGS:
        for w in WARNINGS:
            print(f"  ⚠ {w}")
    else:
        print("  ✔ 沒有發現明顯問題")


HIDDEN = "（已隱藏）"


def anonymize(sections):
    """隱藏電腦名稱、IP、MAC，方便把報告分享給別人"""
    import copy
    import re
    out = copy.deepcopy(sections)
    host = socket.gethostname()
    ip_re = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
    mac_re = re.compile(r"\b(?:[0-9A-Fa-f]{2}[-:]){5}[0-9A-Fa-f]{2}\b")

    def clean(v):
        v = str(v)
        if host:
            v = v.replace(host, HIDDEN)
        return mac_re.sub(HIDDEN, ip_re.sub(HIDDEN, v))

    for sec in out:
        sec["items"] = {k: (HIDDEN if k == "電腦名稱" else clean(v)) for k, v in sec["items"].items()}
        sec["tables"] = [(cap, headers, [[clean(c) for c in row] for row in rows]) for cap, headers, rows in sec["tables"]]
    return out


def build_html(sections, generated, anonymized=False):
    e = html.escape
    parts = []
    for sec in sections:
        body = ""
        if sec["items"]:
            body += "<dl>" + "".join(f"<dt>{e(str(k))}</dt><dd>{e(str(v))}</dd>"
                                     for k, v in sec["items"].items()) + "</dl>"
        for caption, headers, rows in sec["tables"]:
            if not rows:
                continue
            body += (f"<h3>{e(caption)}</h3>" if caption else "") + "<div class='scroll'><table><tr>"
            body += "".join(f"<th>{e(h)}</th>" for h in headers) + "</tr>"
            body += "".join("<tr>" + "".join(f"<td>{e(str(c))}</td>" for c in r) + "</tr>" for r in rows)
            body += "</table></div>"
        parts.append(f"<section><h2>{e(sec['title'])}</h2>{body or '<p class=muted>沒有資料</p>'}</section>")

    if WARNINGS:
        summary = "<div class='box warn'><b>發現 %d 個需要注意的地方</b><ul>%s</ul></div>" % (
            len(WARNINGS), "".join(f"<li>{e(w)}</li>" for w in WARNINGS))
    else:
        summary = "<div class='box ok'><b>✔ 沒有發現明顯問題</b></div>"

    return f"""<!DOCTYPE html>
<html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>硬體檢測報告 - {e(HIDDEN if anonymized else socket.gethostname())}</title>
<style>
  body {{ font-family: "Microsoft JhengHei", "PingFang TC", system-ui, sans-serif; background:#f4f5f7;
         color:#1f2328; margin:0; padding:32px 16px; }}
  main {{ max-width: 920px; margin: 0 auto; }}
  h1 {{ margin: 0 0 4px; font-size: 26px; }}
  .muted {{ color:#6b7280; }}
  section {{ background:#fff; border-radius:12px; padding:20px 24px; margin-top:16px;
            box-shadow: 0 1px 3px rgba(0,0,0,.06); }}
  h2 {{ margin:0 0 12px; font-size:18px; }}
  h3 {{ margin:16px 0 8px; font-size:14px; color:#4b5563; }}
  dl {{ display:grid; grid-template-columns: 140px 1fr; gap:6px 16px; margin:0; }}
  dt {{ color:#6b7280; }} dd {{ margin:0; }}
  .scroll {{ overflow-x:auto; }}
  table {{ border-collapse:collapse; width:100%; font-size:14px; }}
  th, td {{ text-align:left; padding:8px 10px; border-bottom:1px solid #eceef1; white-space:nowrap; }}
  th {{ background:#f8f9fa; font-weight:600; }}
  .box {{ border-radius:12px; padding:16px 20px; margin-top:20px; }}
  .ok {{ background:#e8f6ee; color:#14532d; }}
  .warn {{ background:#fff4e5; color:#7c2d12; }}
  .warn ul {{ margin:8px 0 0; padding-left:20px; }}
</style></head><body><main>
<h1>硬體檢測報告</h1>
<div class="muted">{e(HIDDEN if anonymized else socket.gethostname())}　·　產生時間 {e(generated)}{'　·　已隱藏電腦名稱、IP、MAC' if anonymized else ''}</div>
{summary}
{''.join(parts)}
<p class="muted" style="text-align:center;margin-top:24px">HardWareDetector</p>
</main></body></html>"""


def write_html_report(open_after=True, anonymize=False):
    """產生 HTML 報告並回傳路徑（給小晶在程式裡直接呼叫）；anonymize=True 會隱藏電腦名稱、IP、MAC"""
    WARNINGS.clear()
    sections = run_all()
    if anonymize:
        sections = globals()["anonymize"](sections)
    now = datetime.datetime.now()
    out_dir = REPORT_DIR
    os.makedirs(out_dir, exist_ok=True)
    suffix = "_anon" if anonymize else ""
    path = os.path.join(out_dir, f"report_{now.strftime('%Y%m%d_%H%M%S')}{suffix}.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(build_html(sections, now.strftime("%Y-%m-%d %H:%M:%S"), anonymized=anonymize))
    if IS_WIN and open_after:
        os.startfile(path)
    return path


def main():
    if IS_WIN:
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass

    ap = argparse.ArgumentParser(description="HardWareDetector 硬體檢測小工具")
    ap.add_argument("--html", action="store_true", help="輸出 HTML 報告並自動打開")
    ap.add_argument("--json", action="store_true", help="輸出 JSON 檔")
    ap.add_argument("--anon", action="store_true", help="隱藏電腦名稱、IP、MAC（方便分享）")
    args = ap.parse_args()

    print("正在檢測硬體，大約需要 5～20 秒……")
    sections = run_all()
    if args.anon:
        sections = anonymize(sections)
    print_report(sections)

    now = datetime.datetime.now()
    stamp = now.strftime("%Y%m%d_%H%M%S")
    out_dir = REPORT_DIR
    if args.html or args.json:
        os.makedirs(out_dir, exist_ok=True)
    if args.json:
        path = os.path.join(out_dir, f"report_{stamp}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"generated": now.isoformat(timespec="seconds"), "warnings": WARNINGS,
                       "sections": sections}, f, ensure_ascii=False, indent=2)
        print(f"\nJSON 已輸出：{path}")
    if args.html:
        path = os.path.join(out_dir, f"report_{stamp}.html")
        with open(path, "w", encoding="utf-8") as f:
            f.write(build_html(sections, now.strftime("%Y-%m-%d %H:%M:%S"), anonymized=args.anon))
        print(f"\nHTML 報告已輸出：{path}")
        if IS_WIN:
            os.startfile(path)


if __name__ == "__main__":
    main()
