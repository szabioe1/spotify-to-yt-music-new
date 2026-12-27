import unittest

from spotify_to_yt_music_new import matching as m


def song(name, *artists, explicit=False, album="", duration=200):
    return dict(name=name, artists=list(artists), artist=" ".join(artists), explicit=explicit,
                album=album, duration=duration)


def result(title, *artists, video="v", kind="song", length="3:20", explicit=False, album=None):
    return dict(videoId=video, title=title, artists=[{"name": a} for a in artists], duration=length,
                resultType=kind, explicit=explicit, album=album and {"name": album})


class Acceptable(unittest.TestCase):
    CASES = [  # Spotify song, YouTube artists, YouTube title, acceptable
        (song("Exhibit C", "J A Y E L E C T R O N I C A"), "Jay Electronica", "Exhibit C", True),
        (song("Exhibit C", "Jay Electronica"), "Jay Electronica", "Exhibit A", False),
        (song("Song (Part II)", "X"), "X", "Song (Part III)", False),
        (song("Another Brick in the Wall, Pt. 2", "X"), "X", "Another Brick in the Wall (Part II)", True),
        (song("Heroes - 2017 Remaster", "X"), "X", "Heroes", True),
        (song("Dunaújj - Intro", "X"), "X", "Dunaújj (Intro)", True),
        (song("Cheap Thrills", "Sia"), "Sina", "Cheap Thrills", False),
        (song("Sun Is Shining", "Bob Marley & The Wailers"), "Bob Marley, The Wailers", "Sun Is Shining", True),
        (song("War", "Edwin Starr"), "Edwin Starr", "War (Re-Recorded)", False),
        (song("A New Kind Of Love - Demo", "Frou Frou"), "DJ", "Frou Frou - A New Kind Of Love (Demo) [639hz]", False),
        (song("Yo Voy", "Zion & Lennox"), "Zion y Lennox", "Yo Voy", True),
        (song("Love U", "X"), "X", "Love You", True),
        (song("Tha Patkányz - Természetesen", "3,14"), "Tha Patkányz", "Természetesen", True),
        (song("Tha Patkányz - Természetesen", "3,14"), "Tha Patkányz", "Tha Patkányz - Pipogya", False),
        (song("Black Sabbath", "Black Sabbath"), "Black Sabbath", "Black Sabbath - Black Sabbath", True),
        (song("Black Sabbath", "Black Sabbath"), "Black Sabbath", "Black Sabbath - Paranoid", False),
        (song("In My Room", "Frank Ocean"), "GIULIANO", "FRANK OCEAN - IN MY ROOM ( s l o w e d + r e v e r b )", False),
        (song("Hood Gone Love It", "Jay Rock"), "Up", "hood gone love it - jay rock (speed up)", False),
        (song("Numb", "Linkin Park"), "Linkin Park", "Faint", False),
        (song("Numb", "Linkin Park"), "Linkin Park", "Numb (Live)", False),
        (song("Numb - Live", "Linkin Park"), "Linkin Park", "Numb (Live)", True),
        (song("バス", "X"), "X", "パス", False),
        (song("バス", "X"), "X", "ﾊﾞｽ", True),
        (song("Beyoncé", "X"), "X", "Beyonce", True),
        (song("Hello", "!!!"), "Adele", "Hello", False),
        (song("Hello", "!!!"), "!!!", "Hello", True),
    ]

    def test_cases(self):
        for wanted, artists, title, expected in self.CASES:
            with self.subTest(song=wanted["name"], title=title):
                self.assertEqual(m.acceptable(m.as_credited(wanted, artists), artists, title), expected)


class Trusted(unittest.TestCase):
    CASES = [  # Spotify artist, YouTube artists, certain
        ("Air", "Air Supply", False), ("Air", "Air", True), ("Air", "Beck, Air", True), ("Air", "Beck & Air", True),
        ("Tyler, The Creator", "Tyler, The Creator, Kali Uchis", True), ("Bob Marley", "Bob Marley & The Wailers", True),
        ("Simon & Garfunkel", "Simon, Garfunkel", True), ("Florence + The Machine", "Florence and the Machine", True),
        ("Lil Nas X", "Lil Nas X, Billy Ray Cyrus", True),
    ]

    def test_cases(self):
        for artist, artists, expected in self.CASES:
            with self.subTest(artist=artist, artists=artists):
                self.assertEqual(m.trusted(song("Lost", artist), artists, "Lost"), expected)


class BestMatch(unittest.TestCase):
    wanted = song("Numb", "Linkin Park", explicit=True)

    def test_prefers_the_official_song(self):
        found = m.best_match([result("Linkin Park - Numb", "Fan", video="upload", kind="video"),
                              result("Numb", "Linkin Park", video="official", explicit=True)], self.wanted)
        self.assertEqual((found[0], found[2]), ("official", True))

    def test_no_match_is_better_than_a_wrong_one(self):
        self.assertIsNone(m.best_match([result("Faint", "Linkin Park")], self.wanted))

    def test_wrong_length_needs_checking_and_clips_are_ignored(self):
        self.assertFalse(m.best_match([result("Numb", "Linkin Park", length="4:20", explicit=True)], self.wanted)[2])
        self.assertIsNone(m.best_match([result("Numb", "Linkin Park", length="0:30")], self.wanted))


class ChangedRules(unittest.TestCase):
    wanted = song("Numb", "Linkin Park", explicit=True)

    def test_accepted_version_is_used_but_listed_to_check(self):
        live = [result("Numb (Live)", "Linkin Park", explicit=True)]
        self.assertIsNone(m.best_match(live, self.wanted))
        found = m.best_match(live, self.wanted, m.Rules(accept=frozenset({"live"})))
        self.assertEqual((found[0], found[2]), ("v", False))

    def test_blocked_words(self):
        boosted = [result("Numb (Bass Boosted)", "Linkin Park", explicit=True)]
        self.assertIsNotNone(m.best_match(boosted, self.wanted))
        self.assertIsNone(m.best_match(boosted, self.wanted, m.Rules(block=frozenset({"bass boosted"}))))

    def test_explicit_preference(self):
        clean = [result("Numb", "Linkin Park")]
        self.assertFalse(m.best_match(clean, self.wanted)[2])
        self.assertTrue(m.best_match(clean, self.wanted, m.Rules(explicit=False))[2])

    def test_changing_a_rule_searches_again(self):
        saved = ["v", "Linkin Park - Numb", True, m.DEFAULT.version]
        self.assertTrue(m.still_good(self.wanted, saved))
        self.assertFalse(m.still_good(self.wanted, saved, m.Rules(max_gap=5)))
        self.assertEqual(m.Rules(max_gap=5).version, m.Rules(max_gap=5).version)
