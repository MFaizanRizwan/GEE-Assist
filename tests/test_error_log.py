"""Unexpected errors are explained on the page and written, with their cause, to a log file."""

import logging

from backend.exceptions import TerrainError
from frontend import error_log


def test_the_apps_own_errors_are_shown_as_they_are():
    assert error_log.error_text(TerrainError("The DEM has no elevation values."), "The DEM could not be processed.") \
        == "The DEM has no elevation values."


def test_an_unexpected_error_says_what_it_was_and_where_the_details_are():
    text = error_log.error_text(MemoryError("Unable to allocate 3.2 GiB"), "The DEM could not be processed.")
    assert text.startswith("The DEM could not be processed. (MemoryError: Unable to allocate 3.2 GiB)")
    assert str(error_log.LOG_FILE) in text
    long = error_log.error_text(ValueError("x" * 500), "Failed.")
    assert "…" in long and len(long) < 260 + len(str(error_log.LOG_FILE))


def test_errors_and_their_tracebacks_go_to_the_log_file(tmp_path, monkeypatch):
    monkeypatch.setattr(error_log, "LOG_FILE", tmp_path / "logs" / "gee-assist.log")
    monkeypatch.setattr(error_log, "_installed", False)
    root = logging.getLogger()
    before = list(root.handlers)
    try:
        error_log.install_error_log()
        try:
            raise ZeroDivisionError("division by zero in the contours")
        except ZeroDivisionError:
            logging.getLogger("frontend.workers.task_worker").exception("Background task failed")
        logging.getLogger("x").info("routine message")        # below WARNING: not written
        for handler in root.handlers:
            handler.flush()
        text = (tmp_path / "logs" / "gee-assist.log").read_text(encoding="utf-8")
        assert "Background task failed" in text and "ZeroDivisionError: division by zero in the contours" in text
        assert "Traceback" in text and "routine message" not in text
    finally:
        for handler in root.handlers[:]:
            if handler not in before:
                root.removeHandler(handler)
                handler.close()
