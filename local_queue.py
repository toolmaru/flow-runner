"""작업 접수와 순서 관리: 명령 폴더의 JSON 을 들어온 차례로 하나씩 처리한다"""
import io
import json
import os
import sys
import threading
import time
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import importlib
import importlib.util
import awake as _awake
import studio_paths
JOBS_DIR = studio_paths.jobs_dir()
LOCK = os.path.join(JOBS_DIR, '_worker.lock')
UI_PID_FILE = os.path.join(JOBS_DIR, '_ui.pid')
UI_GRACE = 20.0
RESTART_FILE = os.path.join(JOBS_DIR, '_restart.state')
CANCEL_FILE = os.path.join(JOBS_DIR, '_cancel.state')
CANCEL_TTL = 900.0
DOWNLOADS_FILE = os.path.join(JOBS_DIR, '_downloads.state')
IDLE_CLOSE = 120.0
RETRY_MAX = 2
ENGINE = 'local'
MADE_FILE = '_영상출처.json'
TRY_FILE = '_프롬프트기록.json'
TRY_KEEP = 12
NO_RETRY = ('LOCAL_SETUP', 'LOCAL_REF', 'LOCAL_CMD')

class Cancelled(RuntimeError):
    pass

def driver():
    import local_queue
    return local_queue

def addons():
    sets = studio_paths.sets()
    for _n, d in sets:
        if d not in sys.path:
            sys.path.append(d)
    out = [importlib.import_module(n) for n, _d in sets]
    for a in out:
        if a.API != 1:
            raise RuntimeError('%s 세트의 판(API %s)이 이 스튜디오와 맞지 않습니다 — 앱을 갱신하거나 세트를 새로 받으세요' % (a.TITLE, a.API))
    return out

def __getattr__(name):
    if name == 'LIMIT_NAMES':
        return {k: v for a in addons() for k, v in a.LIMIT_NAMES.items()}
    raise AttributeError(name)

def _choices(job):
    out = [a for a in addons() if a.takes(job)]
    sent = [a for a in out if job.get('_%s_sent' % a.NAME)]
    if sent:
        return sent[:1]
    e, kind = (job.get('engine'), 'image' if job.get('cmd') == 'image' else 'video')
    if isinstance(e, (list, tuple)):
        return sorted(out, key=lambda a: list(e).index(a.NAME))
    return sorted(out, key=lambda a: getattr(a, 'RANK', {'image': 1, 'video': 2})[kind])

def _pick(job, lim=None, now=None):
    cs = _choices(job)
    if not cs:
        return (None, None)
    lim, now = (load_limits() if lim is None else lim, time.time() if now is None else now)
    hs = []
    for a in cs:
        h = a.held(job, lim, now)
        if not h:
            return (a, None)
        hs.append(h)
    ts = [h['until'] for h in hs if h.get('until')]
    return (cs[0], {'limits': [x for h in hs for x in h['limits']], 'until': min(ts) if ts else None, 'alt': None, 'why': {k: w for h in hs for k, w in (h.get('why') or {}).items()}})

def _local_image():
    if importlib.util.find_spec('local_image') is None:
        return None
    import local_image
    return local_image

def engine_of(job, lim=None, now=None):
    a = _pick(job, lim, now)[0]
    if a:
        return a.NAME
    if job.get('cmd') == 'image' and job.get('engine') in (None, ENGINE) and _local_image():
        return ENGINE
    return None

def pid_alive(pid, born_by=None):
    try:
        pid = int(pid or 0)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    import ctypes
    k = ctypes.windll.kernel32
    h = k.OpenProcess(4096, False, pid)
    if not h:
        return False
    try:
        code = ctypes.c_ulong()
        if not (k.GetExitCodeProcess(h, ctypes.byref(code)) and code.value == 259):
            return False
        if born_by is None:
            return True
        from ctypes import wintypes
        buf, n = (ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024))
        if not (k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) and os.path.basename(buf.value).lower() in ('python.exe', 'pythonw.exe')):
            return False
        ft = [wintypes.FILETIME() for _ in range(4)]
        if not k.GetProcessTimes(h, *[ctypes.byref(x) for x in ft]):
            return True
        born = ((ft[0].dwHighDateTime << 32) + ft[0].dwLowDateTime) / 10000000.0 - 11644473600.0
        return born <= float(born_by) + 1.0
    finally:
        k.CloseHandle(h)

def job_kind(job):
    cmd = str((job or {}).get('cmd') or '')
    if cmd in ('video', 'motion'):
        return 'video'
    if cmd == 'image':
        return 'image'
    if cmd == 'fetch':
        return 'video' if str((job or {}).get('out') or '').lower().endswith('.mp4') else 'image'
    return cmd

def made_by(video):
    try:
        d = json.load(io.open(os.path.join(os.path.dirname(video), MADE_FILE), encoding='utf-8'))
        return (d.get(os.path.basename(video)) or {}).get('engine') if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None

def refuse_here(job):
    if engine_of(job):
        return ''
    on = addons()
    if on:
        return '이 판에서 그림 · 영상을 만드는 곳은 %s 입니다 — 엔진을 비우거나 그 이름(%s)으로 적으세요' % (' · '.join((a.TITLE for a in on)), ' · '.join((a.NAME for a in on)))
    return '이 판은 사이트에서 그림 · 영상을 만들지 않습니다 — 그림은 이 컴퓨터의 그림 모델(engine local)로 그리거나 가진 파일을 content.image · content.video 에 적고, 나머지 장면은 코드 무기로 만듭니다'
refuse = refuse_here

def _job_out(jj):
    return jj.get('out')

def _hhmm(ts):
    return time.strftime('%m-%d %H:%M', time.localtime(ts)) if ts else '?'

def load_limits():
    return {k: v for a in addons() for k, v in a.load_limits().items()}

def save_limits(d):
    for a in addons():
        old = a.load_limits()
        new = {k: v for k, v in d.items() if k in old or k in a.LIMIT_NAMES}
        if new != old:
            a.save_limits(new)

def is_limited(lim, eng, now):
    e = (lim or {}).get(eng)
    return bool(isinstance(e, dict) and (not e.get('until') or float(e['until']) > now))

def blocked(job, lim=None, now=None):
    return _pick(job, lim, now)[1]

def blocked_text(b):
    names = __getattr__('LIMIT_NAMES')
    return ' · '.join(('%s — %s' % (names.get(k, k), ((b.get('why') or {}).get(k) or '쉼') + ('(%s 풀림)' % _hhmm(u) if u else '')) for k, u in (b or {}).get('limits') or []))

def route(job, lim=None, now=None):
    return None if blocked(job, lim, now) else engine_of(job, lim, now)

def relay_role():
    return None

def relay_tick(now=None, log=None):
    return None

def _pending_names():
    have, out = (set(os.listdir(JOBS_DIR)) if os.path.isdir(JOBS_DIR) else set(), [])
    for f in sorted(have):
        if not f.endswith('.json') or f.endswith('.result.json') or f.startswith('_'):
            continue
        p, r = (os.path.join(JOBS_DIR, f), f[:-5] + '.result.json')
        try:
            if r in have and os.path.getmtime(os.path.join(JOBS_DIR, r)) >= os.path.getmtime(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
                continue
        except OSError:
            continue
        out.append(f)
    return out

def _load(name):
    try:
        jj = json.load(io.open(os.path.join(JOBS_DIR, name), encoding='utf-8'))
        return jj if isinstance(jj, dict) else {}
    except (OSError, ValueError):
        return {}

def _next(names, now=None):
    now, lim = (time.time() if now is None else now, load_limits())
    for n in names:
        jj = _load(n)
        if float(jj.get('_after') or 0) <= now and (not blocked(jj, lim, now)):
            return n
    return None

def runnable(now=None):
    return _next(_pending_names(), now) is not None

def queues(folder=None):
    fk, note = (os.path.normcase(os.path.abspath(folder)) if folder else None, [])
    for i, n in enumerate(_pending_names(), 1):
        try:
            jj = json.load(io.open(os.path.join(JOBS_DIR, n), encoding='utf-8'))
        except (OSError, ValueError):
            continue
        o = str(jj.get('out') or '')
        if fk and os.path.normcase(os.path.dirname(os.path.abspath(o))) != fk:
            continue
        note.append({'pos': i, 'ahead': i - 1, 'cmd': jj.get('cmd'), 'folder': os.path.basename(os.path.dirname(o)) if o else None, 'seg': jj.get('seg'), 'out': os.path.basename(o) if o else None, 'prio': False, 'after': jj.get('_after'), 'why': blocked_text(blocked(jj)) or None, 'name': n, 'engine': engine_of(jj)})
    return {'note': note}

def write_job(cmd, data, t=None):
    why = refuse(dict(data, cmd=cmd))
    if why:
        raise ValueError(why)
    os.makedirs(JOBS_DIR, exist_ok=True)
    t = int(t if t is not None else time.time() * 1000)
    tmp = os.path.join(JOBS_DIR, '_w%d_%d.tmp' % (os.getpid(), threading.get_ident()))
    with io.open(tmp, 'w', encoding='utf-8') as f:
        eng = engine_of(dict(data, cmd=cmd))
        f.write(json.dumps(dict(data, cmd=cmd, engine=ENGINE if eng == ENGINE else data.get('engine')), ensure_ascii=False))
    while True:
        p = os.path.join(JOBS_DIR, '%d_%s.json' % (t, cmd))
        if not os.path.exists(p[:-5] + '.result.json'):
            try:
                os.rename(tmp, p)
                return (p, t)
            except FileExistsError:
                pass
        t += 1

def submit(cmd, **kw):
    return write_job(cmd, kw)[0]

def _cancelled(job, name):
    if os.path.isfile(os.path.join(JOBS_DIR, name + '.cancelled')):
        return True
    try:
        st = json.load(io.open(CANCEL_FILE, encoding='utf-8'))
        at = float(st.get('at_ms') or 0)
        if time.time() * 1000 - at > CANCEL_TTL * 1000 or int(name.split('_')[0]) > at:
            return False
    except (OSError, ValueError, AttributeError):
        return False
    if st.get('kinds') and job_kind(job) not in st['kinds']:
        return False
    if st.get('all'):
        return True
    rel, segs = (st.get('rel'), st.get('segs'))
    if rel and os.path.normcase(os.path.dirname(os.path.abspath(str(job.get('out') or '')))) != os.path.normcase(os.path.abspath(str(rel))):
        return False
    if segs and str(job.get('seg') or '') not in {str(x) for x in segs}:
        return False
    return bool(rel or segs)

def _ui_state():
    try:
        p, t = (int(io.open(UI_PID_FILE).read().strip() or 0), os.path.getmtime(UI_PID_FILE))
    except (OSError, ValueError):
        return None
    return pid_alive(p, born_by=t) if p > 0 else None

def restart_requested(since):
    try:
        return float(io.open(RESTART_FILE).read().strip() or 0) > since
    except (OSError, ValueError):
        return False

def _finish(name, res):
    p = os.path.join(JOBS_DIR, name)
    with io.open(p[:-5] + '.result.json', 'w', encoding='utf-8') as f:
        f.write(json.dumps(res, ensure_ascii=False))
    for _k in range(20):
        try:
            os.remove(p)
            return
        except FileNotFoundError:
            return
        except PermissionError:
            time.sleep(0.1)

def _keep(name, more):
    p = os.path.join(JOBS_DIR, name)
    if not os.path.isfile(p):
        return
    with io.open(p + '.part', 'w', encoding='utf-8') as f:
        f.write(json.dumps(dict(_load(name), **more), ensure_ascii=False))
    os.replace(p + '.part', p)

def _note_try(job, res, log):
    p, k = (os.path.join(os.path.dirname(job['out']), TRY_FILE), os.path.basename(job['out']))
    row = {'at': time.strftime('%Y-%m-%d %H:%M'), 'cmd': job.get('cmd'), 'engine': res.get('engine'), 'ok': bool(res.get('ok'))}
    row.update({x: v for x, v in (('prompt', job.get('prompt')), ('model', res.get('model') or job.get('local_model'))) if v})
    if not res.get('ok'):
        row['error'] = str(res.get('error') or '')[:200]
    try:
        d = json.load(io.open(p, encoding='utf-8')) if os.path.isfile(p) else {}
        d = d if isinstance(d, dict) else {}
        d[k] = (list(d.get(k) or []) + [row])[-TRY_KEEP:]
        with io.open(p + '.tmp', 'w', encoding='utf-8') as f:
            f.write(json.dumps(d, ensure_ascii=False, indent=1))
        os.replace(p + '.tmp', p)
    except (OSError, ValueError) as e:
        log('  ⚠ 프롬프트 기록을 못 적었습니다: %s' % str(e)[:80])

def _one(name, log):
    p = os.path.join(JOBS_DIR, name)
    try:
        job = json.load(io.open(p, encoding='utf-8'))
        if not isinstance(job, dict) or not job.get('cmd') or (not job.get('out')):
            raise ValueError('cmd · out 칸이 없습니다')
    except OSError:
        time.sleep(0.2)
        return
    except ValueError as e:
        _finish(name, {'ok': False, 'error': '명령 파일 손상: %s' % e})
        return
    base = {'out': job['out'], 'seg': job.get('seg'), 'engine': engine_of(job)}
    why = refuse(job)
    if why or _cancelled(job, name):
        log('  ✖ %s: %s' % (why or '취소된 명령이라 만들지 않습니다', os.path.basename(job['out'])))
        _finish(name, dict(base, ok=False, error=why or '취소됨'))
        return

    def pause(sec):
        if sec > 1 and _cancelled(job, name):
            raise Cancelled()
        time.sleep(sec)
    ext = next((a for a in addons() if a.NAME == base['engine']), None)
    for a in addons():
        if a is not ext:
            a.close()

    def stop():
        if _cancelled(job, name):
            raise Cancelled()
    log('▶ 명령 %s: %s → %s' % (name, ext.TITLE if ext else '로컬 그림', job['out']))
    _awake.set_busy(True)
    t0, tries, again = (time.time(), int(job.get('_try') or 0), None)
    try:
        if ext:
            res = dict(base, **ext.run(job, log, stop, lambda more: _keep(name, more)))
        else:
            res = dict(base, **_local_image().run_job(job, log=log, pause=pause))
    except Cancelled:
        res = dict(base, ok=False, error='취소됨')
    except Exception as e:
        res = dict(base, ok=False, error='%s: %s' % (type(e).__name__, str(e)[:300]))
        log('  ✖ 실패 — %s' % res['error'])
        if ext:
            what, more = ext.after(e, job, log)
            if what == 'wait':
                _keep(name, more)
                return
            again = more if what == 'again' else None
        elif not any((k in str(e) for k in NO_RETRY)):
            again = {}
        again = again if tries < RETRY_MAX and os.path.isfile(p) else None
    res['sec'] = round(time.time() - t0, 1)
    if res.get('error') != '취소됨':
        _note_try(job, res, log)
    if again is not None:
        nxt = dict(job, _try=tries + 1, _why='만들기 실패 — 다시 만든다', **again)
        write_job(job['cmd'], nxt)
        res['retry'] = {'cmd': job['cmd'], 'try': tries + 1, 'why': nxt['_why'], 'engine': base['engine']}
        log('  ↻ 다시 겁니다(%d/%d)' % (tries + 1, RETRY_MAX))
    _finish(name, res)
    log('  결과 %s (%.0f초)' % ('OK' if res.get('ok') else '실패', res['sec']))

def serve(log=print, idle_close=IDLE_CLOSE, until=None):
    raw = log

    def log(m):
        raw('[%s] %s' % (time.strftime('%m-%d %H:%M:%S'), m))
    os.makedirs(JOBS_DIR, exist_ok=True)
    try:
        pid = int(io.open(LOCK).read().strip() or 0)
        if pid != os.getpid() and pid_alive(pid, born_by=os.path.getmtime(LOCK)):
            log('작업자가 이미 떠 있습니다(PID %d) — 그대로 둡니다' % pid)
            return 0
    except (OSError, ValueError):
        pass
    with io.open(LOCK, 'w') as f:
        f.write(str(os.getpid()))
    local_image, exts = (_local_image(), addons())
    started = idle = time.time()
    gone = 0.0
    log('작업자 시작(%s) — 명령 폴더: %s' % (' · '.join((['로컬 그림'] if local_image else []) + [a.TITLE for a in exts]), JOBS_DIR))
    try:
        while True:
            if restart_requested(started):
                log('화면이 새로 켜졌습니다 — 새 코드로 다시 켜지려고 나갑니다(대기가 남았으면 서버가 다시 켭니다)')
                break
            if _ui_state() is False:
                gone = gone or time.time()
                if time.time() - gone >= UI_GRACE:
                    log('화면이 꺼져 작업자도 나갑니다')
                    break
            else:
                gone = 0.0
            if until and until():
                break
            names = _pending_names()
            now = _next(names)
            if local_image:
                local_image.idle_tick(any((engine_of(_load(n)) == ENGINE for n in names)), log)
            if now:
                _one(now, log)
                idle = time.time()
                continue
            _awake.set_busy(False)
            if time.time() - idle >= idle_close:
                log('만들 명령이 없어 나갑니다 — 다음 명령이 오면 서버가 다시 켭니다')
                break
            time.sleep(1.0)
    finally:
        _awake.set_busy(False)
        for a in exts:
            a.close()
        if local_image:
            local_image.stop(log, '작업자 종료')
        try:
            os.remove(LOCK)
        except OSError:
            pass
    return 0

def main(argv):
    if argv != ['serve']:
        print('쓰는 법: python local_queue.py serve')
        return 2
    sys.stdout.reconfigure(encoding='utf-8', line_buffering=True)
    return driver().serve() or 0
if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
