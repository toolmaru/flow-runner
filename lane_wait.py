"""기다림"""
import os
import shutil
import tempfile
import time
import greenlet
_WAKE = {}
_LOST = {}

def start(fn, at=0.0):
    gl = greenlet.greenlet(fn)
    _WAKE[gl] = float(at or 0.0)
    return gl

def wake(gl):
    return _WAKE.get(gl, 0.0)

def step(gl):
    try:
        r = gl.switch()
    except BaseException:
        _WAKE.pop(gl, None)
        _LOST.pop(gl, None)
        raise
    if gl.dead:
        _WAKE.pop(gl, None)
        _LOST.pop(gl, None)
        return (True, r)
    return (False, None)

def current():
    me = greenlet.getcurrent()
    return me if me in _WAKE else None

def clock():
    return time.time() - _LOST.get(greenlet.getcurrent(), 0.0)

def download(page, press, secs):
    if current() is None:
        with page.expect_download(timeout=secs * 1000) as dl:
            press()
        return dl.value
    got = []

    def took(d):
        got.append(d)
    page.on('download', took)
    try:
        press()
        t0 = clock()
        while not got:
            if clock() - t0 >= secs:
                raise TimeoutError('Timeout — %d초 안에 받기가 시작되지 않았습니다' % secs)
            pause(0.5, page)
    finally:
        page.remove_listener('download', took)
    return got[0]

def body(dl):
    d = tempfile.mkdtemp(prefix='flow_dl_')
    try:
        f = os.path.join(d, 'body')
        dl.save_as(f)
        with open(f, 'rb') as r:
            return r.read()
    finally:
        shutil.rmtree(d, ignore_errors=True)

def pause(sec, page=None):
    me = greenlet.getcurrent()
    if me in _WAKE:
        at = _WAKE[me] = time.time() + max(0.0, float(sec))
        me.parent.switch()
        _LOST[me] = _LOST.get(me, 0.0) + max(0.0, time.time() - at)
    elif page is not None:
        page.wait_for_timeout(int(float(sec) * 1000))
    else:
        time.sleep(sec)
