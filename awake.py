"""일하는 동안 절전 막기"""
import contextlib
import threading
import time
GRACE = 600.0
ES_CONTINUOUS = 2147483648
ES_SYSTEM_REQUIRED = 1
_lock = threading.Lock()
_wake = threading.Event()
_count = 0
_busy = False
_last_end = 0.0
_thread = None
_now = time.time

def _apply(want):
    try:
        import ctypes
        k = ctypes.windll.kernel32
        k.SetThreadExecutionState.argtypes = [ctypes.c_uint]
        k.SetThreadExecutionState.restype = ctypes.c_uint
        return bool(k.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if want else 0)))
    except Exception:
        return False

def _want(now):
    return _count > 0 or _busy or now < _last_end + GRACE

def _loop():
    cur = False
    while True:
        with _lock:
            now = _now()
            want = _want(now)
            left = _last_end + GRACE - now if want and (not _count) and (not _busy) else None
        if want != cur:
            _apply(want)
            cur = want
        _wake.wait(None if not want else max(1.0, left) if left is not None else None)
        _wake.clear()

def _kick():
    global _thread
    if _thread is None or not _thread.is_alive():
        _thread = threading.Thread(target=_loop, name='awake', daemon=True)
        _thread.start()
    _wake.set()

def start():
    global _count
    with _lock:
        _count += 1
    _kick()

def end():
    global _count, _last_end
    with _lock:
        _count = max(0, _count - 1)
        _last_end = _now()
    _kick()

@contextlib.contextmanager
def held():
    start()
    try:
        yield
    finally:
        end()

def set_busy(flag):
    global _busy, _last_end
    flag = bool(flag)
    with _lock:
        if flag == _busy:
            return
        _busy = flag
        if not flag:
            _last_end = _now()
    _kick()

def state():
    with _lock:
        return _want(_now())
