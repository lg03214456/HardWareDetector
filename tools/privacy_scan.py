"""
個人資訊掃描：發布或推送前，檢查專案裡有沒有不該公開的個人資料

檢查兩個地方：
  1. Git 追蹤中的所有檔案內容
  2. 所有提交紀錄的作者 / 提交者 Email（必須是 GitHub 的 noreply 地址）

會抓的東西（用通用規則判斷，這個檔案本身不包含任何人的個人資料）：
  ・Email 地址（noreply 地址除外）
  ・GitHub 權杖、AWS 金鑰、私鑰、寫死的密碼
  ・Windows 使用者路徑（C:\\Users\\某人\\…）
  ・電腦名稱（DESKTOP-XXXX、LAPTOP-XXXX 這種預設格式）
  ・IPv4 位址（公開的 DNS 等常見位址除外）
  ・MAC 位址

確定沒問題的例外（例如說明文件裡的範例 IP），寫在 tools/privacy_allowlist.txt，一行一個。

用法：python tools/privacy_scan.py        有發現就回傳錯誤碼 1（GitHub Actions 會顯示紅叉）
"""
import os
import re
import subprocess
import sys

# GitHub 的 Windows 主機預設用 cp1252 輸出，印中文或 ✔ 會直接當掉，所以強制改成 UTF-8
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ALLOWLIST_FILE = os.path.join(ROOT, "tools", "privacy_allowlist.txt")
SKIP_EXT = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".exe", ".dll", ".pyd", ".zip", ".lock"}

# 一定沒問題的位址：公開 DNS、本機、萬用位址
SAFE_IPS = {"1.1.1.1", "8.8.8.8", "8.8.4.4", "127.0.0.1", "0.0.0.0", "255.255.255.255"}
# 範例或佔位用的使用者名稱
SAFE_USERS = {"<使用者>", "%username%", "yourname", "username", "public", "default"}

RULES = [
    ("GitHub 權杖", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}")),
    ("AWS 金鑰", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("私鑰", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("寫死的密碼", re.compile(r"(?i)\b(?:password|passwd|pwd|secret)\s*[:=]\s*['\"][^'\"\s]{4,}['\"]")),
    ("Email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("Windows 使用者路徑", re.compile(r"(?i)\b[A-Z]:\\{1,2}Users\\{1,2}([^\\/\s\"'`<>|]+)")),
    ("電腦名稱", re.compile(r"\b(?:DESKTOP|LAPTOP|WIN)-[A-Z0-9]{6,}\b", re.I)),
    ("IP 位址", re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b")),
    ("MAC 位址", re.compile(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b")),
]


def load_allowlist():
    try:
        with open(ALLOWLIST_FILE, encoding="utf-8") as f:
            return {ln.strip() for ln in f if ln.strip() and not ln.startswith("#")}
    except OSError:
        return set()


def tracked_files():
    try:
        out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", check=True).stdout
        return [f for f in out.splitlines() if f]
    except (OSError, subprocess.CalledProcessError):  # 沒有 Git 就掃整個資料夾
        files = []
        for d, dirs, fs in os.walk(ROOT):
            dirs[:] = [x for x in dirs if not x.startswith(".") and x not in {"__pycache__", "build", "dist", "reports"}]
            files += [os.path.relpath(os.path.join(d, f), ROOT) for f in fs]
        return files


def is_allowed(kind, value, extra):
    v = value.strip()
    if v in extra:
        return True
    if kind == "Email":
        return v.lower().endswith("@users.noreply.github.com") or v.lower().endswith("@example.com")
    if kind == "IP 位址":
        return v in SAFE_IPS or v.startswith(("10.0.0.", "192.0.2.", "198.51.100.", "203.0.113."))  # 文件範例用的保留位址
    if kind == "Windows 使用者路徑":
        return False
    return False


def scan_files(extra):
    hits = []
    me = os.path.relpath(os.path.abspath(__file__), ROOT).replace("\\", "/")
    for rel in tracked_files():
        if rel.replace("\\", "/") in (me, "tools/privacy_allowlist.txt"):
            continue
        if os.path.splitext(rel)[1].lower() in SKIP_EXT:
            continue
        try:
            with open(os.path.join(ROOT, rel), encoding="utf-8", errors="ignore") as f:
                lines = f.read().splitlines()
        except OSError:
            continue
        for no, line in enumerate(lines, 1):
            for kind, rx in RULES:
                for m in rx.finditer(line):
                    val = m.group(0)
                    if kind == "Windows 使用者路徑" and m.group(1).lower() in SAFE_USERS:
                        continue
                    if not is_allowed(kind, val, extra):
                        hits.append((rel, no, kind, val))
    return hits


def scan_commits():
    """所有提交的作者與提交者 Email 都必須是 GitHub noreply 地址"""
    try:
        out = subprocess.run(["git", "log", "--all", "--format=%h%x09%ae%x09%ce"], cwd=ROOT,
                             capture_output=True, text=True, encoding="utf-8", errors="replace", check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    bad = []
    for line in out.splitlines():
        h, ae, ce = (line.split("\t") + ["", ""])[:3]
        for role, e in (("作者", ae), ("提交者", ce)):
            if e and not e.lower().endswith("@users.noreply.github.com") and e.lower() != "noreply@github.com":
                bad.append((h, role, e))
    return bad


def mask(v):
    """畫面上只顯示部分內容，避免掃描結果本身又把資料公開出去"""
    return v if len(v) <= 6 else v[:3] + "…" + v[-2:]


def main():
    extra = load_allowlist()
    file_hits = scan_files(extra)
    commit_hits = scan_commits()
    ok = True
    print("=== 個人資訊掃描 ===")
    if file_hits:
        ok = False
        print(f"\n✘ 檔案內容發現 {len(file_hits)} 筆可能的個人資訊：")
        for rel, no, kind, val in file_hits:
            print(f"  {rel}:{no}  [{kind}]  {mask(val)}")
    else:
        print("✔ 檔案內容：沒有發現個人資訊")
    if commit_hits is None:
        print("– 提交紀錄：沒有 Git 紀錄，略過")
    elif commit_hits:
        ok = False
        print(f"\n✘ 提交紀錄有 {len(commit_hits)} 筆不是 noreply 的 Email：")
        for h, role, e in commit_hits[:20]:
            print(f"  {h} {role}：{mask(e)}")
    else:
        print("✔ 提交紀錄：作者和提交者都是 noreply 地址")
    if not ok:
        print("\n處理方式：刪掉或改掉上面的資料；確定是範例、可以公開的，加進 tools/privacy_allowlist.txt")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
