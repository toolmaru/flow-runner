"""가려진 창에서도 화면이 제 속도로 그려지게 한다"""
import contextlib
import functools
_ON = {}

def _start(page):
    try:
        s = page.context.new_cdp_session(page)
        s.send('Page.startScreencast', {'format': 'jpeg', 'quality': 1, 'maxWidth': 16, 'maxHeight': 16, 'everyNthFrame': 60})
        return s
    except Exception:
        return None

@contextlib.contextmanager
def painting(page):
    k = id(page)
    e = _ON.get(k)
    if e is None:
        e = _ON[k] = [0, _start(page)]
    e[0] += 1
    try:
        yield
    finally:
        e[0] -= 1
        if not e[0]:
            _ON.pop(k, None)
            try:
                e[1].detach()
            except Exception:
                pass
_RATE_JS = '() => new Promise(done => { let n = 0, on = true; const t = performance.now();\n  const f = () => { if (on) { n++; requestAnimationFrame(f); } }; requestAnimationFrame(f);\n  setTimeout(() => { on = false; const ms = performance.now() - t; done([n * 1000 / ms, ms]); }, 400); })'
BUSY_MS = 700
SLOW = 10.0

def keep_fast(page, log=None):
    try:
        was, ms = page.evaluate(_RATE_JS)
        e = _ON.get(id(page))
        if was >= SLOW or e is None or ms >= BUSY_MS:
            return (was, None)
        old, e[1] = (e[1], _start(page))
        try:
            old.detach()
        except Exception:
            pass
        now = page.evaluate(_RATE_JS)[0]
        if log:
            log('  화면이 1초에 %.0f번만 그려져 중계를 다시 켰습니다 → %.0f번%s' % (was, now, '' if e[1] else '(켜지 못함)'))
        return (was, now)
    except Exception:
        return (None, None)

def painted(fn):

    @functools.wraps(fn)
    def run(self, *a, **k):
        with painting(self.page):
            return fn(self, *a, **k)
    return run
