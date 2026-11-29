"""GEE-Assist Pro: the Get Pro dialog for users and the payment review dialog for administrators.

The AI features (the query assistant on the parameter form and AI explanations) need Pro.
Administrators always have it. Users pay the fee by Easypaisa, JazzCash or SadaPay to the
mobile account the server names, enter the transaction ID here, and an administrator approves
it in Pro payments (opened from User management). Each approval adds 30 days.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from backend.auth_exceptions import AuthError, SessionExpiredError
from backend.business.facade import IBusinessFacade
from backend.dto.payment_dto import (
    PAYMENT_APPROVED,
    PAYMENT_PENDING,
    PAYMENT_REJECTED,
    NewPaymentDTO,
    PaymentDTO,
    PaymentPageDTO,
    ProPlanDTO,
)
from backend.dto.validation_dto import ValidationDTO
from backend.exceptions import GeeAssistError
from frontend import theme
from frontend import theming
from frontend.views.account_view import format_date
from frontend.widgets.form_widgets import Banner, BusyButton, FormField
from frontend.workers.task_worker import run_task

# Used until the server answers (and if it cannot be reached): the server's plan wins.
FALLBACK_PLAN = ProPlanDTO(price_pkr=99, duration_days=30, receiver_number="+923433537949",
                           receiver_name="GEE-Assist")
STATUS_TEXT = {PAYMENT_PENDING: "Waiting for review", PAYMENT_APPROVED: "Approved", PAYMENT_REJECTED: "Rejected"}


def _error_text(exc: Exception) -> str:
    return str(exc) if isinstance(exc, GeeAssistError) else "Something went wrong. Please try again."


def _heading(text: str, size: float = 16.2) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    theming.styled(label, lambda: f"font-family: '{theme.SERIF}'; font-size: {size}pt; color: {theme.INK};")
    return label


def _dialog_style() -> str:
    return (
        f"QDialog {{ background: {theme.WHITE}; }}"
        f"QComboBox {{ background: {theme.FIELD_BG}; border: 1px solid {theme.BORDER_STRONG};"
        f" border-radius: 8px; padding: 8px 10px; color: {theme.INK}; }}"
        f"QComboBox QAbstractItemView {{ background: {theme.WHITE}; selection-background-color: {theme.MINT}; }}"
    )


def payment_line(payment: PaymentDTO) -> str:
    """One of the user's payments, as a line of the Get Pro dialog's history."""
    parts = [format_date(payment.created_at), payment.method_label, f"TID {payment.transaction_id}",
             f"{payment.amount_pkr} PKR", STATUS_TEXT.get(payment.status, payment.status.title())]
    if payment.status == PAYMENT_APPROVED and payment.pro_expires_at is not None:
        parts[-1] += f" (Pro until {payment.pro_expires_at.astimezone():%d %b %Y})"
    if payment.note:
        parts.append(f"Note: {payment.note}")
    return "  ·  ".join(parts)


class ProDialog(QDialog):
    """Your Pro status, how to pay, and the form to send the transaction ID for review."""

    session_expired = pyqtSignal()
    pro_changed = pyqtSignal(object)  # the reloaded UserDTO, when the dialog found Pro switched on

    def __init__(self, facade: IBusinessFacade, parent: QWidget | None = None, reason: str = ""):
        super().__init__(parent)
        self._facade = facade
        self._plan = FALLBACK_PLAN
        self._pending = False
        self.setWindowTitle("GEE-Assist Pro")
        self.setMinimumWidth(880)
        theming.styled(self, _dialog_style)

        title = _heading("GEE-Assist Pro")
        self.status = QLabel()
        self.status.setWordWrap(True)
        self._status_tone = "MUTED"  # the theme colour the status line is drawn in
        theming.styled(self.status, lambda: f"font-weight: 600; color: {getattr(theme, self._status_tone)};")
        intro = QLabel("Pro unlocks the AI features: the query assistant that fills the parameter form from "
                       "plain words, and AI explanations of your analysis results.", objectName="Muted")
        intro.setWordWrap(True)
        self.reason = Banner()
        if reason:
            self.reason.show_info(reason)
        self.banner = Banner()

        # ---- how to pay
        self.steps_box = QFrame()
        theming.styled(self.steps_box, lambda: (
            f"QFrame {{ background: {theme.FOAM}; border: 1px solid {theme.BORDER}; border-radius: 10px; }}"
            f"QLabel {{ background: transparent; border: none; }}"))
        self.price = _heading("", 13.5)
        self.receiver = QLabel()
        self.receiver.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        theming.styled(self.receiver, lambda: f"font-size: 15pt; font-weight: 600; color: {theme.INK};")
        self.copy_button = QPushButton("Copy number", objectName="SecondaryButton")
        self.copy_button.setCursor(Qt.CursorShape.PointingHandCursor)
        receiver_row = QHBoxLayout()
        receiver_row.addWidget(self.receiver, 1)
        receiver_row.addWidget(self.copy_button)
        # One label per step: a single wrapped rich-text label was cut short at the bottom.
        self.steps = [QLabel() for _ in range(3)]
        for step in self.steps:
            step.setWordWrap(True)
            step.setTextFormat(Qt.TextFormat.RichText)
        steps_layout = QVBoxLayout(self.steps_box)
        steps_layout.setContentsMargins(18, 14, 18, 14)
        steps_layout.setSpacing(8)
        steps_layout.addWidget(self.price)
        steps_layout.addLayout(receiver_row)
        for step in self.steps:
            steps_layout.addWidget(step)

        # ---- the form
        self.form_box = QWidget()
        self.method = QComboBox()
        self.fields = {
            "sender_number": FormField("Mobile account you paid from", "03001234567",
                                       "The Easypaisa / JazzCash / SadaPay number the money came from"),
            "transaction_id": FormField("Transaction ID (TID)", "e.g. 41234567890",
                                        "Shown in the confirmation SMS and in the app's transaction history"),
        }
        self.method_error = QLabel(objectName="FieldError")
        self.method_error.hide()
        form = QVBoxLayout(self.form_box)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(10)
        form.addWidget(QLabel("Paid with", objectName="FieldLabel"))
        form.addWidget(self.method)
        form.addWidget(self.method_error)
        for field in self.fields.values():
            field.input.returnPressed.connect(self.submit)
            form.addWidget(field)

        # ---- the user's payments
        self.history_title = QLabel("Your payments", objectName="FieldLabel")
        self.history = QLabel(objectName="Muted")
        self.history.setWordWrap(True)
        self.history.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.close_button = QPushButton("Close", objectName="SecondaryButton")
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.submit_button = BusyButton("Submit payment", "Sending…")
        self.submit_button.setDefault(True)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.close_button)
        buttons.addWidget(self.submit_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 22)
        layout.setSpacing(12)
        layout.addWidget(title)
        layout.addWidget(self.status)
        layout.addWidget(intro)
        layout.addWidget(self.reason)
        layout.addWidget(self.banner)
        body = QHBoxLayout()  # how to pay beside the form: short enough for a 768-pixel-high screen
        body.setSpacing(20)
        body.addWidget(self.steps_box, 1, Qt.AlignmentFlag.AlignTop)
        body.addWidget(self.form_box, 1, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(body)
        layout.addWidget(self.history_title)
        layout.addWidget(self.history)
        layout.addSpacing(4)
        layout.addLayout(buttons)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)  # never squeeze the fields

        self.copy_button.clicked.connect(self.copy_number)
        self.close_button.clicked.connect(self.accept)
        self.submit_button.clicked.connect(self.submit)

        self._show_plan(FALLBACK_PLAN, self._facade.get_current_user())
        self.history_title.hide()
        self.history.hide()
        self.reload()

    # ------------------------------------------------------------- loading
    def reload(self) -> None:
        """Ask the server for the plan, the user's Pro status and their payments."""
        run_task(self, self._facade.get_pro_plan, on_success=self._on_plan, on_error=self._on_error)
        run_task(self, self._facade.list_my_payments, on_success=self._on_payments, on_error=lambda _exc: None)

    def _on_plan(self, plan: ProPlanDTO) -> None:
        user = self._facade.get_current_user()
        was_pro = user is not None and user.has_pro
        self._show_plan(plan, user)
        if plan.is_pro and not was_pro:  # an admin approved since the app last asked: pick it up
            run_task(self, self._facade.reload_current_user, on_success=self.pro_changed.emit,
                     on_error=lambda _exc: None)

    def _show_plan(self, plan: ProPlanDTO, user) -> None:
        self._plan = plan
        self._pending = plan.pending_payment_id is not None
        lifetime = plan.lifetime or (user is not None and user.is_admin)
        if lifetime:
            text, tone = "You have Pro for life as an administrator.", "SUCCESS"
        elif plan.is_pro and plan.pro_expires_at is not None:
            text = f"Pro is active until {format_date(plan.pro_expires_at)}. Paying again adds {plan.duration_days} days."
            tone = "SUCCESS"
        elif plan.pro_expires_at is not None:
            text, tone = f"Your Pro ended on {format_date(plan.pro_expires_at)}.", "ERROR"
        else:
            text, tone = "You are on the free plan.", "MUTED"
        self.status.setText(text)
        self._status_tone = tone
        self.status.setStyleSheet(f"font-weight: 600; color: {getattr(theme, tone)};")

        self.price.setText(f"{plan.price_pkr} PKR for {plan.duration_days} days")
        self.receiver.setText(plan.local_receiver_number
                              + (f"  ·  {plan.receiver_name}" if plan.receiver_name else ""))
        labels = ", ".join(label for _id, label in plan.methods[:-1])
        labels = f"{labels} or {plan.methods[-1][1]}" if len(plan.methods) > 1 else plan.methods[0][1]
        texts = (
            f"1. Send <b>{plan.price_pkr} PKR</b> to the number above from {labels} "
            f"(\"Send money\" to a mobile account).",
            "2. Enter the number you paid from and the transaction ID (TID) from the confirmation SMS below.",
            f"3. An administrator checks the payment, usually within a few hours. Pro then lasts "
            f"{plan.duration_days} days and stops by itself afterwards, until you pay again.",
        )
        for step, text in zip(self.steps, texts):
            step.setText(text)
        current = self.method.currentData()
        self.method.clear()
        for method_id, label in plan.methods:
            self.method.addItem(label, method_id)
        if current is not None and self.method.findData(current) >= 0:
            self.method.setCurrentIndex(self.method.findData(current))

        can_pay = not lifetime and not self._pending
        self.steps_box.setVisible(not lifetime)
        self.form_box.setVisible(can_pay)
        self.submit_button.setVisible(can_pay)
        if self._pending:
            self.banner.show_info("Your payment is waiting for review. Pro is switched on as soon as an "
                                  "administrator confirms it; this window shows it when you open it again.")

    def _on_payments(self, payments: list[PaymentDTO]) -> None:
        self.history_title.setVisible(bool(payments))
        self.history.setVisible(bool(payments))
        self.history.setText("\n".join(payment_line(p) for p in payments[:5]))

    # ------------------------------------------------------------- actions
    def copy_number(self) -> None:
        QApplication.clipboard().setText(self._plan.local_receiver_number.replace(" ", ""))
        self.banner.show_success("Number copied. Paste it in your wallet app's \"Send money\" screen.")

    def new_payment(self) -> NewPaymentDTO:
        return NewPaymentDTO(method=self.method.currentData() or "", sender_number=self.fields["sender_number"].text(),
                             transaction_id=self.fields["transaction_id"].text())

    def submit(self) -> None:
        if not self.submit_button.isEnabled() or not self.form_box.isVisibleTo(self):
            return
        self.banner.clear()
        self.method_error.hide()
        for field in self.fields.values():
            field.clear_error()
        self.submit_button.set_busy(True)
        run_task(self, self._facade.submit_pro_payment, self.new_payment(),
                 on_success=self._on_submitted, on_error=self._on_submit_error)

    def _on_submitted(self, result: ValidationDTO) -> None:
        self.submit_button.set_busy(False)
        if not result.is_valid:
            elsewhere = []
            for key, message in result.errors.items():
                if key in self.fields:
                    self.fields[key].set_error(message)
                elif key == "method":
                    self.method_error.setText(message)
                    self.method_error.show()
                else:
                    elsewhere.append(message)
            if elsewhere:
                self.banner.show_error(" ".join(elsewhere))
            return
        for field in self.fields.values():
            field.set_text("")
        self._pending = True
        self.form_box.hide()
        self.submit_button.hide()
        self.banner.show_success(result.message)
        run_task(self, self._facade.list_my_payments, on_success=self._on_payments, on_error=lambda _exc: None)

    def _on_submit_error(self, exc: Exception) -> None:
        self.submit_button.set_busy(False)
        self._on_error(exc)

    def _on_error(self, exc: Exception) -> None:
        if isinstance(exc, SessionExpiredError):
            self.session_expired.emit()
        self.banner.show_error(_error_text(exc))


def offer_pro(parent: QWidget, facade: IBusinessFacade, reason: str = "") -> None:
    """Open the Get Pro dialog, e.g. after an AI feature answered ProRequiredError."""
    dialog = ProDialog(facade, parent, reason)
    dialog.exec()


# --------------------------------------------------------------------------- admin

_COLUMNS = ("Submitted", "User", "Paid with", "From", "Transaction ID", "Amount", "Status")
_FILTERS = (("Waiting for review", PAYMENT_PENDING), ("Approved", PAYMENT_APPROVED),
            ("Rejected", PAYMENT_REJECTED), ("All payments", None))


def _table_style() -> str:
    return (
        f"QTableWidget {{ background: {theme.WHITE}; border: 1px solid {theme.BORDER}; border-radius: 10px;"
        f" gridline-color: transparent; selection-background-color: {theme.MINT}; selection-color: {theme.INK};"
        f" alternate-background-color: {theme.FOAM}; }}"
        f"QTableWidget::item {{ padding: 6px 10px; border-bottom: 1px solid {theme.TABLE_LINE}; }}"
        f"QHeaderView::section {{ background: {theme.WHITE}; color: {theme.MUTED}; border: none;"
        f" border-bottom: 1px solid {theme.BORDER}; padding: 8px 10px; font-weight: 600; font-size: 9pt; }}"
    )


class PaymentsAdminDialog(QDialog):
    """Administrators check each transaction ID in the wallet, then approve or reject it."""

    session_expired = pyqtSignal()
    reviewed = pyqtSignal(object)  # the reviewed PaymentDTO

    def __init__(self, facade: IBusinessFacade, parent: QWidget | None = None):
        super().__init__(parent)
        self._facade = facade
        self._page: PaymentPageDTO | None = None
        self.setWindowTitle("GEE-Assist – Pro payments")
        self.setMinimumSize(1040, 600)
        theming.styled(self, lambda: _dialog_style() + _table_style())

        title = QLabel("Pro payments", objectName="Title")
        self.count = QLabel("", objectName="Subtitle")
        hint = QLabel("Find each transaction ID in your Easypaisa, JazzCash or SadaPay history and check the "
                      "amount, then approve it (the user gets 30 days of Pro, added to any days left) or reject "
                      "it with a note. The user is emailed either way.", objectName="Muted")
        hint.setWordWrap(True)
        self.filter = QComboBox()
        for label, value in _FILTERS:
            self.filter.addItem(label, value)
        self.filter.setFixedWidth(200)
        self.refresh = BusyButton("Refresh", "Loading…", object_name="SecondaryButton")
        self.refresh.setFixedWidth(120)
        head_text = QVBoxLayout()
        head_text.setSpacing(2)
        head_text.addWidget(title)
        head_text.addWidget(self.count)
        head = QHBoxLayout()
        head.addLayout(head_text)
        head.addStretch(1)
        head.addWidget(self.filter)
        head.addWidget(self.refresh)

        self.banner = Banner()
        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setDefaultSectionSize(40)
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)

        self.note = QLineEdit()
        self.note.setPlaceholderText("Note to the user (optional), e.g. \"TID not found in the wallet\"")
        self.note.setMaxLength(500)
        self.reject_button = BusyButton("Reject", "Saving…", object_name="DangerButton")
        self.approve_button = BusyButton("Approve", "Saving…")
        actions = QHBoxLayout()
        actions.addWidget(self.note, 1)
        actions.addWidget(self.reject_button)
        actions.addWidget(self.approve_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 28, 32, 24)
        layout.setSpacing(14)
        layout.addLayout(head)
        layout.addWidget(hint)
        layout.addWidget(self.banner)
        layout.addWidget(self.table, 1)
        layout.addLayout(actions)

        self.refresh.clicked.connect(self.reload)
        self.filter.currentIndexChanged.connect(lambda _i: self.reload())
        self.table.itemSelectionChanged.connect(self._update_actions)
        self.approve_button.clicked.connect(lambda: self.review(True))
        self.reject_button.clicked.connect(lambda: self.review(False))
        self._update_actions()
        self.reload()

    # ------------------------------------------------------------- loading
    def reload(self) -> None:
        self.refresh.set_busy(True)
        run_task(self, self._facade.list_payments, self.filter.currentData(), 0, 200,
                 on_success=self._on_page, on_error=self._on_error)

    def _on_page(self, page: PaymentPageDTO) -> None:
        self.refresh.set_busy(False)
        self._page = page
        shown = self.filter.currentText().lower()
        self.count.setText(f"{page.total} payment{'s' if page.total != 1 else ''} · {shown}")
        self.table.setRowCount(len(page.items))
        for row, payment in enumerate(page.items):
            self._fill_row(row, payment)
        self._update_actions()

    def _fill_row(self, row: int, payment: PaymentDTO) -> None:
        who = payment.full_name or payment.username or payment.user_id
        if payment.username:
            who += f" (@{payment.username})"
        values = (format_date(payment.created_at), who, payment.method_label, payment.sender_number,
                  payment.transaction_id, f"{payment.amount_pkr} PKR", STATUS_TEXT.get(payment.status, payment.status))
        for column, value in enumerate(values):
            item = QTableWidgetItem(value)
            if column == 6:
                colour = {PAYMENT_APPROVED: theme.SUCCESS, PAYMENT_REJECTED: theme.ERROR}.get(payment.status)
                if colour:
                    item.setForeground(QColor(colour))
                if payment.note:
                    item.setToolTip(payment.note)
            self.table.setItem(row, column, item)

    def selected(self) -> PaymentDTO | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows or self._page is None or rows[0].row() >= len(self._page.items):
            return None
        return self._page.items[rows[0].row()]

    def _update_actions(self) -> None:
        payment = self.selected()
        can_review = payment is not None and payment.is_pending
        for widget in (self.approve_button, self.reject_button, self.note):
            widget.setEnabled(can_review)

    # ------------------------------------------------------------- reviewing
    def confirm(self, payment: PaymentDTO, approve: bool) -> bool:
        who = payment.username or payment.full_name or "this user"
        verb = "Approve" if approve else "Reject"
        effect = ("They get 30 days of GEE-Assist Pro." if approve
                  else "They keep their current plan and are asked to check the transaction ID.")
        answer = QMessageBox.question(
            self, f"{verb} payment",
            f"{verb} {payment.amount_pkr} PKR by {payment.method_label} from {payment.sender_number} "
            f"(TID {payment.transaction_id}) for {who}?\n\n{effect}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel,
        )
        return answer == QMessageBox.StandardButton.Yes

    def review(self, approve: bool) -> None:
        payment = self.selected()
        if payment is None or not payment.is_pending or not self.confirm(payment, approve):
            return
        button = self.approve_button if approve else self.reject_button
        button.set_busy(True)
        self.banner.clear()
        run_task(self, self._facade.review_payment, payment.id, approve, self.note.text(),
                 on_success=lambda p: self._on_reviewed(p, button),
                 on_error=lambda exc: self._on_error(exc, button))

    def _on_reviewed(self, payment: PaymentDTO, button: BusyButton) -> None:
        button.set_busy(False)
        self.note.clear()
        who = payment.username or payment.full_name or "the user"
        if payment.status == PAYMENT_APPROVED:
            until = f" until {format_date(payment.pro_expires_at)}" if payment.pro_expires_at else ""
            self.banner.show_success(f"Approved: {who} has Pro{until}.")
        else:
            self.banner.show_success(f"Rejected the payment from {who}.")
        self.reviewed.emit(payment)
        self.reload()

    def _on_error(self, exc: Exception, button: BusyButton | None = None) -> None:
        self.refresh.set_busy(False)
        if button is not None:
            button.set_busy(False)
        if isinstance(exc, SessionExpiredError):
            self.session_expired.emit()
            self.close()
            return
        self.banner.show_error(str(exc) if isinstance(exc, AuthError) else _error_text(exc))
