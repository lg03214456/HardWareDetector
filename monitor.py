"""
背景監控（只讀取，不會更改任何硬體或系統設定）

  每 1 秒：CPU / 記憶體 / 網速 / 電池
  每 2 秒：隨身碟插拔（只看磁碟清單，很省資源）
  每 15 秒：吃資源排行（打開「排行」分頁時改成每 3 秒）
  每 5 秒：網路是否連得上
  每 60 秒：磁碟空間
  每 10 分鐘：記錄各程式的記憶體（記憶體洩漏偵測）
  Windows 另外：
    ・常駐 PowerShell 每 15 秒讀 GPU 使用率、溫度（需 LibreHardwareMonitor）、USB 裝置清單
    ・每 2 秒讀登錄檔，偵測耳機孔 / 麥克風 / 音訊裝置插拔
    ・錯誤紀錄：查最近 7 天的藍屏、意外關機、硬碟錯誤

事件（USB、音訊、網路）會放進佇列，由 pop_events() 取出。
"""
import base64
import datetime
import json
import platform
import re
import socket
import subprocess
import threading
import time

import psutil

IS_WIN = platform.system() == "Windows"

PS_LOOP = r"""
$ErrorActionPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
while ($true) {
  $g = $null
  $eng = Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine |
         Where-Object { $_.Name -like '*engtype_3D' }
  if ($eng) { $g = [math]::Min(100, [math]::Round((($eng | Measure-Object UtilizationPercentage -Sum).Sum), 1)) }
  $t = $null
  # 只看 CPU 的溫度感測器；優先用整顆 CPU 的溫度，名稱對不上時取最高的那個
  $cpuT = @(Get-CimInstance -Namespace root/LibreHardwareMonitor -ClassName Sensor |
            Where-Object { $_.SensorType -eq 'Temperature' -and $_.Value -gt 0 -and
                           $_.Identifier -match '/(intelcpu|amdcpu|cpu)/' })
  if ($cpuT.Count -gt 0) {
    $s = $cpuT | Where-Object { $_.Name -match 'Package|Tctl|Tdie|Core Average|Core Max' } | Select-Object -First 1
    if (-not $s) { $s = $cpuT | Sort-Object Value -Descending | Select-Object -First 1 }
    $t = [math]::Round($s.Value, 1)
  }
  $u = @(Get-CimInstance Win32_PnPEntity -Filter "PNPDeviceID LIKE 'USB%'" |
         ForEach-Object { @{ n = $_.Name; id = $_.PNPDeviceID } })
  $json = @{ gpu = $g; temp = $t; usb = $u } | ConvertTo-Json -Compress -Depth 3
  # 中文等非 ASCII 字元轉成 \uXXXX，避免不同系統編碼造成亂碼
  $json = [regex]::Replace($json, '[^\x00-\x7F]', { param($m) '\u{0:x4}' -f [int][char]$m.Value })
  [Console]::Out.WriteLine($json)
  [Console]::Out.Flush()
  Start-Sleep -Seconds 15
}
"""

# USB 清單中不顯示的「基礎設施」裝置
USB_SKIP = re.compile(r"hub|root|host controller|集線器|主機控制器|根", re.I)
# 同一次插入通常會冒出好幾個裝置，這些是比較籠統的名字，優先選別的
USB_GENERIC = re.compile(r"composite|複合|input device|輸入裝置|mass storage|大量存放|usb 裝置$|^usb device$", re.I)

ERRLOG_PS = r"""
$since = (Get-Date).AddDays(-7)
Get-WinEvent -FilterHashtable @{ LogName = 'System'; StartTime = $since; Id = 41, 6008, 1001, 7, 51, 153 } -ErrorAction SilentlyContinue |
  Where-Object {
    ($_.Id -eq 41   -and $_.ProviderName -eq 'Microsoft-Windows-Kernel-Power') -or
    ($_.Id -eq 6008 -and $_.ProviderName -eq 'EventLog') -or
    ($_.Id -eq 1001 -and $_.ProviderName -eq 'Microsoft-Windows-WER-SystemErrorReporting') -or
    ($_.Id -in 7, 51, 153 -and $_.ProviderName -eq 'disk')
  } |
  Select-Object -First 50 @{ n = 'time'; e = { $_.TimeCreated.ToString('yyyy-MM-dd HH:mm') } }, Id
"""
ERR_LABEL = {41: "意外斷電或當機重開", 6008: "上次沒有正常關機", 1001: "藍屏（系統當機）",
             7: "硬碟有壞軌", 51: "硬碟讀寫錯誤", 153: "硬碟讀寫重試"}


# 記憶體洩漏偵測的門檻
LEAK_SAMPLE_SEC = 600            # 每 10 分鐘記錄一次
LEAK_KEEP = 36                   # 最多保留 6 小時
LEAK_MIN_SAMPLES = 13            # 至少觀察 2 小時
LEAK_MIN_GROW = 300 * 1024 ** 2  # 至少漲了 300 MB
LEAK_MIN_RATE = 100 * 1024 ** 2  # 平均每小時至少漲 100 MB
LEAK_IGNORE = {"System", "Registry", "Memory Compression", "MemCompression", "Secure System", "vmmem", "vmmemWSL"}


LHM_URL = "http://127.0.0.1:8085/data.json"


def cpu_temp_from_lhm_json(tree):
    """從 LibreHardwareMonitor 的 data.json 找 CPU 溫度（欄位名稱不同的版本也盡量相容）"""
    found = []
    cpu_word = re.compile(r"cpu|intel|core i\d|ryzen|amd ", re.I)

    def walk(node, in_cpu):
        text = str(node.get("Text") or "")
        sid = str(node.get("SensorId") or "")
        img = str(node.get("ImageURL") or "")
        here_cpu = in_cpu or bool(re.match(r"^/(intelcpu|amdcpu|cpu)/", sid)) or "cpu" in img.lower() \
            or (bool(cpu_word.search(text)) and bool(node.get("Children")))
        val = str(node.get("Value") or "")
        is_temp = "/temperature/" in sid or str(node.get("Type") or "") == "Temperature" or "°C" in val
        if is_temp and here_cpu and not node.get("Children"):
            m = re.search(r"-?\d+(?:[.,]\d+)?", val)
            if m:
                v = float(m.group().replace(",", "."))
                if v > 0:
                    found.append((text, v))
        for ch in node.get("Children") or []:
            walk(ch, here_cpu)
    for top in tree.get("Children") or []:  # 第一層是電腦本身，不算 CPU
        for hw in top.get("Children") or []:
            walk(hw, False)
    if not found:
        return None
    best = [v for n, v in found if re.search(r"Package|Tctl|Tdie|Core Average|Core Max", n)]
    return round(best[0] if best else max(v for _, v in found), 1)


def lhm_sensors(tree):
    """從 LibreHardwareMonitor 的 data.json 讀 GPU 溫度和風扇轉速
    回傳 dict(gpu_temp=°C 或 None, fans=[(名稱, 轉速 RPM)])"""
    gpu_temps, fans = [], []
    gpu_word = re.compile(r"geforce|radeon|rtx|gtx|quadro|arc\b|graphics|nvidia", re.I)

    def leaves(node, group=""):
        kids = node.get("Children") or []
        if not kids:
            yield node, group
        for ch in kids:
            yield from leaves(ch, str(node.get("Text") or "") if node.get("Children") else group)

    def kind_of(hw, lv):
        for leaf, _ in lv:
            sid = str(leaf.get("SensorId") or "")
            if sid.startswith("/gpu"):
                return "gpu"
            if re.match(r"^/(intelcpu|amdcpu|cpu)/", sid):
                return "cpu"
            if sid.startswith(("/lpc", "/mainboard", "/motherboard")):
                return "board"
        img, text = str(hw.get("ImageURL") or "").lower(), str(hw.get("Text") or "")
        if any(k in img for k in ("nvidia", "ati.png", "amd.png", "gpu")) or gpu_word.search(text):
            return "gpu"
        return "cpu" if "cpu" in img else "other"

    def num(v):
        m = re.search(r"-?\d+(?:[.,]\d+)?", str(v or ""))
        return float(m.group().replace(",", ".")) if m else None

    for top in tree.get("Children") or []:  # 第一層是電腦本身
        for hw in top.get("Children") or []:
            lv = list(leaves(hw))
            kind = kind_of(hw, lv)
            hw_name = str(hw.get("Text") or "")
            for leaf, group in lv:
                name, val = str(leaf.get("Text") or ""), str(leaf.get("Value") or "")
                typ = str(leaf.get("Type") or group)
                v = num(val)
                if v is None or v <= 0:
                    continue
                if kind == "gpu" and ("Temperature" in typ or "°C" in val):
                    gpu_temps.append((name, v))
                elif "Fan" in typ and "RPM" in val.upper() or val.upper().endswith("RPM"):
                    prefix = {"gpu": "顯示卡", "board": "主機板"}.get(kind, hw_name if kind == "other" else "")
                    label = name if re.search(r"gpu|cpu|pump|顯示卡", name, re.I) else f"{prefix} {name}"
                    fans.append((label.strip(), int(v)))
    gpu = None
    if gpu_temps:
        core = [v for n, v in gpu_temps if re.search(r"core|gpu$", n, re.I) and "hot" not in n.lower()]
        gpu = round(core[0] if core else max(v for _, v in gpu_temps), 1)
    return dict(gpu_temp=gpu, fans=fans[:6])


def gb(n):
    return round((n or 0) / 1024 ** 3, 1)


def fmt_bytes(n):
    return f"{n / 1024 ** 3:.1f} GB" if n >= 1024 ** 3 else f"{n / 1024 ** 2:.0f} MB"


def fmt_speed(bps):
    if bps < 1024:
        return f"{bps:.0f} B/s"
    if bps < 1024 ** 2:
        return f"{bps / 1024:.0f} KB/s"
    return f"{bps / 1024 ** 2:.1f} MB/s"


def _clean_reg_text(v):
    """登錄檔文字可能是 '@oem12.inf,%desc%;耳機' 這種格式，只留最後的顯示名稱"""
    v = (v or "").strip()
    if v.startswith("@") and ";" in v:
        v = v.rsplit(";", 1)[1]
    return v.strip()


def _pick_name(names):
    good = [n for n in names if n and not USB_GENERIC.search(n)]
    return (good or names or ["USB 裝置"])[0]


class Monitor:
    def __init__(self):
        self.lock = threading.Lock()
        self.data = dict(cpu=0.0, mem=0.0, mem_used=0, mem_total=0, up=0.0, down=0.0,
                         gpu=None, temp=None, battery=None, plugged=None, disks=[],
                         top_cpu=[], top_mem=[], top_net=[], online=True, offline_since=None,
                         usb=[], audio=[], cpu_perf=None, gpu_temp=None, fans=[], links=[], wifi=None)
        self.cpu_hist = []
        self.perf_hist = []           # CPU 時脈表現（%），降頻偵測用
        self.device_log = []  # (時間, "插入"/"拔除", 類型, 名稱)
        self._events = []
        self._stop = threading.Event()
        self._ps = None
        self._procs = {}
        self._usb = None
        self._audio = None
        self.mem_hist = []
        self.temp_from_http = False
        self.mem_samples = []         # 記憶體洩漏偵測：每 10 分鐘 (時間, {程式: 記憶體})
        self._mem_all = {}
        self.fast_rank = False        # 打開「排行」分頁時設成 True
        self._removable = None        # 目前插著的隨身碟（磁碟代號）
        self._quick_usb_at = 0.0      # 上次由隨身碟快速偵測通報的時間

    # ------------------------------------------------------------ 公開介面
    def start(self):
        for fn in (self._loop, self._net_loop):
            threading.Thread(target=fn, daemon=True).start()
        if IS_WIN:
            threading.Thread(target=self._ps_loop, daemon=True).start()
            threading.Thread(target=self._audio_loop, daemon=True).start()
            threading.Thread(target=self._lhm_http_loop, daemon=True).start()

    def stop(self):
        self._stop.set()
        if self._ps:
            try:
                self._ps.kill()
            except Exception:
                pass

    def snapshot(self):
        with self.lock:
            return dict(self.data)

    def leak_suspects(self):
        """記憶體只漲不降的程式 [(名稱, 開始時的記憶體, 現在的記憶體, 經過小時)]"""
        with self.lock:
            samples = list(self.mem_samples)
        if len(samples) < LEAK_MIN_SAMPLES:
            return []
        out = []
        for name in samples[-1][1]:
            if name in LEAK_IGNORE:
                continue
            series = []  # 只看「最近連續一直開著」的那一段
            for t, m in reversed(samples):
                if name not in m:
                    break
                series.append((t, m[name]))
            series.reverse()
            if len(series) < LEAK_MIN_SAMPLES:
                continue
            (t0, first), (t1, last) = series[0], series[-1]
            hours = (t1 - t0) / 3600
            grow = last - first
            if hours <= 0 or grow < LEAK_MIN_GROW or grow / hours < LEAK_MIN_RATE:
                continue
            drops = sum(1 for (_, a), (_, b) in zip(series, series[1:]) if b < a * 0.95)
            peak = max(v for _, v in series)
            if drops <= 1 and last >= peak * 0.95:  # 幾乎沒降過，而且現在就在最高點附近
                out.append((name, first, last, hours))
        return sorted(out, key=lambda x: -(x[2] - x[1]))

    def avg_mem(self, seconds):
        with self.lock:
            h = self.mem_hist[-seconds:]
        return sum(h) / len(h) if len(h) >= seconds else 0.0

    def avg_perf(self, seconds):
        """最近幾秒的平均時脈表現；資料不夠或讀不到回傳 None"""
        with self.lock:
            h = [v for v in self.perf_hist[-seconds:] if v is not None]
        return sum(h) / len(h) if len(h) >= seconds * 0.8 else None

    def avg_cpu(self, seconds):
        with self.lock:
            h = self.cpu_hist[-seconds:]
        return sum(h) / len(h) if len(h) >= seconds else 0.0

    def pop_events(self):
        with self.lock:
            ev, self._events = self._events, []
        return ev

    def _push(self, kind, **kw):
        with self.lock:
            self._events.append(dict(kind=kind, **kw))

    def _log_device(self, action, typ, name):
        with self.lock:
            self.device_log.insert(0, (datetime.datetime.now().strftime("%H:%M"), action, typ, name))
            del self.device_log[20:]

    # ------------------------------------------------------------ 主迴圈
    @staticmethod
    def _disks():
        out = []
        for p in psutil.disk_partitions(all=False):
            if "cdrom" in p.opts or not p.fstype:
                continue
            try:
                u = psutil.disk_usage(p.mountpoint)
            except OSError:
                continue
            if u.total >= 1024 ** 3:
                out.append((p.mountpoint, u.percent, gb(u.free), "removable" in p.opts))
        return out

    @staticmethod
    def _net_rank():
        """連到網際網路最多的程式 [(名稱, 連線數, 其中一個對方位址)]，只看連線、不看內容"""
        try:
            conns = psutil.net_connections(kind="tcp")
        except (psutil.AccessDenied, OSError):
            return []
        names, count, remote = {}, {}, {}
        for c in conns:
            if not c.pid or c.status != psutil.CONN_ESTABLISHED or not c.raddr:
                continue
            ip = c.raddr.ip
            if ip.startswith(("127.", "10.", "192.168.", "169.254.", "fe80")) or ip == "::1":
                continue
            if c.pid not in names:
                try:
                    n = psutil.Process(c.pid).name()
                    names[c.pid] = n[:-4] if n.lower().endswith(".exe") else n
                except psutil.Error:
                    names[c.pid] = None
            n = names[c.pid]
            if n:
                count[n] = count.get(n, 0) + 1
                remote.setdefault(n, ip)
        return [(n, k, remote[n]) for n, k in sorted(count.items(), key=lambda kv: -kv[1])[:5]]

    def _rank(self):
        ncpu = psutil.cpu_count() or 1
        cpu, mem, seen = {}, {}, set()
        for p in psutil.process_iter(["name"]):
            try:
                pid = p.pid
                seen.add(pid)
                name = p.info["name"] or "?"
                if pid == 0 or name.lower() in ("system idle process", "idle"):
                    continue
                if name.lower().endswith(".exe"):
                    name = name[:-4]
                proc = self._procs.get(pid)
                if proc is None:
                    self._procs[pid] = proc = p
                    proc.cpu_percent(None)
                    c = 0.0
                else:
                    c = proc.cpu_percent(None) / ncpu
                cpu[name] = cpu.get(name, 0.0) + c
                mem[name] = mem.get(name, 0) + proc.memory_info().rss
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
        for pid in list(self._procs):
            if pid not in seen:
                del self._procs[pid]
        self._mem_all = mem
        top_cpu = sorted(cpu.items(), key=lambda kv: -kv[1])[:5]
        top_mem = sorted(mem.items(), key=lambda kv: -kv[1])[:5]
        return top_cpu, top_mem

    def _loop(self):
        from perfcounter import CpuPerformance
        perf = CpuPerformance()  # PDH 查詢要在同一個執行緒建立和讀取
        psutil.cpu_percent(None)
        last, last_t, last_disk, last_rank, last_net = psutil.net_io_counters(), time.time(), 0.0, 0.0, 0.0
        last_sample = 0.0
        while not self._stop.wait(1):
            try:
                cpu = psutil.cpu_percent(None)
                vm = psutil.virtual_memory()
                now, t = psutil.net_io_counters(), time.time()
                dt = max(t - last_t, 1e-3)
                upd = dict(cpu=cpu, mem=vm.percent, mem_used=vm.used, mem_total=vm.total,
                           up=(now.bytes_sent - last.bytes_sent) / dt,
                           down=(now.bytes_recv - last.bytes_recv) / dt)
                last, last_t = now, t
                bat = psutil.sensors_battery()
                upd["battery"] = bat.percent if bat else None
                upd["plugged"] = bat.power_plugged if bat else None
                if t - last_disk > 60:
                    upd["disks"] = self._disks()
                    last_disk = t
                if t - last_rank >= (3 if self.fast_rank else 15):
                    upd["top_cpu"], upd["top_mem"] = self._rank()
                    last_rank = t
                # 查所有網路連線比較耗資源：排行分頁開著時每 3 秒，平常 30 秒（閒置上傳提醒用）就夠
                if t - last_net >= (3 if self.fast_rank else 30):
                    upd["top_net"] = self._net_rank()
                    last_net = t
                upd["cpu_perf"] = perf.read()
                with self.lock:
                    self.data.update(upd)
                    self.cpu_hist.append(cpu)
                    del self.cpu_hist[:-300]
                    self.perf_hist.append(upd["cpu_perf"])
                    del self.perf_hist[:-300]
                    self.mem_hist.append(vm.percent)
                    del self.mem_hist[:-600]
                if int(t) % 2 == 0:
                    self._check_removable()
                if t - last_sample >= LEAK_SAMPLE_SEC and self._mem_all:
                    last_sample = t
                    with self.lock:
                        self.mem_samples.append((t, dict(self._mem_all)))
                        del self.mem_samples[:-LEAK_KEEP]
            except Exception:
                pass

    def refresh_disks(self):
        d = self._disks()
        with self.lock:
            self.data["disks"] = d

    # ------------------------------------------------------------ 網路連線
    @staticmethod
    def _can_connect():
        for host, port in (("1.1.1.1", 443), ("8.8.8.8", 53), ("www.microsoft.com", 443)):
            try:
                with socket.create_connection((host, port), timeout=2):
                    return True
            except OSError:
                continue
        return False

    def _net_loop(self):
        import netinfo
        fails, n = 0, 0
        while not self._stop.wait(5):
            if n % 2 == 0:  # 網路卡速度每 10 秒、Wi-Fi 訊號每 60 秒
                try:
                    lk = netinfo.links()
                    wifi = netinfo.wifi_signal() if n % 12 == 0 and any(k == "wifi" for _, k, _ in lk) else \
                        (self.data.get("wifi") if any(k == "wifi" for _, k, _ in lk) else None)
                    with self.lock:
                        self.data["links"], self.data["wifi"] = lk, wifi
                except Exception:
                    pass
            n += 1
            ok = self._can_connect()
            fails = 0 if ok else fails + 1
            with self.lock:
                online, since = self.data["online"], self.data["offline_since"]
            if online and fails >= 2:
                with self.lock:
                    self.data["online"], self.data["offline_since"] = False, time.time() - 10
                self._push("net_down")
            elif not online and ok:
                with self.lock:
                    self.data["online"], self.data["offline_since"] = True, None
                self._push("net_up", seconds=time.time() - (since or time.time()))

    # ------------------------------------------------------------ PowerShell：GPU / 溫度 / USB
    def _check_removable(self):
        """隨身碟快速偵測：只比對磁碟清單，插上 2 秒內就會反應"""
        try:
            cur = {p.mountpoint for p in psutil.disk_partitions(all=False) if "removable" in p.opts}
        except Exception:
            return
        if self._removable is not None:
            for m in sorted(cur - self._removable):
                self._quick_usb_at = time.time()
                self._log_device("插入", "USB", f"隨身碟 {m}")
                self._push("usb_in", name=f"隨身碟（{m}）")
            for m in sorted(self._removable - cur):
                self._quick_usb_at = time.time()
                self._log_device("拔除", "USB", f"隨身碟 {m}")
                self._push("usb_out", name=f"隨身碟（{m}）")
            if cur != self._removable:
                with self.lock:
                    self.data["disks"] = self._disks()
        self._removable = cur

    def _handle_usb(self, devs):
        if isinstance(devs, dict):
            devs = [devs]
        cur = {}
        for d in devs or []:
            name, pid = (d.get("n") or "").strip(), d.get("id")
            if pid and name and not USB_SKIP.search(name):
                cur[pid] = name
        if self._usb is not None:
            added = [cur[i] for i in cur if i not in self._usb]
            removed = [self._usb[i] for i in self._usb if i not in cur]
            # 剛被隨身碟快速偵測通報過的，就不要再講一次
            quick = time.time() - self._quick_usb_at < 20
            if added and not quick:
                n = _pick_name(added)
                self._log_device("插入", "USB", n)
                self._push("usb_in", name=n)
            if removed and not quick:
                n = _pick_name(removed)
                self._log_device("拔除", "USB", n)
                self._push("usb_out", name=n)
        self._usb = cur
        with self.lock:
            self.data["usb"] = sorted(set(cur.values()))

    def _ps_loop(self):
        enc = base64.b64encode(PS_LOOP.encode("utf-16-le")).decode()
        try:
            self._ps = subprocess.Popen(
                ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", enc],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            for line in self._ps.stdout:
                if self._stop.is_set():
                    break
                try:
                    j = json.loads(line)
                except ValueError:
                    continue
                with self.lock:
                    self.data["gpu"] = j.get("gpu")
                    if j.get("temp") is not None or not self.temp_from_http:
                        self.data["temp"] = j.get("temp")
                        self.temp_from_http = False
                self._handle_usb(j.get("usb"))
        except Exception:
            pass

    # ------------------------------------------------------------ 溫度備用管道：LibreHardwareMonitor 的本機網頁伺服器
    def _lhm_http_loop(self):
        """讀 http://127.0.0.1:8085/data.json（LibreHardwareMonitor 的 Remote Web Server）：
        CPU 溫度（WMI 讀不到時才用）、GPU 溫度、風扇轉速。連續連不上就改成每分鐘試一次，省資源"""
        import urllib.request
        fails = 0
        while not self._stop.wait(15 if fails < 4 else 60):
            try:
                with urllib.request.urlopen(LHM_URL, timeout=3) as r:
                    tree = json.loads(r.read(4 * 1024 * 1024).decode("utf-8", "replace"))
                t, extra = cpu_temp_from_lhm_json(tree), lhm_sensors(tree)
                fails = 0
            except Exception:
                t, extra = None, dict(gpu_temp=None, fans=[])
                fails += 1
            with self.lock:
                self.data.update(extra)
                if self.data.get("temp") is not None and not self.temp_from_http:
                    continue  # WMI 已經讀得到 CPU 溫度，不需要用這裡的
                self.temp_from_http = t is not None
                if t is not None:
                    self.data["temp"] = t

    # ------------------------------------------------------------ 音訊裝置（耳機孔、麥克風）
    @staticmethod
    def _read_audio():
        """讀登錄檔中的音訊端點。DeviceState：1=可用、4=不存在、8=沒插（插孔偵測）"""
        import winreg
        root = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio"
        out = {}
        for flow, typ in (("Render", "輸出"), ("Capture", "輸入")):
            try:
                base = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, f"{root}\\{flow}")
            except OSError:
                continue
            i = 0
            while True:
                try:
                    guid = winreg.EnumKey(base, i)
                except OSError:
                    break
                i += 1
                try:
                    with winreg.OpenKey(base, guid) as k:
                        state = winreg.QueryValueEx(k, "DeviceState")[0]
                    desc = adapter = ""
                    with winreg.OpenKey(base, guid + r"\Properties") as pk:
                        try:
                            desc = winreg.QueryValueEx(pk, "{a45c254e-df1c-4efd-8020-67d146a850e0},2")[0]
                        except OSError:
                            pass
                        try:
                            adapter = winreg.QueryValueEx(pk, "{b3f8fa53-0004-438e-9003-51a46e139bfc},6")[0]
                        except OSError:
                            pass
                except OSError:
                    continue
                desc, adapter = _clean_reg_text(desc), _clean_reg_text(adapter)
                name = f"{desc}（{adapter}）" if adapter else (desc or "音訊裝置")
                out[f"{flow}\\{guid}"] = (typ, name, state & 0xF)
        return out

    def _audio_loop(self):
        while not self._stop.is_set():
            try:
                cur = self._read_audio()
                if self._audio is not None:
                    for key, (typ, name, st) in cur.items():
                        old = self._audio.get(key)
                        was_on = bool(old and old[2] == 1)
                        if st == 1 and not was_on:
                            self._log_device("插入", "耳機/喇叭" if typ == "輸出" else "麥克風", name)
                            self._push("audio_in", io=typ, name=name)
                        elif st != 1 and was_on:
                            self._log_device("拔除", "耳機/喇叭" if typ == "輸出" else "麥克風", name)
                            self._push("audio_out", io=typ, name=name)
                    for key, (typ, name, st) in self._audio.items():
                        if key not in cur and st == 1:
                            self._log_device("拔除", "耳機/喇叭" if typ == "輸出" else "麥克風", name)
                            self._push("audio_out", io=typ, name=name)
                self._audio = cur
                with self.lock:
                    self.data["audio"] = sorted((t, n) for t, n, s in cur.values() if s == 1)
            except Exception:
                pass
            self._stop.wait(2)


def check_error_log():
    """查最近 7 天的系統錯誤紀錄，回傳 [(時間, 說明)]；非 Windows 回傳 None"""
    if not IS_WIN:
        return None
    from hwdetect import ps_json
    rows = ps_json(ERRLOG_PS)
    return [(r.get("time", ""), ERR_LABEL.get(r.get("Id"), f"事件 {r.get('Id')}")) for r in rows]


def tcp_latency(host="1.1.1.1", port=443, n=5):
    """用 TCP 連線時間量測網路延遲（不受系統語言影響）"""
    res = []
    for _ in range(n):
        t = time.perf_counter()
        try:
            with socket.create_connection((host, port), timeout=2):
                pass
            res.append((time.perf_counter() - t) * 1000)
        except OSError:
            pass
        time.sleep(0.2)
    return res
