"""브라우저를 열고 줄에 선 명령을 Flow 에서 만든다 · 한도와 다시 걸기 · 명령줄"""
import io
import json
import os
import subprocess
import sys
import time
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.append(HERE)
import flow_driver as fl
import lane_wait
import site_tab
import site_wait
import studio_paths
API = 1
NAME, TITLE = ('flow', 'Flow')
REFUSE = '이 판은 사이트 가운데 Google Flow 에서만 그림 · 영상을 만듭니다 — 엔진을 비우거나 flow 로 적으세요'
LIMIT_NAMES = {'flow': 'Flow', 'flow_image': 'Flow 그림', 'flow_video': 'Flow 영상'}
LIMITS = os.path.join(studio_paths.jobs_dir(), '_flow_limits.state')
LOGIN_REST = 300.0
REFUSED_REST, REFUSED_MAX = (180.0, 3)
STOP = ('FLOW_IMAGE_SENT', 'FLOW_VIDEO_SENT', 'FLOW_ACCOUNT_MISMATCH', 'FLOW_IMAGE_MISSING', 'FLOW_COST', 'APP_BLOCKED', 'APP_TAB_FEATURE')

def takes(job):
    e, cmd = (job.get('engine'), job.get('cmd'))
    return cmd in ('image', 'video', 'motion') and (e in (None, '', NAME) or (isinstance(e, (list, tuple)) and NAME in e))

def load_limits():
    try:
        d = json.load(io.open(LIMITS, encoding='utf-8'))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}

def save_limits(d):
    os.makedirs(os.path.dirname(LIMITS), exist_ok=True)
    with io.open(LIMITS + '.part', 'w', encoding='utf-8') as f:
        f.write(json.dumps(d, ensure_ascii=False, indent=1))
    os.replace(LIMITS + '.part', LIMITS)

def _rest(side, until, why):
    lim = load_limits()
    lim[side] = {'at': time.time(), 'until': until, 'why': why[:200]}
    save_limits(lim)

def _model(job, lim, now):
    rest = lim.get('flow_image_model') if isinstance(lim.get('flow_image_model'), dict) else {}
    want = fl.img_model(job.get('model'))
    steps = [k for k in fl.IMG_STEPS if fl.IMG_MODELS[k] == want]
    if job.get('engine') != NAME:
        steps = list(fl.IMG_STEPS)[fl.IMG_STEPS.index(steps[0]):]
    return next((k for k in steps if float((rest.get(fl.IMG_MODELS[k]) or {}).get('until') or 0) <= now), None)

def held(job, lim, now):
    kind = 'flow_image' if job.get('cmd') == 'image' else 'flow_video'
    sides = ['flow'] + ([] if job.get('_flow_sent') else [kind])
    out = [(k, float(lim[k].get('until') or 0) or None, str(lim[k].get('why') or '')) for k in sides if isinstance(lim.get(k), dict) and (not lim[k].get('until') or float(lim[k]['until']) > now)]
    if not out and kind == 'flow_image' and (_model(job, lim, now) is None):
        rest = [e for e in lim['flow_image_model'].values() if float(e.get('until') or 0) > now]
        out = [(kind, min((float(e['until']) for e in rest)), '그림 모델의 사용량 한도')]
    if not out:
        return None
    ts = [u for _k, u, _w in out if u]
    return {'limits': [(k, u) for k, u, _w in out], 'until': min(ts) if ts else None, 'alt': None, 'why': {k: w for k, _u, w in out if w}}

class Browser(object):

    def __init__(self, log=print):
        self.log = log
        self.page = self.ctx = self.app = self.last_post = self._flow_start = self._maybe_cancel = None
        self._pw = self._shut = None

    def open(self):
        if self.page is not None and (not self.page.is_closed()):
            return self
        self.close()
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        try:
            feature = site_tab.via(NAME)
            if feature:
                br, self.ctx, self.app = site_tab.attach(self._pw, feature, self.log)
                self._shut = br.close
            else:
                self.ctx = self._pw.chromium.launch_persistent_context(studio_paths.state('flow-chrome'), channel='chrome', headless=False, chromium_sandbox=True, viewport=None, accept_downloads=True)
                self._shut = self.ctx.close
            self.page = self.ctx.new_page() if self.app or not self.ctx.pages else self.ctx.pages[0]
        except BaseException:
            self.close()
            raise
        return self

    def close(self):
        for f in (self._shut, self._pw and self._pw.stop):
            try:
                if f:
                    f()
            except Exception:
                pass
        self.page = self.ctx = self.app = self._pw = self._shut = None

def login():
    exe = next((p for p in (os.path.join(os.environ.get(k) or '', 'Google', 'Chrome', 'Application', 'chrome.exe') for k in ('LOCALAPPDATA', 'PROGRAMFILES', 'PROGRAMFILES(X86)')) if os.path.isfile(p)), None)
    if not exe:
        raise RuntimeError('크롬을 찾지 못했습니다 — 크롬을 설치하세요')
    subprocess.run([exe, '--user-data-dir=' + studio_paths.state('flow-chrome'), '--no-first-run', '--no-default-browser-check', fl.HOME])
_B = None

def close():
    global _B
    if _B is not None:
        _B.close()
        _B = None

def run(job, log, stop, keep):
    global _B
    stop()
    _B = _B or Browser(log)
    g = _B
    g.log, g._maybe_cancel, g.last_post, g._flow_start = (log, stop, None, None)
    f = fl.Flow(g.open())
    os.makedirs(os.path.dirname(os.path.abspath(job['out'])), exist_ok=True)
    if job['cmd'] == 'image':
        m = _model(job, load_limits(), time.time())
        r = f.gen_image(job['prompt'], job['out'], aspect=job.get('aspect') or '9:16', refs=job.get('refs') or [], model=m, think=job.get('think'))
        done = {'ok': True, 'flow_edit': r['edit'], 'model': r['model']}
    else:
        done = {'ok': True, 'flow_edit': _video(f, job, log, stop, keep)}
    if load_limits().get('refused'):
        save_limits(dict(load_limits(), refused=0))
    return done

def _video(f, job, log, stop, keep):
    att = {str(a.get('role') or '').lower(): a.get('path') for a in job.get('attach') or [] if isinstance(a, dict) and a.get('path')}
    first, last = (att.get('first') or job.get('image'), att.get('last') or job.get('last_image'))
    aspect = job.get('aspect') if job.get('aspect') in ('9:16', '16:9') else '16:9' if job.get('canvas') == '16:9' else '9:16'
    prompt, out, sent = (job.get('prompt') or '', job['out'], job.get('_flow_sent'))
    if not sent:
        try:
            if first:
                r = f.send_video(first, prompt, aspect=aspect, last_image=last)
                sent = {'post': r['post'], 'start': r['start']}
            else:
                return f.gen_video(None, prompt, out, aspect=aspect, last_image=last)['edit']
        except Exception as e:
            if not f.g.last_post:
                raise
            log('  Flow — 보낸 뒤에 멈췄습니다. 새로 만들지 않고 받기만 다시 합니다(%s)' % str(e)[:160])
            sent = {'post': f.g.last_post, 'start': f.g._flow_start}
        except BaseException:
            if f.g.last_post:
                keep({'_flow_sent': {'post': f.g.last_post, 'start': f.g._flow_start}})
            raise
        job['_flow_sent'] = sent
        keep({'_flow_sent': sent})
    why = '아직 만드는 중'
    for n in range(fl.LOOK_MAX):
        t0 = lane_wait.clock()
        while lane_wait.clock() - t0 < (fl.LOOK_EVERY if n else fl.FIRST_LOOK):
            stop()
            lane_wait.pause(1, f.page)
        try:
            edit = f.collect(sent['post'], sent['start'], out, prompt=prompt, reload=n >= 1) if sent.get('start') else f.fetch(sent['post'], out, prompt=prompt)
        except fl.FlowLimit:
            raise
        except RuntimeError as e:
            why, edit = (str(e), None)
            if why.startswith('FLOW_NOT_MADE'):
                break
        if edit:
            log('  ✅ Flow 받음 — %s · %s' % (os.path.basename(out), edit))
            return edit
    raise RuntimeError('FLOW_VIDEO_SENT — Flow 에 보낸 영상을 받지 못했습니다(%s) — 크레딧이 이미 나갔을 수 있어 새로 만들지 않습니다 · 프로젝트 %s' % (why[:160], sent['post']))

def after(e, job, log):
    s, now = (str(e), time.time())
    if isinstance(e, fl.FlowLimit):
        login = e.side == 'flow'
        _rest(e.side, now + LOGIN_REST if login else e.until, '구글 로그인이 풀렸습니다 — 브라우저에서 다시 로그인하면 이어집니다' if login and 'FLOW_LANG' not in s else s)
        return ('wait', {})
    if s.startswith('FLOW_IMAGE_LIMIT'):
        lim = load_limits()
        rest = lim.get('flow_image_model') if isinstance(lim.get('flow_image_model'), dict) else {}
        rest[fl.img_model(_model(job, lim, now))] = {'until': now + fl.LOW_REST, 'why': s[:200]}
        lim['flow_image_model'] = rest
        save_limits(lim)
        log('  Flow 그림 모델이 사용량 한도에 닿았습니다 — %s' % ('다음 모델로 그립니다' if _model(job, lim, now) else '풀릴 때까지 줄에서 기다립니다'))
        return ('wait', {})
    if '비정상적인 활동' in s:
        n = int(load_limits().get('refused') or 0) + 1
        _rest('flow', now + (REFUSED_REST if n < REFUSED_MAX else fl.LOW_REST), 'Flow 가 만들기를 거절했습니다(비정상적인 활동 · 잇따라 %d번)' % n)
        save_limits(dict(load_limits(), refused=n))
        return ('wait', {})
    if any((k in s for k in STOP)):
        return ('stop', None)
    if site_wait.is_slow(e):
        a = site_wait.again(job, getattr(e, 'kind', 'cap'), now)
        if a:
            log('  회선이 느려 %.0f초 뒤에 다시 합니다' % a[0])
            close()
            return ('wait', dict(a[1], _after=now + a[0]))
        return ('stop', None)
    close()
    return ('again', {})

def main(argv=None):
    import argparse
    import local_queue
    ap = argparse.ArgumentParser(description='Google Flow 화면에서 그림 · 영상을 만든다')
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('login')
    for cmd in ('image', 'video'):
        p = sub.add_parser(cmd)
        p.add_argument('out')
        p.add_argument('prompt')
        p.add_argument('--aspect', default='9:16')
        if cmd == 'image':
            p.add_argument('--model', choices=fl.IMG_STEPS)
            p.add_argument('--ref', action='append', default=[])
        else:
            p.add_argument('--first')
            p.add_argument('--last')
    a = ap.parse_args(argv)
    if a.cmd == 'login':
        if site_tab.via(NAME):
            print('설정 site_tab 이 flow 라 이미 떠 있는 브라우저를 씁니다 — 그 브라우저에서 구글에 로그인하세요')
            return 2
        print('창에서 구글에 로그인한 뒤 창을 모두 닫으세요')
        login()
        return 0
    full = lambda x: os.path.abspath(x) if x else None
    job = {'out': full(a.out), 'prompt': a.prompt, 'aspect': a.aspect, 'engine': NAME}
    if a.cmd == 'image':
        job.update(refs=[full(x) for x in a.ref], **{'model': a.model} if a.model else {})
    else:
        job.update({k: v for k, v in (('image', full(a.first)), ('last_image', full(a.last))) if v})
    p = local_queue.submit(a.cmd, **job)
    print('Ctrl+C 로 멈춰도 명령은 줄에 남습니다')
    f = p[:-5] + '.result.json'
    local_queue.serve(idle_close=REFUSED_REST + 30, until=lambda: os.path.isfile(f))
    if not os.path.isfile(f):
        print('아직 줄에 있습니다 — %s · 이어서: python local_queue.py serve' % (local_queue.blocked_text(local_queue.blocked(local_queue._load(os.path.basename(p)))) or '기다리는 중'))
        return 5
    r = json.load(io.open(f, encoding='utf-8'))
    print('만들었습니다: %s' % r['out'] if r.get('ok') else '실패: %s' % r.get('error'))
    return 0 if r.get('ok') else 1
if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8', line_buffering=True)
    sys.exit(main())
