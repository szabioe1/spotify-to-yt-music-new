"""Run with: python -m unittest. No test uses the network, a real login or your own settings."""
import os
import tempfile

_folder = tempfile.TemporaryDirectory(prefix="spotify-to-yt-music-new-tests-", ignore_cleanup_errors=True)
os.environ["SPOTIFY_TO_YT_MUSIC_NEW_DATA"] = _folder.name
