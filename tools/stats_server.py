#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""shenqiqi.com 真实访问计数服务（仅本机监听，nginx /api/ 反代）
GET /api/stats?hit=1 -> PV+1，返回 {"pv":N,"uv":M}
UV 按 IP+UA 哈希去重，持久化到 /home/ubuntu/tools/stats.json
"""
import json, hashlib, os, time, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'stats.json')
LOCK = threading.Lock()
MAX_SEEN = 200000  # UV 去重表防膨胀上限


def load():
    try:
        with open(DATA) as f:
            d = json.load(f)
            d.setdefault('pv', 0); d.setdefault('uv', 0); d.setdefault('seen', {})
            return d
    except Exception:
        return {'pv': 0, 'uv': 0, 'seen': {}}


def save(d):
    tmp = DATA + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(d, f)
    os.replace(tmp, DATA)


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if not self.path.startswith('/api/stats'):
            self.send_error(404)
            return
        hit = 'hit=1' in self.path
        ua = self.headers.get('User-Agent', '')
        ip = self.headers.get('X-Real-IP', '') or self.client_address[0]
        with LOCK:
            d = load()
            if hit:
                d['pv'] += 1
                h = hashlib.sha256((ip + '|' + ua).encode('utf-8', 'replace')).hexdigest()[:16]
                if h not in d['seen']:
                    d['seen'][h] = int(time.time())
                    d['uv'] += 1
                    if len(d['seen']) > MAX_SEEN:  # 按时间淘汰最旧的一半
                        items = sorted(d['seen'].items(), key=lambda kv: kv[1])
                        d['seen'] = dict(items[len(items) // 2:])
                save(d)
        body = json.dumps({'pv': d['pv'], 'uv': d['uv']}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


if __name__ == '__main__':
    ThreadingHTTPServer(('127.0.0.1', 8899), H).serve_forever()
