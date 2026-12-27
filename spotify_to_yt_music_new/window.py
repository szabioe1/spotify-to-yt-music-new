"""Shows the window: a small web server that only this PC can reach, and a browser window on it."""
import json
import secrets
import subprocess
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import storage
from .app import App
from .util import explain, stop
from .youtube import find_browser

MAX_REQUEST = 200_000


def same(a, b):
    return secrets.compare_digest(a.encode(), b.encode())


def make_server(app):
    """Every request needs a secret key. The page gets it by handing in the ticket from its
    address. Other programs can see that address, so the ticket works only once.
    """
    key, ticket = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    unused, lock = [ticket], threading.Lock()
    page = Path(__file__).with_name("page.html").read_text(encoding="utf-8")
    font = Path(__file__).with_name("inter.woff2").read_bytes()

    class Handler(BaseHTTPRequestHandler):
        timeout = 30

        def log_message(self, *_):
            pass

        def reply(self, code, body, kind="application/json", nonce=""):
            if not isinstance(body, bytes):
                body = (body if isinstance(body, str) else json.dumps(body)).encode()
            self.send_response(code)
            for name, value in (
                ("Content-Type", kind + "; charset=utf-8"), ("Content-Length", str(len(body))),
                ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                ("Referrer-Policy", "no-referrer"), ("Cross-Origin-Resource-Policy", "same-origin"),
                ("Content-Security-Policy", "default-src 'none'; connect-src 'self'; font-src 'self'; "
                 "img-src https://*.scdn.co https://*.spotifycdn.com; "
                 f"style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'; "
                 "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"),
            ):
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def right_host(self):       # stops other websites that point their name at this PC
            return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

        def allowed(self):
            return self.right_host() and same(self.headers.get("X-Key", ""), key)

        def do_GET(self):
            if self.path == "/" and self.right_host():
                nonce = secrets.token_urlsafe(16)
                return self.reply(200, page.replace("{{nonce}}", nonce), "text/html", nonce)
            if self.path == "/inter.woff2" and self.right_host():
                return self.reply(200, font, "font/woff2")
            if self.path == "/api/state" and self.allowed():
                app.last_seen = time.time()
                return self.reply(200, app.view())
            self.reply(404, {"error": "Not found"})

        def do_POST(self):
            try:
                size = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                size = -1
            if not 0 <= size <= MAX_REQUEST:
                return self.reply(413, {"error": "Too large"})
            if self.path == "/api/open" and self.right_host():
                given = self.rfile.read(size).decode("utf-8", "replace")
                with lock:
                    if unused and same(given, unused[0]):
                        unused.clear()
                        return self.reply(200, {"key": key})
                return self.reply(403, {"error": "Not allowed"})
            if not self.allowed() or not self.path.startswith("/api/"):
                return self.reply(403, {"error": "Not allowed"})
            try:
                app.do(self.path[5:], json.loads(self.rfile.read(size) or b"{}"))
                self.reply(200, app.view())
            except Exception as ex:
                self.reply(400, {"error": explain(ex)})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    return server, f"http://127.0.0.1:{server.server_port}/#{ticket}"


def run_window():
    app = App()
    server, url = make_server(app)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    exe, window = find_browser(), None
    if exe:
        window = subprocess.Popen(
            [exe, f"--app={url}", f"--user-data-dir={storage.data_dir() / 'window'}", "--no-first-run",
             "--no-default-browser-check", "--disable-background-mode", "--window-size=1080,760"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        webbrowser.open(url)
    # Quit when the window closes, or when the page has been silent for 3 minutes
    # (browsers slow down hidden pages to about one request a minute).
    silent, seen = 0, app.last_seen
    while silent < 180 and (window is None or window.poll() is None):
        time.sleep(1)
        silent = 0 if app.busy or seen != app.last_seen else silent + 1
        seen = app.last_seen
    stop.set()                      # finish the current step and save
    for cancel in app.cancels.values():
        cancel.set()
    end = time.time() + 15
    # a login has to delete its temporary browser profile first
    while (app.busy or app.logging_in()) and time.time() < end:
        time.sleep(0.2)
    server.shutdown()
