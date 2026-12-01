"""Running in the background, and which notifications the user wants, kept in
``workspace/notifications.json``.

* ``run_in_background``: closing the window keeps GEE-Assist running in the notification area
  (system tray) instead of quitting.
* ``task_completion``: a download or an analysis finished (or failed) while GEE-Assist was in the
  background.
* ``pro_requests``: administrators only, a user asked for GEE-Assist Pro.

All are on unless the user turned them off (Options → Settings…, Options → Notifications, or the
tray icon's menu).
"""

from __future__ import annotations

import json
from pathlib import Path

from backend.config.paths import DATA_ROOT

SETTINGS_FILE = DATA_ROOT / "workspace" / "notifications.json"

RUN_IN_BACKGROUND = "run_in_background"
TASK_COMPLETION = "task_completion"
PRO_REQUESTS = "pro_requests"
DEFAULTS = {RUN_IN_BACKGROUND: True, TASK_COMPLETION: True, PRO_REQUESTS: True}


def load(path: Path | None = None) -> dict[str, bool]:
    """Every setting, with the default for any the file does not have (or no file at all)."""
    settings = dict(DEFAULTS)
    try:
        saved = json.loads(Path(path or SETTINGS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return settings
    if isinstance(saved, dict):
        settings.update({key: bool(saved[key]) for key in DEFAULTS if key in saved})
    return settings


def is_enabled(name: str, path: Path | None = None) -> bool:
    return load(path).get(name, True)


def set_enabled(name: str, on: bool, path: Path | None = None) -> None:
    if name not in DEFAULTS:
        raise ValueError(f"Unknown notification: {name!r}")
    settings = load(path)
    settings[name] = bool(on)
    path = Path(path or SETTINGS_FILE)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    except OSError:
        pass   # the choice holds for this session even if it cannot be saved
