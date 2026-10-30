"""Local web server: serves the app page and a small JSON API. Nothing leaves this computer."""
import json
import os
import socket
import sys
import tempfile
import threading
import traceback
import webbrowser
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

from .session import Busy, Session

SESSION = Session()
UPLOAD_DIR = os.path.join(tempfile.gettempdir(), 'restraint_calc_uploads')
APP = 'Joint Restraint Counter'


def resource(name):
    base = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))
    p = os.path.join(base, 'web', name)
    if not os.path.exists(p):
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'web', name)
    return p


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype='application/json', headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self):
        n = int(self.headers.get('Content-Length') or 0)
        return json.loads(self.rfile.read(n) or b'{}')

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        S = SESSION
        try:
            if u.path in ('/', '/index.html'):
                with open(resource('index.html'), 'rb') as f:
                    return self._send(200, f.read(), 'text/html; charset=utf-8')
            if u.path == '/api/state':
                return self._send(200, S.state())
            if u.path == '/api/job':
                return self._send(200, S.job.state())
            if u.path == '/api/page':
                crop = None
                if 'x0' in q:
                    crop = tuple(float(q[k]) for k in ('x0', 'y0', 'x1', 'y1'))
                box = tuple(float(q[k]) for k in ('bx0', 'by0', 'bx1', 'by1')) if 'bx0' in q else None
                return self._send(200, S.page_image(int(q['p']) - 1, int(q.get('dpi', 60)), crop, box), 'image/jpeg')
            if u.path == '/api/excel':
                name = (S.name or 'plans') + '_restraints.xlsx'
                return self._send(200, S.excel(),
                                  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                                  {'Content-Disposition': f'attachment; filename="{name}"'})
            if u.path == '/api/markup':
                name = (S.name or 'plans') + '_restraint_markup.pdf'
                return self._send(200, S.markup_pdf(), 'application/pdf',
                                  {'Content-Disposition': f'attachment; filename="{name}"'})
            if u.path == '/api/project':
                return self._send(200, S.save_project(), 'application/json',
                                  {'Content-Disposition': f'attachment; filename="{S.name or "plans"}_restraints.json"'})
            return self._send(404, {'error': 'not found'})
        except Exception as e:
            traceback.print_exc()
            return self._send(500, {'error': str(e)})

    def do_POST(self):
        u = urlparse(self.path)
        S = SESSION
        try:
            if u.path == '/api/upload':
                name = os.path.basename(self.headers.get('X-Filename', 'plans.pdf'))
                n = int(self.headers.get('Content-Length') or 0)
                os.makedirs(UPLOAD_DIR, exist_ok=True)
                dest = os.path.join(UPLOAD_DIR, name)
                with open(dest, 'wb') as f:
                    left = n
                    while left > 0:
                        chunk = self.rfile.read(min(1 << 20, left))
                        if not chunk:
                            break
                        f.write(chunk)
                        left -= len(chunk)
                S.open_pdf(dest, name)
                return self._send(200, {'ok': True})
            d = self._json()
            if S.plan is None and u.path not in ('/api/project',):
                raise ValueError('Open a plan set PDF first.')
            if u.path == '/api/tables':
                S.reread_tables(d.get('pages', ''))
            elif u.path == '/api/scan':
                S.rescan(d.get('pages', ''))
            elif u.path == '/api/set':
                S.save_set(d)
            elif u.path == '/api/delset':
                S.delete_set(d['id'])
            elif u.path == '/api/fit':
                S.update_fit(d)
            elif u.path == '/api/addfit':
                S.add_fit(d)
            elif u.path == '/api/settings':
                S.set_settings(d)
            elif u.path == '/api/project':
                S.load_project(json.dumps(d))
            else:
                return self._send(404, {'error': 'not found'})
            return self._send(200, S.state())
        except Busy as e:
            return self._send(409, {'error': str(e), 'busy': True})
        except Exception as e:
            traceback.print_exc()
            return self._send(400, {'error': str(e)})


def free_port(start=8775):
    for p in range(start, start + 50):
        with socket.socket() as s:
            try:
                s.bind(('127.0.0.1', p))
                return p
            except OSError:
                continue
    raise RuntimeError("No free port")


def main(open_browser=True, port=None):
    port = port or free_port()
    srv = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    url = f'http://127.0.0.1:{port}/'
    print("=" * 60)
    print(f" {APP}")
    print(f" Running at {url}")
    print(" Your browser should open. Keep this window open while you work;")
    print(" close it when you're done. Nothing is sent over the internet.")
    print("=" * 60)
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
