# spotify-to-yt-music-new

Transfer your Spotify liked songs and playlists to YouTube Music. A free, open source way to migrate your library. Working as of December 2026.

![A list of playlists being copied from Spotify to YouTube Music](docs/screenshot.png)

- Copies liked songs and playlists, from a window or the command line
- Matches by title and artist, and avoids live, remix, cover and sped up versions unless that's what you saved
- Lists the songs that are missing or need checking, with links to listen to them
- Continues where it left off, without adding songs twice

## Requirements

- Python 3.10 or newer
- Spotify Premium (Spotify requires it to create an app)
- Chrome, Edge or Brave is recommended for the window

Built and used on Windows. The macOS and Linux versions haven't been tested yet.

## Installation

Download the ZIP from **Code > Download ZIP** and unpack it, then run `start.bat` on Windows or `sh start.sh` on macOS and Linux. The first run installs the dependencies into a `.venv` folder.

Or install it with pip from the unpacked folder:

```
python -m pip install .
spotify-to-yt-music-new
```

## Setup

### Spotify

1. Create an app in the [Spotify dashboard](https://developer.spotify.com/dashboard). Any name works.
2. Add `http://127.0.0.1:8888/callback` as a redirect URI and tick **Web API**.
3. Copy the **Client ID** into spotify-to-yt-music-new. The client secret isn't needed.

Spotify limits a personal app to its owner and [five added users](https://developer.spotify.com/documentation/web-api/concepts/access-tiers), so there is no shared Client ID.

### YouTube Music

Pick one of these in the window:

- **Firefox:** uses the YouTube login you already have in Firefox
- **Login window:** opens a separate browser where you log in to Google
- **Paste headers:** for when Google refuses the login window. Copied from your own browser's developer tools

If YouTube ends the login partway through, log in again and repeat the copy.

Copying again only adds what's missing. Songs you removed on Spotify stay on YouTube Music, and a playlist you deleted on YouTube Music is made again.

## Command line

Connect both accounts in the window first.

```
spotify-to-yt-music-new                      open the window
spotify-to-yt-music-new list                 show your playlists
spotify-to-yt-music-new copy                 copy everything
spotify-to-yt-music-new copy --only "Mix"    copy one playlist
spotify-to-yt-music-new logout               delete the saved logins
```

If you didn't install with pip, use `start.bat` or `sh start.sh` in place of `spotify-to-yt-music-new`.

## Settings

Change these under **Settings** in the window, or in `settings.json` in the data folder. The ones marked * can only be changed in the file.

| Setting | Default | Description |
|---|---|---|
| `liked_name` | `Liked songs (Spotify)` | Name of the playlist made from your liked songs |
| `name_prefix` | empty | Text in front of new playlist names |
| `privacy` | `PRIVATE` | `PRIVATE`, `UNLISTED` or `PUBLIC`, for new playlists |
| `doubtful` | `add` | `add` or `skip` matches that need checking |
| `prefer_explicit` | `true` | Treat clean versions of explicit songs as doubtful |
| `accept_versions` | `[]` | Versions to accept as a last resort, such as `["live"]` |
| `block_words` | `[]` | More versions to refuse, such as `["bass boosted"]` |
| `colors` | dark | `background`, `surface`, `text` and `accent`, as `#rrggbb` |
| `max_length_gap` * | `20` | Seconds a match may differ before it counts as doubtful |
| `title_similarity` * | `0.84` | How alike titles must be, from 0.7 (loose) to 1 (exact) |
| `search_pause` * | `0` | Seconds to wait between songs |
| `spotify_port` * | `8888` | Port in the redirect URI. Change it in the Spotify dashboard too |

Changing how songs are matched makes the next copy search every song again, which may replace earlier matches.

## Data folder

| System | Location |
|---|---|
| Windows | `%LOCALAPPDATA%\spotify-to-yt-music-new` |
| macOS | `~/Library/Application Support/spotify-to-yt-music-new` |
| Linux | `~/.local/share/spotify-to-yt-music-new` |

It contains your settings, `progress.json` (what has been copied) and `report.txt` (songs to check). Keep `progress.json`, or songs may be added again. Set `SPOTIFY_TO_YT_MUSIC_NEW_DATA` to use a different folder.

See [SECURITY.md](SECURITY.md) for how logins are stored.

## Known issues

- Spotify may refuse playlists that belong to someone else.
- Local files and podcasts can't be copied.
- If the connection drops while songs are being added, up to 50 of them can appear twice.
- Only one window or command can copy at a time.
- YouTube Music has no official API, so a change on their side can break the app.

## Development

```
python -m pip install -e .
python -m unittest
```

The matching rules are in `spotify_to_yt_music_new/matching.py`. Raise `MATCHER` when you change them, so older matches are searched again.

## License

[MIT](LICENSE). Built with [ytmusicapi](https://github.com/sigma67/ytmusicapi) and [Spotipy](https://github.com/spotipy-dev/spotipy). The window uses the [Inter](https://rsms.me/inter/) font, under its own [license](spotify_to_yt_music_new/inter-LICENSE.txt). Not affiliated with Spotify or YouTube.
