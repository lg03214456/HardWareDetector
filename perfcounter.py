"""
CPU 時脈表現：讀 Windows 效能計數器「% Processor Performance」（不需要系統管理員權限、不用 PowerShell）

  100% = 跑在 CPU 的基本時脈；超過 100% = 正在加速（Turbo / Boost）；
  明顯低於 100% = 被降速了（省電模式、過熱降頻、電源不足）。

用法：
    pc = CpuPerformance()
    pc.read()   # 每秒呼叫一次；第一次會是 None（這個計數器需要兩次取樣才算得出來）
"""
import ctypes
import platform

IS_WIN = platform.system() == "Windows"
COUNTER = r"\Processor Information(_Total)\% Processor Performance"
PDH_FMT_DOUBLE = 0x00000200


class _PdhValue(ctypes.Structure):
    # PDH_FMT_COUNTERVALUE：CStatus(DWORD) 之後是 8 位元組對齊的聯集，這裡只用 double
    _fields_ = [("CStatus", ctypes.c_uint32), ("doubleValue", ctypes.c_double)]


class CpuPerformance:
    def __init__(self):
        self.ok = False
        if not IS_WIN:
            return
        try:
            self._pdh = ctypes.windll.pdh
            self._query = ctypes.c_void_p()
            self._counter = ctypes.c_void_p()
            if self._pdh.PdhOpenQueryW(None, None, ctypes.byref(self._query)) != 0:
                return
            if self._pdh.PdhAddEnglishCounterW(self._query, ctypes.c_wchar_p(COUNTER), None,
                                               ctypes.byref(self._counter)) != 0:
                self._pdh.PdhCloseQuery(self._query)
                return
            self._pdh.PdhCollectQueryData(self._query)
            self.ok = True
        except (AttributeError, OSError):
            self.ok = False

    def read(self):
        """回傳目前的時脈表現（%），讀不到回傳 None"""
        if not self.ok:
            return None
        try:
            if self._pdh.PdhCollectQueryData(self._query) != 0:
                return None
            v = _PdhValue()
            if self._pdh.PdhGetFormattedCounterValue(self._counter, PDH_FMT_DOUBLE, None, ctypes.byref(v)) != 0:
                return None
            return round(v.doubleValue, 1) if 0 < v.doubleValue < 1000 else None
        except OSError:
            return None

    def close(self):
        if self.ok:
            try:
                self._pdh.PdhCloseQuery(self._query)
            except OSError:
                pass
            self.ok = False
