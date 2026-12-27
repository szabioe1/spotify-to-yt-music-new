"""Copies one playlist, and remembers what was done so it can continue or be repeated safely."""
from .matching import may_stay, still_good
from .settings import rules as rules_from
from .spotify import to_songs
from .storage import data_dir, read_json, write_file, write_json
from .util import pause, retry
from .youtube import exists, find_song, require_login, song_url

CHUNK = 50          # songs added per request
MAX_SONGS = 5000    # YouTube playlist size limit


def load_state():
    path = data_dir() / "progress.json"
    try:
        return read_json(path, {"matches": {}, "playlists": {}})
    except ValueError:
        raise RuntimeError(f"Your saved progress can't be read. Restore or delete {path}. "
                           "Without it, songs may be added again.") from None


def save_state(state):
    write_json(data_dir() / "progress.json", state)


def report_file():
    return data_dir() / "report.txt"


def write_report(state):
    lines = []
    for p in state["playlists"].values():
        if p.get("notes"):
            lines += [f"== {p['name']} =="] + p["notes"] + [""]
    write_file(report_file(), ("\n".join(lines) or "Everything matched.\n").encode())


def match_songs(state, entry, songs, settings, progress):
    """Finds every song on YouTube Music. Returns the videoIds in order, and notes for the user."""
    from ytmusicapi import YTMusic
    finder = YTMusic()      # not logged in: with some accounts, search leaves out the exact song
    rules = rules_from(settings)
    notes, videos, first = [], [], {}
    for n, song in enumerate(songs, 1):
        saved = state["matches"].get(song["id"])
        if not still_good(song, saved, rules):      # new, not found last time, or a wrong match
            found = [*find_song(finder, song, rules), rules.version]
            if not found[0] and may_stay(song, saved, rules):
                found = saved       # YouTube sometimes finds nothing. The old version searches again next time
            state["matches"][song["id"]] = found
            if saved and saved[0] and saved[0] != found[0]:
                for other in state["playlists"].values():       # they may share the song
                    if saved[0] in other["added"]:
                        other.setdefault("wrong", []).append(saved[0])
            if n % 10 == 0:
                save_state(state)
            pause(settings["search_pause"])
        video, title, sure = state["matches"][song["id"]][:3]
        label = f"{song['artist']} - {song['name']}"
        if not video:
            notes.append(f"SKIPPED: {label}  ->  {title}" if title else f"NOT FOUND: {label}")
        elif not sure and settings["doubtful"] == "skip":
            notes.append(f"SKIPPED: {label}  ->  {title}  {song_url(video)}")
        else:
            videos.append(video)
            if video in first:
                notes.append(f"SAME SONG: {label}  ->  {first[video]}")
            else:
                first[video] = label
            if not sure:
                notes.append(f"CHECK: {label}  ->  {title}  {song_url(video)}")
        if progress:
            progress(n, len(songs), "matching")
        if n % 25 == 0 or n == len(songs):
            print(f"    matched {n}/{len(songs)}")
    entry["notes"] = notes
    save_state(state)
    return videos, notes


def remove_wrong(yt, entry, wrong, state):
    """Takes songs this tool added before out of the playlist it made. Songs the user
    added are left alone. Returns how many it couldn't find.
    """
    missing = set(wrong)
    # YouTube can show an added video as the official song, with another videoId, so
    # songs are recognised by the ID of their place in the playlist.
    places = {place: v for v, place in entry.get("places", {}).items()}
    for part in entry["parts"]:
        tracks = retry(yt.get_playlist, part, limit=None).get("tracks", [])
        bad = [(places.get(t.get("setVideoId"), t.get("videoId")), t) for t in tracks
               if t.get("setVideoId")]
        bad = [(v, t) for v, t in bad if v in wrong]
        for i in range(0, len(bad), CHUNK):
            reply = retry(yt.remove_playlist_items, part, [t for _, t in bad[i:i + CHUNK]])
            if "SUCCEEDED" not in str(reply):
                raise RuntimeError(f"YouTube Music refused to remove songs: {str(reply)[:200]}")
            gone = {v for v, _ in bad[i:i + CHUNK]}
            missing -= gone
            entry["added"] = [v for v in entry["added"] if v not in gone]
            save_state(state)
            pause(1)
    entry["added"] = [v for v in entry["added"] if v not in missing]
    return len(missing)


def forget_deleted(yt, entry):
    """Forgets playlists the user deleted on YouTube Music, so their songs are added again."""
    for n in reversed(range(len(entry["parts"]))):
        if not retry(exists, yt, entry["parts"][n]):
            del entry["parts"][n], entry["added"][n * MAX_SONGS:(n + 1) * MAX_SONGS]


def add_songs(yt, state, entry, todo, name, description, settings, progress):
    from ytmusicapi.exceptions import YTMusicServerError as Refused     # so nothing was added
    while todo:
        used = len(entry["added"])
        if progress:
            progress(used, used + len(todo), "adding")
        part = used // MAX_SONGS
        if part >= len(entry["parts"]):
            title = (settings["name_prefix"] + name).replace("<", "").replace(">", "").strip() or "Untitled"
            if part:
                title += f" ({part + 1})"
            new_id = retry(yt.create_playlist, title, description, settings["privacy"], only=Refused)
            if not isinstance(new_id, str):
                raise RuntimeError(f"YouTube Music refused to create it: {str(new_id)[:200]}")
            entry["parts"].append(new_id)
            save_state(state)
            pause(2)
        chunk = todo[:min(CHUNK, MAX_SONGS - used % MAX_SONGS)]
        reply = retry(yt.add_playlist_items, entry["parts"][part], chunk, duplicates=True, only=Refused)
        if "SUCCEEDED" not in str(reply.get("status", "")):
            raise RuntimeError(f"YouTube Music refused songs: {str(reply)[:200]}")
        entry["added"] += chunk
        entry.setdefault("places", {}).update(
            (r["videoId"], r["setVideoId"]) for r in reply.get("playlistEditResults", [])
            if r and r.get("videoId") and r.get("setVideoId"))
        todo = todo[len(chunk):]
        save_state(state)
        pause(1)


def copy_playlist(yt, state, job, rows, settings, progress=None):
    """Returns (songs in the YouTube Music playlist, notes)."""
    require_login(yt)
    songs, skipped = to_songs(rows)
    entry = state["playlists"].setdefault(job["key"], {"parts": [], "added": []})
    entry["name"], entry["complete"] = job["name"], False
    videos, notes = match_songs(state, entry, songs, settings, progress)
    if skipped:
        notes.insert(0, f"{skipped} item(s) skipped (local files, podcasts or removed songs)")

    require_login(yt)       # finding the songs can take long enough for the login to end
    forget_deleted(yt, entry)
    wrong = (set(entry.get("wrong", [])) & set(entry["added"])) - set(videos)
    if len(wrong) > len(entry["added"]) / 10:
        # many changes: refill it in the original order, but leave songs no longer on Spotify
        wrong |= set(entry["added"]) & set(videos)
    if wrong:
        left = remove_wrong(yt, entry, wrong, state)
        if left:
            notes.insert(0, f"{left} old song(s) couldn't be removed from the YouTube Music "
                            "playlist. Remove them there if you don't want them.")
    entry["wrong"] = []
    done = set(entry["added"])
    todo = [v for v in dict.fromkeys(videos) if v not in done]
    add_songs(yt, state, entry, todo, job["name"], job["desc"], settings, progress)
    print(f"    done: {len(entry['added'])} songs on YouTube Music, "
          f"{sum(x.startswith('NOT FOUND') for x in notes)} not found")
    entry["complete"] = True
    return len(entry["added"]), notes
