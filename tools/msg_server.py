#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""shenqiqi.com 留言板服务（仅本机监听 8890，nginx /api/msg/ 反代）
参考 crowya（WordPress Argon）留言板能力：
  发留言（昵称 / 邮箱或QQ号 / 网站 / 内容 / 验证码 / 颜文字）· 嵌套回复 · 点赞去重 ·
  UA 徽章（系统+浏览器）· 相对时间（前端算）· 楼层号 · 频率限制 · 管理员删除
存储：/home/ubuntu/tools/msgs.json（原子写），验证码 HMAC 签名密钥存 captcha.key
"""
import json, hashlib, hmac, os, re, time, threading, struct, base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOOLS = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(TOOLS, 'msgs.json')
KEYF = os.path.join(TOOLS, 'captcha.key')
LOCK = threading.Lock()
MAX_LIST = 2000          # 留言总量上限
CAPTCHA_TTL = 600        # 验证码 10 分钟有效
POST_INTERVAL = 20       # 同一访客两次发言最小间隔（秒）
DAILY_LIMIT = 30         # 同一访客每日发言上限
LIKED_CAP = 8000         # 点赞去重表上限

OWNER_NAME = '深七七'


def get_secret():
    try:
        with open(KEYF, 'rb') as f:
            k = f.read().strip()
            if len(k) >= 32:
                return k
    except Exception:
        pass
    k = base64.b64encode(os.urandom(32))
    with open(KEYF, 'wb') as f:
        f.write(k)
    try:
        os.chmod(KEYF, 0o600)
    except Exception:
        pass
    return k.strip()


SECRET = get_secret()


def load():
    try:
        with open(DATA) as f:
            d = json.load(f)
            d.setdefault('seq', 0); d.setdefault('list', []); d.setdefault('events', {}); d.setdefault('geo', {})
            return d
    except Exception:
        return {'seq': 0, 'list': [], 'events': {}, 'geo': {}}


def save(d):
    tmp = DATA + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, DATA)


def iphash(ip, ua):
    return hashlib.sha256((ip + '|' + ua + '|' + SECRET.decode()[:8]).encode('utf-8', 'replace')).hexdigest()[:16]


def parse_ua(ua):
    u = ua or ''
    os_ = 'Windows' if 'Windows' in u else \
          'Android' if 'Android' in u else \
          'iPhone' if 'iPhone' in u else 'iPad' if 'iPad' in u else \
          'macOS' if ('Mac OS X' in u or 'Macintosh' in u) else \
          'Linux' if 'Linux' in u else '其他设备'
    br = ''
    for pat, name in [(r'Edg(?:e|A|iOS)?/[\d.]+', 'Edge'), (r'QQBrowser/[\d.]+', 'QQ浏览器'),
                      (r'MicroMessenger/[\d.]+', '微信'), (r'Firefox/[\d.]+', 'Firefox'),
                      (r'Chrome/[\d.]+', 'Chrome'), (r'Version/[\d.]+.*Safari', 'Safari'),
                      (r'Safari/[\d.]+', 'Safari')]:
        if re.search(pat, u):
            br = name
            break
    if not br:
        br = '浏览器'
    return {'os': os_, 'br': br}


GEO_MAX = 4000  # 归属地缓存上限


def geo_lookup(ip, cache):
    """best-effort IP 归属地（ip-api.com 免费接口，中文，2.5s 超时；失败返回空串）。"""
    if not ip or ':' in ip or ip.startswith(('127.', '10.', '192.168.', '172.')):
        return ''
    if ip in cache:
        return cache[ip]
    loc = ''
    try:
        import urllib.request
        u = 'http://ip-api.com/json/%s?fields=regionName,city,isp&lang=zh-CN' % ip
        with urllib.request.urlopen(u, timeout=2.5) as r:
            dd = json.load(r)
        parts = [str(dd.get(k) or '') for k in ('regionName', 'city', 'isp')]
        loc = ' '.join([x for x in parts if x]).strip()
    except Exception:
        loc = ''
    if len(cache) < GEO_MAX:
        cache[ip] = loc
    return loc


def clean_str(s, maxlen):
    s = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', str(s or '')).strip()
    return s[:maxlen]


def captcha_pair():
    a = int(time.time())
    x, y = __import__('random').randint(1, 9), __import__('random').randint(1, 9)
    ans = x + y
    payload = '%d|%d' % (a + CAPTCHA_TTL, ans)
    sig = hmac.new(SECRET, payload.encode(), hashlib.sha256).hexdigest()[:16]
    tok = base64.urlsafe_b64encode(('%s|%s' % (payload, sig)).encode()).decode()
    return {'q': '%d + %d = ?' % (x, y), 'token': tok, 'exp': a + CAPTCHA_TTL}


def captcha_check(token, answer):
    try:
        raw = base64.urlsafe_b64decode(token.encode()).decode()
        exp, ans, sig = raw.split('|')
        if hmac.new(SECRET, ('%s|%s' % (exp, ans)).encode(), hashlib.sha256).hexdigest()[:16] != sig:
            return False
        if int(exp) < int(time.time()):
            return False
        return str(int(answer)) == ans
    except Exception:
        return False


def find_node(lst, nid):
    for n in lst:
        if n['id'] == nid:
            return n
        r = find_node(n.get('replies', []), nid)
        if r is not None:
            return r
    return None


def strip_private(n):
    """对外只输出安全字段（不回传 IP/指纹）。"""
    out = {k: n[k] for k in ('id', 'name', 'qq', 'site', 'content', 'time', 'floor', 'likes', 'ua', 'rname', 'loc') if k in n}
    out['owner'] = (n.get('name') == OWNER_NAME)
    out['replies'] = [strip_private(r) for r in n.get('replies', [])]
    return out


class H(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        p = self.path.split('?')[0]
        ip = self.headers.get('X-Real-IP', '') or self.client_address[0]
        ua = self.headers.get('User-Agent', '')
        if p == '/api/msg/captcha':
            self._send(200, captcha_pair())
            return
        if p == '/api/msg/list':
            with LOCK:
                d = load()
                # 点赞去重表瘦身
                if len(d.get('events', {})) > LIKED_CAP:
                    items = sorted(d['events'].items(), key=lambda kv: kv[1][0])
                    d['events'] = dict(items[len(items) // 2:])
                    save(d)
            nodes = [strip_private(n) for n in reversed(d['list'])]  # 新留言在前
            total = sum(1 + len(n.get('replies', [])) for n in d['list'])
            self._send(200, {'ok': 1, 'total': total, 'list': nodes})
            return
        self._send(404, {'ok': 0, 'err': 'not found'})

    def do_POST(self):
        p = self.path.split('?')[0]
        ip = self.headers.get('X-Real-IP', '') or self.client_address[0]
        ua = self.headers.get('User-Agent', '')
        who = iphash(ip, ua)
        try:
            ln = int(self.headers.get('Content-Length', 0) or 0)
            body = json.loads(self.rfile.read(min(ln, 20000)).decode('utf-8', 'replace')) if ln else {}
        except Exception:
            body = {}
        if p == '/api/msg/like':
            nid = body.get('id')
            with LOCK:
                d = load()
                n = find_node(d['list'], nid)
                if not n:
                    self._send(404, {'ok': 0, 'err': '留言不存在'})
                    return
                ev = d['events'].setdefault(who, {})
                liked = ev.setdefault('liked', [])
                if nid in liked:
                    liked.remove(nid)
                    n['likes'] = max(0, int(n.get('likes', 0)) - 1)
                    act = 'unliked'
                else:
                    liked.append(nid)
                    n['likes'] = int(n.get('likes', 0)) + 1
                    act = 'liked'
                save(d)
            self._send(200, {'ok': 1, 'act': act, 'likes': n['likes'], 'mine': act == 'liked'})
            return
        if p == '/api/msg/post':
            name = clean_str(body.get('name'), 24) or '匿名旅人'
            contact = clean_str(body.get('contact'), 60)
            site = clean_str(body.get('site'), 120)
            content = clean_str(body.get('content'), 1000)
            parent = body.get('parent')
            ans = str(body.get('answer', '')).strip()
            tok = str(body.get('token', ''))
            if not content:
                self._send(400, {'ok': 0, 'err': '留言内容不能为空'})
                return
            if not captcha_check(tok, ans):
                self._send(400, {'ok': 0, 'err': '验证码不对，再试一次'})
                return
            qq = contact if re.fullmatch(r'\d{5,12}', contact) else ''
            if site and not re.match(r'https?://', site):
                site = 'https://' + site
            if site and not re.match(r'https?://[\w.-]+(:\d+)?(/|$)', site):
                site = ''
            now = int(time.time())
            d0 = load()
            geo_cache = d0.get('geo', {})
            loc = geo_lookup(ip, geo_cache)  # 网络调用放在锁外
            del d0
            with LOCK:
                d = load()
                if ip in geo_cache:
                    d.setdefault('geo', {})[ip] = geo_cache[ip]
                ev = d['events'].setdefault(who, {})
                if now - int(ev.get('last', 0)) < POST_INTERVAL:
                    self._send(429, {'ok': 0, 'err': '说得太快啦，休息 %d 秒再发' % (POST_INTERVAL - (now - int(ev.get('last', 0))))})
                    return
                today = time.strftime('%Y-%m-%d', time.localtime(now))
                cnt = ev.get('cnt', [''])[0] == today and ev['cnt'][1] or 0
                if cnt >= DAILY_LIMIT:
                    self._send(429, {'ok': 0, 'err': '今天发言次数已达上限，明天再来吧'})
                    return
                if len(d['list']) >= MAX_LIST:
                    self._send(507, {'ok': 0, 'err': '留言板已满，感谢支持'})
                    return
                pn = None
                if parent is not None:
                    pn = find_node(d['list'], parent)
                    if pn is None:
                        self._send(400, {'ok': 0, 'err': '回复的留言已不存在'})
                        return
                    if len(pn.get('replies', [])) >= 20:
                        self._send(400, {'ok': 0, 'err': '这条留言的回复已经够多啦'})
                        return
                d['seq'] += 1
                node = {'id': d['seq'], 'name': name, 'qq': qq, 'site': site,
                        'content': content, 'time': now, 'floor': d['seq'],
                        'likes': 0, 'ua': parse_ua(ua), 'loc': loc}
                if pn is not None:
                    if pn.get('rname'):
                        node['rname'] = pn['rname'] + ' / ' + pn['name']
                    else:
                        node['rname'] = pn['name']
                    pn.setdefault('replies', []).append(node)
                else:
                    d['list'].append(node)
                ev['last'] = now
                ev['cnt'] = [today, cnt + 1]
                save(d)
            out = strip_private(node)
            out['ok'] = 1
            self._send(200, out)
            return
        if p == '/api/msg/admin/delete':
            key = str(body.get('key', ''))
            adm = ''
            try:
                lf = os.path.join(TOOLS, 'site.local.json')
                if os.path.exists(lf):
                    adm = json.load(open(lf)).get('admin_key', '')
            except Exception:
                pass
            if not adm or key != adm:
                self._send(403, {'ok': 0, 'err': 'forbidden'})
                return
            with LOCK:
                d = load()

                def rm(lst, nid):
                    for i, n in enumerate(lst):
                        if n['id'] == nid:
                            del lst[i]
                            return True
                        if rm(n.get('replies', []), nid):
                            return True
                    return False
                ok = rm(d['list'], body.get('id'))
                if ok:
                    save(d)
            self._send(200, {'ok': 1 if ok else 0})
            return
        self._send(404, {'ok': 0, 'err': 'not found'})

    def log_message(self, *a):
        pass


if __name__ == '__main__':
    ThreadingHTTPServer(('127.0.0.1', 8890), H).serve_forever()
