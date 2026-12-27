"""Command line. Without a command it opens the window."""
import argparse
import sys

from . import __version__, settings, spotify, storage, youtube
from .copying import copy_playlist, load_state, report_file, save_state, write_report
from .util import explain

HELP = """Copy Spotify liked songs and playlists to YouTube Music.

  spotify-to-yt-music-new                       open the window
  spotify-to-yt-music-new list                  show your playlists
  spotify-to-yt-music-new copy                  copy everything
  spotify-to-yt-music-new copy --only "Mix"     copy one playlist
  spotify-to-yt-music-new logout                delete the saved logins from this computer

list and copy need both accounts connected in the window once.
Safe to stop and run again: it continues where it left off."""


def copy(args):
    options = settings.load()
    sp, me = spotify.connect(options)
    jobs = spotify.get_jobs(sp, me, options["liked_name"])
    if args.only:
        jobs = [j for j in jobs if j["name"].strip().lower() == args.only.strip().lower()]
        if not jobs:
            print("No playlist with that name. Run 'spotify-to-yt-music-new list' to see the names.")
            return 1
    if args.command == "list":
        for j in jobs:
            print(j["name"] + ("" if j["mine"] else "   (not yours, may be blocked)"))
        return 0
    (yt, _), failed = youtube.connect(), []
    with storage.lock_copying():
        state = load_state()
        for n, j in enumerate(jobs, 1):
            print(f"[{n}/{len(jobs)}] {j['name']}")
            try:
                copy_playlist(yt, state, j, list(j["fetch"]()), options)
            except Exception as ex:
                print(f"    FAILED: {explain(ex)}")
                failed.append(j["name"])
            save_state(state)
            write_report(state)
    print(f"\nFinished: {len(jobs) - len(failed)} of {len(jobs)} copied. See {report_file()}")
    if failed:
        print("Failed (run again to retry): " + ", ".join(failed))
    return 1 if failed else 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="spotify-to-yt-music-new", description=HELP,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", nargs="?", default="window", choices=["window", "copy", "list", "logout"])
    parser.add_argument("--only", metavar="NAME", help="with copy: just the playlist with this name")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)
    storage.remove_leftovers()
    if args.command == "logout":
        for name in ("spotify", "youtube"):
            storage.forget_login(name)
        print("Saved logins deleted from this computer.")
        return 0
    if args.command == "window":
        from .window import run_window
        run_window()
        return 0
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace")        # song titles a console can't show
    return copy(args)


def run():
    try:
        return main()
    except KeyboardInterrupt:
        print("\nStopped. Run the same command again to continue.")
        return 1
    except Exception as ex:
        if sys.stdout is None and sys.platform == "win32":      # started without a console
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, str(ex), "spotify-to-yt-music-new couldn't start", 16)
        else:
            print(f"spotify-to-yt-music-new: {explain(ex)}", file=sys.stderr)
        return 1
