"""The app updates itself: download the new Setup, check it, run it over the installed app."""

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

httpx = pytest.importorskip("httpx")

from backend.business.update import AppUpdater, is_newer, same_version  # noqa: E402
from backend.business.update import app_updater as module  # noqa: E402
from backend.exceptions import UpdateError  # noqa: E402

RELEASE = b"MZ" + b"\0" * 1_200_000 + b"setup 1.2.0"
ROOT = Path(__file__).resolve().parents[1]


def _installed(tmp_path, name="GEE-Assist.exe") -> Path:
    folder = tmp_path / "Programs" / "GEE Assist"
    folder.mkdir(parents=True)
    exe = folder / name
    exe.write_bytes(b"MZ old version")
    (folder / "_internal").mkdir()
    return exe


def _server(body: bytes = RELEASE, content_type="application/octet-stream", status=200):
    def handler(request):
        return httpx.Response(status, content=body, headers={"content-type": content_type,
                                                             "content-length": str(len(body))})
    return httpx.Client(transport=httpx.MockTransport(handler))


def _updater(tmp_path, exe, version="1.2.0.0", body=RELEASE, launched=None, **kw):
    return AppUpdater(executable=exe, frozen=True, http=_server(body, **kw), version_of=lambda path: version,
                      download_root=tmp_path / "temp", launch=(launched.append if launched is not None else None))


def _app_files(exe):
    return sorted(p.name for p in exe.parent.iterdir())


@pytest.fixture(autouse=True)
def plenty_of_space(monkeypatch):
    """The tests' folders get plenty of free space (the real check needs gigabytes)."""
    real = shutil.disk_usage
    monkeypatch.setattr(shutil, "disk_usage", lambda path: real(path)._replace(free=50_000_000_000))


def test_versions_compare_by_number():
    assert is_newer("1.10.0", "1.9.3") and is_newer("v2.0", "1.99.99") and not is_newer("1.0.0", "1.0")
    assert same_version("1.2", "1.2.0") and same_version("1.2.0.0", "1.2.0") and not same_version("1.2.1", "1.2.0")


def test_download_checks_the_setup_and_runs_it_over_the_installed_app(tmp_path):
    exe = _installed(tmp_path)
    launched, seen = [], []
    updater = _updater(tmp_path, exe, launched=launched)
    setup = updater.download("https://example.test/GEE-Assist-Setup-1.2.0.exe", "1.2.0",
                             sha256=hashlib.sha256(RELEASE).hexdigest(), progress=lambda d, t: seen.append((d, t)))
    assert setup == tmp_path / "temp" / "GEE-Assist-update" / "GEE-Assist-Setup-1.2.0.exe"
    assert seen[-1] == (len(RELEASE), len(RELEASE))
    assert _app_files(exe) == ["GEE-Assist.exe", "_internal"]          # nothing in the app's folder yet
    assert updater.install(setup) == "installing"
    command = launched[0]
    assert command[0] == str(setup)
    assert {"/VERYSILENT", "/SUPPRESSMSGBOXES", "/RELAUNCH=1", "/CURRENTUSER", f"/DIR={exe.parent}"} <= set(command)
    updater.cleanup()                                                    # the next start
    assert not setup.exists() and exe.exists()


def test_an_install_shared_by_all_users_asks_the_setup_for_administrator_rights(tmp_path, monkeypatch):
    exe = _installed(tmp_path)
    updater = _updater(tmp_path, exe)
    monkeypatch.setattr(AppUpdater, "folder_writable", lambda self: False)
    command = updater.setup_command(tmp_path / "GEE-Assist-Setup-1.2.0.exe")
    assert "/ALLUSERS" in command and "/CURRENTUSER" not in command


def test_a_web_page_link_is_recognised_and_nothing_changes(tmp_path):
    exe = _installed(tmp_path)
    page = _updater(tmp_path, exe, body=b"<html>releases</html>", content_type="text/html")
    with pytest.raises(UpdateError) as caught:
        page.download("https://github.com/org/gee-assist/releases/latest", "1.2.0")
    assert caught.value.web_page
    assert _app_files(exe) == ["GEE-Assist.exe", "_internal"]
    assert not list((tmp_path / "temp" / "GEE-Assist-update").iterdir())


def test_a_damaged_download_is_refused(tmp_path):
    exe = _installed(tmp_path)
    with pytest.raises(UpdateError, match="SHA-256 does not match"):
        _updater(tmp_path, exe).download("https://example.test/x.exe", "1.2.0", sha256="0" * 64)
    with pytest.raises(UpdateError, match="too small"):
        _updater(tmp_path, exe, body=b"MZ tiny").download("https://example.test/x.exe", "1.2.0")
    assert not list((tmp_path / "temp" / "GEE-Assist-update").iterdir())   # the failed downloads are gone


def test_the_wrong_version_is_refused(tmp_path):
    exe = _installed(tmp_path)
    with pytest.raises(UpdateError, match="version 1.0.0, not 1.2.0"):   # e.g. built without raising the number
        _updater(tmp_path, exe, version="1.0.0.0").download("https://example.test/x.exe", "1.2.0")
    with pytest.raises(UpdateError, match="not a GEE-Assist Setup"):      # no version at all
        _updater(tmp_path, exe, version="").download("https://example.test/x.exe", "1.2.0")
    assert not list((tmp_path / "temp" / "GEE-Assist-update").iterdir())


def test_a_download_can_be_cancelled(tmp_path):
    exe = _installed(tmp_path)
    with pytest.raises(UpdateError, match="cancelled"):
        _updater(tmp_path, exe).download("https://example.test/x.exe", "1.2.0", cancelled=lambda: True)
    assert not list((tmp_path / "temp" / "GEE-Assist-update").iterdir())


def test_a_full_drive_is_reported_before_downloading(tmp_path, monkeypatch):
    exe = _installed(tmp_path)
    real = shutil.disk_usage
    monkeypatch.setattr(shutil, "disk_usage", lambda path: real(path)._replace(free=200_000_000))
    with pytest.raises(UpdateError, match="Not enough free space"):
        _updater(tmp_path, exe).download("https://example.test/x.exe", "1.2.0")
    assert not list((tmp_path / "temp" / "GEE-Assist-update").iterdir())


def test_a_setup_that_cannot_start_changes_nothing(tmp_path):
    exe = _installed(tmp_path)
    setup = tmp_path / "GEE-Assist-Setup-1.2.0.exe"
    setup.write_bytes(RELEASE)

    def refuse(command):
        raise OSError("blocked")

    updater = AppUpdater(executable=exe, frozen=True, download_root=tmp_path / "temp", launch=refuse)
    with pytest.raises(UpdateError, match="Nothing was changed"):
        updater.install(setup)
    assert exe.read_bytes() == b"MZ old version"


def test_running_from_source_never_installs_anything(tmp_path):
    updater = AppUpdater(executable=Path(sys.executable), frozen=False, launch=lambda c: pytest.fail("launched"))
    assert not updater.can_self_update()
    with pytest.raises(UpdateError):
        updater.install(tmp_path / "x.exe")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows file properties")
def test_the_version_is_read_from_a_programs_file_properties():
    version = module.file_version(Path(sys.executable))                 # python.exe carries one
    assert version.startswith(f"{sys.version_info.major}.{sys.version_info.minor}.")
    assert module.file_version(ROOT / "main.py") == ""                   # a file without one


def test_main_reports_its_version_without_starting_the_app(tmp_path):
    report = tmp_path / "v.txt"
    subprocess.run([sys.executable, str(ROOT / "main.py"), "--write-version", str(report)], cwd=ROOT, timeout=60,
                   check=True)
    from backend.config.version import APP_VERSION

    assert report.read_text(encoding="utf-8") == APP_VERSION


def test_the_installer_waits_for_the_app_and_reopens_it():
    """The Setup script and the app agree on the mutex, and the update options the updater uses exist."""
    script = (ROOT / "installer" / "GEE-Assist.iss").read_text(encoding="utf-8")
    main = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "AppMutex = 'GEE-Assist-Running'" in script and 'APP_MUTEX = "GEE-Assist-Running"' in main
    assert "{param:RELAUNCH|0}" in script and "Check: Relaunch" in script
    assert "VersionInfoVersion={#AppVersion}" in script                  # what the updater checks
    assert "PrivilegesRequired=lowest" in script and "commandline" in script   # /CURRENTUSER and /ALLUSERS
    assert 'Name: "{app}\\_internal"' in script                         # old program files never linger


# ------------------------------------------------------------------ the window
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="module")
def qt_app():
    """One application for the window tests, kept alive while they run (a discarded one is
    destroyed at once, taking its windows down with it)."""
    pytest.importorskip("PyQt6")
    from PyQt6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_a_required_update_offers_no_later(qt_app):
    from unittest.mock import MagicMock

    from backend.dto.version_dto import AppVersionDTO
    from frontend.views import update_dialog

    facade = MagicMock()
    facade.can_self_update.return_value = True
    forced = update_dialog.UpdateDialog(AppVersionDTO("9.0.0", "9.0.0", "https://x/Setup.exe", force_update=True,
                                                      update_available=True), facade)
    assert forced.later_button.text() == "Quit GEE-Assist" and "must be updated" in forced.windowTitle() + \
        forced.findChildren(type(forced.status))[0].text()
    optional = update_dialog.UpdateDialog(AppVersionDTO("9.0.0", "1.0.0", "https://x/Setup.exe",
                                                        update_available=True), facade)
    assert optional.later_button.text() == "Later"


def test_the_dialog_downloads_starts_the_setup_and_closes_the_app(qt_app, monkeypatch, tmp_path):
    from unittest.mock import MagicMock

    from backend.dto.version_dto import AppVersionDTO
    from frontend.views import update_dialog

    def run_now(owner, fn, *args, on_success=None, on_error=None):
        try:
            result = fn(*args)
        except Exception as exc:  # noqa: BLE001
            on_error(exc)
        else:
            on_success(result)

    quit_calls = []
    monkeypatch.setattr(update_dialog, "run_task", run_now)
    monkeypatch.setattr(update_dialog.QTimer, "singleShot", lambda ms, fn: quit_calls.append(fn))
    facade = MagicMock()
    facade.can_self_update.return_value = True
    facade.download_update.return_value = tmp_path / "GEE-Assist-Setup-1.2.0.exe"
    facade.install_update.return_value = "installing"
    dialog = update_dialog.UpdateDialog(AppVersionDTO("1.2.0", "1.0.0", "https://x/Setup.exe",
                                                      update_available=True), facade)
    dialog.update_button.click()
    assert dialog.state == "done" and "reopens" in dialog.status.text()
    facade.install_update.assert_called_once_with(tmp_path / "GEE-Assist-Setup-1.2.0.exe")
    assert quit_calls == [update_dialog.QApplication.quit]            # the app closes for the Setup
    facade.download_update.side_effect = module.UpdateError("The download failed (HTTP 404).")
    again = update_dialog.UpdateDialog(AppVersionDTO("1.2.0", "1.0.0", "https://x/Setup.exe",
                                                     update_available=True), facade)
    again.update_button.click()
    assert again.state == "failed" and "current version still works" in again.status.text()
    assert again.update_button.text() == "Try again"
