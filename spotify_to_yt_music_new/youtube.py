"""YouTube Music: logging in, and searching for songs."""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests

from .matching import DEFAULT, best_match
from .storage import TEMP_PREFIX, load_login, save_login
from .util import find_all, find_key, retry

HOME = "https://music.youtube.com/"


# --- saved login: {"headers": what a browser sends, "brand": the channel's ID or ""}

def has_login():
    return bool(load_login("youtube").get("headers"))


def load_page(headers):
    """YouTube Music's page with this login. Cookies are only ever sent to youtube.com."""
    url = HOME
    for _ in range(5):
        # requests reads some odd addresses differently than urlsplit, so check the one it will use
        url = requests.Request("GET", url).prepare().url
        parts = urlsplit(url)
        if parts.scheme != "https" or not f".{parts.hostname}".endswith(".youtube.com"):
            return ""                   # sent to a login page somewhere else
        page = requests.get(url, timeout=30, allow_redirects=False, headers={
            "cookie": headers["cookie"], "accept-language": "en",
            "user-agent": headers.get("user-agent", "Mozilla/5.0")})
        if not page.is_redirect:
            page.raise_for_status()
            return page.text
        url = urljoin(url, page.headers["location"])
    return ""


def active_account(headers):
    """None if YouTube treats the login as logged out, or which of the user's accounts is active."""
    page = load_page(headers)
    if not re.search(r'"LOGGED_IN"\s*:\s*true', page):
        return None
    index = re.search(r'"SESSION_INDEX"\s*:\s*"?(\d+)', page)
    brand = re.search(r'"DELEGATED_SESSION_ID"\s*:\s*"(\d+)"', page)
    return dict(index=index[1] if index else "0", brand=brand[1] if brand else "")


def save(headers):
    account = active_account(headers)
    if not account:
        raise RuntimeError("YouTube treats this login as logged out. Reload music.youtube.com "
                           "in your browser, then try again.")
    save_login("youtube", {"headers": {**headers, "x-goog-authuser": account["index"]},
                           "brand": account["brand"]})


def connect():
    """Returns (client, account name)."""
    from ytmusicapi import YTMusic
    login = load_login("youtube")
    if not login.get("headers"):
        raise RuntimeError("YouTube Music isn't set up yet. Open the window and log in there first.")
    yt = YTMusic(json.dumps(login["headers"]), login["brand"] or None)
    found = find_key(yt._send_request("account/account_menu", {}), "activeAccountHeaderRenderer")
    if found is None:
        raise RuntimeError("YouTube Music has ended this login. Log in again.")
    name = found.get("accountName") or {}
    runs = "".join(r.get("text", "") for r in name.get("runs", []))
    return yt, runs or name.get("simpleText") or "Logged in"


def require_login(yt):
    """YouTube can end a login at any time, and then private playlists look broken."""
    if find_key(retry(yt._send_request, "account/account_menu", {}),
                "activeAccountHeaderRenderer") is None:
        raise RuntimeError("YouTube Music logged you out. Log out, log in again, then copy again. "
                           "Your progress is saved.")


def exists(yt, playlist):
    """False for a deleted playlist: YouTube answers with an empty page."""
    return "contents" in yt._send_request("browse", {"browseId": f"VL{playlist}"})


def song_url(video):
    return f"{HOME}watch?v={video}"


# --- ways to log in. Each returns headers.

# The cookies that make up a login. YouTube also piles up dozens of large temporary
# ones (ST-...), and sending those gets the request refused as too large.
LOGIN_COOKIES = re.compile(r"(LOGIN_INFO|S?APISID|[HS]?SID|SIDCC|PREF|SOCS|YSC|VISITOR_INFO1_LIVE"
                           r"|__Secure-[13]P(SID|SIDTS|SIDCC|APISID))$")


def session_headers(jar, agent):
    return {
        "cookie": "; ".join(f"{k}={v}" for k, v in jar.items() if LOGIN_COOKIES.match(k)),
        "user-agent": agent, "x-goog-authuser": "0", "accept": "*/*",
        "content-type": "application/json", "origin": "https://music.youtube.com",
        "authorization": "SAPISIDHASH filled_in_per_request"}


def logged_in(jar):
    return "__Secure-3PAPISID" in jar and "LOGIN_INFO" in jar


def parse_headers(raw):
    """Request headers the user copied from their browser's developer tools."""
    import ytmusicapi
    sent = {k.lower(): v for k, v in json.loads(ytmusicapi.setup(headers_raw=raw)).items()}
    jar = dict(c.strip().split("=", 1) for c in sent["cookie"].split(";") if "=" in c)
    if not logged_in(jar):
        raise ValueError("no login in these headers")
    return session_headers(jar, sent.get("user-agent", "Mozilla/5.0"))


def firefox_cookie_files():
    """Cookie databases of this user's Firefox profiles, most recently used first."""
    roots = [Path.home() / ".mozilla/firefox",
             Path.home() / "snap/firefox/common/.mozilla/firefox",
             Path.home() / "Library/Application Support/Firefox/Profiles"]
    if os.environ.get("APPDATA"):
        roots.append(Path(os.environ["APPDATA"]) / "Mozilla/Firefox/Profiles")
    if os.environ.get("LOCALAPPDATA"):      # Firefox from the Microsoft Store
        roots += (Path(os.environ["LOCALAPPDATA"]) / "Packages").glob(
            "Mozilla.Firefox_*/LocalCache/Roaming/Mozilla/Firefox/Profiles")
    files = [f for root in roots if root.is_dir() for f in root.glob("*/cookies.sqlite")]

    def used(f):
        wal = f.with_name("cookies.sqlite-wal")
        return max(p.stat().st_mtime for p in (f, wal) if p.is_file())
    return sorted(files, key=used, reverse=True)


def firefox_login(_cancel=None):
    """Uses the YouTube session from Firefox. Firefox locks its cookie file, so this reads a
    temporary copy, takes only the youtube.com cookies from it, and deletes it right away.
    """
    tried = 0
    for source in firefox_cookie_files():
        with tempfile.TemporaryDirectory(prefix=TEMP_PREFIX, ignore_cleanup_errors=True) as tmp:
            for name in ("cookies.sqlite", "cookies.sqlite-wal"):
                if source.with_name(name).is_file():
                    shutil.copyfile(source.with_name(name), Path(tmp) / name)
            db = sqlite3.connect(Path(tmp) / "cookies.sqlite")
            try:
                rows = db.execute(
                    "SELECT originAttributes, name, value FROM moz_cookies "
                    "WHERE host IN ('.youtube.com', 'music.youtube.com')").fetchall()
            finally:
                db.close()
        jars = {}                           # normal tabs first, then containers
        for origin, name, value in sorted(rows):
            jars.setdefault(origin, {})[name] = value
        for jar in jars.values():
            if logged_in(jar):
                tried += 1
                headers = session_headers(jar, "Mozilla/5.0 (Windows NT 10.0; Win64; x64; "
                                               "rv:140.0) Gecko/20100101 Firefox/140.0")
                if active_account(headers):
                    return headers
    if tried:
        raise RuntimeError("YouTube treats your Firefox login as logged out. Reload "
                           "music.youtube.com in Firefox, wait a few seconds, then try again.")
    raise RuntimeError("You're not logged in to YouTube in Firefox. Open music.youtube.com "
                       "there, log in, then try again.")


def find_browser():
    paths = []
    for base in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        if os.environ.get(base):
            paths += [Path(os.environ[base]) / p for p in (
                "Google/Chrome/Application/chrome.exe",
                "Microsoft/Edge/Application/msedge.exe",
                "BraveSoftware/Brave-Browser/Application/brave.exe")]
    paths += [Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
              Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge")]
    found = next((str(p) for p in paths if p.is_file()), None)
    if found or sys.platform == "win32":    # searching by name on Windows could run a file
        return found                        # called chrome.exe from the current folder
    names = ("google-chrome", "chrome", "chromium", "chromium-browser", "microsoft-edge", "brave-browser", "brave")
    return next(filter(None, map(shutil.which, names)), None)


def browser_login(cancel, extra_args=(), timeout=600):
    """Opens a separate, empty browser window on YouTube Music and waits for the user to
    log in there. Only its youtube.com cookies are kept; the temporary profile is deleted.
    """
    import websocket
    exe = find_browser()
    if not exe:
        raise RuntimeError("Couldn't find Chrome, Edge or Brave. Paste the headers instead.")
    profile = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX))
    proc = subprocess.Popen(
        [exe, f"--user-data-dir={profile}", "--remote-debugging-port=0", "--no-first-run",
         "--no-default-browser-check", "--new-window", *extra_args, HOME],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ws = None
    try:
        port_file, end = profile / "DevToolsActivePort", time.time() + 30
        while not (port_file.is_file() and len(port_file.read_text().split()) == 2):
            if time.time() > end or cancel.is_set():
                raise RuntimeError("The login window didn't open")
            time.sleep(0.3)
        port, path = port_file.read_text().split()
        ws = websocket.create_connection(
            f"ws://127.0.0.1:{port}{path}", timeout=15, suppress_origin=True)
        number = 0

        def ask(method):
            nonlocal number
            number += 1
            ws.send(json.dumps({"id": number, "method": method}))
            while True:
                reply = json.loads(ws.recv())
                if reply.get("id") == number:
                    return reply.get("result", {})

        agent, end = ask("Browser.getVersion")["userAgent"], time.time() + timeout
        while True:
            jar = {c["name"]: c["value"] for c in ask("Storage.getCookies")["cookies"]
                   if c["domain"] in (".youtube.com", "music.youtube.com")}
            if logged_in(jar):
                break
            if cancel.wait(1.5):
                raise RuntimeError("Login cancelled")
            if time.time() > end:
                raise RuntimeError("Login took too long. Try again.")
        return session_headers(jar, agent)
    except (websocket.WebSocketException, OSError) as ex:
        raise RuntimeError("The login window was closed before you were logged in") from ex
    finally:
        if ws:
            try:
                ws.send(json.dumps({"id": 0, "method": "Browser.close"}))
                ws.close()
            except (websocket.WebSocketException, OSError):     # already closed by the user
                pass
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.terminate()
        for _ in range(10):         # Windows releases the files a moment later
            shutil.rmtree(profile, ignore_errors=True)
            if not profile.exists():
                break
            time.sleep(0.5)


# --- searching

def read_result(kind, item):
    """One search result, read by its links instead of its labels. ytmusicapi looks for
    English words such as "Songs", and drops results when the account uses a language
    it has no translation for, such as Hungarian.
    """
    if kind == "musicCardShelfRenderer":
        title, columns = item.get("title"), [item.get("subtitle")]
        play = [item.get("onTap"), item.get("title"), item.get("buttons")]
    else:
        columns = [c.get("musicResponsiveListItemFlexColumnRenderer", {}).get("text")
                   for c in item.get("flexColumns", [])]
        title, columns = (columns or [None])[0], columns[1:]
        play = [item.get("overlay"), title]
        if "GREY_OUT" in item.get("musicItemRendererDisplayPolicy", ""):
            return None
    watch = find_key(play, "watchEndpoint") or {}
    name = "".join(run.get("text", "") for run in (title or {}).get("runs", []))
    if not watch.get("videoId") or not name:
        return None
    linked, plain, album, duration = [], [], None, None
    for c, column in enumerate(columns):
        for n, run in enumerate((column or {}).get("runs", [])):
            text, page = run.get("text", "").strip(), find_key(run, "browseId") or ""
            if re.fullmatch(r"\d+(:\d\d)+", text):
                duration = text
            elif page.startswith("MPRE"):
                album = {"name": text}
            elif page:
                linked.append(text)
            elif c == 0 and n % 2 == 0 and text:        # later columns are play counts
                plain.append(text)
    kind = find_key(watch, "musicVideoType")
    badges = find_key(item, "badges") or find_key(item, "subtitleBadges")
    return dict(videoId=watch["videoId"], explicit=bool(badges), title=name, album=album, duration=duration,
                artists=[{"name": a} for a in linked or plain],
                resultType="song" if kind == "MUSIC_VIDEO_TYPE_ATV" else "video")


def search(yt, query, songs_only):
    body = {"query": query}
    if songs_only:
        body["params"] = "EgWKAQIIAWoMEA4QChADEAQQCRAF"
    reply = retry(yt._send_request, "search", body)
    found = (read_result(*pair) for pair in find_all(
        reply, ("musicCardShelfRenderer", "musicResponsiveListItemRenderer")))
    return [r for r in found if r]


def find_song(yt, song, rules=DEFAULT):
    """Returns [videoId or None, matched title, looks_right]."""
    plain = re.sub(r"\s*[(\[](feat|ft|with)\b.*?[)\]]|\s+-\s.*$", "", song["name"],
                   flags=re.I) or song["name"]
    everyone = " ".join(song["artists"])
    tries = [(f"{everyone} {song['name']}", True)]
    tries += [(f"{a} {plain}", True) for a in (song["artists"][:1] + song["artists"][-1:])]
    tries += [(f"{everyone} {song['name']}", False),
              (f"{song['artists'][0] if song['artists'] else ''} {plain} {song['album']}", True)]
    found, seen = None, {}
    for query, songs_only in dict.fromkeys(tries):
        for r in search(yt, query, songs_only):
            if not (seen.get(r["videoId"]) or {}).get("duration"):      # some lists leave it out
                seen[r["videoId"]] = r
        found = best_match(seen.values(), song, rules)     # compare with earlier searches too
        if found and found[2]:
            return found
    return found or [None, "", False]
