"""
資安監控（只讀取狀態，不會開關或修改任何設定）

【基本防護狀態】每 30 分鐘檢查一次
  ・防火牆：網域 / 私人 / 公用三種網路是否開啟
  ・防毒：Windows 資訊安全中心回報的防毒軟體是否啟用、病毒碼是否最新
  ・Windows Update：上次安裝更新是幾天前、是否有更新在等重新開機
  ・使用者帳戶控制（UAC）是否開啟
  ・LibreHardwareMonitor 的溫度網頁伺服器（8085）是不是只有本機連得到

【變化監控】每 60 秒檢查一次，跟「基準」比較，多了新東西就通報
  ・開機自動啟動的程式（登錄檔 Run / RunOnce、啟動資料夾）
  ・連到網際網路的程式
  ・在等外部連進來（開放連線埠）的程式
  第一次使用的前 30 分鐘是「學習期」：看到的都當成正常，不會通報。
  通報過的項目會自動加進基準，不會重複通報。
  基準存在 security_baseline.json；按「目前狀態都是正常的」可以重新建立。
"""
import base64
import datetime
import json
import os
import platform
import subprocess
import threading
import time

import psutil

IS_WIN = platform.system() == "Windows"
LEARN_SECONDS = 30 * 60
SELF_STARTUP = {"HardwareBuddy"}  # 小晶自己的開機啟動項目，不用提醒
SIG_MAX_DAYS = 7        # 病毒碼超過幾天沒更新算過期
UPDATE_MAX_DAYS = 45    # 超過幾天沒裝 Windows 更新算太久

BASIC_PS = r"""
$ErrorActionPreference = 'SilentlyContinue'
$fw = @(Get-NetFirewallProfile | ForEach-Object { @{ n = "$($_.Name)"; on = "$($_.Enabled)" } })
$m = Get-MpComputerStatus
$mp = $null
if ($m) {
  $mp = @{ rtp = [bool]$m.RealTimeProtectionEnabled; av = [bool]$m.AntivirusEnabled;
           sig = $(if ($m.AntivirusSignatureLastUpdated) { $m.AntivirusSignatureLastUpdated.ToString('yyyy-MM-dd') });
           scan = $(if ($m.QuickScanEndTime) { $m.QuickScanEndTime.ToString('yyyy-MM-dd') }) }
}
$av = @(Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct |
        ForEach-Object { @{ n = $_.displayName; s = [int]$_.productState } })
$hf = Get-HotFix | Where-Object { $_.InstalledOn } | Sort-Object InstalledOn -Descending | Select-Object -First 1
$last = $(if ($hf) { $hf.InstalledOn.ToString('yyyy-MM-dd') })
# 有沒有擋住外部連到 8085（LibreHardwareMonitor 網頁伺服器）的防火牆規則
$lhm = @(Get-NetFirewallRule -Direction Inbound -Action Block -Enabled True |
         Get-NetFirewallPortFilter | Where-Object { @($_.LocalPort) -contains '8085' }).Count -gt 0
$json = @{ fw = $fw; mp = $mp; av = $av; upd = $last; lhm_block = $lhm } | ConvertTo-Json -Depth 4 -Compress
[regex]::Replace($json, '[^\x00-\x7F]', { param($x) '\u{0:x4}' -f [int][char]$x.Value })
"""

FW_NAMES = {"Domain": "網域網路", "Private": "私人網路", "Public": "公用網路"}


def _run_ps(script, timeout=60):
    enc = base64.b64encode(script.encode("utf-16-le")).decode()
    out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                          "-EncodedCommand", enc], capture_output=True, text=True, encoding="utf-8",
                         errors="replace", timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return json.loads(out.stdout) if out.stdout.strip() else {}


def _days_since(datestr):
    try:
        return (datetime.date.today() - datetime.date.fromisoformat(datestr)).days
    except (TypeError, ValueError):
        return None


def _reg(root, path, name):
    import winreg
    try:
        with winreg.OpenKey(root, path) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def _reg_exists(root, path):
    import winreg
    try:
        winreg.CloseKey(winreg.OpenKey(root, path))
        return True
    except OSError:
        return False


# --------------------------------------------------------------------------- 基本防護狀態
LHM_PORT = 8085


def lhm_port_exposed():
    """8085 有在監聽嗎？None = 沒有在監聽、False = 只聽本機、True = 所有網路介面都聽得到"""
    try:
        conns = psutil.net_connections(kind="tcp")
    except (psutil.AccessDenied, OSError):
        return None
    addrs = [c.laddr.ip for c in conns if c.status == psutil.CONN_LISTEN and c.laddr and c.laddr.port == LHM_PORT]
    if not addrs:
        return None
    return any(ip not in ("127.0.0.1", "::1") for ip in addrs)

def basic_checks():
    """回傳 [{key, name, ok(True/False/None), detail, alert}]；ok=None 代表讀不到"""
    if not IS_WIN:
        return [dict(key="na", name="資安檢查", ok=None, detail="只支援 Windows", alert="")]
    import winreg
    out = []
    try:
        d = _run_ps(BASIC_PS)
    except Exception:
        d = {}

    # 防火牆
    fw = d.get("fw") or []
    if isinstance(fw, dict):
        fw = [fw]
    if fw:
        off = [FW_NAMES.get(f.get("n"), f.get("n")) for f in fw if str(f.get("on")).lower() not in ("true", "1")]
        out.append(dict(key="firewall", name="防火牆", ok=not off,
                        detail="三種網路都開著" if not off else "沒開：" + "、".join(off),
                        alert=f"防火牆有關掉的地方：{'、'.join(off)}"))
    else:
        out.append(dict(key="firewall", name="防火牆", ok=None, detail="讀不到（可能由其他防護軟體管理）", alert=""))

    # 防毒（以 Windows 資訊安全中心的回報為準，可辨識第三方防毒）
    av = d.get("av") or []
    if isinstance(av, dict):
        av = [av]
    on = [a for a in av if int(a.get("s") or 0) & 0x1000]
    mp = d.get("mp") or {}
    third = [a for a in on if "defender" not in (a.get("n") or "").lower()]
    if third:
        a = third[0]
        fresh = not (int(a.get("s") or 0) & 0x10)
        out.append(dict(key="antivirus", name="防毒", ok=True, detail=f"{a.get('n')} 運作中", alert=""))
        out.append(dict(key="signature", name="病毒碼", ok=fresh, detail="已是最新" if fresh else "需要更新",
                        alert=f"{a.get('n')} 的病毒碼過期了"))
    elif mp:
        rtp = bool(mp.get("rtp"))
        out.append(dict(key="antivirus", name="防毒", ok=rtp,
                        detail="Microsoft Defender 即時保護開著" if rtp else "Microsoft Defender 即時保護被關掉了",
                        alert="防毒的即時保護被關掉了"))
        days = _days_since(mp.get("sig"))
        if days is not None:
            out.append(dict(key="signature", name="病毒碼", ok=days <= SIG_MAX_DAYS,
                            detail=f"{days} 天前更新" if days else "今天更新過",
                            alert=f"病毒碼已經 {days} 天沒更新了"))
        sd = _days_since(mp.get("scan"))
        if sd is not None:
            out.append(dict(key="scan", name="上次掃描", ok=None if sd <= 14 else False,
                            detail="今天" if sd == 0 else f"{sd} 天前",
                            alert=f"已經 {sd} 天沒有掃毒了"))
    elif on:
        out.append(dict(key="antivirus", name="防毒", ok=True, detail=f"{on[0].get('n')} 運作中", alert=""))
    else:
        out.append(dict(key="antivirus", name="防毒", ok=False if av else None,
                        detail="沒有啟用的防毒軟體" if av else "讀不到",
                        alert="沒有偵測到啟用中的防毒軟體"))

    # Windows Update
    days = _days_since(d.get("upd"))
    if days is not None:
        out.append(dict(key="update", name="Windows Update", ok=days <= UPDATE_MAX_DAYS,
                        detail=f"上次安裝更新：{days} 天前",
                        alert=f"已經 {days} 天沒有安裝 Windows 更新了"))
    if _reg_exists(winreg.HKEY_LOCAL_MACHINE,
                   r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired"):
        out.append(dict(key="reboot", name="待重新開機", ok=False, detail="有更新安裝好了，要重新開機才會生效",
                        alert="有 Windows 更新在等重新開機"))

    # LibreHardwareMonitor 的網頁伺服器（8085）：只有本機連得到才安全
    exposed = lhm_port_exposed()
    if exposed is not None:
        if not exposed:
            out.append(dict(key="lhm_port", name="溫度伺服器", ok=True, detail="8085 只有這台電腦連得到", alert=""))
        elif d.get("lhm_block"):
            out.append(dict(key="lhm_port", name="溫度伺服器", ok=True, detail="8085 對外開放，但防火牆已擋住外部連線",
                            alert=""))
        else:
            out.append(dict(key="lhm_port", name="溫度伺服器", ok=False,
                            detail="8085 對區網開放，同一個網路的人可能看得到你的硬體資訊",
                            alert="LibreHardwareMonitor 的網頁伺服器對區網開放"))

    # UAC
    lua = _reg(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System", "EnableLUA")
    if lua is not None:
        out.append(dict(key="uac", name="使用者帳戶控制", ok=bool(lua), detail="開著" if lua else "被關掉了",
                        alert="使用者帳戶控制（UAC）被關掉了"))
    return out


# --------------------------------------------------------------------------- 變化監控
def startup_entries():
    """開機自動啟動的項目 {識別: 指令或路徑}"""
    out = {}
    if not IS_WIN:
        return out
    import winreg
    keys = [(winreg.HKEY_CURRENT_USER, "HKCU", r"Software\Microsoft\Windows\CurrentVersion\Run"),
            (winreg.HKEY_CURRENT_USER, "HKCU", r"Software\Microsoft\Windows\CurrentVersion\RunOnce"),
            (winreg.HKEY_LOCAL_MACHINE, "HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run"),
            (winreg.HKEY_LOCAL_MACHINE, "HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\RunOnce"),
            (winreg.HKEY_LOCAL_MACHINE, "HKLM", r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Run")]
    for root, tag, path in keys:
        try:
            with winreg.OpenKey(root, path) as k:
                i = 0
                while True:
                    try:
                        name, val, _ = winreg.EnumValue(k, i)
                    except OSError:
                        break
                    i += 1
                    out[f"{tag}\\{path.rsplit(chr(92), 1)[-1]}\\{name}"] = str(val)
        except OSError:
            continue
    for folder in (os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup"),
                   os.path.join(os.environ.get("PROGRAMDATA", ""), r"Microsoft\Windows\Start Menu\Programs\StartUp")):
        try:
            for fn in os.listdir(folder):
                if fn.lower() != "desktop.ini":
                    out[f"啟動資料夾\\{fn}"] = os.path.join(folder, fn)
        except OSError:
            continue
    return out


def net_snapshot():
    """(連到網際網路的程式 {名稱: 對方位址}, 開放連線埠的程式 {名稱: [連接埠]})；讀不到回傳 None"""
    try:
        conns = psutil.net_connections(kind="tcp")
    except (psutil.AccessDenied, OSError):
        return None
    names, out_apps, listen = {}, {}, {}

    def pname(pid):
        if pid not in names:
            try:
                n = psutil.Process(pid).name()
                names[pid] = n[:-4] if n.lower().endswith(".exe") else n
            except psutil.Error:
                names[pid] = None
        return names[pid]

    for c in conns:
        if not c.pid:
            continue
        if c.status == psutil.CONN_LISTEN:
            ip = c.laddr.ip if c.laddr else ""
            if ip.startswith("127.") or ip == "::1":
                continue
            n = pname(c.pid)
            if n:
                listen.setdefault(n, set()).add(c.laddr.port)
        elif c.status == psutil.CONN_ESTABLISHED and c.raddr:
            ip = c.raddr.ip
            if ip.startswith(("127.", "10.", "192.168.", "169.254.")) or ip == "::1" or ip.startswith("fe80"):
                continue
            n = pname(c.pid)
            if n:
                out_apps.setdefault(n, ip)
    return out_apps, {k: sorted(v) for k, v in listen.items()}


class SecurityMonitor:
    def __init__(self, base_dir):
        self.path = os.path.join(base_dir, "security_baseline.json")
        self.lock = threading.Lock()
        self.checks, self.checked_at, self.running = [], 0.0, False
        self.changes = []  # (時間, 文字)
        self.net_ok = True
        self._last_startup = 0.0
        self.base = self._load()

    # ---------------------------------------------------------------- 基準
    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                b = json.load(f)
            b.setdefault("startup", {})
            b.setdefault("net", [])
            b.setdefault("listen", [])
            b.setdefault("created", time.time())
            return b
        except (OSError, ValueError):
            return {"startup": {}, "net": [], "listen": [], "created": time.time()}

    def _save(self):
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self.base, f, ensure_ascii=False, indent=1)
        except OSError:
            pass

    @property
    def learning(self):
        return time.time() - self.base["created"] < LEARN_SECONDS

    def reset_baseline(self):
        """把目前看到的全部當成正常，重新開始學習"""
        with self.lock:
            self.base = {"startup": startup_entries(), "net": [], "listen": [], "created": time.time()}
            snap = net_snapshot()
            if snap:
                self.base["net"] = sorted(snap[0])
                self.base["listen"] = sorted(snap[1])
            self.changes.clear()
            self._save()

    def _log(self, text):
        self.changes.insert(0, (datetime.datetime.now().strftime("%m/%d %H:%M"), text))
        del self.changes[20:]

    # ---------------------------------------------------------------- 檢查
    def run_basic(self):
        self.running = True
        try:
            checks = basic_checks()
        finally:
            self.running = False
        with self.lock:
            self.checks, self.checked_at = checks, time.time()
        return checks

    def check_changes(self):
        """回傳新發現的變化 [{kind, name, detail}]；學習期內只記錄、不通報"""
        events = []
        learning = self.learning
        with self.lock:
            now = time.time()
            if now - self._last_startup >= 300 or not self.base["startup"]:  # 開機程式每 5 分鐘看一次
                self._last_startup = now
                cur = startup_entries()
                for k, v in cur.items():
                    if k not in self.base["startup"]:
                        self.base["startup"][k] = v
                        name = k.rsplit("\\", 1)[-1]
                        if not learning and name not in SELF_STARTUP:
                            events.append(dict(kind="startup", name=name, detail=v))
                            self._log(f"新的開機啟動程式：{name}")
                for k in [k for k in self.base["startup"] if k not in cur]:
                    del self.base["startup"][k]
            snap = net_snapshot()
            self.net_ok = snap is not None
            if snap:
                apps, listen = snap
                for n, ip in apps.items():
                    if n not in self.base["net"]:
                        self.base["net"].append(n)
                        if not learning:
                            events.append(dict(kind="net", name=n, detail=ip))
                            self._log(f"第一次看到 {n} 連上網路（{ip}）")
                for n, ports in listen.items():
                    if n not in self.base["listen"]:
                        self.base["listen"].append(n)
                        if not learning:
                            p = "、".join(map(str, ports[:3]))
                            events.append(dict(kind="listen", name=n, detail=p))
                            self._log(f"{n} 開放了連接埠 {p}")
            self._save()
        return events
