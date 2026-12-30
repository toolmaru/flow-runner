"""Google Flow 화면 조작: 프로젝트 열기 · 설정 · 그림 붙이기 · 만들기 · 받기"""
import io
import json
import os
import re
import shutil
import tempfile
import time
try:
    from playwright.sync_api import Error as PWError
except ImportError:

    class PWError(Exception):
        pass
import page_paint
import studio_paths
import site_tab
import lane_wait
import site_wait
HOME = 'https://flow.google.com'
ACCOUNT = studio_paths.private('flow_account', '') or studio_paths.value('flow_account', '')
MODEL = 'Veo 3.1 - Lite'
COST = 10
STALL = 300.0
APPEAR = 60.0
LOW_REST = 3 * 3600
STATE = os.path.join(studio_paths.jobs_dir(), '_flow_state.json')
PROMPT_BOX = '무엇을 만들고 싶으신가요?'
TOUR_SKIP = re.compile('^\\s*(Skip|건너뛰기)\\s*$')
CREDIT_RE = re.compile('크레딧\\s*([\\d,]+)\\s*개')
COST_RE = re.compile('([\\d,]+)\\s*크레딧')
PCT_RE = re.compile('(\\d{1,3})\\s*%')
_TILES_JS = "() => [...document.querySelectorAll('flow-grid-tile-container')].map(t => {\n  const m = t.querySelector('video, img');\n  return {name: t.getAttribute('aria-label') || '', text: (t.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 80),\n          src: m ? (m.currentSrc || m.src || m.getAttribute('poster') || '') : '', alt: m ? (m.getAttribute('alt') || '') : ''};\n})"
FRAME_MIN = 0.85
SCAN = 40
IMG_OPEN_WAIT = 12
FIRST_LOOK = 50
LOOK_EVERY = 20
LOOK_MAX = 20
VIDEO_ALT = '생성된 동영상 썸네일'
_UP_RE = re.compile('^\\d{10}_')
IMG_MODELS = {'pro': 'Nano Banana 3', 'flash': 'Nano Banana 2.1', 'lite': 'Nano Banana 2 Lite', None: 'Nano Banana 2.1'}
IMG_STEPS = ('pro', 'flash', 'lite')

def img_model(model):
    return IMG_MODELS.get(str(model or '').lower() or None) or IMG_MODELS[None]
IMG_THINK = {'normal': '보통', 'high': '높음'}
IMG_2K = ('^2K',)
IMG_2K_MIN = 2000
IMG_DL_WAIT = 120
_SIZE_TAIL = re.compile('=[sw]\\d+[^?/]*')
_FETCH_B64_JS = "async (u) => {\n  const r = await fetch(u);\n  if (!r.ok) return '';\n  const b = new Uint8Array(await r.arrayBuffer());\n  let s = '';\n  for (let i = 0; i < b.length; i += 0x8000) s += String.fromCharCode.apply(null, b.subarray(i, i + 0x8000));\n  return btoa(s);\n}"
IMG_GET_TRIES = 6
ORIG_REQ_WAIT = 30
IMG_GET_EVERY = 15

def _fail_txt(text, model):
    if '실패' not in text or 'warning' not in text:
        return
    msg = text.split('실패', 1)[1].strip()[:120]
    if '한도' in msg:
        raise RuntimeError('FLOW_IMAGE_LIMIT — Flow 가 %s 사용량 한도에 닿았다고 알렸습니다(%s) — 같은 모델로 다시 그리지 않습니다 · 다른 모델로 거세요' % (model, msg))
    raise RuntimeError('FLOW_IMAGE_FAILED — Flow 가 실패를 알렸습니다(%s · %s)' % (model, msg))
_EDIT_SRC_JS = "(n) => {\n  const k = s => (s || '').replace(/[…\\s]+$/, '');\n  const im = [...document.querySelectorAll('img')].filter(i => (i.currentSrc || i.src || '').includes('flow.google.com/asb/'));\n  const hit = im.find(i => n && (k(i.alt).startsWith(k(n)) || k(n).startsWith(k(i.alt))) && k(i.alt));\n  return hit ? (hit.currentSrc || hit.src) : '';\n}"
REF_SEARCH = '애셋 검색'
REF_FIND_WAIT = 8
REF_CACHE = os.environ.get('FLOW_RUNNER_FLOW_REFS') or os.path.join(os.environ.get('LOCALAPPDATA') or tempfile.gettempdir(), 'flow-runner', 'flow_refs.json')

def _ref_key(path):
    import hashlib
    h = hashlib.sha1()
    with io.open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()

def _ref_cache():
    try:
        return json.load(io.open(REF_CACHE, encoding='utf-8'))
    except (OSError, ValueError):
        return {}

def _ref_remember(key, name):
    d = _ref_cache()
    d[key] = name
    try:
        os.makedirs(os.path.dirname(REF_CACHE), exist_ok=True)
        io.open(REF_CACHE + '.part', 'w', encoding='utf-8').write(json.dumps(d, ensure_ascii=False))
        os.replace(REF_CACHE + '.part', REF_CACHE)
    except OSError:
        pass
UPLOAD_WAIT = 180
IMG_STALL = 120.0

class FlowLimit(RuntimeError):

    def __init__(self, msg, until=None, side='flow'):
        RuntimeError.__init__(self, msg)
        self.until, self.side = (until, side)

def _load_state():
    try:
        return json.load(io.open(STATE, encoding='utf-8'))
    except (OSError, ValueError):
        return {}

def _save_state(d):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    io.open(STATE, 'w', encoding='utf-8').write(json.dumps(d, ensure_ascii=False, indent=1))

class Flow(object):

    def __init__(self, g, account=ACCOUNT):
        self.g = g
        self.account = account

    @property
    def page(self):
        return self.g.page

    def log(self, m):
        self.g.log(m)

    def _cancel_point(self):
        f = getattr(self.g, '_maybe_cancel', None)
        if f:
            f()

    def _shot(self, tag):
        path = os.path.join(tempfile.gettempdir(), 'flow_%s_%s.png' % (tag, time.strftime('%Y%m%d-%H%M%S')))
        try:
            self.page.screenshot(path=path)
            return path
        except Exception:
            return '?'

    def _btn(self, name, exact=True):
        return self.page.get_by_role('button', name=name, exact=exact)

    def _visible(self, loc, wait=0.0):
        w = site_wait.Wait(self.page, stall=wait) if wait else None
        while True:
            try:
                if loc.count() and loc.first.is_visible():
                    return True
            except Exception:
                pass
            if w is None or not w.more():
                return False
            w.pause(0.3)

    def _click_if(self, loc, wait=0.0):
        if self._visible(loc, wait):
            site_wait.click(self.page, loc.first)
            return True
        return False

    def _goto(self, url):
        site_wait.goto(self.page, url + ('&' if '?' in url else '?') + 'hl=ko', 'domcontentloaded')

    def _href(self):
        try:
            return self.page.evaluate('() => location.href') or ''
        except Exception:
            return self.page.url or ''

    def _wait_href(self, part, cap, tag, what):
        w = site_wait.Wait(self.page, stall=cap)
        while part not in self._href():
            if not w.more():
                raise RuntimeError('%s — %s(%s) · 화면 %s' % (tag, what, w.why, self._shot(tag.lower())))
            w.pause()
        return self._href().split('?')[0]

    def _check_account(self):
        css = 'a[role=button][aria-label*="%s"]' % ('(%s)' % self.account if self.account else '@')
        if not self._visible(self.page.locator(css), wait=15):
            if re.match('https?://[^/]+/about([/?#]|$)', self._href()) or self._visible(self.page.get_by_text(re.compile('^(로그인|Sign in)$')), wait=0):
                raise FlowLimit('FLOW_LOGGED_OUT — Flow 에 %s 로그인이 풀렸습니다 · 화면 %s' % (self.account or '구글 계정', self._shot('login')))
            raise RuntimeError('FLOW_ACCOUNT_MISMATCH — Flow 화면의 계정이 %s 가 아닙니다 · 화면 %s' % (self.account or '로그인된 계정', self._shot('account')))
        lang = str(self.page.evaluate('() => document.documentElement.lang') or 'ko')
        if not lang.startswith('ko'):
            raise FlowLimit('FLOW_LANG — Flow 화면이 한국어로 열리지 않았습니다(%s) — 구글 계정의 언어를 한국어로 바꾸면 이어집니다' % lang)

    def _tour(self):
        return self.page.get_by_role('dialog').get_by_role('button', name=TOUR_SKIP)

    def _new_project(self, cap=60):
        new, tab = (self.page.get_by_text('새 프로젝트', exact=True), self.page.get_by_role('tab', name='프로젝트'))
        w = site_wait.Wait(self.page, stall=cap)
        while True:
            for loc in (self._tour(), self._btn('나중에'), self._btn('시작하기'), new, tab):
                if not self._visible(loc) or (loc is tab and tab.first.get_attribute('aria-selected') == 'true'):
                    continue
                try:
                    loc.first.click(timeout=3000)
                except PWError:
                    break
                if loc is new:
                    return
            if not w.more():
                raise RuntimeError('FLOW_NEW_PROJECT_NOT_FOUND — Flow 첫 화면에서 «새 프로젝트»를 못 눌렀습니다(%s) · 화면 %s' % (w.why, self._shot('home')))
            w.pause()

    def _dismiss(self):
        self._click_if(self._tour())
        self._click_if(self._btn('나중에'), wait=1.5)
        self._click_if(self._btn('시작하기'), wait=0.5)

    @page_paint.painted
    def open_project(self):
        st = _load_state()
        url = st.get('project') if st.get('account') == self.account else None
        if url:
            self._goto(url)
            time.sleep(1.5)
            if '/project/' in self._href():
                self._check_account()
                self._dismiss()
                return self._href().split('?')[0]
            self.log('  Flow 작업 프로젝트가 열리지 않아 새로 만듭니다(%s → %s)' % (url, self._href()))
        self._goto(HOME + ('/?authuser=' + self.account.replace('@', '%40') if self.account else ''))
        self._check_account()
        self._new_project()
        url = self._wait_href('/project/', 60, 'FLOW_PROJECT_NOT_OPENED', '«새 프로젝트» 뒤 프로젝트 화면이 안 열렸습니다')
        _save_state({'account': self.account, 'project': url})
        self.log('  Flow 작업 프로젝트를 새로 만들었습니다: %s' % url)
        time.sleep(2)
        self._dismiss()
        return url

    def credits(self):
        site_wait.click(self.page, self._btn('계정 세부정보').first)
        box = self.page.locator('[aria-label="크레딧 표시"]')
        try:
            box.first.wait_for(state='visible', timeout=15000)
            txt = re.sub('\\s+', ' ', box.first.inner_text())
        finally:
            self._click_if(self._btn('계정 패널 닫기'), wait=2)
        m = CREDIT_RE.search(txt)
        if not m:
            raise RuntimeError('FLOW_CREDITS_UNREADABLE — 크레딧 글을 못 읽었습니다: %r' % txt[:80])
        reset = re.sub('.*?개\\s*', '', txt).replace('movie_filter_auto', '').strip()
        return (int(m.group(1).replace(',', '')), reset)

    def _prompt_bar(self):
        side = self.page.get_by_role('button', name='닫기', exact=True).filter(has_text='right_panel_close')
        self._click_if(side, wait=1.0)
        agent = self._btn('Flow 에이전트')
        agent.first.wait_for(state='visible', timeout=20000)
        if 'spark_off' not in (agent.first.inner_text() or ''):
            site_wait.click(self.page, agent.first)
            time.sleep(0.8)
            if 'spark_off' not in (agent.first.inner_text() or ''):
                raise RuntimeError('FLOW_AGENT_ON — «Flow 에이전트»가 꺼지지 않습니다 · 화면 %s' % self._shot('agent'))

    def _radio(self, name):
        r = self.page.get_by_role('radio', name=name)
        if r.first.get_attribute('aria-checked') != 'true':
            site_wait.click(self.page, r.first)
            time.sleep(0.3)
        if r.first.get_attribute('aria-checked') != 'true':
            raise RuntimeError('FLOW_SETTING — «%s»가 골라지지 않습니다 · 화면 %s' % (name, self._shot('setting')))

    @page_paint.painted
    def _settings(self, aspect):
        site_wait.click(self.page, self._btn('설정 트리거').first)
        self._radio('동영상')
        self._radio('프레임')
        self._radio(aspect)
        model = self._btn('모델 제품군 선택')
        if MODEL not in (model.first.inner_text() or ''):
            site_wait.click(self.page, model.first)
            site_wait.click(self.page, self.page.get_by_role('menuitem', name=MODEL).first)
            time.sleep(0.5)
            if MODEL not in (model.first.inner_text() or ''):
                raise RuntimeError('FLOW_MODEL — 모델이 %s 로 안 바뀝니다 · 화면 %s' % (MODEL, self._shot('model')))
        self._radio('x1')
        cost_a = self.page.locator('a').filter(has_text=COST_RE)
        cost = int(COST_RE.search(cost_a.first.inner_text()).group(1).replace(',', '')) if self._visible(cost_a, 5) else None
        self.page.keyboard.press('Escape')
        time.sleep(0.5)
        if cost != COST:
            raise RuntimeError('FLOW_COST — 설정 창의 크레딧이 %s 입니다(바란 값 %d) — 보내지 않습니다 · 화면 %s' % (cost, COST, self._shot('cost')))
        return cost

    @page_paint.painted
    def _frame(self, slot, image, stays=False):
        src = os.path.abspath(image)
        if not os.path.isfile(src):
            raise RuntimeError('FLOW_IMAGE_MISSING — 그림 파일이 없습니다: %s' % src)
        key = _ref_key(src) if stays else None
        if key:
            old = _ref_cache().get(key)
            if old and self._pick_existing(slot, old):
                self.log('  Flow 참조 — 전에 올린 %s 를 골라 붙임(다시 올리지 않음)' % old)
                return
        app = getattr(self.g, 'app', None)
        tmp = app['upload'] if app else os.path.join(tempfile.gettempdir(), 'flow_up')
        os.makedirs(tmp, exist_ok=True)
        name = '%s_%s' % (time.strftime('%m%d%H%M%S'), os.path.basename(src))
        self._uploaded = getattr(self, '_uploaded', set()) | {name}
        up = os.path.join(tmp, name)
        shutil.copyfile(src, up)
        try:
            site_wait.click(self.page, self._btn(slot).first)
            sb = self.page.get_by_role('textbox', name=REF_SEARCH)
            if self._visible(sb, 0) and (sb.first.input_value(timeout=2000) or ''):
                sb.first.fill('', timeout=3000)
            up_btn = self.page.get_by_role('button', name=re.compile('미디어 업로드')).first
            site_wait.ready(self.page, up_btn)
            with self.page.expect_file_chooser(timeout=site_wait.CLICK_MS) as fc:
                site_wait.press(up_btn)
            fc.value.set_files(up)
            self._click_if(self._btn('동의'), wait=8)
            site_wait.click(self.page, self.page.get_by_role('option', name=name).first)
            still = (lambda: self._visible(self.page.get_by_role('option', name=name), 0)) if stays else lambda: self._visible(self._btn(slot), 0)
            if not self._attach_wait(still, name, UPLOAD_WAIT + 30):
                raise RuntimeError('FLOW_FRAME_NOT_SET — «%s» 칸에 그림이 안 들어갔습니다 · 화면 %s' % (slot, self._shot('frame')))
            if key:
                _ref_remember(key, name)
        finally:
            try:
                os.remove(up)
            except OSError:
                pass

    def _attach_wait(self, still_open, name, cap):
        add = self._btn('프롬프트에 추가')
        t0, locked = (lane_wait.clock(), None)
        while still_open():
            if lane_wait.clock() - t0 > cap:
                return False
            if self._visible(add, 0):
                try:
                    on = add.first.is_enabled(timeout=1000)
                except PWError:
                    continue
                if on:
                    locked = None
                    try:
                        add.first.click(timeout=2000)
                    except Exception:
                        pass
                else:
                    locked = locked or lane_wait.clock()
                    if lane_wait.clock() - locked > UPLOAD_WAIT:
                        raise RuntimeError('FLOW_UPLOAD_STUCK — %d초 동안 «프롬프트에 추가»가 잠겨 있습니다(%s) · 화면 %s' % (UPLOAD_WAIT, name, self._shot('upload')))
            lane_wait.pause(0.5)
        return True

    def _pick_existing(self, slot, name):
        try:
            site_wait.click(self.page, self._btn(slot).first)
            box = self.page.get_by_role('textbox', name=REF_SEARCH)
            box.first.fill(name, timeout=10000)
            opt = self.page.get_by_role('option', name=name)
            if not self._visible(opt, REF_FIND_WAIT):
                raise LookupError('검색에 안 나옴')
            site_wait.click(self.page, opt.first)
            if not self._attach_wait(lambda: self._visible(opt, 0), name, 15):
                raise LookupError('골라도 창이 그대로')
            return True
        except Exception as e:
            why = ' '.join(str(e).split())[:260]
            self.log('  Flow 참조 — 전에 올린 %s 를 못 골라 새로 올립니다(%s: %s) · 화면 %s' % (name, type(e).__name__, why, self._shot('refpick')))
            try:
                self.page.get_by_role('textbox', name=REF_SEARCH).first.fill('', timeout=3000)
            except Exception:
                pass
            self.page.keyboard.press('Escape')
            time.sleep(0.5)
            return False

    def _tiles(self):
        try:
            return self.page.evaluate(_TILES_JS) or []
        except Exception:
            return []

    @staticmethod
    def _sig(t):
        return (t.get('name') or '', t.get('src') or '')

    def _new_tile(self, before):
        old = {self._sig(t) for t in before}
        up = getattr(self, '_uploaded', set())
        now = self._tiles()
        vid = lambda ts: [t for t in ts if (t.get('name') or '') not in up and (not _UP_RE.match(t.get('name') or ''))]
        if len(vid(now)) > len(vid(before)):
            return True
        return any((self._sig(t) not in old for t in vid(now[:4])))

    def _wait_done(self, before):
        t0 = lane_wait.clock()
        while not self._new_tile(before):
            if lane_wait.clock() - t0 > APPEAR:
                raise RuntimeError('FLOW_NOT_SENT — «생성 시작» 뒤 %d초 안에 새 칸이 안 생겼습니다 · 화면 %s' % (APPEAR, self._shot('send')))
            lane_wait.pause(1)
        last, last_t, seen_pct, t_new = (None, lane_wait.clock(), False, lane_wait.clock())
        while True:
            self._cancel_point()
            t = (self._tiles() or [{}])[0]
            txt = t.get('text') or ''
            if 'play_circle' in txt and (not PCT_RE.search(txt)) and (seen_pct or lane_wait.clock() - t_new > 45):
                return t
            seen_pct = seen_pct or bool(PCT_RE.search(txt))
            sig = txt
            if sig != last:
                last, last_t = (sig, lane_wait.clock())
                m = PCT_RE.search(txt)
                if m:
                    self.log('    Flow 만드는 중 %s%%' % m.group(1))
            elif lane_wait.clock() - last_t > STALL:
                raise RuntimeError('FLOW_STALLED — %d초 동안 진행이 그대로입니다(칸 글 %r) · 화면 %s' % (STALL, txt[:60], self._shot('stall')))
            lane_wait.pause(3)

    @page_paint.painted
    def _ours(self, prompt, cap=20):
        p = re.sub('\\s+', ' ', prompt or '').strip()
        parts = [p[:50], p[-60:]]
        t0 = lane_wait.clock()
        while True:
            body = re.sub('\\s+', ' ', self.page.evaluate("() => document.body ? document.body.innerText : ''") or '')
            if all((x in body for x in parts)):
                return True
            if lane_wait.clock() - t0 >= cap:
                return False
            lane_wait.pause(0.5)

    @page_paint.painted
    def _open_tile(self, i, cap=30):
        site_wait.click(self.page, self.page.locator('flow-grid-tile-container').nth(i))
        return self._wait_href('/edit/', cap, 'FLOW_EDIT_NOT_OPENED', '영상 칸을 눌러도 편집 화면이 안 열렸습니다')

    def _download(self, prompt, out):
        edit = self._open_tile(0)
        self.g.last_post = edit
        if not self._ours(prompt):
            raise RuntimeError('FLOW_NOT_OURS — 맨 앞 영상의 기록에 보낸 프롬프트가 없습니다(%s) · 화면 %s' % (edit, self._shot('ours')))
        return self._save(edit, out)

    @page_paint.painted
    def _save(self, edit, out, size=('^720p',), wait=300, tries=1):
        dl_btn = self._btn('미디어 다운로드').first
        t0 = lane_wait.clock()
        while not dl_btn.is_enabled():
            if lane_wait.clock() - t0 > STALL:
                raise RuntimeError('FLOW_DOWNLOAD_LOCKED — %d초 동안 다운로드 단추가 잠겨 있습니다(%s) · 화면 %s' % (STALL, edit, self._shot('locked')))
            lane_wait.pause(3)
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        part, dl, miss = (out + '.part', None, [])
        for x in size:
            for k in range(tries):
                if k:
                    self._goto(edit)
                    dl_btn = self._btn('미디어 다운로드').first
                    t1 = lane_wait.clock()
                    while not (self._visible(dl_btn, 0) and dl_btn.is_enabled()) and lane_wait.clock() - t1 < 30:
                        lane_wait.pause(1, self.page)
                site_wait.click(self.page, dl_btn)
                item = self.page.get_by_role('menuitem', name=re.compile(x)).first
                if not self._visible(item, 10) or not item.is_enabled():
                    self.page.keyboard.press('Escape')
                    miss.append('%s 잠김' % x)
                    break
                try:
                    dl = lane_wait.download(self.page, lambda: site_wait.press(item), wait)
                    break
                except Exception as e:
                    if 'Timeout' not in type(e).__name__ and 'Timeout' not in str(e):
                        raise
                    dl = None
                    miss.append('%s %d초 안 받아짐(화면 %s)' % (x, wait, self._shot('dl')))
                    self.log('  ⚠ Flow 받기 — %s 가 %d초 안에 안 받아졌습니다(%d/%d)' % (x, wait, k + 1, tries))
                    self.page.keyboard.press('Escape')
            if dl is not None:
                break
        if dl is None:
            raise RuntimeError('FLOW_DOWNLOAD_TIMEOUT — 받지 못했습니다(%s · %s)' % (edit, ' · '.join(miss)))
        if miss:
            self.log('  Flow 받기 — %s 로 받았습니다(앞서 %s)' % (dl.suggested_filename or '?', ' · '.join(miss)))
        dl.save_as(part)
        if os.path.getsize(part) < 50 * 1024:
            raise RuntimeError('FLOW_DOWNLOAD_SMALL — 받은 파일이 %d 바이트입니다(%s)' % (os.path.getsize(part), edit))
        os.replace(part, out)
        return edit

    def fetch(self, post, out, prompt=None, scan=SCAN, image=None, before=None):
        proj0 = post.split('/edit/')[0]
        self._goto(proj0)
        time.sleep(1.5)
        self._check_account()
        self._dismiss()
        if '/edit/' in post:
            self._goto(post)
            time.sleep(1.5)
        if '/edit/' in self._href():
            if prompt and (not self._ours(prompt)):
                raise RuntimeError('FLOW_FETCH_NOT_OURS — 이 편집 화면의 기록에 그 프롬프트가 없습니다(%s)' % post)
            return self._save(self._href().split('?')[0], out)
        proj = self._href().split('?')[0]
        if not prompt and (not image):
            raise RuntimeError('FLOW_FETCH_NO_PROMPT — 프로젝트에서 찾으려면 보낸 첫 그림이나 프롬프트가 있어야 합니다(%s · 편집 주소를 주면 그 영상을 받습니다)' % proj)
        tiles = self._tiles()
        seen = []
        lim = min(scan, len(tiles))
        if before:
            k = next((i for i, t in enumerate(tiles) if (t.get('name') or '') == before), None)
            if k is None:
                raise RuntimeError('FLOW_FETCH_NOT_FOUND — 보낼 때 올린 첫 그림 칸 %s 이 화면에 없어 찾지 않습니다(옛 영상을 받지 않게 · %s)' % (before, proj))
            lim = min(lim, k)
        for i in range(lim):
            if 'play_circle' not in (tiles[i].get('text') or ''):
                continue
            if self._href().split('?')[0] != proj:
                self._goto(proj)
                time.sleep(1.5)
            edit = self._open_tile(i)
            if self._ours(prompt, cap=6):
                return self._save(edit, out)
        raise RuntimeError('FLOW_FETCH_NOT_FOUND — 프로젝트 맨 앞 %d칸에 이 세그 영상이 없습니다(%s · 견준 영상 %d편 첫 화면 닮음 %s)' % (scan, proj, len(seen), seen[:12]))

    def send_video(self, image, prompt, aspect='9:16', last_image=None):
        if aspect not in ('9:16', '16:9'):
            aspect = '9:16'
        if not image:
            raise RuntimeError('FLOW_SEND_NO_IMAGE — 보내고 나중에 받기는 첫 그림이 있어야 칸을 찾습니다(글만 보낸 영상은 gen_video)')
        proj = self.open_project()
        have, reset = self.credits()
        if have < COST:
            raise FlowLimit('FLOW_LOW_CREDITS — Flow 크레딧 %d개(한 편 %d) · %s' % (have, COST, reset), until=time.time() + LOW_REST, side='flow_video')
        self._prompt_bar()
        self._settings(aspect)
        self._cancel_point()
        n0 = set(getattr(self, '_uploaded', set()))
        self._frame('시작', image)
        start = next(iter(getattr(self, '_uploaded', set()) - n0))
        self.g._flow_start = start
        if last_image:
            self._cancel_point()
            self._frame('종료', last_image)
        box = self.page.get_by_role('textbox', name=PROMPT_BOX)
        site_wait.click(self.page, box.first)
        box.first.fill(prompt or '', timeout=15000)
        before = self._tiles()
        self._cancel_point()
        site_wait.press(self._btn('생성 시작').first)
        self.g.last_post = proj
        t0 = lane_wait.clock()
        while not self._new_tile(before):
            if lane_wait.clock() - t0 > APPEAR:
                raise RuntimeError('FLOW_NOT_SENT — «생성 시작» 뒤 %d초 안에 새 칸이 안 생겼습니다 · 화면 %s' % (APPEAR, self._shot('send')))
            lane_wait.pause(1)
        self.log('  Flow 보냄(받기는 나중에) — %s · %s · 크레딧 %d개(보내기 전) · 첫 그림 칸 %s' % (MODEL, aspect, have, start))
        return {'post': proj, 'start': start, 'credits_before': have, 'reset': reset}

    def collect(self, post, start, out, prompt=None, reload=False):
        proj = post.split('/edit/')[0]
        if reload or self._href().split('?')[0] != proj:
            self._goto(proj)
            time.sleep(1.5)
            self._check_account()
            self._dismiss()
        self.g.last_post = proj
        tiles = self._tiles()
        k = next((i for i, t in enumerate(tiles) if (t.get('name') or '') == start), None)
        if k is None:
            raise RuntimeError('FLOW_TILE_NOT_FOUND — 첫 그림 칸 %s 이 화면에 없습니다(%s)' % (start, proj))
        v = next((i for i in range(k - 1, -1, -1) if not _UP_RE.match(tiles[i].get('name') or '')), None)
        if v is None:
            if reload:
                raise RuntimeError('FLOW_NOT_MADE — 첫 그림 칸 %s 앞에 영상 칸이 없습니다(만들어지지 않았거나 실패해 지워짐 · %s)' % (start, proj))
            return None
        t = tiles[v]
        if PCT_RE.search(t.get('text') or '') or (t.get('alt') or '') != VIDEO_ALT:
            return None
        edit = self._open_tile(v)
        self.g.last_post = edit
        if prompt and (not self._ours(prompt)):
            raise RuntimeError('FLOW_NOT_OURS — 첫 그림 칸 %s 앞 영상의 기록에 보낸 프롬프트가 없습니다(%s) · 화면 %s' % (start, edit, self._shot('ours')))
        return self._save(edit, out)

    @page_paint.painted
    def _image_settings(self, aspect, model, think):
        site_wait.click(self.page, self._btn('설정 트리거').first)
        self._radio('이미지')
        for btn, item, want in (('가로세로 비율', 'menuitemradio', aspect), ('모델 제품군 선택', 'menuitem', model)):
            b = self._btn(btn, exact=False)
            if not (b.first.inner_text() or '').strip().replace('🍌', '').strip().startswith(want):
                site_wait.click(self.page, b.first)
                pick = self.page.get_by_role(item, name=re.compile('^\\W*' + re.escape(want) + '(\\s|$)')).first
                if not self._visible(pick, 5):
                    have = [x.strip() for x in self.page.get_by_role(item).all_inner_texts() if x.strip()]
                    raise RuntimeError('FLOW_SETTING — «%s» 메뉴에 %s 이 없습니다(메뉴에 있는 것: %s) · 화면 %s' % (btn, want, ' · '.join(have) or '없음', self._shot('setting')))
                site_wait.click(self.page, pick)
                time.sleep(0.5)
                if want not in (b.first.inner_text() or ''):
                    raise RuntimeError('FLOW_SETTING — «%s»가 %s 로 안 바뀝니다 · 화면 %s' % (btn, want, self._shot('setting')))
        if self._visible(self.page.get_by_role('radio', name='보통'), 0):
            self._radio(think)
        self._radio('x1')
        cost_a = self.page.locator('a').filter(has_text=COST_RE)
        cost = int(COST_RE.search(cost_a.first.inner_text()).group(1).replace(',', '')) if self._visible(cost_a, 5) else None
        self.page.keyboard.press('Escape')
        time.sleep(0.5)
        if cost != 0:
            raise RuntimeError('FLOW_COST — 그림인데 설정 창의 크레딧이 %s 입니다(바란 값 0) — 보내지 않습니다 · 화면 %s' % (cost, self._shot('cost')))

    def gen_image(self, prompt, out, aspect='9:16', refs=(), model=None, think=None):
        mname = img_model(model)
        self.open_project()
        self.g.last_post = None
        self._prompt_bar()
        self._image_settings(aspect, mname, IMG_THINK.get(think, '보통'))
        for r in refs or []:
            self._cancel_point()
            self._frame('프롬프트 상자에 소재 추가', r, stays=True)
        box = self.page.get_by_role('textbox', name=PROMPT_BOX)
        site_wait.click(self.page, box.first)
        box.first.fill(prompt or '', timeout=15000)
        before = self._tiles()
        old = {self._sig(t) for t in before}
        up = getattr(self, '_uploaded', set())
        self._cancel_point()
        site_wait.press(self._btn('생성 시작').first)
        self.log('  Flow 그림 보냄 — %s · %s · 참조 %d장' % (mname, aspect, len(refs or [])))
        mine = lambda ts: bool(ts) and (ts[0].get('name') or '') not in up and (not _UP_RE.match(ts[0].get('name') or '')) and (self._sig(ts[0]) not in old)
        t0 = lane_wait.clock()
        while not mine(self._tiles()):
            if lane_wait.clock() - t0 > APPEAR:
                raise RuntimeError('FLOW_NOT_SENT — «생성 시작» 뒤 %d초 안에 새 칸이 안 생겼습니다 · 화면 %s' % (APPEAR, self._shot('send')))
            lane_wait.pause(1)
        last, last_t, named = (None, lane_wait.clock(), False)
        while True:
            self._cancel_point()
            t = (self._tiles() or [{}])[0]
            _fail_txt(t.get('text') or '', mname)
            named = named or bool(prompt and (t.get('name') or '').startswith(prompt[:40]))
            if not PCT_RE.search(t.get('text') or '') and t.get('src') and (not (prompt and (t.get('name') or '').startswith(prompt[:40]))):
                break
            if (t.get('text'), t.get('src')) != last:
                last, last_t = ((t.get('text'), t.get('src')), lane_wait.clock())
            elif lane_wait.clock() - last_t > IMG_STALL:
                raise RuntimeError('FLOW_STALLED — 그림이 %d초 동안 그대로입니다(칸 글 %r) · 화면 %s' % (IMG_STALL, (t.get('text') or '')[:60], self._shot('stall')))
            lane_wait.pause(2)
        src = t.get('src') or ''
        opened = True
        try:
            edit = self._open_tile(0, IMG_OPEN_WAIT)
        except (RuntimeError, PWError) as e:
            if not named:
                raise RuntimeError('FLOW_IMAGE_SENT — 그림은 다 그려졌는데 칸이 안 열려 우리 그림인지 확인하지 못했습니다 — %s — 다시 그리지 않습니다(그림 주소 %s)' % (str(e)[:200], src[:160]))
            self.log('  ⚠ Flow 그림 칸이 안 열려 칸에서 읽은 주소로 받습니다 — %s' % str(e)[:200])
            edit, opened = (self._href().split('?')[0], False)
        if opened and (not named) and (not self._ours(prompt)):
            raise RuntimeError('FLOW_NOT_OURS — 맨 앞 그림의 기록에 보낸 프롬프트가 없습니다(%s) · 화면 %s' % (edit, self._shot('ours')))
        raw = out + '.flowdl'
        try:
            self._get_image(src, edit, raw, name=t.get('name'))
        except Exception as e:
            raise RuntimeError('FLOW_IMAGE_SENT — 그림은 다 그려져 Flow 에 있는데 받지 못했습니다 — %s: %s — 다시 그리지 않습니다(편집 화면 %s · 그림 주소 %s)' % (type(e).__name__, str(e)[:300], edit, src[:160]))
        from PIL import Image
        im = Image.open(raw)
        im.load()
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        ext = os.path.splitext(out)[1].lower()
        more, said = ({}, '')
        im = im.convert('RGB') if ext in ('.jpg', '.jpeg') else im
        im.save(out + '.part', format='JPEG' if ext in ('.jpg', '.jpeg') else 'WEBP' if ext == '.webp' else 'PNG', **{'quality': 95} if ext in ('.jpg', '.jpeg') else {})
        os.replace(out + '.part', out)
        os.remove(raw)
        self.log('  ✅ Flow 그림 받음 — %s (%d×%d · %d KB)%s · %s' % (os.path.basename(out), im.size[0], im.size[1], os.path.getsize(out) // 1024, said, edit))
        return {'out': out, 'edit': edit, 'model': mname, 'size': list(im.size), **more}

    def _fetch_orig(self, src):
        u = _SIZE_TAIL.sub('=s0', src, count=1) if _SIZE_TAIL.search(src) else src.replace('?', '=s0?', 1) if '?' in src else src + '=s0'
        if 'flow.google.com/' not in u:
            return (b'', 'Flow 그림 주소가 아닙니다(%r)' % src[:160])
        t0 = time.time()
        try:
            import base64
            b64 = self.page.evaluate(_FETCH_B64_JS, u)
            body, r_err = (base64.b64decode(b64) if b64 else b'', '')
        except Exception as e:
            body, r_err = (b'', '%s: %s' % (type(e).__name__, str(e)[:120]))
        if len(body) >= 50 * 1024:
            self.log('  Flow 그림 원본 — 화면 안 받기 %d KB · %.0f초' % (len(body) // 1024, time.time() - t0))
            return (body, '')
        t1 = time.time()
        try:
            r = site_tab.get(self.page.context, u, ORIG_REQ_WAIT, app=getattr(self.g, 'app', None))
            st, body = (r.why, r.body)
        except Exception as e:
            st, body = ('%s: %s' % (type(e).__name__, str(e)[:80]), b'')
        if len(body) >= 50 * 1024:
            self.log('  Flow 그림 원본 — 화면 안 받기 실패(%s) · 따로 받기 %d KB · %.0f초' % (r_err[:80] or '작음', len(body) // 1024, time.time() - t1))
            return (body, '')
        return (b'', '화면 안 받기 %s · 원본 주소 %s(%.0f초)(…%s)' % (r_err or '작음', st, time.time() - t1, u[-60:]))

    def _edit_src(self, name):
        try:
            return self.page.evaluate(_EDIT_SRC_JS, name or '') or None
        except Exception:
            return None

    @page_paint.painted
    def _get_image(self, src, edit, raw, name=None):
        cur = self._edit_src(name) or src
        why = []
        for k in range(IMG_GET_TRIES):
            body, w = self._fetch_orig(cur)
            if body:
                break
            why.append(w)
            self.log('  Flow 그림 원본을 못 받았습니다(%d/%d) — %s' % (k + 1, IMG_GET_TRIES, w[:160]))
            if k + 1 >= IMG_GET_TRIES:
                raise RuntimeError('FLOW_IMAGE_GET — %d번 받아 보고 못 받았습니다 · 마지막 까닭: %s' % (IMG_GET_TRIES, why[-1]))
            lane_wait.pause(IMG_GET_EVERY)
            try:
                self._goto(edit)
                time.sleep(2)
            except Exception:
                pass
            new = self._edit_src(name)
            if new and new != cur:
                self.log('  Flow 그림 주소가 바뀌었습니다 — 새 주소로 받습니다')
                cur = new
        os.makedirs(os.path.dirname(os.path.abspath(raw)), exist_ok=True)
        io.open(raw, 'wb').write(body)
        from PIL import Image
        with Image.open(raw) as im0:
            wh = im0.size
        if max(wh) >= IMG_2K_MIN:
            return raw
        try:
            self._save(edit, raw + '.2k', size=IMG_2K, wait=IMG_DL_WAIT, tries=2)
            os.replace(raw + '.2k', raw)
        except Exception as e:
            self.log('  ⚠ Flow 받기 — 2K 로 키워 받지 못해 원본(%d×%d)으로 둡니다: %s: %s' % (wh[0], wh[1], type(e).__name__, str(e)[:160]))
            for p in (raw + '.2k', raw + '.2k.part'):
                if os.path.isfile(p):
                    os.remove(p)
        return raw

    def gen_video(self, image, prompt, out, aspect='9:16', last_image=None):
        if aspect not in ('9:16', '16:9'):
            aspect = '9:16'
        self.open_project()
        have, reset = self.credits()
        if have < COST:
            raise FlowLimit('FLOW_LOW_CREDITS — Flow 크레딧 %d개(한 편 %d) · %s' % (have, COST, reset), until=time.time() + LOW_REST, side='flow_video')
        self._prompt_bar()
        self._settings(aspect)
        if image:
            self._cancel_point()
            self._frame('시작', image)
        if last_image:
            self._cancel_point()
            self._frame('종료', last_image)
        box = self.page.get_by_role('textbox', name=PROMPT_BOX)
        site_wait.click(self.page, box.first)
        box.first.fill(prompt or '', timeout=15000)
        before = self._tiles()
        self._cancel_point()
        site_wait.press(self._btn('생성 시작').first)
        self.g.last_post = self._href().split('?')[0]
        self.log('  Flow 보냄 — %s · %s · 크레딧 %d개(보내기 전)' % (MODEL, aspect, have))
        self._wait_done(before)
        edit = self._download(prompt or '', out)
        self.log('  ✅ Flow 받음 — %s (%d KB) · %s' % (os.path.basename(out), os.path.getsize(out) // 1024, edit))
        return {'out': out, 'edit': edit, 'credits_before': have, 'reset': reset}
