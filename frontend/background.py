"""Keep GEE-Assist running in the background when its window is closed.

Closing the signed-in window (its X button or Alt+F4) hides it instead of quitting: the icon in the
notification area (system tray) stays, downloads and analyses carry on, and a notification says
when one finishes or fails. Clicking the icon (or a notification) brings the window back; its menu
turns the notifications on or off and quits the app for good. File → Exit (Ctrl+Q) still quits.

Running in the background can be turned off (Options → Settings…, or the tray icon's menu): closing
the window then quits the app, as File → Exit does.

A download, analysis or prediction is announced unless the user is looking at its own page: the
window hidden, minimised or behind another app, or showing a different page, all get the notification.

Administrators are also told when a user asks for GEE-Assist Pro while the window is in the
background. Which notifications are shown is kept in ``frontend.notification_settings``.
"""

from __future__ import annotations

from PyQt6 import sip
from PyQt6.QtCore import QObject, QTimer
from PyQt6.QtGui import QAction, QCloseEvent, QIcon
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from frontend import assets, notification_settings, palette, theme, theming
from frontend.notification_settings import PRO_REQUESTS, RUN_IN_BACKGROUND, TASK_COMPLETION
from frontend.task_watchers import DownloadWatcher, ProRequestWatcher

STILL_RUNNING_TITLE = "GEE-Assist is still running"
STILL_RUNNING_TEXT = ("Downloads and analyses carry on in the background. Click the GEE-Assist icon to "
                      "open it again, or right-click it to quit.")
RUN_IN_BACKGROUND_TEXT = "Keep running when the window is closed"
NOTIFY_TASKS_TEXT = "Notify when downloads and analyses finish"
NOTIFY_PRO_TEXT = "Notify about Pro requests"
MESSAGE_MS = 8000


def tray_available() -> bool:
    return QSystemTrayIcon.isSystemTrayAvailable()


class BackgroundMode(QObject):
    """The tray icon, the watchers and the notifications of one signed-in window."""

    def __init__(self, window, facade, parent: QObject | None = None):
        super().__init__(parent)
        self._window = window
        self._facade = facade
        self._told_still_running = False
        self._click_action = None   # what clicking the last notification does

        self.tray = QSystemTrayIcon(QIcon(str(assets.app_icon(palette.THEME))), self)
        self.tray.setToolTip("GEE-Assist")
        self.menu = QMenu()
        theming.styled(self.menu, lambda: theme.MENU_STYLE)
        self.open_action = QAction("Open GEE-Assist", self.menu)
        self.run_in_background = QAction(RUN_IN_BACKGROUND_TEXT, self.menu)
        self.notify_tasks = QAction(NOTIFY_TASKS_TEXT, self.menu)
        self.notify_pro = QAction(NOTIFY_PRO_TEXT, self.menu)
        for action in (self.run_in_background, self.notify_tasks, self.notify_pro):
            action.setCheckable(True)
        self.quit_action = QAction("Quit GEE-Assist", self.menu)
        self.menu.addAction(self.open_action)
        self.menu.addSeparator()
        self.menu.addAction(self.run_in_background)
        self.menu.addAction(self.notify_tasks)
        self.menu.addAction(self.notify_pro)
        self.menu.addSeparator()
        self.menu.addAction(self.quit_action)
        self.menu.aboutToShow.connect(self.sync_checks)
        self.tray.setContextMenu(self.menu)

        self.open_action.triggered.connect(self.show_window)
        self.quit_action.triggered.connect(window.exit_app)
        self.run_in_background.toggled.connect(
            lambda on: notification_settings.set_enabled(RUN_IN_BACKGROUND, on))
        self.notify_tasks.toggled.connect(lambda on: notification_settings.set_enabled(TASK_COMPLETION, on))
        self.notify_pro.toggled.connect(lambda on: notification_settings.set_enabled(PRO_REQUESTS, on))
        self.tray.activated.connect(self._on_activated)
        self.tray.messageClicked.connect(self._on_message_clicked)

        # ---- what is announced
        self.downloads = DownloadWatcher(facade, self)
        self.downloads.completed.connect(self._download_completed)
        self.downloads.failed.connect(self._download_failed)
        window.analysis.analysis_finished.connect(self._analysis_finished)
        window.analysis.analysis_failed.connect(self._analysis_failed)
        window.prediction.prediction_ready.connect(self._prediction_finished)
        window.prediction.prediction_failed.connect(self._prediction_failed)
        self.pro_requests = ProRequestWatcher(facade, self)
        self.pro_requests.new_requests.connect(self._pro_requested)

        self.set_admin(window.is_admin())
        self.sync_checks()
        self.downloads.start()
        self.tray.show()
        app = QApplication.instance()
        if app is not None:   # the hidden window must not count as "the last window closed"
            app.setQuitOnLastWindowClosed(False)

    # ------------------------------------------------------------- lifecycle
    def set_admin(self, admin: bool) -> None:
        self.notify_pro.setVisible(admin)
        if admin:
            self.pro_requests.start()
        else:
            self.pro_requests.stop()

    def dispose(self) -> None:
        """Signed out or quitting: the icon goes, and closing the sign-in window quits again."""
        self.downloads.stop()
        self.pro_requests.stop()
        self.tray.hide()
        app = QApplication.instance()
        if app is not None:
            app.setQuitOnLastWindowClosed(True)
        self.menu.deleteLater()
        self.deleteLater()

    def sync_checks(self) -> None:
        settings = notification_settings.load()
        for action, name in ((self.run_in_background, RUN_IN_BACKGROUND), (self.notify_tasks, TASK_COMPLETION),
                             (self.notify_pro, PRO_REQUESTS)):
            action.blockSignals(True)
            action.setChecked(settings[name])
            action.blockSignals(False)

    # ------------------------------------------------------------- the window
    def close_to_background(self, event: QCloseEvent) -> bool:
        """The user closed the window: hide it instead (True: the close event is dealt with).

        With running in the background turned off, the app quits (the close event is ignored and
        the quit closes the window again, for good): the tray otherwise keeps the app alive. So
        does it when there is no tray icon to bring the window back with."""
        event.ignore()
        if not notification_settings.is_enabled(RUN_IN_BACKGROUND) or not self.tray.isVisible():
            self._window.exit_app()
            return True
        self._window.hide()
        if not self._told_still_running:
            self._told_still_running = True
            self._click_action = None
            self.tray.showMessage(STILL_RUNNING_TITLE, STILL_RUNNING_TEXT,
                                  QSystemTrayIcon.MessageIcon.Information, MESSAGE_MS)
        return True

    def show_window(self) -> None:
        window = self._window
        if sip.isdeleted(window):
            return
        if window.isMinimized() or not window.isVisible():
            window.showMaximized()
        window.raise_()
        window.activateWindow()

    def in_background(self) -> bool:
        window = self._window
        return not window.isVisible() or window.isMinimized() or not window.isActiveWindow()

    def looking_at(self, page) -> bool:
        """True while the user sees ``page`` (any page, when None) in the window in front."""
        if self.in_background():
            return False
        return page is None or self._window.current_page() is page

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.show_window()

    def _on_message_clicked(self) -> None:
        self.show_window()
        action, self._click_action = self._click_action, None
        if action is not None:
            QTimer.singleShot(0, action)   # e.g. a modal dialog: not from inside the tray's signal

    # ------------------------------------------------------------- notifications
    def notify(self, setting: str, title: str, text: str, on_click=None, error: bool = False,
               page=None) -> bool:
        """Show a notification if the user wants this kind and is not already looking at it: the
        window is in the background, or (given the ``page`` it belongs to) shows another page."""
        if not notification_settings.is_enabled(setting) or self.looking_at(page):
            return False
        self._click_action = on_click
        icon = QSystemTrayIcon.MessageIcon.Warning if error else QSystemTrayIcon.MessageIcon.Information
        self.tray.showMessage(title, text, icon, MESSAGE_MS)
        return True

    def _download_completed(self, job) -> None:
        self.notify(TASK_COMPLETION, "Download complete", f"{job.name} has been downloaded.",
                    self._window.show_downloads, page=self._window.downloads)

    def _download_failed(self, job) -> None:
        reason = f" {job.error}" if job.error else ""
        self.notify(TASK_COMPLETION, "Download stopped", f"{job.name} could not be downloaded.{reason}",
                    self._window.show_downloads, error=True, page=self._window.downloads)

    def _analysis_finished(self, result) -> None:
        processes = ", ".join(getattr(result, "processes", []) or [])
        what = f"{result.category}: {processes}" if processes else str(getattr(result, "category", "Analysis"))
        self.notify(TASK_COMPLETION, "Analysis complete", f"{what} is ready.", self._window.show_analysis,
                    page=self._window.analysis)

    def _analysis_failed(self, message: str) -> None:
        self.notify(TASK_COMPLETION, "Analysis failed", message or "The analysis could not be run.",
                    self._window.show_analysis, error=True, page=self._window.analysis)

    def _prediction_finished(self, result) -> None:
        best = getattr(result, "best", None)
        text = f"Best model: {best.label}." if best is not None else "The results are ready."
        self.notify(TASK_COMPLETION, "Prediction complete", text, self._window.show_prediction,
                    page=self._window.prediction)

    def _prediction_failed(self, message: str) -> None:
        self.notify(TASK_COMPLETION, "Prediction failed", message or "The prediction could not be run.",
                    self._window.show_prediction, error=True, page=self._window.prediction)

    def _pro_requested(self, payments: list) -> None:
        if len(payments) == 1:
            payment = payments[0]
            who = payment.full_name or (f"@{payment.username}" if payment.username else "A user")
            text = (f"{who} sent a {payment.method_label} payment of PKR {payment.amount_pkr} "
                    "and is waiting for review.")
        else:
            text = f"{len(payments)} new Pro requests are waiting for review."
        self.notify(PRO_REQUESTS, "New Pro request", text, self._window.open_pro_payments)
