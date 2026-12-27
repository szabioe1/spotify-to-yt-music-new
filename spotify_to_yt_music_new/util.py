"""Stopping, retrying and error messages."""
import threading

stop = threading.Event()


class Stopped(Exception):
    pass


def pause(seconds):
    if stop.wait(seconds):
        raise Stopped


def explain(ex):
    if getattr(ex, "http_status", None) == 403:
        return "Spotify blocked this (not your playlist, or the app owner has no Premium)"
    if getattr(ex, "http_status", None) == 429:
        return f"Spotify is refusing requests for now. Try again in {asked_wait(ex) // 60 + 1} minute(s)."
    return str(ex)[:300] or type(ex).__name__


def asked_wait(ex):
    """Seconds a rate limited service asks to wait."""
    seconds = str((getattr(ex, "headers", None) or {}).get("Retry-After", ""))
    return int(seconds) if seconds.isdecimal() else 0


def retry(fn, *args, only=Exception, **kwargs):
    """only: the errors to try again after. Others may mean it worked, but the answer got lost."""
    for wait in (5, 20, 60, None):
        pause(0)
        try:
            return fn(*args, **kwargs)
        except Exception as ex:
            if (wait is None or not isinstance(ex, only) or asked_wait(ex) > 300
                    or getattr(ex, "http_status", None) in (400, 401, 403, 404)):
                raise
            wait = max(wait, asked_wait(ex))
            print(f"    problem ({str(ex)[:100]}), retrying in {wait}s")
            pause(wait)


def find_key(data, key):
    """First value stored under key, anywhere in nested YouTube replies."""
    if isinstance(data, dict):
        if key in data:
            return data[key]
        data = list(data.values())
    if isinstance(data, list):
        for item in data:
            found = find_key(item, key)
            if found is not None:
                return found
    return None


def find_all(data, keys):
    """Every value stored under one of the keys, in page order."""
    if isinstance(data, dict):
        for key, value in data.items():
            if key in keys:
                yield key, value
            yield from find_all(value, keys)
    elif isinstance(data, list):
        for item in data:
            yield from find_all(item, keys)
