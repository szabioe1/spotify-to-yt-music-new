#!/bin/sh
# Opens spotify-to-yt-music-new. The first start installs what it needs into .venv, in this folder.
set -e
cd "$(dirname "$0")"
if [ ! -x .venv/bin/spotify-to-yt-music-new ]; then
  python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' || { echo "Python 3.10 or newer is needed."; exit 1; }
  echo "First start: installing what it needs. This takes a minute."
  python3 -m venv .venv
  .venv/bin/python -m pip install --quiet --disable-pip-version-check -e .
fi
exec .venv/bin/python -m spotify_to_yt_music_new "$@"
