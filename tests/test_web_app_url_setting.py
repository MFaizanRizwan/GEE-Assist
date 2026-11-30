"""Administrators can set the website address (Options > Settings); by default it is the deployed site."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import MagicMock  # noqa: E402

import pytest  # noqa: E402

from backend.business.facade.business_facade import BusinessFacade  # noqa: E402
from backend.business.settings import SettingsService  # noqa: E402
from backend.business.settings.settings_rules import web_app_url_error  # noqa: E402
from backend.config import settings as app_config  # noqa: E402
from backend.data.settings_store import LocalSettingsStore, MemorySettingsStore  # noqa: E402
from backend.dto.settings_dto import AppSettingsUpdateDTO  # noqa: E402
from backend.dto.user_dto import UserDTO  # noqa: E402

KEY = "AIzaSyD-thisIsAFakeKeyForTests_123456"
SAVED = {"gee_project": "my-gee-project-123", "gemini_api_key": KEY}


@pytest.fixture(autouse=True)
def _back_to_the_default_address():
    yield
    app_config.set_web_app_url("")


def _update(**extra):
    return AppSettingsUpdateDTO(gee_project="my-gee-project-123", session_duration=86400.0, **extra)


def test_the_default_is_the_address_used_until_now():
    service = SettingsService(MemorySettingsStore(SAVED), MagicMock())
    assert service.get_settings().web_app_url == ""
    assert app_config.web_app_url() == app_config.get_settings().web_app_url
    assert service.get_settings().default_web_app_url == app_config.get_settings().web_app_url


@pytest.mark.parametrize(("url", "ok"), [
    ("", True), ("https://gee-assist-web.vercel.app", True), ("http://localhost:5173", True),
    ("gee-assist.com", False), ("https://has space.com", False), ("ftp://x.com", False),
])
def test_addresses_are_checked(url, ok):
    assert (web_app_url_error(url) is None) == ok


def test_a_saved_address_is_used_at_once_and_empty_goes_back_to_the_default():
    store = MemorySettingsStore(SAVED)
    service = SettingsService(store, MagicMock())
    assert service.save_settings(_update(web_app_url=" https://my-site.example.com/ ")).is_valid
    assert app_config.web_app_url() == "https://my-site.example.com"
    assert store.values["web_app_url"] == "https://my-site.example.com"

    assert service.save_settings(_update(web_app_url="")).is_valid
    assert app_config.web_app_url() == app_config.get_settings().web_app_url
    assert "web_app_url" not in store.values


def test_saving_without_the_field_keeps_the_saved_address():
    store = MemorySettingsStore({**SAVED, "web_app_url": "https://my-site.example.com"})
    service = SettingsService(store, MagicMock())
    assert app_config.web_app_url() == "https://my-site.example.com"  # applied at start-up
    assert service.save_settings(_update()).is_valid  # a normal user saving their own settings
    assert store.values["web_app_url"] == "https://my-site.example.com"


def test_the_address_is_kept_in_the_settings_file(tmp_path, monkeypatch):
    import keyring

    monkeypatch.setattr(keyring, "get_password", lambda *a: None)
    store = LocalSettingsStore(tmp_path / "s.json", "x")
    store.save("my-gee-project-123", 86400, None, "https://my-site.example.com")
    assert store.load()["web_app_url"] == "https://my-site.example.com"
    store.save("my-gee-project-123", 86400, None, "")
    assert "web_app_url" not in store.load()


def test_only_administrators_change_it():
    user_service, settings_service = MagicMock(), MagicMock()
    facade = BusinessFacade(user_service, MagicMock(), MagicMock(), MagicMock(), settings_service=settings_service)
    user_service.current_user = UserDTO(id="u", username="u", full_name="U", role="user")
    result = facade.save_app_settings(_update(web_app_url="https://evil.example.com"))
    assert "Only administrators" in result.errors["web_app_url"]
    settings_service.save_settings.assert_not_called()

    facade.save_app_settings(_update())  # their own settings, without the field: fine
    settings_service.save_settings.assert_called_once()

    user_service.current_user = UserDTO(id="a", username="a", full_name="A", role="admin")
    facade.save_app_settings(_update(web_app_url="https://my-site.example.com"))
    assert settings_service.save_settings.call_count == 2


def test_the_feedback_links_follow_the_address():
    from frontend.views.feedback_dialog import community_url

    app_config.set_web_app_url("https://my-site.example.com/")
    assert community_url("feedback") == "https://my-site.example.com/community?tab=feedback"


def test_the_field_shows_for_administrators_only():
    from PyQt6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    from tests.test_settings_dialog import Facade

    from frontend.views.settings_dialog import SettingsDialog

    user = SettingsDialog(Facade(SAVED))
    assert not user.web_field.isVisibleTo(user) and user.entered_settings().web_app_url is None

    admin = SettingsDialog(Facade(SAVED, role="admin"))
    assert admin.web_field.isVisibleTo(admin)
    admin.web_field.set_text("https://my-site.example.com")
    assert admin.entered_settings().web_app_url == "https://my-site.example.com"
