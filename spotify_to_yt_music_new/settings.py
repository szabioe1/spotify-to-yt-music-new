"""Everything the user can customize. Saved as settings.json in the app's folder."""
import re

from .matching import Rules, simple
from .storage import data_dir, read_json, write_json

DEFAULTS = {
    # playlists
    "liked_name": "Liked songs (Spotify)",  # name of the playlist made from your liked songs
    "name_prefix": "",                      # put in front of every new playlist's name
    "privacy": "PRIVATE",                   # PRIVATE, UNLISTED or PUBLIC
    # matching
    "doubtful": "add",                      # add or skip songs that need checking
    "prefer_explicit": True,                # avoid clean versions of explicit songs
    "accept_versions": [],                  # e.g. ["live"]: use one when nothing better is found
    "block_words": [],                      # more versions to refuse, e.g. ["bass boosted"]
    "max_length_gap": 20,                   # seconds a match may differ before it needs checking
    "title_similarity": 0.84,               # 0.7 is loose, 1 is exact
    # technical
    "search_pause": 0,                      # seconds between songs; raise it if YouTube refuses searches
    "spotify_port": 8888,                   # port in the redirect URI
    # window colours
    "colors": {"background": "#161617", "surface": "#212123", "text": "#f5f5f7", "accent": "#4aa3ff"},
}
CHOICES = {"privacy": ("PRIVATE", "UNLISTED", "PUBLIC"), "doubtful": ("add", "skip")}
RANGES = {"max_length_gap": (1, 120), "title_similarity": (0.7, 1), "search_pause": (0, 60),
          "spotify_port": (1024, 65535)}


def check(data):
    """Returns complete settings, or raises ValueError naming the one that is wrong."""
    if not isinstance(data, dict):
        raise ValueError("Settings must be a JSON object")
    unknown = set(data) - set(DEFAULTS)
    if unknown:
        raise ValueError(f"Unknown setting: {', '.join(sorted(unknown))}")
    result = {**DEFAULTS, **data}
    for name, value in result.items():
        default, right = DEFAULTS[name], True
        if name in CHOICES:
            right = value in CHOICES[name]
        elif name in RANGES:
            low, high = RANGES[name]
            right = (isinstance(value, (int, float)) and not isinstance(value, bool) and low <= value <= high
                     and (name != "spotify_port" or isinstance(value, int)))
        elif isinstance(default, bool):
            right = isinstance(value, bool)
        elif isinstance(default, str):
            right = isinstance(value, str) and len(value) <= 100
        elif isinstance(default, list):
            right = isinstance(value, list) and len(value) <= 50 and all(
                isinstance(v, str) and simple(v) for v in value)
        elif name == "colors":
            if isinstance(value, dict) and {"left", "right"} & set(value):
                value = {}      # chosen for the first design, which had two halves
            right = isinstance(value, dict) and set(value) <= set(default) and all(
                isinstance(c, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", c) for c in value.values())
            if right:
                result[name] = {**default, **value}
        if not right:
            raise ValueError(f"This setting has a value that can't be used: {name.replace('_', ' ')}")
    if not result["liked_name"].strip():
        raise ValueError("The liked songs playlist needs a name")
    return result


def path():
    return data_dir() / "settings.json"


def load():
    try:
        return check(read_json(path(), {}))
    except ValueError as ex:
        raise ValueError(f"{ex}. Fix or delete {path()}") from None


def save(data):
    result = check(data)
    write_json(path(), result, indent=2)
    return result


def rules(settings):
    return Rules(similarity=settings["title_similarity"], max_gap=settings["max_length_gap"],
                 explicit=settings["prefer_explicit"],
                 accept=frozenset(map(simple, settings["accept_versions"])),
                 block=frozenset(map(simple, settings["block_words"])))
