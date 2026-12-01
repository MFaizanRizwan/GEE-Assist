"""Watch work that goes on while the window may be hidden, and say when something happens.

* ``DownloadWatcher`` polls the download jobs (an in-memory list, cheap to read) and emits
  ``completed`` / ``failed`` once per job when it reaches that state.
* ``ProRequestWatcher`` (administrators) asks the server for payments waiting for review now and
  then, and emits ``new_requests`` with the ones it had not seen. The ones already waiting when it
  starts are only remembered, not announced.
"""

from __future__ import annotations

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from backend.dto.download_dto import JOB_COMPLETED, JOB_FAILED
from backend.dto.payment_dto import PAYMENT_PENDING
from frontend.workers.task_worker import run_task

DOWNLOAD_POLL_MS = 2000
PRO_POLL_MS = 60_000


class DownloadWatcher(QObject):
    completed = pyqtSignal(object)   # DownloadJobDTO
    failed = pyqtSignal(object)      # DownloadJobDTO

    def __init__(self, facade, parent: QObject | None = None, interval_ms: int = DOWNLOAD_POLL_MS):
        super().__init__(parent)
        self._facade = facade
        self._status: dict[str, str] | None = None   # job id -> status last seen (None: not looked yet)
        self._timer = QTimer(self)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self.check)

    def start(self) -> None:
        self.check()   # the jobs as they are now: finished before we looked is not news
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def check(self) -> None:
        try:
            jobs = list(self._facade.list_downloads())
        except Exception:   # noqa: BLE001 - a watcher must never take the app down
            return
        first_look, seen = self._status is None, self._status or {}
        now = {job.id: job.status for job in jobs}
        if not first_look:
            for job in jobs:
                if seen.get(job.id) == job.status:
                    continue
                if job.status == JOB_COMPLETED:
                    self.completed.emit(job)
                elif job.status == JOB_FAILED:
                    self.failed.emit(job)
        self._status = now


class ProRequestWatcher(QObject):
    new_requests = pyqtSignal(list)   # PaymentDTOs waiting for review that were not seen before

    def __init__(self, facade, parent: QObject | None = None, interval_ms: int = PRO_POLL_MS):
        super().__init__(parent)
        self._facade = facade
        self._seen: set[str] | None = None
        self._busy = False
        self._timer = QTimer(self)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self.check)

    def start(self) -> None:
        self.check()
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def check(self) -> None:
        if self._busy:
            return
        self._busy = True
        run_task(self, self._facade.list_payments, PAYMENT_PENDING, 0, 50,
                 on_success=self._on_page, on_error=self._on_error)

    def _on_error(self, _exc: Exception) -> None:
        self._busy = False   # e.g. offline: try again next time, quietly

    def _on_page(self, page) -> None:
        self._busy = False
        pending = [payment for payment in getattr(page, "items", []) if payment.is_pending]
        ids = {payment.id for payment in pending}
        if self._seen is None:
            self._seen = ids
            return
        new = [payment for payment in pending if payment.id not in self._seen]
        self._seen |= ids
        if new:
            self.new_requests.emit(new)
