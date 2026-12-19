"""
主角的各種檢查：資安、資源警示、電池健康度、硬體健康檢查、錯誤紀錄、硬碟測速、報告、延遲測試

做成 Mixin，由 pet.py 的 Pet 類別繼承。耗時的工作都放在背景執行緒，
做完再用 self.q.put(...) 交回主執行緒更新畫面。
"""
import os
import threading
import time
import traceback

import dialogue
import disktest
import history
import hwhealth
from common import IDLE_UPLOAD_BPS, IS_WIN
from monitor import check_error_log, fmt_bytes, fmt_speed, tcp_latency
from paths import BASE
from winsys import idle_seconds

HEALTH_EVERY = 6 * 3600  # 硬體健康檢查的間隔（秒）
BT_EVERY = 15 * 60       # 藍牙電量檢查的間隔（秒）
THROTTLE_PERF = 70       # 時脈表現低於基本時脈的 % 算降頻
GPU_HOT = 85             # 顯示卡 °C 以上提醒
SLOW_LINK = 100          # 有線網路 Mbps 以下提醒
WEAK_WIFI = 35           # Wi-Fi 訊號 % 以下（持續 3 分鐘）提醒


class ChecksMixin:
    def security_loop(self):
        """背景：開啟 15 秒後先檢查一次；之後變化每 60 秒、基本防護每 30 分鐘"""
        time.sleep(15)
        last_basic = 0.0
        while True:
            try:
                if time.time() - last_basic >= 1800:
                    last_basic = time.time()
                    checks = self.security.run_basic()
                    self.q.put(lambda c=checks: self.security_basic_done(c, manual=False))
                for ev in self.security.check_changes():
                    self.q.put(lambda e=ev: self.security_event(e))
            except Exception:
                traceback.print_exc()
            time.sleep(60)

    def run_security_check(self):
        if self.security.running:
            return
        self.say("幫你檢查防火牆、防毒和更新……", 3000)

        def work():
            try:
                checks = self.security.run_basic()
                self.q.put(lambda: self.security_basic_done(checks, manual=True))
            except Exception:
                traceback.print_exc()
        threading.Thread(target=work, daemon=True).start()

    def security_basic_done(self, checks, manual):
        bad = [c for c in checks if c["ok"] is False]
        if not bad:
            if manual:
                self.happy_until = time.time() + 1.4
                self.say("防火牆、防毒、更新都正常，很安全！", 5000, on_click=lambda: self.open_card("security"))
            return
        shown = False
        for c in bad:
            if manual or self.alert("sec_" + c["key"], f"{c['alert']}！\n點這裡看怎麼處理。", cooldown=6 * 3600,
                                    tab="advice"):
                shown = True
                if manual:
                    break
        if manual:
            self.notify("發現 " + "、".join(c["name"] for c in bad) + " 需要注意。\n點這裡看怎麼處理。", 9000,
                        tab="advice")
        if shown:
            self.do_action("stand", 5, "shield")

    def security_event(self, ev):
        k, n, d = ev["kind"], ev["name"], ev["detail"]
        if k == "startup":
            text = f"多了一個開機自動啟動的程式：\n{n}\n是你剛裝的嗎？不認得的話要小心喔。"
        elif k == "net":
            text = f"第一次看到「{n}」連上網路\n（連到 {d}）。是你認得的程式嗎？"
        else:
            text = f"「{n}」開放了連接埠 {d}，\n在等外部連進來。是你認得的程式嗎？"
        self.do_action("stand", 5, "shield")
        self.notify(text, 12000, tab="security")
        self.buddy_reply(["我也幫你盯著！", "小心一點比較好～"], 2500)

    def reset_security_baseline(self):
        def work():
            self.security.reset_baseline()
            self.q.put(lambda: self.say("好！現在的開機程式和連網程式都當成正常的，\n之後有新的出現我再告訴你。", 5000))
        threading.Thread(target=work, daemon=True).start()

    def check_alerts(self, s):
        if s["mem"] >= 90:
            top = s["top_mem"][0] if s["top_mem"] else None
            who = f"\n最佔記憶體的是「{top[0]}」（{fmt_bytes(top[1])}）。" if top else ""
            if self.alert("mem", f"記憶體用了 {s['mem']:.0f}%……我快喘不過氣了。{who}\n我整理了幾個改善方法。",
                          tab="advice"):
                self.do_action("stand", 5, "magnify")
        # 你沒在用電腦（閒置 5 分鐘以上），上傳卻一直很大 → 可能有程式在偷偷傳資料
        if IS_WIN and s["up"] >= IDLE_UPLOAD_BPS and idle_seconds() >= 300:
            self.up_high_since = self.up_high_since or time.time()
            if time.time() - self.up_high_since >= 60:
                nets = s.get("top_net") or []
                who = "、".join(n for n, _, _ in nets[:3]) or "（看不出來）"
                if self.alert("idle_upload", f"你不在的時候，電腦一直在上傳資料（{fmt_speed(s['up'])}）！\n"
                              f"連網最多的是：{who}\n如果是雲端備份或更新就沒關係，不認得的話要小心。",
                              cooldown=3600, tab="rank"):
                    self.do_action("stand", 6, "shield")
        else:
            self.up_high_since = None
        if self.monitor.avg_cpu(30) >= 90:
            top = s["top_cpu"][0] if s["top_cpu"] else None
            who = f"是「{top[0]}」在吃 CPU！（{top[1]:.0f}%）" if top else "CPU 已經全速跑了 30 秒。"
            if self.alert("cpu", f"抓到了！{who}\n我整理了幾個改善方法。", tab="advice"):
                self.do_action("stand", 5, "magnify")
                self.buddy_reply(dialogue.EVENT_REPLIES["culprit"], 2000)
        for name, first, last, hours in self.monitor.leak_suspects()[:1]:
            if self.alert("leak_" + name, f"「{name}」最近 {hours:.0f} 小時從 {fmt_bytes(first)} 漲到 {fmt_bytes(last)}，\n"
                          "一直沒降下來，可能有記憶體洩漏。\n點這裡看怎麼處理。", cooldown=3 * 3600, tab="advice"):
                self.do_action("stand", 5, "magnify")
        t = s["temp"]
        if t is not None and t >= 85:
            self.alert("temp", f"好熱！CPU 已經 {t:.0f}°C 了，\n檢查一下散熱或通風吧。", tab="advice")
        for m, pct, free, _ in s["disks"]:
            if pct >= 90:
                self.alert("disk" + m, f"{m} 只剩 {free} GB 了（用了 {pct:.0f}%），\n該清一下空間囉。",
                           cooldown=3600 * 6, tab="advice")
        if s["battery"] is not None and not s["plugged"] and s["battery"] <= 20:
            self.alert("bat", f"電池只剩 {s['battery']:.0f}%，記得插電！", cooldown=900)
        # CPU 很忙、時脈卻掉到基本時脈的 70% 以下 → 過熱或供電不足降頻（用電池時本來就會降速，不算）
        perf = self.monitor.avg_perf(60)
        if perf is not None and perf < THROTTLE_PERF and self.monitor.avg_cpu(60) >= 80 and s["plugged"] is not False:
            hot = f"（CPU {s['temp']:.0f}°C）" if s["temp"] is not None else ""
            if self.alert("throttle", f"CPU 很忙，時脈卻只剩基本時脈的 {perf:.0f}%{hot}，\n可能是過熱降頻了。點這裡看怎麼處理。",
                          cooldown=3 * 3600, tab="advice"):
                self.do_action("pant", 5)
        g = s.get("gpu_temp")
        if g is not None and g >= GPU_HOT:
            self.alert("gpu_temp", f"顯示卡 {g:.0f}°C，有點燙！\n檢查一下機殼通風和顯示卡風扇吧。", cooldown=3600, tab="advice")
        for name, kind, speed in s.get("links") or []:
            if kind == "wired" and 0 < speed <= SLOW_LINK:
                self.alert("link_" + name, f"有線網路只連到 {speed} Mbps，\n可能是網路線老舊或沒插緊。點這裡看怎麼處理。",
                           cooldown=24 * 3600, tab="advice")
        w = s.get("wifi")
        if w and w["signal"] < WEAK_WIFI:
            self.wifi_weak_since = getattr(self, "wifi_weak_since", None) or time.time()
            if time.time() - self.wifi_weak_since >= 180:
                self.alert("wifi", f"Wi-Fi 訊號只剩 {w['signal']}%，網路可能會不穩。\n點這裡看怎麼改善。",
                           cooldown=2 * 3600, tab="advice")
        else:
            self.wifi_weak_since = None
        if time.time() - getattr(self, "last_forecast", 0) >= 3600:
            self.last_forecast = time.time()
            for k, _, title, _, _ in history.forecast_problem(self.history.disk_forecast()):
                self.alert(k, title + "。\n點這裡看怎麼清出空間。", cooldown=24 * 3600, tab="advice")

    # ----------------------------------------------------------------- 藍牙裝置電量
    def bluetooth_loop(self):
        """每 15 分鐘讀一次藍牙裝置電量；電腦沒有會回報電量的藍牙裝置時，改成每小時看一次"""
        time.sleep(45)
        while True:
            try:
                devs = hwhealth.read_bluetooth()
            except Exception:
                traceback.print_exc()
                devs = []
            self.q.put(lambda d=devs: self._bluetooth_done(d))
            time.sleep(BT_EVERY if devs else 3600)

    def _bluetooth_done(self, devs):
        self.bluetooth = devs
        for k, _, title, _, _ in hwhealth.bluetooth_problems(devs):
            self.alert(k, title + "，記得充電！", cooldown=6 * 3600, tab="device")

    # ----------------------------------------------------------------- 硬體健康（硬碟、螢幕更新率、記憶體速度）
    def health_loop(self):
        """背景：開啟 30 秒後檢查一次，之後每 6 小時一次"""
        time.sleep(30)
        while True:
            self.run_health_check(manual=False, wait=True)
            time.sleep(HEALTH_EVERY)

    def run_health_check(self, manual=True, wait=False):
        if self.health_running:
            return
        self.health_running = True
        if manual:
            self.say("幫你檢查硬碟、螢幕和記憶體……", 3000)

        def work():
            try:
                res = hwhealth.check_all()
            except Exception:
                traceback.print_exc()
                res = None
            self.q.put(lambda: self._health_done(res, manual))
        if wait:  # 已經在背景執行緒裡了，直接做
            work()
        else:
            threading.Thread(target=work, daemon=True).start()

    def _health_done(self, res, manual):
        self.health_running = False
        if res is None:
            if manual:
                self.say("讀不到硬體健康資訊。", 4000)
            return
        self.hw_health = res
        found = hwhealth.problems(res)
        seen = set(self.settings.get("hw_seen") or [])
        # 硬碟快壞了：每天提醒一次；其他建議（更新率、記憶體速度）：同一件事只主動說一次，之後放在建議分頁
        urgent = [p for p in found if p[1] == "warn" and p[0].startswith("disk_")]
        new = [p for p in found if p[0] not in seen and p not in urgent]
        if urgent:
            k, _, title, _, _ = urgent[0]
            text = f"{title}！\n點這裡看怎麼處理。"
            if manual:
                self.notify(text, 10000, tab="advice")
            if manual or self.alert(k, text, cooldown=24 * 3600, tab="advice"):
                self.do_action("worried", 5, "disk")
                self.buddy_reply(["要記得備份喔！", "資料最重要！"], 2500)
        elif new and not manual:
            self.do_action("stand", 4, "magnify")
            self.notify(f"我幫你做了硬體健康檢查，發現 {len(new)} 個可以改善的地方：\n{new[0][2]}", 10000,
                        tab="advice")
        if manual and not urgent:
            if found:
                self.notify(f"檢查完了，有 {len(found)} 個建議：\n{found[0][2]}", 9000, tab="advice")
            else:
                self.happy_until = time.time() + 1.4
                self.say("硬碟、螢幕、記憶體都很健康！", 5000, on_click=lambda: self.open_card("disk"))
        self.settings["hw_seen"] = sorted(seen | {p[0] for p in found})
        self.save_settings()

    def check_battery_health(self):
        try:
            if not IS_WIN:
                return
            from hwdetect import ps_json
            d = ps_json("Get-CimInstance -Namespace root\\wmi -ClassName BatteryStaticData | Select-Object DesignedCapacity")
            f = ps_json("Get-CimInstance -Namespace root\\wmi -ClassName BatteryFullChargedCapacity | Select-Object FullChargedCapacity")
            dc = (d[0].get("DesignedCapacity") or 0) if d else 0
            fc = (f[0].get("FullChargedCapacity") or 0) if f else 0
            if dc > 0 and fc > 0:
                self.battery_health = fc / dc * 100
            if dc > 0 and fc > 0 and fc / dc < 0.8:
                h = fc / dc * 100
                time.sleep(12)
                self.q.put(lambda: self.alert("bathealth", f"電池健康度剩 {h:.0f}%，續航會比新的時候短喔。",
                                              cooldown=10 ** 9))
        except Exception:
            traceback.print_exc()

    # ----------------------------------------------------------------- 錯誤紀錄
    def run_errlog_check(self, auto=False):
        if self.errlog_running:
            return
        self.errlog_running = True
        if not auto:
            self.say("翻一下系統紀錄……", 3000)

        def work():
            try:
                res = check_error_log()
            except Exception:
                traceback.print_exc()
                res = None
            self.q.put(lambda: self._errlog_done(res, auto))

        threading.Thread(target=work, daemon=True).start()
        if auto:  # 之後每天檢查一次
            self.root.after(24 * 3600 * 1000, lambda: self.run_errlog_check(auto=True))

    def _errlog_done(self, res, auto):
        self.errlog_running = False
        self.errlog_checked = time.time()
        self.errlog = res
        if res is None:
            if not auto:
                self.say("讀不到系統紀錄。", 4000)
            return
        if res:
            kinds = {}
            for _, w in res:
                kinds[w] = kinds.get(w, 0) + 1
            summary = "、".join(f"{k} {v} 次" for k, v in kinds.items())
            self.do_action("worried", 5)
            self.notify(f"最近 7 天的紀錄裡有：\n{summary}", 10000, tab="log")
            self.buddy_reply(dialogue.EVENT_REPLIES["errlog"], 2500)
        elif not auto:
            self.happy_until = time.time() + 1.2
            self.say("最近 7 天沒有藍屏、意外關機或硬碟錯誤，很健康！", 5000)

    # ----------------------------------------------------------------- 硬碟測速
    def start_speedtest(self, mount=None):
        if self.speedtest_drive:
            self.say("正在測速中，等我一下～", 2500)
            return
        if not mount:
            mount = (os.path.splitdrive(BASE)[0] + "\\") if IS_WIN else "/"
        self.speedtest_drive, self.speedtest_pct = mount, 0
        self.say(f"開始幫 {mount} 測速！\n要寫入再讀取 512 MB，大約 5～30 秒……", 4000)

        def prog(pct):
            self.speedtest_pct = pct

        def work():
            try:
                w, r = disktest.run(mount, BASE, prog)
                msg = f"{mount} 測速完成！\n寫入 {w:,.0f} MB/s ・ 讀取 {r:,.0f} MB/s\n{disktest.rating(r)}"
                self.q.put(lambda: self._speedtest_done(mount, (w, r), msg))
            except Exception as ex:
                err = str(ex)
                self.q.put(lambda: self._speedtest_done(mount, None, err))

        threading.Thread(target=work, daemon=True).start()

    def _speedtest_done(self, mount, res, msg):
        self.speedtest_drive = None
        if res:
            self.speed_results[mount] = res
            self.happy_until = time.time() + 1.4
        else:
            self.do_action("worried", 3)
        self.monitor.refresh_disks()
        self.say(msg, 9000, on_click=lambda: self.open_card("disk"))

    def make_report(self, anonymize=False):
        self.say("報告產生中，大約 10～20 秒……", 4000)

        def work():
            try:
                import hwdetect
                hwdetect.write_html_report(open_after=True, anonymize=anonymize)
                self.q.put(lambda: self.say("報告做好了！已經幫你打開，\n檔案在 reports 資料夾。", 6000))
            except Exception as ex:
                err = str(ex)
                self.q.put(lambda: self.say(f"報告產生失敗：{err}", 6000))

        threading.Thread(target=work, daemon=True).start()

    def latency_test(self):
        self.say("測試網路延遲中……", 3000)

        def work():
            res = tcp_latency()
            if not res:
                msg = "連不上外部網路，檢查一下網路連線吧。"
            else:
                avg = sum(res) / len(res)
                feel = "很順！" if avg < 30 else "還不錯。" if avg < 80 else "有點慢喔。"
                msg = f"網路延遲：平均 {avg:.0f} ms（最快 {min(res):.0f}／最慢 {max(res):.0f}）\n{feel}"
                if len(res) < 5:
                    msg += f"\n有 {5 - len(res)} 次連線失敗。"
            self.q.put(lambda: self.say(msg, 8000))

        threading.Thread(target=work, daemon=True).start()
