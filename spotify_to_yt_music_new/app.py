"""Everything the window can show or do. The page only talks to this."""
import re
import threading
import time
import webbrowser

from . import settings as settings_file
from . import spotify, storage, youtube
from .copying import copy_playlist, load_state, save_state, write_report
from .util import Stopped, explain, stop


class App:
    def __init__(self):
        self.lock = threading.RLock()
        self.settings = settings_file.load()
        self.sp = self.yt = None
        self.jobs = {}
        self.busy, self.message = False, ""
        self.accounts = {n: dict(state="off", name="", error="") for n in ("sp", "yt")}
        self.cancels = {n: threading.Event() for n in ("sp", "yt")}
        self.firefox = bool(youtube.firefox_cookie_files())
        self.last_seen = time.time()
        if spotify.has_login():
            self.login("sp")
        if youtube.has_login():
            self.login("yt")

    def view(self):
        with self.lock:
            return dict(
                spotify=self.accounts["sp"], youtube=self.accounts["yt"], firefox=self.firefox,
                redirect=spotify.redirect_uri(self.settings), client_id=spotify.client_id(),
                settings=self.settings, defaults=settings_file.DEFAULTS, folder=str(storage.data_dir()),
                busy=self.busy, stopping=self.busy and stop.is_set(), message=self.message,
                jobs=[{k: v for k, v in j.items() if k not in ("fetch", "desc")} for j in self.jobs.values()])

    def login(self, which, before=None):
        account = self.accounts[which]
        if account["state"] == "wait" or self.busy:
            return
        account.update(state="wait", error="")
        cancel = self.cancels[which] = threading.Event()

        def run():
            try:
                if before:
                    before(cancel)
                if which == "sp":
                    client, name = spotify.connect(self.settings, cancel)
                    jobs = self.prepare(spotify.get_jobs(client, name, self.settings["liked_name"]))
                else:
                    client, name = youtube.connect()
                with self.lock:
                    if cancel.is_set():
                        raise RuntimeError("")
                    setattr(self, which, client)
                    if which == "sp":
                        self.jobs = jobs
                    account.update(state="on", name=name)
            except Exception as ex:
                account.update(state="off", error="" if cancel.is_set() else explain(ex))
        threading.Thread(target=run, daemon=True).start()

    def logging_in(self):
        return any(a["state"] == "wait" for a in self.accounts.values())

    @staticmethod
    def recall(job, state):
        """Fills in what was copied before."""
        old = state["playlists"].get(job["key"], {})
        job.update(copied=len(old.get("added", [])), complete=bool(old.get("complete")))
        return old

    def prepare(self, jobs):
        state = load_state()
        for job in jobs:
            old = self.recall(job, state)
            job.update(phase="idle", n=0, of=0, error="", notes=old.get("notes", []) if job["complete"] else [])
            if job["copied"]:
                job["phase"] = "done" if job["complete"] else "stopped"
        return {job["key"]: job for job in jobs}

    def logout(self, which):
        if self.busy:
            return
        with self.lock:
            if which == "sp":
                spotify.forget()
                self.jobs = {}
            else:
                storage.forget_login("youtube")
            setattr(self, which, None)
            self.accounts[which].update(state="off", name="", error="")

    def change_settings(self, changes):
        with self.lock:
            if self.busy:
                raise ValueError("Wait until copying is finished, then change the settings.")
            self.settings = settings_file.save({**self.settings, **changes})
            if "liked" in self.jobs:
                self.jobs["liked"]["name"] = self.settings["liked_name"]

    def start(self, keys, fresh):
        with self.lock:
            jobs = [j for k, j in self.jobs.items() if k in set(keys)]
            if self.busy or not jobs or not self.yt or not self.sp:
                return
            lock = None
            try:
                lock = storage.lock_copying()
                state = load_state()
            except Exception as ex:
                if lock:
                    lock.close()
                self.message = explain(ex)
                return
            self.busy = True
            for job in jobs:
                job.update(phase="waiting", n=0, of=0, error="", notes=[])
        threading.Thread(target=self.copy, args=(lock, jobs, state, fresh), daemon=True).start()

    def copy(self, lock, jobs, state, fresh):
        try:
            with lock:
                try:
                    self.copy_all(jobs, state, fresh)
                finally:
                    save_state(state)
                    write_report(state)
        except Stopped:
            self.message = "Stopped. Copy again to continue where you left off."
        except Exception as ex:
            self.message = f"Copying stopped: {explain(ex)}"
        finally:
            for job in jobs:
                if job["phase"] not in ("done", "failed"):
                    self.recall(job, state)
                    job["phase"] = "stopped"
            with self.lock:
                stop.clear()        # or the next login would stop too
                self.busy = False

    def copy_all(self, jobs, state, fresh):
        good = bad = check = 0
        for n, job in enumerate(jobs, 1):
            self.message = f"Copying playlist {n} of {len(jobs)}"
            job["phase"] = "reading"

            def progress(i, total, phase, job=job):
                job.update(phase=phase, n=i, of=total)
            try:
                rows = list(job["fetch"]())
                if fresh and job["complete"]:       # not before reading worked
                    state["playlists"].pop(job["key"], None)
                _, job["notes"] = copy_playlist(self.yt, state, job, rows, self.settings, progress)
                job["phase"] = "done"
                good += 1
                check += len(job["notes"])
            except Stopped:
                raise
            except Exception as ex:
                job.update(phase="failed", error=explain(ex))
                bad += 1
            self.recall(job, state)
            save_state(state)
        self.message = f"{good} playlist{'' if good == 1 else 's'} copied."
        if check:
            self.message += f" {check} song{'' if check == 1 else 's'} to check."
        if bad:
            self.message += f" {bad} failed."

    def do(self, action, data):
        if action == "spotify":
            cid = str(data.get("client_id", "")).strip()
            if len(cid) != 32 or not set(cid.lower()) <= set("0123456789abcdef"):
                raise ValueError("That Client ID doesn't look right.")
            if self.accounts["sp"]["state"] == "off":
                spotify.save_client_id(cid)
                self.login("sp")
        elif action == "youtube":
            self.login("yt", lambda cancel: youtube.save(youtube.browser_login(cancel)))
        elif action == "firefox":
            self.login("yt", lambda cancel: youtube.save(youtube.firefox_login(cancel)))
        elif action == "headers":
            try:
                headers = youtube.parse_headers(str(data.get("raw", "")).strip())
            except Exception:
                raise ValueError("Those aren't the right headers. Copy the request headers, not "
                                 "the response, of a POST request while logged in.") from None
            youtube.save(headers)
            self.login("yt")
        elif action == "cancel" and data.get("which") in self.cancels:
            self.cancels[data["which"]].set()
        elif action == "logout" and data.get("which") in self.accounts:
            self.logout(data["which"])
        elif action == "settings":
            self.change_settings(data)
        elif action == "start":
            self.start(data.get("keys", []), bool(data.get("fresh")))
        elif action == "stop":
            with self.lock:
                if self.busy:
                    stop.set()
        elif action == "seen" and not self.busy:
            self.message = ""
        elif action == "dashboard":
            webbrowser.open("https://developer.spotify.com/dashboard")
        elif action == "listen" and re.fullmatch(r"[\w-]{5,20}", str(data.get("video")), re.A):
            webbrowser.open(youtube.song_url(data["video"]))
        elif action == "folder":
            webbrowser.open(storage.data_dir().as_uri())
