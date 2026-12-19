"""Log for errors the code used to hide with `except: pass` (My Apps Phase 4).

One line per place and error type per session goes to
logs\\silent-errors.log. Nothing else changes: the code carries on exactly as
before. This module never raises.
"""
import os
import threading
import time

_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "logs")
_FILE = os.path.join(_DIR, "silent-errors.log")
_MAX_BYTES = 1_000_000
_LOCK = threading.Lock()
_SEEN = set()


def log(where: str, exc: BaseException = None) -> None:
    """Record a swallowed error once per place and error type per session."""
    try:
        name = type(exc).__name__ if exc is not None else "-"
        key = (where, name)
        with _LOCK:
            if key in _SEEN:
                return
            _SEEN.add(key)
            os.makedirs(_DIR, exist_ok=True)
            try:
                if os.path.getsize(_FILE) > _MAX_BYTES:
                    os.replace(_FILE, _FILE + ".old")
            except OSError:
                pass  # no file yet: nothing to rotate
            stamp = time.strftime("%d-%m-%y %H:%M:%S")
            with open(_FILE, "a", encoding="utf-8") as f:
                f.write(f"{stamp}  {where}  {name}: {exc}\n")
    except Exception:  # the logger itself must never break the app
        return
