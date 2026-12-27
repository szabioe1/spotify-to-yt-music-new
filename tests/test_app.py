import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

from spotify_to_yt_music_new import app, copying, storage, util, window, youtube


class Refused(Exception):
    http_status = 429

    def __init__(self, seconds):
        self.headers = {"Retry-After": str(seconds)}


class Copying(unittest.TestCase):
    def setUp(self):
        with mock.patch.object(youtube, "firefox_cookie_files", return_value=[]):
            self.app = app.App()
        self.app.sp = self.app.yt = object()
        self.progress = storage.data_dir() / "progress.json"
        self.addCleanup(self.progress.unlink, missing_ok=True)
        self.save(complete=True)

    def save(self, complete):
        old = {"name": "Mix", "parts": ["P"], "added": ["a", "b"], "complete": complete}
        copying.save_state({"matches": {}, "playlists": {"k": old}})
        self.job = dict(key="k", name="Mix", desc="", fetch=lambda: [])
        self.app.jobs = self.app.prepare([self.job])

    def copy(self, does=lambda *_: (2, []), fresh=False):
        with mock.patch.object(app, "copy_playlist", does):
            self.app.start(["k"], fresh)
            end = time.time() + 10
            while self.app.busy and time.time() < end:
                time.sleep(0.01)
        self.assertFalse(self.app.busy)

    def test_stop_does_not_stop_what_comes_later(self):
        def stopped(*_):
            self.app.do("stop", {})
            util.pause(0)
        self.copy(stopped)
        self.assertEqual(self.job["phase"], "stopped")
        self.assertFalse(util.stop.is_set())
        self.app.do("stop", {})             # too late: nothing is being copied
        self.assertFalse(util.stop.is_set())

    def test_failing_to_save_does_not_leave_it_busy(self):
        with mock.patch.object(app, "save_state", side_effect=PermissionError("in use")):
            self.copy()
        self.assertIn("in use", self.app.message)

    def test_unreadable_progress_is_explained_and_kept(self):
        self.progress.write_text("{half")
        self.copy()
        self.assertIn("can't be read", self.app.message)
        self.assertEqual(self.progress.read_text(), "{half")

    def test_new_playlists_keep_the_old_record_until_spotify_was_read(self):
        def broken():
            raise RuntimeError("Spotify is down")
        self.job["fetch"] = broken
        self.copy(fresh=True)
        self.assertEqual((self.job["phase"], self.job["copied"]), ("failed", 2))
        self.assertIn("k", copying.load_state()["playlists"])
        self.job["fetch"] = lambda: []
        self.copy(fresh=True)
        self.assertNotIn("k", copying.load_state()["playlists"])

    def test_new_playlists_only_replace_finished_ones(self):
        self.save(complete=False)
        self.copy(fresh=True)
        self.assertIn("k", copying.load_state()["playlists"])

    def test_waits_for_another_program_that_copies(self):
        code = ("import sys; from spotify_to_yt_music_new import storage; f = storage.lock_copying(); "
                "print('locked', flush=True); sys.stdin.read()")
        other = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(other.stdout.close)
        self.assertEqual(other.stdout.readline().strip(), b"locked")
        self.copy(mock.Mock(side_effect=AssertionError("copied anyway")))
        self.assertIn("is copying", self.app.message)
        self.assertEqual(self.job["phase"], "done")
        other.stdin.close()
        other.wait(10)
        self.copy()
        self.assertEqual(self.app.message, "1 playlist copied.")

    def test_opens_only_youtube_songs(self):
        with mock.patch.object(app.webbrowser, "open") as opened:
            for video in ("../x", "https://evil.test/", "a b c d e f", None):
                self.app.do("listen", {"video": video})
            opened.assert_not_called()
            self.app.do("listen", {"video": "dQw4w9WgXcQ"})
            opened.assert_called_once_with("https://music.youtube.com/watch?v=dQw4w9WgXcQ")


class Closing(unittest.TestCase):
    def test_waits_for_a_login_to_delete_its_profile(self):
        self.addCleanup(util.stop.clear)
        cleaned = []

        def login(cancel):
            cancel.wait(10)
            time.sleep(1.5)         # longer than the server takes to stop
            cleaned.append(True)
            raise RuntimeError("Login cancelled")
        with mock.patch.object(youtube, "firefox_cookie_files", return_value=[]):
            a = app.App()
        with mock.patch.object(youtube, "browser_login", login), mock.patch.object(window, "App", return_value=a), \
                mock.patch.object(window, "find_browser", return_value="browser"), \
                mock.patch.object(window.subprocess, "Popen", return_value=mock.Mock(poll=lambda: 0)):
            a.do("youtube", {})
            window.run_window()
        self.assertTrue(cleaned)


class RateLimit(unittest.TestCase):
    def test_waits_as_long_as_asked_and_can_be_stopped(self):
        self.addCleanup(util.stop.clear)
        threading.Timer(0.2, util.stop.set).start()
        start = time.time()
        with self.assertRaises(util.Stopped):
            util.retry(mock.Mock(side_effect=Refused(120)))
        self.assertLess(time.time() - start, 3)
        waits = []
        with mock.patch.object(util, "pause", waits.append):
            self.assertEqual(util.retry(mock.Mock(side_effect=[Refused(30), "read"])), "read")
        self.assertEqual(waits, [0, 30, 0])

    def test_gives_up_on_a_long_wait_and_says_how_long(self):
        with self.assertRaises(Refused) as caught:
            util.retry(mock.Mock(side_effect=Refused(3600)))
        self.assertIn("61 minute", util.explain(caught.exception))
