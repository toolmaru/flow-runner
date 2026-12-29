"""이미 떠 있는 브라우저(CDP)에 붙기 · 로그인된 탭으로 파일 받기"""
import io
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import studio_paths
ENGINES = {'flow': 'make'}

class AppTabError(RuntimeError):
    pass

def via(engine):
    names = [x.strip().lower() for x in str(studio_paths.value('site_tab', '')).split(',') if x.strip()]
    bad = [x for x in names if x not in ENGINES]
    if bad:
        raise ValueError('설정 site_tab 에 모르는 엔진이 있습니다: %s(쓸 수 있는 것 = %s)' % (', '.join(bad), ' · '.join(ENGINES)))
    return ENGINES[engine] if engine in names else ''

def conn_file():
    f = os.environ.get('FLOW_RUNNER_APP_TAB') or ''
    return f

def conn(feature):
    f = conn_file()
    try:
        d = json.load(io.open(f, encoding='utf-8-sig'))
        c = {'url': str(d['url']).rstrip('/'), 'token': (d['tokens'] or {}).get(feature), 'upload': str(d['upload']), 'feature': feature}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise AppTabError('APP_TAB_CONN — 앱의 접속 파일을 못 읽었습니다(%s · %s: %s) — 앱이 켜져 있는지 봅니다' % (f, type(e).__name__, str(e)[:80]))
    if not c['token']:
        raise AppTabError('APP_TAB_FEATURE — 앱에 «%s» 연결이 없습니다(앱이 연 것 = %s) — 설정 site_tab 에서 그 엔진을 뺍니다' % (feature, ' · '.join(d['tokens']) or '없음'))
    return c

def _auth(c):
    return {'Authorization': 'Bearer ' + c['token']}

def _own_theme(ctx):
    new = ctx.new_page

    def new_page(*a, **k):
        p = new(*a, **k)
        p.emulate_media(color_scheme='null')
        return p
    ctx.new_page = new_page
    return ctx
ATTACH_WAIT = 180.0
ATTACH_EVERY = 5.0

def attach(pw, feature, log=print):
    t0, said = (time.time(), 0.0)
    while True:
        try:
            c = conn(feature)
            try:
                br = pw.chromium.connect_over_cdp(c['url'], headers=_auth(c), is_local=True, timeout=30000)
            except Exception as e:
                raise AppTabError('APP_TAB_CONNECT — 앱 안 브라우저에 못 붙었습니다(%s · %s) — 앱이 켜져 있는지 봅니다' % (type(e).__name__, str(e).replace(c['token'], '…')[:160])) from None
            return (br, _own_theme(br.contexts[0]), c)
        except AppTabError as e:
            if str(e).startswith('APP_TAB_FEATURE') or time.time() - t0 >= ATTACH_WAIT:
                raise
            if time.time() - said >= 30:
                log('  앱을 기다립니다 — %s' % str(e)[:200])
                said = time.time()
            time.sleep(ATTACH_EVERY)

class Got(object):

    def __init__(self, status, ctype, body, why=''):
        self.status, self.ctype, self.body = (status, ctype, body)
        self.ok = 200 <= int(status or 0) < 300
        self.why = '응답 %s%s' % (status, ' · ' + why if why else '')

def _app_get(c, src, timeout):
    rq = urllib.request.Request(c['url'] + '/fetch?url=' + urllib.parse.quote(src, safe=''), headers=_auth(c))
    try:
        with urllib.request.urlopen(rq, timeout=timeout) as r:
            return Got(r.status, r.headers.get('Content-Type') or '', r.read())
    except urllib.error.HTTPError as e:
        host = e.headers.get('X-Blocked-Host')
        return Got(e.code, '', b'', '앱이 막은 호스트 %s(앱의 받기 허용 목록에 없음)' % host if host else e.headers.get('X-Error') or '')

def get(ctx, src, timeout, app=None, headers=None):
    if app:
        return _app_get(app, src, timeout)
    r = ctx.request.get(src, timeout=int(timeout * 1000), **{'headers': headers} if headers else {})
    return Got(r.status, str((getattr(r, 'headers', None) or {}).get('content-type') or ''), r.body() if r.ok else b'')
