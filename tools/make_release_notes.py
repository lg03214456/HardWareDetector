"""
產生 GitHub Release 的發布說明（由 .github/workflows/release.yml 呼叫）

用法：python tools/make_release_notes.py <版本標籤> <套件授權 markdown> <輸出檔> [SHA256SUMS.txt]
內容：版本、下載方式、如何確認檔案沒被換掉、權限摘要（取自 PERMISSIONS.md 的「一句話總結」）、
      通過的檢查、第三方套件授權表
"""
import os
import re
import sys

# GitHub 的 Windows 主機預設用 cp1252 輸出，印中文或 ✔ 會直接當掉，所以強制改成 UTF-8
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def section(md, title):
    """取出 PERMISSIONS.md 某個「## 標題」底下的內容"""
    m = re.search(rf"^## {re.escape(title)}\s*\n(.*?)(?=^## |\Z)", md, re.M | re.S)
    return m.group(1).strip() if m else ""


def main():
    tag, licenses_md, out = sys.argv[1], sys.argv[2], sys.argv[3]
    sums = ""
    repo = os.environ.get("GITHUB_REPOSITORY", "<擁有者>/<專案>")
    if len(sys.argv) > 4:
        try:
            with open(sys.argv[4], encoding="ascii") as f:
                sums = f.read().strip()
        except OSError:
            sums = ""
    with open(os.path.join(ROOT, "PERMISSIONS.md"), encoding="utf-8") as f:
        perm = f.read()
    try:
        with open(licenses_md, encoding="utf-8") as f:
            lic = f.read().strip()
    except OSError:
        lic = "（授權清單產生失敗，請看壓縮檔裡的 THIRD_PARTY_LICENSES.txt）"

    notes = f"""## 硬體小管家 {tag}

### 下載與執行
1. 下載下方的 `HardwareBuddy-{tag}-windows.zip`，解壓縮到任何資料夾。
2. 雙擊 `HardwareBuddy.exe`。第一次執行時，Windows 可能顯示「Windows 已保護您的電腦」，因為這個 exe 沒有數位簽章，按「其他資訊」→「仍要執行」即可。
3. 不想執行 exe 的話，可以下載原始碼，用 `run_pet.bat` 執行，效果完全一樣（需要 Python 3.11 以上）。

### 確認檔案沒有被換掉（選擇性）
這個版本是由 GitHub Actions 自動建置的，附有 SHA256 檢查碼和 GitHub 的建置來源證明。

- **比對檢查碼**：在下載的資料夾開 PowerShell，執行 `Get-FileHash HardwareBuddy-{tag}-windows.zip`，結果要跟下面（或 `SHA256SUMS.txt`）一樣：
```
{sums or "（見 SHA256SUMS.txt）"}
```
- **驗證建置來源**（有安裝 GitHub CLI 的話）：`gh attestation verify HardwareBuddy-{tag}-windows.zip -R {repo}`，顯示驗證成功就代表檔案確實是這個專案的 GitHub Actions 建出來的。

### 權限與資料
{section(perm, "一句話總結")}

完整說明（會讀取什麼、寫入什麼、連到哪裡）請看壓縮檔裡的 `PERMISSIONS.md`。

### 這個版本通過的自動檢查
- ✅ 個人資訊掃描：程式碼和提交紀錄沒有 Email、IP、MAC、電腦名稱、使用者路徑、金鑰、密碼
- ✅ 套件漏洞掃描：程式用的套件和打包工具都沒有已公開的漏洞
- ✅ 套件完整性：程式用的套件（`requirements.lock`）和打包工具（`requirements-dev.lock`）都符合官方檔案的雜湊值
- ✅ 程式檢查：沒有語法錯誤或打錯的名稱

### 第三方套件與授權
{lic}

各套件的授權條款全文在壓縮檔裡的 `THIRD_PARTY_LICENSES.txt`。
"""
    with open(out, "w", encoding="utf-8") as f:
        f.write(notes)
    print(f"發布說明已產生：{out}")


if __name__ == "__main__":
    main()
