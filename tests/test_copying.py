import unittest
from unittest import mock

from spotify_to_yt_music_new import copying, settings, util


class FakeYouTube:
    """Keeps playlists in memory, like YouTube Music would."""

    def __init__(self):
        self.playlists, self.privacy, self.logged_in, self.places = {}, {}, True, 0

    def _send_request(self, endpoint, body):
        assert endpoint == "account/account_menu"
        return {"activeAccountHeaderRenderer": {}} if self.logged_in else {}

    def create_playlist(self, title, description, privacy):
        self.playlists[title], self.privacy[title] = [], privacy
        return title

    def add_playlist_items(self, playlist, videos, duplicates):
        added = []
        for v in videos:
            self.places += 1
            added.append({"videoId": v, "setVideoId": f"place{self.places}"})
        self.playlists[playlist] += [dict(a) for a in added]
        return {"status": "STATUS_SUCCEEDED", "playlistEditResults": added}

    def get_playlist(self, playlist, limit):
        return {"tracks": self.playlists[playlist]}

    def remove_playlist_items(self, playlist, tracks):
        gone = {t["setVideoId"] for t in tracks}
        self.playlists[playlist] = [t for t in self.playlists[playlist] if t["setVideoId"] not in gone]
        return "STATUS_SUCCEEDED"


def rows(*names):
    return [{"track": {"id": n, "name": n, "duration_ms": 200_000, "artists": [{"name": "Artist"}]}} for n in names]


class Copying(unittest.TestCase):
    job = dict(key="k", name="Mix", desc="")

    def setUp(self):
        self.yt, self.state, self.searches = FakeYouTube(), {"matches": {}, "playlists": {}}, 0
        self.answers = {}
        for target, value in ((f"{copying.__name__}.find_song", self.find), (f"{copying.__name__}.pause", self.pause),
                              ("ytmusicapi.YTMusic", mock.Mock())):
            patch = mock.patch(target, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.stop_after = None

    def find(self, _finder, song, _rules):
        self.searches += 1
        return self.answers.get(song["name"], [f"id-{song['name']}", f"Artist - {song['name']}", True])

    def pause(self, _seconds):
        if self.stop_after is not None:
            self.stop_after -= 1
            if self.stop_after < 0:
                raise util.Stopped

    def copy(self, *names, **changes):
        return copying.copy_playlist(self.yt, self.state, self.job, rows(*names), settings.check(changes))

    def videos(self, name="Mix"):
        return [t["videoId"] for t in self.yt.playlists[name]]

    def test_copies_in_order_and_adds_nothing_twice(self):
        self.copy("a", "b", "c")
        self.copy("a", "b", "c", "d")
        self.assertEqual(self.videos(), ["id-a", "id-b", "id-c", "id-d"])
        self.assertEqual(self.searches, 4)
        self.assertEqual(self.yt.privacy, {"Mix": "PRIVATE"})

    def test_continues_after_a_stop(self):
        names = [f"s{n}" for n in range(120)]
        self.stop_after = 122           # one pause per search, then during adding
        with self.assertRaises(util.Stopped):
            self.copy(*names)
        self.assertLess(len(self.videos()), 120)
        self.stop_after = None
        self.copy(*names)
        self.assertEqual(self.videos(), [f"id-{n}" for n in names])
        self.assertEqual(self.searches, 120)

    def test_replaces_a_wrong_song_even_if_youtube_changed_its_id(self):
        names = [f"s{n}" for n in range(20)]
        self.answers["s3"] = ["wrong", "Artist - s3 (Live)", True]
        self.copy(*names)
        self.yt.playlists["Mix"][3]["videoId"] = "changed-by-youtube"
        self.yt.playlists["Mix"].append({"videoId": "added-by-user", "setVideoId": "user"})
        del self.answers["s3"]
        self.copy(*names)
        self.assertNotIn("changed-by-youtube", self.videos())
        self.assertEqual(self.videos()[-2:], ["added-by-user", "id-s3"])

    def test_changes_nothing_when_logged_out(self):
        self.yt.logged_in = False
        with self.assertRaisesRegex(RuntimeError, "logged you out"):
            self.copy("a")
        self.assertEqual((self.yt.playlists, self.searches), ({}, 0))

    def test_reports_what_was_not_copied(self):
        self.answers = {"a": [None, "", False], "b": ["b", "Fan - b", False], "c": ["b", "Artist - b", True]}
        _, notes = self.copy("a", "b", "c")
        self.assertEqual([n.split(":")[0] for n in notes], ["NOT FOUND", "CHECK", "SAME SONG"])

    def test_settings_are_used(self):
        self.answers = {"b": ["b", "Fan - b", False]}
        _, notes = self.copy("a", "b", doubtful="skip", privacy="UNLISTED", name_prefix="From Spotify: ")
        self.assertEqual(self.videos("From Spotify: Mix"), ["id-a"])
        self.assertEqual(self.yt.privacy, {"From Spotify: Mix": "UNLISTED"})
        self.assertTrue(notes[0].startswith("SKIPPED"))
