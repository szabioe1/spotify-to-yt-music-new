"""Spotify: logging in and reading. The requested permissions can't change anything there."""
import secrets
import threading
import time
from urllib.parse import parse_qs, urlsplit

import requests
import spotipy
from spotipy.cache_handler import CacheHandler
from spotipy.oauth2 import RequestHandler, SpotifyOauthError, SpotifyPKCE, start_local_http_server

from .storage import load_login, save_login
from .util import retry

SCOPES = "user-library-read playlist-read-private playlist-read-collaborative"


def redirect_uri(settings):
    return f"http://127.0.0.1:{settings['spotify_port']}/callback"


def client_id():
    return load_login("spotify").get("client_id", "")


def save_client_id(value):
    save_login("spotify", {"client_id": value})


def has_login():
    return bool(load_login("spotify").get("token"))


def forget():
    """Deletes the saved login. The Client ID stays, so logging in again is quick."""
    save_client_id(client_id())


class EncryptedToken(CacheHandler):
    """Keeps spotipy's token with the other encrypted logins."""

    def get_cached_token(self):
        return load_login("spotify").get("token")

    def save_token_to_cache(self, token_info):
        save_login("spotify", {**load_login("spotify"), "token": token_info})


class Answer(RequestHandler):
    timeout = 2         # browsers open spare connections and send nothing on them

    def do_GET(self):
        state = parse_qs(urlsplit(self.path).query).get("state", [""])[0]
        if secrets.compare_digest(state.encode(), self.server.expected_state.encode()):
            super().do_GET()
        else:
            self.send_error(400, "Not the answer to this login")


class Login(SpotifyPKCE):
    """Spotify login in the browser. Can be cancelled, and gives up after 5 minutes."""
    cancel = threading.Event()

    def _get_auth_response_local_server(self, redirect_port):
        server = start_local_http_server(redirect_port, Answer)
        server.expected_state = self.state
        server.timeout, end = 1, time.time() + 300
        try:
            self._open_auth_url()
            while not (server.auth_code or server.error or self.cancel.is_set() or time.time() > end):
                server.handle_request()
        finally:
            server.server_close()
        if server.error is not None:
            raise SpotifyOauthError(f"Spotify login failed: {server.error}")
        if not server.auth_code:
            raise SpotifyOauthError("Login wasn't finished in the browser. Try again.")
        return server.auth_code


def connect(settings, cancel=None):
    """Returns (client, user id)."""
    if not client_id():
        raise RuntimeError("Spotify isn't set up yet. Open the window and log in there first.")
    auth = Login(client_id=client_id(), redirect_uri=redirect_uri(settings), scope=SCOPES,
                 cache_handler=EncryptedToken(), state=secrets.token_urlsafe(24))
    if cancel:
        auth.cancel = cancel
    auth.get_access_token()         # logs in if needed. Not retried, unlike reading
    # With a session of our own, spotipy leaves waiting to retry(), which can be stopped
    client = spotipy.Spotify(auth_manager=auth, requests_session=requests.Session())
    return client, retry(client.current_user)["id"]


def pages(fetch, limit=50):
    offset = 0
    while True:
        page = retry(fetch, limit=limit, offset=offset)
        yield from page["items"]
        if not page.get("next"):
            return
        offset += limit


def get_jobs(client, me, liked_name):
    """Everything that can be copied, liked songs first."""
    liked = retry(client.current_user_saved_tracks, limit=1).get("total")
    jobs = [dict(key="liked", name=liked_name, desc="Liked songs from Spotify", mine=True, image=None,
                 total=liked, fetch=lambda: pages(client.current_user_saved_tracks))]
    for p in pages(client.current_user_playlists):
        if not p:
            continue
        count = p.get("items") or p.get("tracks") or {}
        jobs.append(dict(
            key=p["id"], name=p["name"] or "Untitled", desc=p.get("description") or "",
            mine=p["owner"]["id"] == me,
            image=next((i.get("url") for i in (p.get("images") or [])[:2][::-1]), None),
            total=count.get("total") if isinstance(count, dict) else None,
            fetch=lambda i=p["id"]: pages(
                lambda limit, offset: client.playlist_items(i, limit=limit, offset=offset))))
    return jobs


def to_songs(rows):
    """Returns (songs, number skipped). Handles old and new Spotify field names."""
    songs, skipped = [], 0
    for row in rows:
        t = (row or {}).get("item") or (row or {}).get("track")
        if (not isinstance(t, dict) or t.get("is_local") or not t.get("duration_ms")
                or t.get("type", "track") != "track"):
            skipped += 1
            continue
        songs.append({
            "id": t.get("id") or t["name"],
            "name": t["name"],
            "explicit": bool(t.get("explicit")),
            "artist": " ".join(a["name"] for a in t["artists"]),
            "artists": [a["name"] for a in t["artists"] if a.get("name")],
            "album": (t.get("album") or {}).get("name") or "",
            "duration": t["duration_ms"] / 1000,
        })
    return songs, skipped
