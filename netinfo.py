"""
網路連線品質（只讀取）

  ・有線網路的連線速度：用 psutil 讀網路卡回報的速度（例如 1000 Mbps / 100 Mbps）
  ・Wi-Fi 訊號強度：讀 `netsh wlan show interfaces` 的「訊號」欄位（不用 PowerShell，也不讀 Wi-Fi 密碼）

虛擬網路卡（VPN、虛擬機、WSL、藍牙網路）不列入判斷。
"""
import platform
import re
import subprocess

import psutil

IS_WIN = platform.system() == "Windows"
VIRTUAL = re.compile(r"vethernet|vmware|virtualbox|hyper-v|loopback|bluetooth|藍牙|tailscale|zerotier|npcap|"
                     r"tap-|tap\b|wireguard|openvpn|vpn|docker|wsl|teredo|isatap|pseudo", re.I)
WIRELESS = re.compile(r"wi-?fi|wlan|wireless|無線", re.I)
SIGNAL = re.compile(r"^\s*(?:Signal|訊號|信号)\s*:\s*(\d+)\s*%", re.I | re.M)
RATE = re.compile(r"^\s*(?:Receive rate \(Mbps\)|接收速率 \(Mbps\)|接收速率\(Mbps\))\s*:\s*([\d.]+)", re.I | re.M)


def links():
    """目前連上的實體網路卡 [(名稱, 種類 'wired'/'wifi', 速度 Mbps)]"""
    out = []
    try:
        stats = psutil.net_if_stats()
    except OSError:
        return out
    for name, st in stats.items():
        if not st.isup or VIRTUAL.search(name):
            continue
        kind = "wifi" if WIRELESS.search(name) else "wired"
        if kind == "wired" and not re.search(r"ethernet|乙太|以太|eth|en\d|本機連線|local area", name, re.I):
            continue
        out.append((name, kind, int(st.speed or 0)))
    return out


def wifi_signal():
    """Wi-Fi 訊號 {signal: %, rate: Mbps}；沒有 Wi-Fi 或讀不到回傳 None"""
    if not IS_WIN:
        return None
    try:
        r = subprocess.run(["netsh", "wlan", "show", "interfaces"], capture_output=True, timeout=10,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return None
    text = ""
    for enc in ("utf-8", "cp950", "mbcs"):
        try:
            text = r.stdout.decode(enc)
            break
        except (UnicodeDecodeError, LookupError):
            continue
    m = SIGNAL.search(text)
    if not m:
        return None
    rate = RATE.search(text)
    return dict(signal=int(m.group(1)), rate=float(rate.group(1)) if rate else None)
