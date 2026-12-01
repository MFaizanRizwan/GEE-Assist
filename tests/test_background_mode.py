"""Running in the background: closing hides the window, finished work is announced, admins hear
about Pro requests, and the notifications can be turned off."""

from types import SimpleNamespace

import pytest
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QCloseEvent
from PyQt6.QtWidgets import QApplication, QWidget

from backend.dto.download_dto import JOB_COMPLETED, JOB_FAILED, JOB_RUNNING
from frontend import background, notification_settings
from frontend.notification_settings import PRO_REQUESTS, TASK_COMPLETION
from frontend.task_watchers import DownloadWatcher, ProRequestWatcher


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def settings_file(tmp_path, monkeypatch):
    path = tmp_path / "notifications.json"
    monkeypatch.setattr(notification_settings, "SETTINGS_FILE", path)
    return path


# ----------------------------------------------------------------------------- settings
def test_notifications_are_on_until_turned_off():
    assert notification_settings.load() == {notification_settings.RUN_IN_BACKGROUND: True,
                                            TASK_COMPLETION: True, PRO_REQUESTS: True}
    notification_settings.set_enabled(TASK_COMPLETION, False)
    assert not notification_settings.is_enabled(TASK_COMPLETION)
    assert notification_settings.is_enabled(PRO_REQUESTS)


def test_a_broken_settings_file_means_the_defaults(settings_file):
    settings_file.write_text("not json", encoding="utf-8")
    assert notification_settings.is_enabled(TASK_COMPLETION)


def test_an_unknown_notification_is_refused():
    with pytest.raises(ValueError):
        notification_settings.set_enabled("nope", True)


# ----------------------------------------------------------------------------- watchers
def _job(job_id, status, name="Sentinel-2_1_2", error=""):
    return SimpleNamespace(id=job_id, status=status, name=name, error=error)


class FakeFacade:
    def __init__(self):
        self.jobs = []

    def list_downloads(self):
        return list(self.jobs)

    def list_payments(self, *_args):
        return SimpleNamespace(items=[])


def test_download_watcher_announces_each_job_once_when_it_finishes(app):
    facade = FakeFacade()
    facade.jobs = [_job("old", JOB_COMPLETED), _job("a", JOB_RUNNING), _job("b", JOB_RUNNING)]
    watcher = DownloadWatcher(facade)
    done, failed = [], []
    watcher.completed.connect(lambda job: done.append(job.id))
    watcher.failed.connect(lambda job: failed.append(job.id))
    watcher.check()   # what was finished before it looked is not news
    facade.jobs = [_job("old", JOB_COMPLETED), _job("a", JOB_COMPLETED), _job("b", JOB_FAILED)]
    watcher.check()
    watcher.check()
    assert done == ["a"] and failed == ["b"]


def test_pro_watcher_only_announces_requests_it_has_not_seen(app):
    watcher = ProRequestWatcher(SimpleNamespace())
    news = []
    watcher.new_requests.connect(lambda payments: news.append([p.id for p in payments]))
    pay = lambda pid: SimpleNamespace(id=pid, is_pending=True)  # noqa: E731
    watcher._on_page(SimpleNamespace(items=[pay("1")]))               # already waiting at start
    watcher._on_page(SimpleNamespace(items=[pay("1"), pay("2")]))
    watcher._on_page(SimpleNamespace(items=[pay("2")]))
    assert news == [["2"]]


# ----------------------------------------------------------------------------- background mode
class FakeWindow(QWidget):
    finished = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, admin=False):
        super().__init__()
        self.analysis = SimpleNamespace(analysis_finished=self.finished, analysis_failed=self.failed)
        self.prediction = SimpleNamespace(prediction_ready=self.finished, prediction_failed=self.failed)
        self.downloads = SimpleNamespace(name="downloads page")
        self.admin = admin
        self.shown = []
        self.page = None

    def current_page(self):
        return self.page

    def is_admin(self):
        return self.admin

    def exit_app(self):
        pass

    def show_downloads(self):
        self.shown.append("downloads")

    def show_analysis(self):
        self.shown.append("analysis")

    def show_prediction(self):
        self.shown.append("prediction")

    def open_pro_payments(self):
        self.shown.append("payments")


@pytest.fixture
def mode(app, monkeypatch):
    window = FakeWindow()
    mode = background.BackgroundMode(window, FakeFacade())
    messages = []
    monkeypatch.setattr(mode.tray, "showMessage", lambda title, text, *a: messages.append((title, text)))
    monkeypatch.setattr(mode.tray, "isVisible", lambda: True)
    mode.messages = messages
    yield mode
    mode.dispose()
    window.deleteLater()


def test_closing_the_window_hides_it_and_says_the_app_still_runs(mode):
    mode._window.show()
    event = QCloseEvent()
    assert mode.close_to_background(event)
    assert not event.isAccepted() and not mode._window.isVisible()
    assert mode.messages == [(background.STILL_RUNNING_TITLE, background.STILL_RUNNING_TEXT)]
    mode.close_to_background(QCloseEvent())
    assert len(mode.messages) == 1   # said once


def test_the_app_keeps_running_with_no_window_shown(mode):
    assert not QApplication.instance().quitOnLastWindowClosed()


def test_a_finished_download_is_announced_in_the_background(mode):
    mode._download_completed(_job("a", JOB_COMPLETED, name="Landsat_1_2"))
    assert mode.messages == [("Download complete", "Landsat_1_2 has been downloaded.")]
    mode._on_message_clicked()
    QApplication.processEvents()
    assert mode._window.shown == ["downloads"]


def test_a_finished_analysis_is_announced(mode):
    mode._analysis_finished(SimpleNamespace(category="Vegetation", processes=["NDVI"]))
    mode._analysis_failed("Out of memory")
    assert mode.messages == [("Analysis complete", "Vegetation: NDVI is ready."), ("Analysis failed", "Out of memory")]


def test_nothing_is_announced_when_the_notifications_are_off(mode):
    notification_settings.set_enabled(TASK_COMPLETION, False)
    mode._download_completed(_job("a", JOB_COMPLETED))
    assert mode.messages == []


def test_nothing_is_announced_while_the_user_is_on_that_page(mode, monkeypatch):
    monkeypatch.setattr(mode, "in_background", lambda: False)
    mode._window.page = mode._window.downloads
    mode._download_completed(_job("a", JOB_COMPLETED))
    mode._window.page = mode._window.analysis
    mode._analysis_finished(SimpleNamespace(category="Water", processes=["NDWI"]))
    assert mode.messages == []


def test_a_task_is_announced_while_the_user_is_on_another_page(mode, monkeypatch):
    monkeypatch.setattr(mode, "in_background", lambda: False)
    mode._window.page = mode._window.analysis   # the window in front, on the Analysis page
    mode._download_completed(_job("a", JOB_COMPLETED, name="Landsat_1_2"))
    mode._window.page = mode._window.downloads
    mode._analysis_finished(SimpleNamespace(category="Water", processes=["NDWI"]))
    assert [title for title, _ in mode.messages] == ["Download complete", "Analysis complete"]


def test_a_task_is_announced_while_the_window_is_minimised(mode, monkeypatch):
    mode._window.page = mode._window.downloads   # its own page, but minimised
    monkeypatch.setattr(mode._window, "isMinimized", lambda: True)
    monkeypatch.setattr(mode._window, "isVisible", lambda: True)
    mode._download_completed(_job("a", JOB_COMPLETED))
    assert [title for title, _ in mode.messages] == ["Download complete"]


def test_pro_requests_are_not_announced_while_the_app_is_in_front(mode, monkeypatch):
    monkeypatch.setattr(mode, "in_background", lambda: False)
    mode._pro_requested([SimpleNamespace(full_name="A", username="a", method_label="x", amount_pkr=1)])
    assert mode.messages == []


def test_admins_hear_about_a_new_pro_request(mode):
    payment = SimpleNamespace(full_name="Ali Khan", username="ali", method_label="JazzCash", amount_pkr=1500)
    mode._pro_requested([payment])
    assert mode.messages == [("New Pro request",
                              "Ali Khan sent a JazzCash payment of PKR 1500 and is waiting for review.")]
    mode._on_message_clicked()
    QApplication.processEvents()
    assert mode._window.shown == ["payments"]


def test_pro_request_notifications_can_be_turned_off_on_their_own(mode):
    notification_settings.set_enabled(PRO_REQUESTS, False)
    mode._pro_requested([SimpleNamespace(full_name="", username="a", method_label="x", amount_pkr=1)] * 2)
    mode._download_completed(_job("a", JOB_COMPLETED))
    assert [title for title, _ in mode.messages] == ["Download complete"]


def test_the_tray_menu_toggles_the_saved_choice(mode):
    mode.notify_tasks.setChecked(False)
    assert not notification_settings.is_enabled(TASK_COMPLETION)
    mode.notify_tasks.setChecked(True)
    assert notification_settings.is_enabled(TASK_COMPLETION)


def test_the_pro_choice_is_only_offered_to_admins(mode):
    assert not mode.notify_pro.isVisible()
    mode.set_admin(True)
    assert mode.notify_pro.isVisible()
    mode.set_admin(False)


def test_signing_out_lets_closing_the_last_window_quit_again(app):
    mode = background.BackgroundMode(FakeWindow(), FakeFacade())
    mode.dispose()
    assert app.quitOnLastWindowClosed()


# ----------------------------------------------------------------------------- one copy at a time
def test_starting_the_app_again_shows_the_running_copy(app):
    import subprocess
    import sys
    import uuid

    from PyQt6.QtCore import QEventLoop, QTimer

    from frontend.single_instance import SingleInstance, ask_running_copy_to_show

    name = f"GEE-Assist-test-{uuid.uuid4().hex}"
    assert not ask_running_copy_to_show(name)   # nothing running yet
    instance = SingleInstance(name)
    shown = []
    loop = QEventLoop()
    instance.show_requested.connect(lambda: (shown.append(True), loop.quit()))
    second = subprocess.Popen(
        [sys.executable, "-c",
         "import sys; from PyQt6.QtCore import QCoreApplication; app = QCoreApplication([]); "
         "from frontend.single_instance import ask_running_copy_to_show; "
         f"sys.exit(0 if ask_running_copy_to_show({name!r}) else 1)"])
    QTimer.singleShot(10_000, loop.quit)
    loop.exec()
    assert second.wait(10) == 0 and shown == [True]
    instance.close()
    assert not ask_running_copy_to_show(name)   # quitting frees it for a restart


# ----------------------------------------------------------------------------- running in the background off
def test_with_running_in_the_background_off_closing_quits(mode, monkeypatch):
    quits = []
    monkeypatch.setattr(mode._window, "exit_app", lambda: quits.append(True))
    notification_settings.set_enabled(notification_settings.RUN_IN_BACKGROUND, False)
    mode._window.show()
    event = QCloseEvent()
    assert mode.close_to_background(event)
    assert quits == [True] and mode.messages == []


def test_without_a_tray_icon_closing_quits_rather_than_leaving_nothing_to_click(mode, monkeypatch):
    quits = []
    monkeypatch.setattr(mode._window, "exit_app", lambda: quits.append(True))
    monkeypatch.setattr(mode.tray, "isVisible", lambda: False)
    assert mode.close_to_background(QCloseEvent())
    assert quits == [True]


def test_the_tray_menu_turns_running_in_the_background_off(mode):
    mode.sync_checks()
    assert mode.run_in_background.isChecked()
    mode.run_in_background.setChecked(False)
    assert not notification_settings.is_enabled(notification_settings.RUN_IN_BACKGROUND)


class SettingsFacade:
    def __init__(self, admin=False):
        from backend.dto.settings_dto import AppSettingsDTO

        self.settings = AppSettingsDTO("my-gee-project-123", True, "AIza…1234", 7 * 86400)
        self.admin = admin

    def get_app_settings(self):
        return self.settings

    def get_current_user(self):
        return SimpleNamespace(is_admin=self.admin)

    def save_app_settings(self, _update):
        from backend.dto.validation_dto import ValidationDTO

        return ValidationDTO(is_valid=True, message="Saved.")


def test_settings_turn_running_in_the_background_off(app):
    from backend.dto.validation_dto import ValidationDTO
    from frontend.views.settings_dialog import SettingsDialog

    dialog = SettingsDialog(SettingsFacade())
    assert dialog.run_in_background.isChecked() and dialog.notify_tasks.isChecked()
    assert notification_settings.PRO_REQUESTS not in dialog.background_toggles   # not an admin
    dialog.run_in_background.setChecked(False)
    assert notification_settings.is_enabled(notification_settings.RUN_IN_BACKGROUND)   # not before Save
    dialog._on_saved(ValidationDTO(is_valid=True, message="Saved."))
    assert not notification_settings.is_enabled(notification_settings.RUN_IN_BACKGROUND)
    assert notification_settings.is_enabled(notification_settings.TASK_COMPLETION)


def test_settings_keep_a_choice_made_from_the_tray_meanwhile(app):
    from backend.dto.validation_dto import ValidationDTO
    from frontend.views.settings_dialog import SettingsDialog

    dialog = SettingsDialog(SettingsFacade(admin=True))
    assert notification_settings.PRO_REQUESTS in dialog.background_toggles
    notification_settings.set_enabled(notification_settings.TASK_COMPLETION, False)   # from the tray
    dialog._on_saved(ValidationDTO(is_valid=True, message="Saved."))
    assert not notification_settings.is_enabled(notification_settings.TASK_COMPLETION)


def test_the_first_run_does_not_show_the_background_choices(app):
    from frontend.views.settings_dialog import SettingsDialog

    dialog = SettingsDialog(SettingsFacade(), first_run=True)
    assert dialog.run_in_background.parent() is None
