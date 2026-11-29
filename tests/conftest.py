"""Shared test set-up."""

import os

# The tests run in the light theme, whatever theme is saved on this computer.
os.environ.setdefault("GEE_ASSIST_THEME", "light")
# ... and in the classical layout, whatever layout is saved (or being tried) on this computer.
os.environ.setdefault("GEE_ASSIST_LAYOUT", "classical")


import pytest  # noqa: E402


@pytest.fixture(autouse=True, scope="module")
def _free_the_widgets_a_test_file_left_behind():
    """Delete the windows and widgets each test file leaves behind, once its tests are done.

    Tests build dialogs and pages without an event loop, so ``deleteLater()`` never ran and
    nothing was freed: by the last files ~11,600 widgets were alive, and every live theme
    switch re-styled all of them (~25 s each), which made test_spin_and_probe_cursor.py look
    hung. Runs after the file's own module fixtures are torn down.
    """
    yield
    import sys

    if "PyQt6.QtWidgets" not in sys.modules:  # this file used no Qt
        return
    from PyQt6.QtCore import QEvent
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        return
    for widget in app.topLevelWidgets():
        widget.close()
        widget.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.fixture(autouse=True)
def _back_to_the_light_theme():
    """The theme now switches live, in this process: a test that switches it must not leave
    every later test running in that theme. Put the light theme back (without saving it)."""
    yield
    from frontend import palette

    if palette.THEME != "light":
        from frontend import theming

        theming.set_theme("light", persist=False)
