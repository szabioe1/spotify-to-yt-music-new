import http.client
import json
import os
import socket
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from spotify_to_yt_music_new import settings, spotify, storage, window, youtube

SECRET = "very-secret-cookie-value"


class SavedLogins(unittest.TestCase):
    def tearDown(self):
        storage.forget_login("youtube")

    def test_comes_back_and_can_be_deleted(self):
        storage.save_login("youtube", {"headers": {"cookie": SECRET * 200}})
        self.assertEqual(storage.load_login("youtube"), {"headers": {"cookie": SECRET * 200}})
        storage.forget_login("youtube")
        self.assertEqual(storage.load_login("youtube"), {})

    def test_never_on_disk_as_plain_text(self):
        storage.save_login("youtube", {"cookie": SECRET})
        for file in storage.data_dir().rglob("*"):
            if file.is_file():
                self.assertNotIn(SECRET.encode(), file.read_bytes(), file)

    @unittest.skipUnless(sys.platform == "win32", "DPAPI")
    def test_changed_or_foreign_file_counts_as_logged_out(self):
        storage.save_login("youtube", {"cookie": SECRET})
        file = storage.data_dir() / "youtube.login"
        data = bytearray(file.read_bytes())
        data[-20] ^= 1
        file.write_bytes(data)
        self.assertEqual(storage.load_login("youtube"), {})

    @unittest.skipIf(sys.platform == "win32", "permissions work differently")
    def test_files_are_private(self):
        path = storage.data_dir() / "progress.json"
        storage.write_json(path, {})
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_only_old_leftovers_are_removed(self):
        import tempfile
        old, new = (Path(tempfile.mkdtemp(prefix=storage.TEMP_PREFIX)) for _ in range(2))
        os.utime(old, (time.time() - 7200,) * 2)
        storage.remove_leftovers()
        self.assertEqual((old.exists(), new.exists()), (False, True))
        new.rmdir()


class YouTubeCookies(unittest.TestCase):
    def reply(self, location=None, text=""):
        return mock.Mock(is_redirect=bool(location), headers={"location": location}, text=text)

    def test_not_sent_outside_youtube(self):
        for place in ("https://accounts.google.com/x", "http://music.youtube.com/", "https://youtube.com.evil.test/",
                      "https://evilyoutube.com/", "https://evil.test\\@music.youtube.com/"):
            with self.subTest(place), mock.patch.object(youtube.requests, "get", return_value=self.reply(place)) as get:
                self.assertIsNone(youtube.active_account({"cookie": SECRET}))
                self.assertEqual(get.call_count, 1)

    def test_follows_youtube(self):
        replies = [self.reply("https://consent.youtube.com/m"), self.reply(text='"LOGGED_IN":true,"SESSION_INDEX":"2"')]
        with mock.patch.object(youtube.requests, "get", side_effect=replies):
            self.assertEqual(youtube.active_account({"cookie": SECRET}), {"index": "2", "brand": ""})

    def test_pasted_headers_keep_only_the_login(self):
        raw = ("cookie: __Secure-3PAPISID=a; LOGIN_INFO=b; ST-junk=c; other=d\nx-goog-authuser: 0\n"
               "authorization: SAPISIDHASH x\nuser-agent: Firefox\nx-something: private")
        headers = youtube.parse_headers(raw)
        self.assertEqual(headers["cookie"], "__Secure-3PAPISID=a; LOGIN_INFO=b")
        self.assertNotIn("x-something", headers)
        with self.assertRaises(ValueError):
            youtube.parse_headers("cookie: other=d\nx-goog-authuser: 0")


class SpotifyLogin(unittest.TestCase):
    def test_ignores_an_answer_to_someone_elses_request(self):
        login = spotify.Login(client_id="0" * 32, redirect_uri="http://127.0.0.1:0/callback", scope=spotify.SCOPES,
                              cache_handler=spotify.EncryptedToken(), state="ours")
        servers, start = [], spotify.start_local_http_server
        with mock.patch.object(spotify, "start_local_http_server", lambda *a: servers.append(start(*a)) or servers[0]), \
                mock.patch.object(login, "_open_auth_url"):
            def visit():
                port = servers[0].server_port
                self.addCleanup(socket.create_connection(("127.0.0.1", port)).close)     # a browser's spare one
                for query in ("code=attacker&state=theirs", "code=attacker", "error=attacker", "code=good&state=ours"):
                    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                    c.request("GET", f"/callback?{query}")
                    c.getresponse().read()
                    c.close()
            login._open_auth_url.side_effect = lambda: threading.Thread(target=visit, daemon=True).start()
            self.assertEqual(login._get_auth_response_local_server(0), "good")

    def test_asks_only_for_reading(self):
        self.assertTrue(all("read" in scope for scope in spotify.SCOPES.split()))


class Window(unittest.TestCase):
    def setUp(self):
        self.app = mock.Mock(view=lambda: {"ok": True}, last_seen=0)
        self.server, url = window.make_server(self.app)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.ticket = url.split("#")[1]

    def ask(self, method, path, body=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            c.request(method, path, body, {k.replace("_", "-"): v for k, v in headers.items()})
            r = c.getresponse()
            return r.status, r.read().decode(), r.headers
        finally:
            c.close()

    def test_ticket_works_once_and_is_not_the_key(self):
        self.assertEqual(self.ask("POST", "/api/open", "wrong")[0], 403)
        status, body, _ = self.ask("POST", "/api/open", self.ticket)
        key = json.loads(body)["key"]
        self.assertEqual(status, 200)
        self.assertEqual(self.ask("POST", "/api/open", self.ticket)[0], 403)
        self.assertEqual(self.ask("GET", "/api/state", X_Key=self.ticket)[0], 404)
        self.assertEqual(self.ask("GET", "/api/state", X_Key=key)[0], 200)

    def test_refuses_without_key_or_from_another_name(self):
        key = json.loads(self.ask("POST", "/api/open", self.ticket)[1])["key"]
        self.assertEqual(self.ask("GET", "/api/state")[0], 404)
        self.assertEqual(self.ask("POST", "/api/start", "{}", X_Key="é")[0], 403)
        for path in ("/", "/api/state"):
            self.assertEqual(self.ask("GET", path, X_Key=key, Host="evil.test")[0], 404)
        self.assertEqual(self.ask("POST", "/api/start", "{}", X_Key=key, Host="evil.test")[0], 403)
        self.app.do.assert_not_called()

    def test_refuses_bad_sizes(self):
        for size in ("-1", "x", "999999999"):
            self.assertEqual(self.ask("POST", "/api/start", X_Key="x", Content_Length=size)[0], 413)

    def test_page_allows_only_its_own_script(self):
        _, page, headers = self.ask("GET", "/")
        policy = headers["Content-Security-Policy"]
        nonce = policy.split("script-src 'nonce-")[1].split("'")[0]
        self.assertIn(f'<script nonce="{nonce}">', page)
        self.assertNotIn("unsafe-inline", policy)
        self.assertNotEqual(policy, self.ask("GET", "/")[2]["Content-Security-Policy"])

    def test_font_comes_from_the_app(self):
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        self.addCleanup(c.close)
        c.request("GET", "/inter.woff2")
        r = c.getresponse()
        self.assertEqual((r.status, r.read(4)), (200, b"wOF2"))
        self.assertIn("font-src 'self'", r.headers["Content-Security-Policy"])

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_never_starts_a_browser_from_the_current_folder(self):
        with mock.patch.dict(os.environ, {"PROGRAMFILES": "", "PROGRAMFILES(X86)": "", "LOCALAPPDATA": ""}), \
                mock.patch("shutil.which", return_value="chrome.exe"):
            self.assertIsNone(youtube.find_browser())


class Settings(unittest.TestCase):
    def test_saved_and_loaded(self):
        self.addCleanup(lambda: settings.path().unlink())
        settings.save({"liked_name": "Szívek", "colors": {"text": "#000000"}})
        loaded = settings.load()
        self.assertEqual((loaded["liked_name"], loaded["colors"]["text"], loaded["privacy"]),
                         ("Szívek", "#000000", "PRIVATE"))

    def test_colours_of_the_old_design_become_the_new_default(self):
        old = {"left": "#eceff0", "right": "#a9dbe4", "text": "#10262e", "accent": "#0b4f63", "surface": "#ffffff"}
        self.assertEqual(settings.check({"colors": old})["colors"], settings.DEFAULTS["colors"])

    def test_bad_values_are_refused(self):
        for bad in ({"privacy": "EVERYONE"}, {"colors": {"text": "red;} body{"}}, {"colors": {"x": "#000000"}},
                    {"title_similarity": 0}, {"spotify_port": 80}, {"spotify_port": 8888.5}, {"search_pause": True},
                    {"liked_name": " "}, {"block_words": [""]}, {"block_words": "live"}, {"nope": 1}, []):
            with self.subTest(bad), self.assertRaises(ValueError):
                settings.check(bad)
