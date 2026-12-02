"""The app's log file, and error messages that say what actually went wrong.

The installed app has no console, so whatever was logged went nowhere: an unexpected failure
on someone's PC showed only "The DEM could not be processed." with no way to find out why.
Now warnings and errors, with their tracebacks, go to ``%APPDATA%\\GEE-Assist\\logs\\gee-assist.log``
(the project's ``workspace/logs`` when run from source), and an unexpected error's message on
the page names the error and points to that file.
"""

from __future__ import annotations

import logging
import sys
import threading
from logging.handlers import RotatingFileHandler

from backend.config.paths import DATA_ROOT
from backend.exceptions import GeeAssistError

LOG_FILE = DATA_ROOT / "workspace" / "logs" / "gee-assist.log"
_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
_installed = False


def install_error_log() -> None:
    """Write warnings, errors and uncaught exceptions to LOG_FILE (1 MB, and 3 older files)."""
    global _installed
    if _installed:
        return
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(LOG_FILE, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    except OSError:
        return   # no writable data folder: the app still runs, without a log
    handler.setLevel(logging.WARNING)
    handler.setFormatter(logging.Formatter(_FORMAT))
    root = logging.getLogger()
    root.addHandler(handler)
    if root.level > logging.WARNING or root.level == logging.NOTSET:
        root.setLevel(logging.WARNING)
    previous_hook = sys.excepthook

    def log_uncaught(kind, value, trace):
        logging.getLogger("gee-assist").error("Uncaught error", exc_info=(kind, value, trace))
        previous_hook(kind, value, trace)

    def log_thread(args):
        logging.getLogger("gee-assist").error(f"Uncaught error in thread {args.thread.name if args.thread else ''}",
                                              exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    sys.excepthook = log_uncaught
    threading.excepthook = log_thread
    _installed = True


def error_text(exc: BaseException, fallback: str) -> str:
    """What to show for a failure: the app's own explanation, or for an unexpected error, the
    fallback plus what the error was and where its details are."""
    if isinstance(exc, GeeAssistError):
        return str(exc)
    detail = " ".join(str(exc).split())
    if len(detail) > 160:
        detail = detail[:157] + "…"
    what = f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__
    return f"{fallback} ({what}). Details are in the log: {LOG_FILE}"
