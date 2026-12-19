"""
改善建議：依目前的電腦狀態，給出具體可以做的事。

【規則怎麼運作】
  每條規則檢查一種狀況，成立就產生一則建議：
    level  "warn"（需要注意，紅色）或 "tip"（建議，黃色）
    title  一句話說明問題
    why    為什麼會出現這則建議（附實際數字）
    steps  可以怎麼做（一步一步）
  小晶只提供建議，不會自動幫你關程式或改任何設定。
  想改門檻或內容，直接改下面的數字和文字即可。
"""
import time

import psutil

import hwhealth

# 門檻
MEM_HIGH = 85          # 記憶體 % 以上算偏高
MEM_SMALL_GB = 8.5     # 總記憶體小於這個值，又經常偏高 → 建議加記憶體
CPU_HIGH = 80          # 最近 1 分鐘平均 CPU % 以上算偏高
DISK_FULL = 90         # 磁碟使用 % 以上
TEMP_HOT = 80          # CPU 溫度 °C 以上
UPTIME_DAYS = 7        # 連續開機幾天以上建議重開機
BATTERY_HEALTH = 80    # 電池健康度 % 以下
THROTTLE_PERF = 70     # CPU 忙碌時，時脈低於基本時脈的 % 算降頻
GPU_HOT = 85           # 顯示卡溫度 °C 以上
SLOW_LINK = 100        # 有線網路 Mbps 以下
WEAK_WIFI = 35         # Wi-Fi 訊號 % 以下

BROWSERS = ("chrome", "msedge", "firefox", "opera", "brave", "vivaldi")


def _gb(n):
    return n / 1024 ** 3


def _size(n):
    return f"{_gb(n):.1f} GB" if n >= 1024 ** 3 else f"{n / 1024 ** 2:.0f} MB"


SECURITY_STEPS = {
    "firewall": ["按 Windows 鍵搜尋「Windows 安全性」→「防火牆與網路保護」",
                 "把顯示「關閉」的網路打開（如果你有安裝其他防護軟體，它可能會接管防火牆）"],
    "antivirus": ["按 Windows 鍵搜尋「Windows 安全性」→「病毒與威脅防護」",
                  "確認「即時保護」是開著的；有安裝其他防毒軟體的話，打開它確認有在運作"],
    "signature": ["「Windows 安全性」→「病毒與威脅防護」→「防護更新」→「檢查更新」",
                  "確認電腦有連上網路，Windows Update 沒有被暫停"],
    "scan": ["「Windows 安全性」→「病毒與威脅防護」→「快速掃描」，大約幾分鐘"],
    "update": ["「設定」→「Windows Update」→「檢查更新」", "如果有暫停更新，記得恢復"],
    "reboot": ["存好檔案後，選「重新啟動」（不是關機），更新才會完成"],
    "uac": ["按 Windows 鍵搜尋「變更使用者帳戶控制設定」", "把滑桿調回預設的第二格，可以擋下程式偷偷取得系統權限"],
    "lhm_port": ["如果不需要溫度：在 LibreHardwareMonitor 取消勾選「Options → Remote Web Server → Run」",
                 "需要溫度的話，用系統管理員身分開啟 PowerShell，執行：\n"
                 "New-NetFirewallRule -DisplayName 'LibreHardwareMonitor 8085 只給本機用' -Direction Inbound "
                 "-Protocol TCP -LocalPort 8085 -Action Block",
                 "這條規則只擋其他電腦，小晶在本機讀溫度不受影響；之後用 remove_temperature_tools.bat 可以一起移除"],
}


def build(s, monitor, errlog=None, battery_health=None, security=None, health=None, extra=None):
    """回傳建議清單（最重要的排前面）"""
    out = []
    top_mem, top_cpu = s.get("top_mem") or [], s.get("top_cpu") or []

    # ---- 記憶體偏高
    if s["mem"] >= MEM_HIGH:
        names = "、".join(f"{n}（{_size(v)}）" for n, v in top_mem[:3])
        steps = [f"最佔記憶體的是：{names}" if names else "點「排行」分頁看哪個程式最佔記憶體",
                 "關掉現在沒在用的程式"]
        if top_mem and top_mem[0][0].lower() in BROWSERS:
            steps.append("瀏覽器分頁很吃記憶體：關掉不用的分頁，或在瀏覽器設定開啟「記憶體節省 / 效率模式」")
        steps.append("還是很高的話，存好檔案後重新開機")
        out.append(dict(level="warn", title=f"記憶體用了 {s['mem']:.0f}%，偏高",
                        why=f"已用 {_gb(s['mem_used']):.1f} / {_gb(s['mem_total']):.1f} GB，"
                            "記憶體不夠時電腦會開始變慢、卡頓。", steps=steps))

    # ---- 記憶體太小（經常偏高）
    if _gb(s["mem_total"]) < MEM_SMALL_GB and monitor.avg_mem(600) >= MEM_HIGH:
        out.append(dict(level="tip", title="記憶體容量可能不太夠",
                        why=f"這台只有 {_gb(s['mem_total']):.0f} GB，最近 10 分鐘平均都在 {MEM_HIGH}% 以上。",
                        steps=["同時開的程式和分頁少一點",
                               "如果電腦可以擴充，加到 16 GB 會順很多（可以用「產生完整硬體報告」看有幾個空插槽）"]))

    # ---- 記憶體洩漏（只漲不降的程式）
    for name, first, last, hours in monitor.leak_suspects()[:2]:
        steps = [f"存好資料後，把「{name}」關掉再重新開啟，記憶體就會回到正常",
                 f"更新「{name}」到最新版，很多洩漏問題新版會修掉"]
        if name.lower() in BROWSERS:
            steps.insert(1, "瀏覽器的話，也可以檢查是不是某個擴充功能或分頁一直在吃記憶體（Shift+Esc 開瀏覽器的工作管理員）")
        steps.append("重開後還是一直漲的話，可以回報給這個程式的開發者")
        out.append(dict(level="tip", title=f"「{name}」可能有記憶體洩漏",
                        why=f"最近 {hours:.1f} 小時從 {_size(first)} 一路漲到 {_size(last)}，幾乎沒有降下來過。",
                        steps=steps))

    # ---- CPU 偏高
    cpu_avg = monitor.avg_cpu(60)
    if cpu_avg >= CPU_HIGH:
        who = f"「{top_cpu[0][0]}」（{top_cpu[0][1]:.0f}%）" if top_cpu else "某個程式"
        out.append(dict(level="warn", title=f"CPU 最近 1 分鐘平均 {cpu_avg:.0f}%",
                        why=f"目前最吃 CPU 的是 {who}。CPU 一直滿載會讓電腦變慢、變熱、耗電。",
                        steps=["如果是你正在用的程式（例如轉檔、遊戲、編譯），等它做完就好",
                               "如果不認得這個程式，或它不該這麼忙：按 Ctrl+Shift+Esc 打開工作管理員，結束它",
                               "經常這樣的話，可以掃毒確認沒有不明程式在背景執行"]))

    # ---- 溫度
    t = s.get("temp")
    if t is not None and t >= TEMP_HOT:
        out.append(dict(level="warn", title=f"CPU 溫度 {t:.0f}°C，偏高",
                        why="長時間高溫會降速（變慢），也會縮短零件壽命。",
                        steps=["確認出風口沒有被擋住；筆電不要放在床上或棉被上",
                               "筆電可以墊高或用散熱墊",
                               "桌機可以清一下風扇和散熱片的灰塵"]))

    # ---- 磁碟快滿
    for m, pct, free, removable in s.get("disks") or []:
        if pct >= DISK_FULL and not removable:
            steps = ["清空資源回收筒",
                     "Windows「設定 → 系統 → 儲存空間」→「暫存檔案」，勾選後移除",
                     "把大型影片、照片、安裝檔搬到外接硬碟或雲端"]
            if m.upper().startswith("C"):
                steps.insert(1, "開啟「儲存空間感知」讓 Windows 自動清理暫存檔")
            out.append(dict(level="warn", title=f"{m} 只剩 {free} GB（用了 {pct:.0f}%）",
                            why="系統碟空間不足時，更新會失敗、電腦也會變慢。", steps=steps))

    # ---- 錯誤紀錄
    if errlog:
        kinds = {}
        for _, w in errlog:
            kinds[w] = kinds.get(w, 0) + 1
        disk_err = any("硬碟" in k for k in kinds)
        steps = []
        if disk_err:
            steps.append("硬碟有錯誤紀錄：先把重要資料備份到別的地方")
            steps.append("用「產生完整硬體報告」看硬碟健康狀態")
        if any("藍屏" in k for k in kinds):
            steps.append("更新顯示卡和晶片組驅動程式、執行 Windows Update")
        if any("關機" in k or "斷電" in k for k in kinds):
            steps.append("如果不是你自己強制關機或停電，檢查電源線、延長線；筆電注意電池")
        out.append(dict(level="warn" if disk_err else "tip",
                        title="最近 7 天有異常紀錄：" + "、".join(f"{k} {v} 次" for k, v in kinds.items()),
                        why="偶爾一次通常沒關係；經常發生代表硬體或驅動可能有問題。", steps=steps))

    # ---- 硬體健康（硬碟、螢幕更新率、記憶體速度、驅動程式、開機時間）：規則寫在 hwhealth.problems()
    # ---- extra：C 槽預估（history.forecast_problem）、藍牙電量（hwhealth.bluetooth_problems）
    for _, level, title, why, steps in hwhealth.problems(health) + list(extra or []):
        out.append(dict(level=level, title=title, why=why, steps=steps))

    # ---- CPU 降頻
    perf = monitor.avg_perf(60) if hasattr(monitor, "avg_perf") else None
    if perf is not None and perf < THROTTLE_PERF and monitor.avg_cpu(60) >= CPU_HIGH and s.get("plugged") is not False:
        out.append(dict(level="warn", title=f"CPU 降頻了：很忙的時候只跑到基本時脈的 {perf:.0f}%",
                        why="CPU 太熱或供電不夠時，會自動降速保護自己，電腦就會變慢。",
                        steps=["清一下機殼、筆電出風口的灰塵，確認風扇有在轉",
                               "筆電放在硬桌面上，不要放在棉被或腿上擋住通風",
                               "「設定」→「系統」→「電源」→ 電源模式改成「平衡」或「最佳效能」",
                               "筆電要用原廠變壓器，瓦數不夠也會降頻"]))
    # ---- 顯示卡溫度
    g = s.get("gpu_temp")
    if g is not None and g >= GPU_HOT:
        out.append(dict(level="warn", title=f"顯示卡 {g:.0f}°C，偏熱",
                        why="顯示卡長時間高溫會降頻、縮短壽命。",
                        steps=["確認機殼通風，顯示卡風扇沒有被線材擋住", "清顯示卡散熱片的灰塵",
                               "玩遊戲時可以限制最高 FPS，降低負載"]))
    # ---- 網路線速度、Wi-Fi 訊號
    for name, kind, speed in s.get("links") or []:
        if kind == "wired" and 0 < speed <= SLOW_LINK:
            out.append(dict(level="tip", title=f"有線網路只連到 {speed} Mbps",
                            why=f"「{name}」的連線速度比一般的 1000 Mbps 慢很多，網速會被卡住。",
                            steps=["換一條 Cat5e 或 Cat6 的網路線（線上印的字可以看出規格）",
                                   "重新插緊網路線兩端，或換一個路由器的孔",
                                   "如果用的是 USB 網路卡，有些本來就只支援 100 Mbps"]))
    w = s.get("wifi")
    if w and w["signal"] < WEAK_WIFI:
        out.append(dict(level="tip", title=f"Wi-Fi 訊號只有 {w['signal']}%",
                        why="訊號太弱時網路會變慢、斷斷續續。",
                        steps=["靠近路由器一點，或移開中間的障礙物（牆、金屬、微波爐）",
                               "路由器有 5 GHz 和 2.4 GHz 時：近距離用 5 GHz，隔牆用 2.4 GHz",
                               "家裡比較大的話，可以考慮 Mesh 或訊號延伸器"]))

    # ---- 電池
    if battery_health is not None and battery_health < BATTERY_HEALTH:
        out.append(dict(level="tip", title=f"電池健康度剩 {battery_health:.0f}%",
                        why="電池老化後續航會變短，屬於正常耗損。",
                        steps=["長時間插電使用時，可以在筆電廠商的軟體裡開啟「充電上限 80%」之類的保護模式",
                               "續航明顯不夠用時，可以考慮更換電池"]))

    # ---- 很久沒重開機
    days = (time.time() - psutil.boot_time()) / 86400
    if days >= UPTIME_DAYS:
        out.append(dict(level="tip", title=f"已經連續開機 {days:.0f} 天",
                        why="長時間不重開機，記憶體裡會累積殘留的資料，有些更新也要重開機才會生效。",
                        steps=["找個空檔存好檔案，重新開機一次"]))

    # ---- 資安
    for c in security or []:
        if c.get("ok") is False:
            serious = c["key"] in ("firewall", "antivirus", "uac")
            out.append(dict(level="warn" if serious else "tip", title=f"資安：{c['name']} — {c['detail']}",
                            why="防護沒開或太久沒更新，中毒或被入侵的風險會變高。" if serious
                            else "保持更新可以修補已知的安全漏洞。",
                            steps=SECURITY_STEPS.get(c["key"], ["打開「Windows 安全性」檢查這一項"])))

    # ---- 網路
    if not s.get("online", True):
        out.append(dict(level="warn", title="網路目前連不上",
                        why="小晶連不到外部網站。",
                        steps=["確認 Wi-Fi 或網路線有接好", "重新開啟數據機 / 路由器",
                               "其他裝置也連不上的話，可能是網路業者的問題"]))
    return out
