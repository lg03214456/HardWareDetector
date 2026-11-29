"""
硬碟讀寫測速（只做讀寫測試，不改任何設定）

做法：在該磁碟上寫入一個 512 MB 的暫存檔，再讀回來，算出 MB/s，最後刪除暫存檔。
Windows 上使用「不經過系統快取」的方式讀寫，結果才會接近硬碟真實速度。
"""
import mmap
import os
import platform
import tempfile
import time

import psutil

IS_WIN = platform.system() == "Windows"
SIZE = 512 * 1024 * 1024
BLOCK = 8 * 1024 * 1024


def _same_disk(a, b):
    if IS_WIN:
        return os.path.splitdrive(os.path.abspath(a))[0].upper() == os.path.splitdrive(os.path.abspath(b))[0].upper()
    try:
        return os.stat(a).st_dev == os.stat(b).st_dev
    except OSError:
        return False


def pick_dir(mount, base):
    """找一個在這顆磁碟上、可以寫入的資料夾"""
    for d in (tempfile.gettempdir(), base, mount):
        if d and os.path.isdir(d) and _same_disk(d, mount) and os.access(d, os.W_OK):
            return d
    return None


def rating(read_mb):
    if read_mb >= 1500:
        return "很快的 NVMe SSD！"
    if read_mb >= 400:
        return "SATA SSD 等級，夠用。"
    if read_mb >= 90:
        return "傳統硬碟（HDD）等級。"
    return "有點慢，可能是隨身碟或老舊硬碟。"


def _win_test(path, size, progress):
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    io_args = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    k32.WriteFile.argtypes = io_args
    k32.ReadFile.argtypes = io_args
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    INVALID = wintypes.HANDLE(-1).value
    NO_BUF, WRITE_THROUGH, SEQ = 0x20000000, 0x80000000, 0x08000000

    buf = mmap.mmap(-1, BLOCK)  # 依記憶體分頁對齊，符合不經快取讀寫的要求
    buf.write(os.urandom(BLOCK))
    cbuf = ctypes.c_char.from_buffer(buf)
    addr = ctypes.addressof(cbuf)
    n = size // BLOCK
    done = wintypes.DWORD(0)
    try:
        h = k32.CreateFileW(path, 0x40000000, 0, None, 2, NO_BUF | WRITE_THROUGH, None)
        if h == INVALID:
            raise ctypes.WinError(ctypes.get_last_error())
        t0 = time.perf_counter()
        try:
            for i in range(n):
                if not k32.WriteFile(h, addr, BLOCK, ctypes.byref(done), None):
                    raise ctypes.WinError(ctypes.get_last_error())
                progress(int((i + 1) / n * 50))
        finally:
            k32.CloseHandle(h)
        w = time.perf_counter() - t0

        h = k32.CreateFileW(path, 0x80000000, 0, None, 3, NO_BUF | SEQ, None)
        if h == INVALID:
            raise ctypes.WinError(ctypes.get_last_error())
        t0 = time.perf_counter()
        try:
            for i in range(n):
                if not k32.ReadFile(h, addr, BLOCK, ctypes.byref(done), None):
                    raise ctypes.WinError(ctypes.get_last_error())
                progress(50 + int((i + 1) / n * 50))
        finally:
            k32.CloseHandle(h)
        r = time.perf_counter() - t0
    finally:
        del cbuf
        buf.close()
    return w, r


def _posix_test(path, size, progress):
    data = os.urandom(BLOCK)
    n = size // BLOCK
    t0 = time.perf_counter()
    with open(path, "wb", buffering=0) as f:
        for i in range(n):
            f.write(data)
            progress(int((i + 1) / n * 50))
        os.fsync(f.fileno())
    w = time.perf_counter() - t0
    t0 = time.perf_counter()
    with open(path, "rb", buffering=0) as f:
        for i in range(n):
            f.read(BLOCK)
            progress(50 + int((i + 1) / n * 50))
    r = time.perf_counter() - t0
    return w, r


def run(mount, base, progress=lambda pct: None, size=SIZE):
    """回傳 (寫入 MB/s, 讀取 MB/s)。失敗會丟出 RuntimeError，訊息可直接顯示給使用者"""
    d = pick_dir(mount, base)
    if not d:
        raise RuntimeError(f"{mount} 上找不到可以寫入的位置")
    if psutil.disk_usage(mount).free < size * 2:
        raise RuntimeError(f"{mount} 剩餘空間不到 {size * 2 // 1024 ** 2} MB，先不測了")
    path = os.path.join(d, f"_hwd_speedtest_{os.getpid()}.tmp")
    try:
        w, r = (_win_test if IS_WIN else _posix_test)(path, size, progress)
    except OSError as e:
        raise RuntimeError(f"測速失敗：{e}") from e
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    mb = size / 1024 ** 2
    return mb / max(w, 1e-6), mb / max(r, 1e-6)
