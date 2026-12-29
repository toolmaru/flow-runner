"""통신을 보며 기다리고, 느린 회선에서 다시 하기"""
import re
import time
import weakref
import lane_wait
STALL = 60.0
CAP = 600.0
OPEN_MAX = 180.0
LOOP_N = 8
GOTO_MS = 20000
CLICK_MS = 60000
STEP_MS = 10000
GAP_LOOP, GAP_FIRST, GAP_MAX, TOTAL = (3.0, 30.0, 300.0, 7200.0)
QUIET_MAX = 3
NOISE = re.compile('play\\.google\\.com|/gen_204|/log(_event)?\\b|jserror|google-analytics|/api/stats/|sentry|statsig', re.I)
BLOCKED = 'ERR_BLOCKED_BY_'

class Slow(Exception):
    kind = 'cap'

class SlowError(Slow, RuntimeError):
    pass

class Blocked(RuntimeError):
    pass

class Net(object):

    def __init__(self, page):
        self.open, self.n, self.navs, self.docs, self.blocked = ({}, 0, [], [], [])
        if hasattr(page, 'on'):
            page.on('request', self._start)
            page.on('requestfinished', self._end)
            page.on('requestfailed', self._fail)
            page.on('framenavigated', self._nav)

    def _start(self, r):
        if getattr(r, 'resource_type', '') in ('eventsource', 'ping') or NOISE.search(r.url):
            return
        self.n += 1
        self.open[r] = time.time()
        if getattr(r, 'resource_type', '') == 'document' and self._top(r):
            self.docs = self.docs[-49:] + [time.time()]

    @staticmethod
    def _top(r):
        try:
            return r.frame.parent_frame is None
        except Exception:
            return True

    def _end(self, r):
        if self.open.pop(r, None):
            self.n += 1

    def _fail(self, r):
        self._end(r)
        if BLOCKED in str(getattr(r, 'failure', '') or ''):
            self.blocked.append((time.time(), r.method, r.url.split('?')[0][:160]))

    def _nav(self, f):
        if f.parent_frame is None:
            self.navs = self.navs[-49:] + [time.time()]

    def busy(self):
        now = time.time()
        return any((now - t < OPEN_MAX for t in list(self.open.values())))

    def looping(self, since=0.0):
        return sum((t >= since for t in self.docs)) >= LOOP_N
_NETS = weakref.WeakKeyDictionary()

def net(page):
    if page is None:
        return Net(None)
    n = _NETS.get(page)
    if n is None:
        n = _NETS[page] = Net(page)
    return n

def blocked(page, since, part='', methods=('POST', 'PUT')):
    return next((u for t, m, u in net(page).blocked if t >= since and part in u and (m in methods)), None)

class Wait(object):

    def __init__(self, page, cap=None, stall=None):
        self.page, self.net = (page, net(page))
        self.cap, self.stall = (CAP if cap is None else cap, STALL if stall is None else stall)
        self.t0 = self.calm = lane_wait.clock()
        self.at, self.n, self.kind, self.why = (time.time(), self.net.n, '', '')

    def sec(self):
        return lane_wait.clock() - self.t0

    def more(self):
        now = lane_wait.clock()
        if self.net.n != self.n or self.net.busy():
            self.n, self.calm = (self.net.n, now)
        if self.net.looping(self.at):
            self.kind, self.why = ('loop', '화면이 스스로 다시 불러오기를 되풀이함(%d번)' % len([t for t in self.net.docs if t >= self.at]))
        elif now - self.calm >= self.stall:
            self.kind, self.why = ('quiet', '통신이 %.0f초 동안 없음' % (now - self.calm))
        elif now - self.t0 >= self.cap:
            self.kind, self.why = ('cap', '통신은 이어지는데 %.0f초가 지남' % (now - self.t0))
        else:
            return True
        return False

    def pause(self, sec=0.5):
        lane_wait.pause(sec, self.page)

    def error(self, text, cls=SlowError):
        shut = sorted({u for t, _m, u in self.net.blocked if t >= self.at})
        e = cls('%s(%s%s): %s' % (text, self.why, ' · 앱이 막은 요청 ' + ' · '.join(shut[:3]) if shut else '', getattr(self.page, 'url', '')))
        e.kind = self.kind or 'cap'
        return e

def is_timeout(e):
    return type(e).__name__ == 'TimeoutError'

def goto(page, url, until='commit', cap=None):
    w = Wait(page, cap)
    going = False
    while w.more():
        if not going:
            n0 = len(w.net.navs)
            try:
                page.goto(url, wait_until='commit', timeout=GOTO_MS)
                break
            except Exception as e:
                if BLOCKED in str(e):
                    raise Blocked('APP_BLOCKED — 앱의 검사가 이 주소를 막았습니다: %s' % url.split('?')[0]) from None
                if is_timeout(e):
                    going = True
                elif 'net::ERR_' in str(e) or 'interrupted by another navigation' in str(e):
                    w.pause(3.0)
                    continue
                else:
                    raise
        elif len(w.net.navs) > n0:
            break
        w.pause()
    else:
        raise w.error('SITE_OPEN — 화면이 안 열렸습니다')
    want = {'domcontentloaded': "() => document.readyState !== 'loading'", 'load': "() => document.readyState === 'complete'"}.get(until)
    while want and hasattr(page, 'wait_for_function'):
        try:
            page.wait_for_function(want, timeout=2000, polling=200)
            break
        except Exception:
            pass
        if not w.more():
            raise w.error('SITE_OPEN — 화면이 다 안 떴습니다')
        w.pause()

def click(page, loc, cap=None):
    w = Wait(page, cap)
    trial = False
    while True:
        try:
            if trial:
                loc.click(timeout=STEP_MS, trial=True)
            return loc.click(timeout=STEP_MS)
        except Exception as e:
            if not is_timeout(e) or not w.more():
                raise
            trial = True
        w.pause()

def ready(page, loc, cap=None):
    w = Wait(page, cap)
    while True:
        try:
            return loc.click(timeout=STEP_MS, trial=True)
        except Exception as e:
            if not is_timeout(e) or not w.more():
                raise
        w.pause()

def press(loc):
    return loc.click(timeout=CLICK_MS)

def is_slow(e):
    if isinstance(e, Blocked) or BLOCKED in str(e):
        return False
    return isinstance(e, Slow) or is_timeout(e) or 'net::ERR_' in str(e)

def again(job, kind='cap', now=None):
    now = time.time() if now is None else now
    n, q = (int(job.get('_slow_n') or 0), int(job.get('_slow_q') or 0) + (kind == 'quiet'))
    t0 = float(job.get('_slow_t0') or now)
    gap = min(GAP_MAX, (GAP_LOOP if kind == 'loop' else GAP_FIRST) * 2 ** min(n, 10))
    if q > QUIET_MAX or now + gap - t0 > TOTAL:
        return None
    return (gap, {'_slow_t0': t0, '_slow_n': n + 1, '_slow_q': q})
