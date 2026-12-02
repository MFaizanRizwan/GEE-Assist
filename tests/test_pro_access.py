"""GEE-Assist Pro: who may use the AI features, the payment calls, and the Pro dialogs."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

from backend.auth_exceptions import ConflictError, PermissionDeniedError, ServerUnavailableError
from backend.business.facade.business_facade import BusinessFacade
from backend.business.facade.i_business_facade import IBusinessFacade
from backend.business.user import UserService
from backend.business.user.user_service import PRO_RECHECK_SECONDS, normalize_pk_mobile
from backend.data.auth_session import AuthSession
from backend.data.session_store import MemorySessionStore
from backend.dto.payment_dto import NewPaymentDTO, PaymentDTO, PaymentPageDTO, ProPlanDTO
from backend.dto.user_dto import UserDTO
from backend.exceptions import ProRequiredError

NOW = datetime.now(timezone.utc)


def _user(role="user", pro_expires_at=None):
    data = {"id": "u1", "username": "ali", "full_name": "Ali Khan", "role": role, "is_active": True,
            "email": "ali@example.com", "email_verified": True, "created_at": "2026-11-03T06:06:09Z"}
    if pro_expires_at is not None:
        data["pro_expires_at"] = pro_expires_at.isoformat()
    return data


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class FakeApi:
    def __init__(self, user):
        self.user = user
        self.calls = []
        self.me_error = None

    def login(self, username, password, app_version=None):
        return {"access_token": "a1", "refresh_token": "r1", "expires_in": 1800, "user": self.user}

    def me(self, token):
        self.calls.append("me")
        if self.me_error:
            raise self.me_error
        return self.user

    def pro_plan(self, token):
        return {"price_pkr": 99, "duration_days": 30, "receiver_number": "+923433537949",
                "receiver_name": "GEE-Assist", "methods": [{"id": "easypaisa", "label": "Easypaisa"}],
                "is_pro": False, "lifetime": False}

    def submit_payment(self, token, payload):
        self.calls.append(("submit", payload))
        if payload["transaction_id"] == "USED123456":
            raise ConflictError("This transaction ID has already been submitted.")
        return {"id": "p1", "user_id": "u1", "status": "pending", "amount_pkr": 99, **payload}

    def review_payment(self, token, payment_id, approve, note=None):
        self.calls.append(("review", payment_id, approve, note))
        return {"id": payment_id, "user_id": "u2", "method": "jazzcash", "sender_number": "+923001234567",
                "transaction_id": "T123456", "amount_pkr": 99, "status": "approved" if approve else "rejected"}


def _signed_in(user):
    api, clock = FakeApi(user), Clock()
    store = MemorySessionStore()
    service = UserService(api, store, clock, session=AuthSession(api, store, clock))
    service.log_in("ali", "password1")
    return service, api, clock


# ------------------------------------------------------------- who has Pro
def test_admins_are_always_pro():
    admin = UserDTO.from_api(_user(role="admin"))
    assert admin.has_pro and "lifetime" in admin.plan_text


def test_users_have_pro_only_until_it_ends():
    assert not UserDTO.from_api(_user()).has_pro
    assert UserDTO.from_api(_user(pro_expires_at=NOW + timedelta(days=30))).has_pro
    ended = UserDTO.from_api(_user(pro_expires_at=NOW - timedelta(seconds=1)))
    assert not ended.has_pro and "ended" in ended.plan_text
    # It stops by itself: the same account is Pro today and not after the end date.
    paid = UserDTO.from_api(_user(pro_expires_at=NOW + timedelta(days=1)))
    assert paid.pro_active(NOW) and not paid.pro_active(NOW + timedelta(days=2))


def test_require_pro_refuses_a_free_user_after_asking_the_server():
    service, api, _clock = _signed_in(_user())
    with pytest.raises(ProRequiredError, match="99 PKR"):
        service.require_pro()
    assert "me" in api.calls  # an approval since sign-in would have been picked up


def test_require_pro_picks_up_an_approval_without_signing_in_again():
    service, api, _clock = _signed_in(_user())
    api.user = _user(pro_expires_at=NOW + timedelta(days=30))  # an admin approved the payment
    assert service.require_pro().has_pro


def test_require_pro_asks_the_server_again_once_the_answer_is_old():
    service, api, clock = _signed_in(_user(pro_expires_at=NOW + timedelta(days=3)))
    service.require_pro()
    assert api.calls == []  # fresh from sign-in
    clock.now += PRO_RECHECK_SECONDS + 1
    api.user = _user(pro_expires_at=NOW - timedelta(days=1))  # the server says it has ended
    with pytest.raises(ProRequiredError, match="ended"):
        service.require_pro()


def test_require_pro_keeps_a_paid_user_working_while_the_server_is_unreachable():
    service, api, clock = _signed_in(_user(pro_expires_at=NOW + timedelta(days=3)))
    clock.now += PRO_RECHECK_SECONDS + 1
    api.me_error = ServerUnavailableError("offline")
    assert service.require_pro().has_pro


# ------------------------------------------------------------- AI features are gated
def _facade(user_service):
    request_service, explanation = MagicMock(), MagicMock()
    facade = BusinessFacade(user_service, request_service, MagicMock(), MagicMock(),
                            explanation_service=explanation)
    return facade, request_service, explanation


def test_ai_features_need_pro():
    user_service = MagicMock()
    user_service.require_pro.side_effect = ProRequiredError("Pro needed")
    facade, request_service, explanation = _facade(user_service)
    for call in (lambda: facade.submit_query("NDVI of Lahore"),
                 lambda: facade.prepare_explanation(MagicMock()),
                 lambda: facade.explain_analysis_result(MagicMock())):
        with pytest.raises(ProRequiredError):
            call()
    request_service.submit_query.assert_not_called()
    explanation.prepare.assert_not_called()
    explanation.explain.assert_not_called()


def test_pro_users_reach_the_query_assistant():
    user_service = MagicMock()
    facade, request_service, _ = _facade(user_service)
    facade.submit_query("NDVI of Lahore")
    request_service.submit_query.assert_called_once_with("NDVI of Lahore")


# ------------------------------------------------------------- payments
def test_pakistani_mobile_numbers_are_normalised():
    assert normalize_pk_mobile("0343 3537949") == "+923433537949"
    assert normalize_pk_mobile("923433537949") == "+923433537949"
    assert normalize_pk_mobile("+92-343-3537949") == "+923433537949"
    assert normalize_pk_mobile("+14155550000") is None


def test_submit_payment_checks_fields_before_sending():
    service, api, _ = _signed_in(_user())
    result = service.submit_pro_payment(NewPaymentDTO("cash", "12345", "x"))
    assert set(result.errors) == {"method", "sender_number", "transaction_id"}
    assert not any(isinstance(c, tuple) for c in api.calls)


def test_submit_payment_sends_cleaned_values():
    service, api, _ = _signed_in(_user())
    result = service.submit_pro_payment(NewPaymentDTO("jazzcash", "0300 1234567", "ab-123 456"))
    assert result.is_valid and "review" in result.message
    assert ("submit", {"method": "jazzcash", "sender_number": "+923001234567",
                       "transaction_id": "AB123456"}) in api.calls


def test_a_reused_transaction_id_comes_back_as_an_error():
    service, _api, _ = _signed_in(_user())
    result = service.submit_pro_payment(NewPaymentDTO("easypaisa", "03001234567", "USED123456"))
    assert "already been submitted" in result.errors["form"]


def test_admins_do_not_pay():
    service, api, _ = _signed_in(_user(role="admin"))
    assert not service.submit_pro_payment(NewPaymentDTO("easypaisa", "03001234567", "T1234567")).is_valid


def test_only_admins_review_payments():
    service, _api, _ = _signed_in(_user())
    with pytest.raises(PermissionDeniedError):
        service.review_payment("p1", True)
    admin_service, api, _ = _signed_in(_user(role="admin"))
    assert admin_service.review_payment("p1", False, "  not found  ").status == "rejected"
    assert ("review", "p1", False, "not found") in api.calls


def test_plan_number_is_shown_the_local_way():
    plan = ProPlanDTO.from_api(FakeApi(_user()).pro_plan("t"))
    assert plan.local_receiver_number == "0343 3537949"


# ------------------------------------------------------------- dialogs
@pytest.fixture(scope="module")
def app():
    from PyQt6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _wait_until(condition, timeout=3.0):
    import time

    from PyQt6.QtWidgets import QApplication

    end = time.monotonic() + timeout
    while not condition() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    assert condition()


def _ui_facade(user):
    facade = MagicMock(spec=IBusinessFacade)
    facade.get_current_user.return_value = UserDTO.from_api(user)
    return facade


def test_pro_dialog_shows_where_to_pay(app):
    from frontend.views.pro_dialog import ProDialog

    facade = _ui_facade(_user())
    dialog = ProDialog(facade)
    dialog._on_plan(ProPlanDTO.from_api(FakeApi(_user()).pro_plan("t")))
    assert "0343 3537949" in dialog.receiver.text()
    assert "99 PKR" in dialog.price.text()
    assert dialog.form_box.isVisibleTo(dialog)


def test_pro_dialog_hides_the_form_for_admins_and_pending_payments(app):
    from frontend.views.pro_dialog import ProDialog

    admin = ProDialog(_ui_facade(_user(role="admin")))
    assert not admin.form_box.isVisibleTo(admin) and "for life" in admin.status.text()

    dialog = ProDialog(_ui_facade(_user()))
    plan = ProPlanDTO.from_api({**FakeApi(_user()).pro_plan("t"), "pending_payment_id": "p1"})
    dialog._on_plan(plan)
    assert not dialog.form_box.isVisibleTo(dialog)


def test_payments_admin_dialog_reviews_only_pending_payments(app, monkeypatch):
    from frontend.views.pro_dialog import PaymentsAdminDialog

    facade = _ui_facade(_user(role="admin"))
    dialog = PaymentsAdminDialog(facade)
    base = {"user_id": "u2", "method": "sadapay", "sender_number": "+923001234567", "amount_pkr": 99,
            "username": "sara"}
    page = PaymentPageDTO(total=2, items=[
        PaymentDTO.from_api({**base, "id": "p1", "transaction_id": "T1111111", "status": "pending"}),
        PaymentDTO.from_api({**base, "id": "p2", "transaction_id": "T2222222", "status": "approved"}),
    ])
    dialog._on_page(page)
    dialog.table.selectRow(1)
    assert not dialog.approve_button.isEnabled()
    dialog.table.selectRow(0)
    assert dialog.approve_button.isEnabled()
    monkeypatch.setattr(dialog, "confirm", lambda payment, approve: True)
    dialog.review(True)
    _wait_until(lambda: facade.review_payment.called)
    facade.review_payment.assert_called_once_with("p1", True, "")
