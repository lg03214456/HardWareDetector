"""
產生第三方套件授權清單（由 .github/workflows/release.yml 呼叫）

直接從已安裝套件的資訊裡讀授權類型和授權檔全文（LICENSE、COPYING、NOTICE……，
包含新式套件放在 licenses/ 子資料夾的檔案）。

用法：python tools/collect_licenses.py <全文輸出檔> <markdown 表格輸出檔> 套件1 套件2 …
"""
import importlib.metadata as md
import re
import sys

# GitHub 的 Windows 主機預設用 cp1252 輸出，印中文或 ✔ 會直接當掉，所以強制改成 UTF-8
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

NAME_RE = re.compile(r"(^|/)(LICEN[CS]E|COPYING|NOTICE|AUTHORS)[^/]*$", re.I)


def license_type(meta):
    if meta.get("License-Expression"):
        return meta["License-Expression"]
    classifiers = [c.split("::")[-1].strip() for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
    if classifiers:
        return "; ".join(dict.fromkeys(classifiers))
    lic = (meta.get("License") or "").strip()
    return lic.splitlines()[0][:80] if lic else "（未標示）"


def homepage(meta):
    for v in meta.get_all("Project-URL") or []:
        label, _, url = v.partition(",")
        if label.strip().lower() in ("homepage", "home", "source", "source code", "repository"):
            return url.strip()
    return meta.get("Home-page") or ""


def main():
    full_out, md_out, names = sys.argv[1], sys.argv[2], sys.argv[3:]
    full, rows = [], ["| 套件 | 版本 | 授權 | 網址 |", "|---|---|---|---|"]
    for name in names:
        dist = md.distribution(name)
        meta = dist.metadata
        ltype = license_type(meta)
        rows.append(f"| {meta['Name']} | {dist.version} | {ltype} | {homepage(meta)} |")
        full.append("=" * 72 + f"\n{meta['Name']} {dist.version}\n授權：{ltype}\n網址：{homepage(meta)}\n" + "=" * 72)
        texts = [f for f in dist.files or [] if NAME_RE.search(str(f).replace("\\", "/")) and ".dist-info" in str(f)]
        if not texts:
            full.append("（套件沒有附上授權檔，請到上方網址查看）\n")
        for f in texts:
            try:
                with open(f.locate(), encoding="utf-8", errors="replace") as fp:
                    full.append(f"--- {f.name} ---\n{fp.read().strip()}\n")
            except (OSError, FileNotFoundError):
                full.append(f"--- {f.name}（讀取失敗）---\n")
    with open(full_out, "w", encoding="utf-8") as fp:
        fp.write("第三方套件授權條款\n本程式使用了以下開源套件，以下為各套件的授權條款全文。\n\n" + "\n".join(full))
    with open(md_out, "w", encoding="utf-8") as fp:
        fp.write("\n".join(rows) + "\n")
    print(f"已產生授權清單：{len(names)} 個套件")


if __name__ == "__main__":
    main()
