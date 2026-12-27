"""Picks the right song from search results. Title and artist decide; length only breaks ties."""
import difflib
import hashlib
import re
import sys
import unicodedata
from dataclasses import dataclass

# These versions are only picked when the Spotify song is that version too.
NEVER = {"instrumental", "karaoke", "cover", "nightcore", "slowed", "sped up", "speed up", "8d", "tribute",
         "reaction", "tutorial", "lesson", "live", "edit", "remix", "acoustic", "demo",
         "unplugged", "session", "sessions", "rehearsal", "clean", "censored", "acapella",
         "a cappella", "mashup", "snippet", "reverb", "chopped", "screwed", "re recorded",
         "rerecorded", "hz"}
SOMETIMES = {"mix", "extended"}
LIVE_ALBUM = re.compile(r"\blive (at|from|in|on)\b|\blive$|\bunplugged\b|[(\[]live\b", re.I)
MATCHER = 5       # raise this when matching changes, so older matches are searched again


@dataclass(frozen=True)
class Rules:
    """What the user can change about matching."""
    similarity: float = 0.84            # how alike the titles must be
    max_gap: float = 20                 # seconds of difference that still looks right
    explicit: bool = True               # mark clean versions of explicit songs as doubtful
    accept: frozenset = frozenset()     # versions to use when nothing better is found
    block: frozenset = frozenset()      # more versions to refuse

    @property
    def refused(self):
        return (NEVER | self.block) - self.accept

    @property
    def version(self):
        """Saved with every match, so changing a rule searches the songs again."""
        if self == Rules():
            return MATCHER
        parts = [self.similarity, self.max_gap, self.explicit, sorted(self.accept), sorted(self.block)]
        return f"{MATCHER}-{hashlib.sha256(repr(parts).encode()).hexdigest()[:8]}"


DEFAULT = Rules()


ACCENTS = re.compile("[\u0300-\u036f\u0591-\u05c7\u064b-\u065f\u0670]")      # Latin, Greek, Cyrillic, Hebrew, Arabic


def simple(text):
    """Lower case, no accents or punctuation. Marks that make another letter stay, as in Japanese."""
    text = unicodedata.normalize("NFKD", text.casefold().replace("&", " and "))
    text = unicodedata.normalize("NFC", ACCENTS.sub("", text))
    return " ".join(re.sub(r"['\u2019`]", "", text).translate(PUNCTUATION).split())


PUNCTUATION = {i: " " for i in range(sys.maxunicode)
               if unicodedata.category(chr(i))[0] in "PSZ" and chr(i) not in "'\u2019`"}


def title_forms(title, artists=""):
    """The title as written, without extras in brackets, and each part around a dash.
    In "Artist - Song" the artist's name is not a title.
    """
    bare = re.sub(r"[(\[{][^)\]}]*[)\]}]", " ", title)
    bare = re.sub(r"\s(feat|ft)\b.*$", " ", bare, flags=re.I)
    parts = re.split(r"\s+[-\u2013\u2014|]\s+", bare)
    names = {simple(a) for a in artists.split(", ")}
    for end in (0, -1):
        if len(parts) > 1 and simple(parts[end]) in names:
            parts.pop(end)
    return {f for f in map(simple, (title, bare, *parts)) if f}


def versions(title, rules=DEFAULT):
    """Words like live or remix, but only where they describe the version."""
    extras = " ".join(re.findall(r"[(\[{]([^)\]}]*)[)\]}]", title)
                      + re.split(r"\s+[-\u2013\u2014|]\s+", title)[1:])
    extras = re.sub(r"(?<=\b\w) (?=\w\b)", "", extras)      # "s l o w e d"
    words = f" {simple(extras)} "
    found = {v for v in NEVER | SOMETIMES | rules.block if f" {v} " in words}
    if re.search(r"\d ?hz\b", words):                       # "639hz"
        found.add("hz")
    if simple(re.sub(r"[(\[{][^)\]}]*[)\]}]", " ", title)).endswith(" remix"):
        found.add("remix")
    return found


PLAIN = set("remix mix version edit radio single album original official explicit dirty main full lp the a "
            "and of in from feat ft with remaster remastered studio recording audio video music hd".split())


def other_version(song, title):
    """True for a named version the Spotify song doesn't mention, like someone else's remix."""
    known = PLAIN | set(simple(" ".join([song["name"], song["album"], *song["artists"]])).split())
    extras = (re.findall(r"[(\[{]([^)\]}]*)[)\]}]", title)
              + re.split(r"\s+[-\u2013\u2014|]\s+", title)[1:])
    return any(re.search(r"\b(remix|mix|version|edit)\b", simple(e))
               and any(w not in known and not w.isdigit() for w in simple(e).split()) for e in extras)


# What may follow a dash without being part of the song's name.
VERSION_NOTE = re.compile(r"remaster|version|\bfeat|\bft\b|\bwith\b|\bfrom\b|soundtrack|single|album"
                          r"|mono|stereo|bonus|original|\b(19|20)\d\d\b", re.I)


def part_number(title):
    """2 for "Song (Part II)" and "Song, Pt. 2", None without a part."""
    found = re.search(r"\b(?:part|pt|vol|volume) (\d+|[ivx]+)\b", simple(title))
    roman = ["", "i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x"]
    return found and (str(roman.index(found[1])) if found[1] in roman else found[1].lstrip("0"))


def title_match(want, got, got_artists=""):
    """0 to 1. The first part of the wanted title is the song, the rest is its version."""
    if part_number(want) != part_number(got):
        return 0.0
    want, got = (re.sub(r"\b(part|pt|vol|volume)\b\.? *(\d+|[ivx]+)\b", "", t, flags=re.I)
                 if simple(t).split()[:1] not in (["part"], ["pt"], ["vol"], ["volume"]) else t
                 for t in (want, got))
    first, *rest = re.split(r"\s+-\s+", want)
    wanted = {simple(want)}
    if not rest or versions(want) or VERSION_NOTE.search(" ".join(rest)):
        wanted |= title_forms(first)
    best = 0.0
    for a in wanted - {""}:
        for b in title_forms(got, got_artists):
            score = difflib.SequenceMatcher(a=a, b=b).ratio()
            if re.findall(r"\d+", a) != re.findall(r"\d+", b):
                score -= 0.3
            ends = [re.search(r"\b(\w|[ivx]+)$", t) for t in (a, b)]        # Exhibit A, Part II
            if all(ends) and ends[0][0] != ends[1][0]:
                score -= 0.3
            best = max(best, score)
    return best


BETWEEN_ARTISTS = re.compile(r",\s+|\s+(?:[&+x]|and|y|feat\.?|ft\.?|with|vs\.?)\s+", re.I)


def same_artist(song, got_artists, got_title=""):
    """With a title, the artist may also be named there, or be part of a longer name."""
    def tight(name):                    # "The Wailers & X", "The Wailers, X" and "T h e ..." alike
        return re.sub(r"\band\b|\s", "", simple(name))

    def each(names):                    # whole names, so Air isn't Air Supply
        return f"|{'|'.join(simple(n) or n.strip() for n in BETWEEN_ARTISTS.split(names))}|"
    text = f" {simple(got_artists)} {simple(got_title)} " if got_title else ""
    names = [n for n in song["artists"] if n.strip()]
    theirs = [tight(got_artists), *map(tight, got_artists.split(", "))]
    return not names or any(
        each(n) in each(got_artists) or simple(n) and (f" {simple(n)} " in text or tight(n) in theirs)
        # small spelling differences, but only in long names: Sina isn't Sia
        or (len(tight(n)) >= 8 and any(difflib.SequenceMatcher(a=tight(n), b=a).ratio() > 0.8
                                       for a in theirs)) for n in names)


def other_script(a, b):
    """True when only one title is in Latin letters, so they can't be compared."""
    latin = [bool(re.search("[a-z]", simple(t))) for t in (a, b)]
    return latin[0] != latin[1]


def as_credited(song, artists):
    """Spotify sometimes has "Artist - Song" as the title, under another artist's name.
    Compares with that artist's song when the result is by them.
    """
    first, _, rest = song["name"].partition(" - ")
    if rest and simple(first) == simple(artists) and first not in song["artists"]:
        return {**song, "name": rest, "artists": [first]}
    return song


def acceptable(song, artists, title, rules=DEFAULT):
    return (title_match(song["name"], title, artists) >= rules.similarity and same_artist(song, artists, title)
            and not (versions(title, rules) & rules.refused) - versions(song["name"], rules))


def trusted(song, artists, title, rules=DEFAULT):
    """The right song, the right version, and from the artist rather than a re-upload."""
    return (acceptable(song, artists, title, rules) and versions(title, rules) == versions(song["name"], rules)
            and same_artist(song, artists) and not other_version(song, title))


def best_match(results, song, rules=DEFAULT):
    """Returns [videoId, matched title, looks_right] or None."""
    best, best_score, liked = None, 0, song
    for r in results:
        artists, title = ", ".join(a["name"] for a in r["artists"]), r["title"]
        song = as_credited(liked, artists)
        gap = None
        if re.fullmatch(r"\d+(:\d\d)+", r.get("duration") or ""):
            seconds = 0
            for part in r["duration"].split(":"):
                seconds = seconds * 60 + int(part)
            gap = abs(seconds - song["duration"])
            if seconds < song["duration"] / 2:      # a clip
                continue
        their_album = (r.get("album") or {}).get("name") or ""
        if (LIVE_ALBUM.search(their_album) and not LIVE_ALBUM.search(song["album"])
                and "live" not in versions(song["name"]) | rules.accept):
            continue
        good = acceptable(song, artists, title, rules)
        if not good and not (other_script(song["name"], title) and gap is not None and gap <= 2
                             and same_artist(song, artists, title)):
            continue
        odd = versions(title, rules) ^ versions(song["name"], rules)
        length = 0.5 if gap is None else max(0, 1 - gap / 30)
        album = simple(their_album) == simple(song["album"])
        censored = rules.explicit and song["explicit"] and r["resultType"] == "song" and not r.get("explicit")
        score = (3 * title_match(song["name"], title, artists) + 1.5 * length + 0.4 * album
                 + 1.2 * (r["resultType"] == "song") - 1.2 * (len(odd) + other_version(song, title))
                 - censored - 1.5 * (not same_artist(song, artists)))
        if best is None or score > best_score:
            best_score = score
            best = [r["videoId"], f"{artists} - {title}",
                    trusted(song, artists, title, rules) and not censored
                    and gap is not None and gap <= rules.max_gap]
    return best


def may_stay(song, saved, rules=DEFAULT):
    """Whether an older match is still allowed, for when a new search finds nothing."""
    if not saved or not saved[0]:
        return False
    artists, _, title = saved[1].partition(" - ")
    song = as_credited(song, artists)
    return acceptable(song, artists, title, rules) or (
        other_script(song["name"], title) and same_artist(song, artists, title))


def still_good(song, saved, rules=DEFAULT):
    """Whether a match saved earlier can be kept."""
    if saved and saved[3:] == ["skip"]:         # the user chose to leave this song out
        return True
    if not saved or not saved[0] or saved[3:] != [rules.version]:
        return False
    artists, _, title = saved[1].partition(" - ")
    song = as_credited(song, artists)
    return trusted(song, artists, title, rules) or saved[2] is False
