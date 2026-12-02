"""GEE-Assist Pro: the Get Pro dialog for users and the payment review dialog for administrators.

The AI features (the query assistant on the parameter form and AI explanations) need Pro.
Administrators always have it. Users pay the fee by Easypaisa, JazzCash or SadaPay to the
mobile account the server names, enter the transaction ID here, and an administrator approves
it in Pro payments (opened from User management). Each approval adds 30 days.

The Get Pro dialog compares the two plans, says what Pro is for, and walks through paying. It
scrolls and fits itself to the screen it opens on: side by side on a wide window, stacked on a
narrow one, so nothing is cut off on a small laptop screen or with large Windows text scaling.
"""

from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QBoxLayout,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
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
from frontend import fieldbook, fonts, theme, theming
from frontend.views.account_view import format_date
from frontend.widgets.form_widgets import Banner, BusyButton, FormField
from frontend.workers.task_worker import run_task

# Used until the server answers (and if it cannot be reached): the server's plan wins.
FALLBACK_PLAN = ProPlanDTO(price_pkr=99, duration_days=30, receiver_number="+923433537949",
                           receiver_name="GEE-Assist")
STATUS_TEXT = {PAYMENT_PENDING: "Waiting for review", PAYMENT_APPROVED: "Approved", PAYMENT_REJECTED: "Rejected"}

# What each plan includes: (feature, what it does, in the free plan). Pro only gates the two AI
# features; the facade calls require_pro() for the query assistant and for AI explanations.
PLAN_FEATURES = (
    ("Data catalogue and query form", "Browse the Earth Engine datasets and build any request by hand.", True),
    ("Downloads into your projects", "Imagery saved per project, with live progress you can leave and return to.",
     True),
    ("Local analyses", "Spectral indices, vector maps, terrain (DEM) and IDW surfaces on your own machine.", True),
    ("Viewer, map layouts and terminal", "Inspect rasters, lay out maps and drive everything from gkonsol.", True),
    ("Query assistant", "Describe the data you need in plain words and Gemini fills the form for you.", False),
    ("AI explanations", "Gemini reads a result map and explains what its values mean.", False),
)

WIDE_WIDTH = 900  # from this dialog width the plans and the payment steps sit side by side


def _error_text(exc: Exception) -> str:
    return str(exc) if isinstance(exc, GeeAssistError) else "Something went wrong. Please try again."


def _heading(text: str, size: float = fonts.XL) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    theming.styled(label, lambda: f"font-family: '{theme.SERIF}'; font-size: {size}pt; font-weight: 600;"
                                  f" color: {theme.INK};")
    return label


def _label(text: str = "", name: str = "", wrap: bool = True) -> QLabel:
    label = QLabel(text, objectName=name) if name else QLabel(text)
    label.setWordWrap(wrap)
    return label


def _rule(name: str = "Rule") -> QFrame:
    line = QFrame(objectName=name)
    line.setFixedHeight(1)
    return line


def _radius() -> int:
    return fieldbook.CARD_RADIUS if fieldbook.active() else 10


def _dialog_style() -> str:
    return (
        f"QDialog {{ background: {theme.WHITE}; }}"
        f"QComboBox {{ background: {theme.FIELD_BG}; border: 1px solid {theme.BORDER_STRONG};"
        f" border-radius: 8px; padding: 8px 10px; color: {theme.INK}; }}"
        f"QComboBox QAbstractItemView {{ background: {theme.WHITE}; selection-background-color: {theme.MINT}; }}"
    )


def _pro_style() -> str:
    """The Get Pro dialog's own sheets: the plan comparison, the payment panel and their type."""
    r = _radius()
    mono, display = fonts.MONO, theme.SERIF
    head_rule = fieldbook.SPINE if fieldbook.active() else theme.BORDER_STRONG
    return _dialog_style() + (
        f"QScrollArea {{ background: {theme.WHITE}; border: none; }}"
        f"QWidget#ProContent {{ background: {theme.WHITE}; }}"
        f"QFrame#ComparePanel {{ background: {theme.WHITE}; border: 1px solid {theme.BORDER}; border-radius: {r}px; }}"
        f"QFrame#ProColumn {{ background: {theme.ACCENT_SOFT}; border: 1px solid {theme.ACCENT_SOLID};"
        f" border-radius: {r}px; }}"
        f"QFrame#PayPanel {{ background: {theme.FOAM}; border: 1px solid {theme.BORDER}; border-radius: {r}px; }}"
        f"QFrame#ReceiverBox {{ background: {theme.WHITE}; border: 1px solid {theme.BORDER_STRONG};"
        f" border-radius: 9px; }}"
        f"QFrame#ComparePanel QLabel, QFrame#PayPanel QLabel, QFrame#ReceiverBox QLabel"
        f" {{ background: transparent; border: none; }}"
        f"QFrame#Rule {{ background: {theme.BORDER}; border: none; }}"
        f"QFrame#HeadRule {{ background: {head_rule}; border: none; }}"
        f"QLabel#ProSection {{ font-family: '{display}'; font-size: {fonts.LG}pt; font-weight: 600;"
        f" color: {theme.INK}; }}"
        f"QLabel#PlanName {{ font-family: '{display}'; font-size: {fonts.LG}pt; font-weight: 600;"
        f" color: {theme.INK}; }}"
        f"QLabel#PlanPrice {{ font-family: '{mono}'; font-size: {fonts.MD}pt; font-weight: 600;"
        f" color: {theme.INK}; }}"
        f"QLabel#PlanTerm, QLabel#ColumnHint {{ color: {theme.MUTED}; font-size: {fonts.XS}pt; }}"
        f"QFrame#ComparePanel QLabel#PlanTag {{ background: {theme.ACCENT_SOLID}; color: {theme.ACCENT_TEXT}; border-radius: 8px;"
        f" padding: 1px 8px; font-size: {fonts.XS}pt; font-weight: 600; }}"
        f"QLabel#FeatureName, QLabel#BenefitLead {{ color: {theme.INK}; font-weight: 600; }}"
        f"QLabel#FeatureNote {{ color: {theme.MUTED}; font-size: {fonts.SM}pt; }}"
        f"QLabel#BenefitText, QLabel#StepText {{ color: {theme.TEXT}; }}"
        f"QLabel#FinePrint {{ color: {theme.MUTED}; font-size: {fonts.SM}pt; }}"
        f"QLabel#Price {{ font-family: '{mono}'; font-size: {fonts.XL}pt; font-weight: 600; color: {theme.INK}; }}"
        f"QLabel#PriceTerm {{ color: {theme.MUTED}; }}"
        f"QLabel#Receiver {{ font-family: '{mono}'; font-size: {fonts.LG}pt; font-weight: 600;"
        f" color: {theme.INK}; }}"
        f"QFrame#PayPanel QLabel#StepNo {{ background: {theme.ACCENT_SOLID}; color: {theme.ACCENT_TEXT}; border-radius: 11px;"
        f" font-family: '{mono}'; font-size: {fonts.SM}pt; font-weight: 700; }}"
        f"QLabel#ProStepTitle {{ color: {theme.INK}; font-weight: 600; }}"
        f"QLabel#History {{ font-family: '{mono}'; font-size: {fonts.SM}pt; color: {theme.MUTED}; }}"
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


class PlanMark(QWidget):
    """A drawn tick (included) or dash (not included) in the plan comparison, in the theme's accent."""

    def __init__(self, included: bool, parent: QWidget | None = None):
        super().__init__(parent)
        self.included = included
        self.setFixedSize(22, 22)
        self.setAccessibleName("Included" if included else "Not included")
        self.setToolTip(self.accessibleName())
        theming.on_theme_changed(self._repaint)

    def _repaint(self) -> None:  # a Python method: on_theme_changed holds it weakly, a Qt slot cannot be
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt API)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        round_pen = (Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        if self.included:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(theme.ACCENT_SOLID))
            p.drawEllipse(QRectF(1, 1, 20, 20))
            p.setPen(QPen(QColor(theme.ACCENT_TEXT), 2.2, *round_pen))
            tick = QPainterPath(QPointF(6.5, 11.4))
            tick.lineTo(9.6, 14.4)
            tick.lineTo(15.6, 8)
            p.drawPath(tick)
        else:
            p.setPen(QPen(QColor(theme.SUBTLE), 2.2, *round_pen))
            p.drawLine(QPointF(7, 11), QPointF(15, 11))
        p.end()


class ProDialog(QDialog):
    """Free and Pro side by side, what Pro is for, and the form to send the transaction ID."""

    session_expired = pyqtSignal()
    pro_changed = pyqtSignal(object)  # the reloaded UserDTO, when the dialog found Pro switched on

    def __init__(self, facade: IBusinessFacade, parent: QWidget | None = None, reason: str = ""):
        super().__init__(parent)
        self._facade = facade
        self._plan = FALLBACK_PLAN
        self._pending = False
        self._status_tone = "MUTED"  # the theme colour the status line is drawn in
        self.setWindowTitle("GEE-Assist Pro")
        self.setMinimumSize(360, 360)
        theming.styled(self, _pro_style)

        # ---- header
        title = _heading("GEE-Assist Pro")
        self.status = _label()
        theming.styled(self.status, self._status_css)
        self.intro = _label("The free plan covers the whole Earth Engine workflow, from query to analysis. "
                            "Pro adds the AI that writes your queries and explains your results.", "Muted")
        self.reason = Banner()
        if reason:
            self.reason.show_info(reason)
        self.banner = Banner()

        # ---- the two columns: plans and benefits | how to pay
        self.compare_box = self._build_comparison()
        self.benefits_box = self._build_benefits()
        self.steps_box = self._build_payment()
        plans_column = QWidget()
        plans_layout = QVBoxLayout(plans_column)
        plans_layout.setContentsMargins(0, 0, 0, 0)
        plans_layout.setSpacing(20)
        plans_layout.addWidget(self.compare_box)
        plans_layout.addWidget(self.benefits_box)
        plans_layout.addStretch(1)
        pay_column = QWidget()
        pay_layout = QVBoxLayout(pay_column)
        pay_layout.setContentsMargins(0, 0, 0, 0)
        pay_layout.addWidget(self.steps_box)
        pay_layout.addStretch(1)
        self.body = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.body.addWidget(plans_column)
        self.body.addWidget(pay_column)

        # ---- the user's payments
        self.history_title = _label("Your payments", "ProSection")
        self.history = _label("", "History")
        self.history.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        content = QWidget(objectName="ProContent")
        self.content_layout = QVBoxLayout(content)
        self.content_layout.setSpacing(12)
        self.content_layout.addWidget(title)
        self.content_layout.addWidget(self.status)
        self.content_layout.addWidget(self.intro)
        self.content_layout.addWidget(self.reason)
        self.content_layout.addWidget(self.banner)
        self.content_layout.addSpacing(6)
        self.content_layout.addLayout(self.body)
        self.content_layout.addSpacing(8)
        self.content_layout.addWidget(self.history_title)
        self.content_layout.addWidget(self.history)
        self.content_layout.addStretch(1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(content)

        # ---- footer: always visible below the scrolling content
        self.close_button = QPushButton("Close", objectName="SecondaryButton")
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.footer = QHBoxLayout()
        self.footer.addStretch(1)
        self.footer.addWidget(self.close_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 18)
        layout.setSpacing(12)
        layout.addWidget(self.scroll, 1)
        layout.addWidget(_rule())
        layout.addLayout(self.footer)

        self.copy_button.clicked.connect(self.copy_number)
        self.close_button.clicked.connect(self.accept)
        self.submit_button.clicked.connect(self.submit)

        self._show_plan(FALLBACK_PLAN, self._facade.get_current_user())
        self.history_title.hide()
        self.history.hide()
        self._fit_to_screen()
        self.reload()

    # ------------------------------------------------------------- building
    def _build_comparison(self) -> QFrame:
        """Free and Pro as two columns of ticks, Pro tinted in the theme's accent."""
        box = QFrame(objectName="ComparePanel")
        grid = QGridLayout(box)
        grid.setContentsMargins(18, 16, 10, 12)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(0, 1)
        for column in (1, 2):
            grid.setColumnMinimumWidth(column, 80)
        rows = 2 + 2 * len(PLAN_FEATURES)
        grid.addWidget(QFrame(objectName="ProColumn"), 0, 2, rows, 1)  # first, so it is drawn under the cells

        heading = QWidget()
        heading_layout = QVBoxLayout(heading)
        heading_layout.setContentsMargins(0, 0, 0, 0)
        heading_layout.setSpacing(2)
        heading_layout.addWidget(_label("Compare plans", "ProSection"))
        heading_layout.addWidget(_label("Everything in Free is also in Pro.", "ColumnHint"))
        grid.addWidget(heading, 0, 0, Qt.AlignmentFlag.AlignBottom)

        self.plan_tags: dict[str, QLabel] = {}
        self.plan_prices: dict[str, QLabel] = {}
        for column, plan in ((1, "Free"), (2, "Pro")):
            head = QWidget()
            head_layout = QVBoxLayout(head)
            head_layout.setContentsMargins(4, 10, 4, 2)
            head_layout.setSpacing(2)
            tag = _label("Your plan", "PlanTag", wrap=False)
            tag.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
            policy = tag.sizePolicy()
            policy.setRetainSizeWhenHidden(True)  # both plan heads keep the same height either way
            tag.setSizePolicy(policy)
            tag.hide()
            price = _label("0 PKR", "PlanPrice", wrap=False)
            term = _label("always", "PlanTerm", wrap=False)
            for widget in (tag, _label(plan, "PlanName", wrap=False), price, term):
                head_layout.addWidget(widget, 0, Qt.AlignmentFlag.AlignHCenter)
            self.plan_tags[plan] = tag
            self.plan_prices[plan] = price
            if plan == "Pro":
                self.plan_term = term
            grid.addWidget(head, 0, column)
        grid.addWidget(_rule("HeadRule"), 1, 0, 1, 2)

        for index, (name, note, free) in enumerate(PLAN_FEATURES):
            row = 2 + 2 * index
            if index:
                grid.addWidget(_rule(), row - 1, 0, 1, 2)
            text = QWidget()
            text_layout = QVBoxLayout(text)
            text_layout.setContentsMargins(0, 0, 0, 0)
            text_layout.setSpacing(1)
            text_layout.addWidget(_label(name, "FeatureName"))
            text_layout.addWidget(_label(note, "FeatureNote"))
            text.setAccessibleName(f"{name}: {'free and Pro' if free else 'Pro only'}")
            grid.addWidget(text, row, 0)
            grid.addWidget(PlanMark(free), row, 1, Qt.AlignmentFlag.AlignCenter)
            grid.addWidget(PlanMark(True), row, 2, Qt.AlignmentFlag.AlignCenter)
        grid.setRowMinimumHeight(rows - 1, 8)  # breathing room inside the Pro column's foot
        return box

    def _build_benefits(self) -> QWidget:
        """Why Pro, in three short lines: what the AI does for you, and what paying commits you to."""
        box = QWidget()
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        layout.addWidget(_label("What Pro does for you", "ProSection"))
        self.benefit_texts: list[QLabel] = []
        for lead, text in (
            ("Skip the form.", "Write a request such as “Sentinel-2 NDVI for last summer” and the "
                               "assistant fills the dataset, dates and settings for you to check and run."),
            ("Understand every result.", "Each analysis map can come back with a plain-language explanation, "
                                         "saved in the project and ready for your PDF report."),
            ("No subscription.", ""),  # filled from the plan: its length is the server's
        ):
            row = QVBoxLayout()
            row.setSpacing(2)
            row.addWidget(_label(lead, "BenefitLead"))
            body = _label(text, "BenefitText")
            row.addWidget(body)
            self.benefit_texts.append(body)
            layout.addLayout(row)
        layout.addWidget(_label("The AI features use your own Gemini API key, set in Settings.", "FinePrint"))
        return box

    def _step(self, number: int, title: str, parent_layout: QVBoxLayout) -> None:
        row = QHBoxLayout()
        row.setSpacing(10)
        badge = QLabel(str(number), objectName="StepNo")
        badge.setFixedSize(22, 22)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(_label(title, "ProStepTitle"), 1)
        parent_layout.addLayout(row)

    def _build_payment(self) -> QFrame:
        """Price, where to send it, the transaction form and what happens next."""
        box = QFrame(objectName="PayPanel")
        layout = QVBoxLayout(box)
        layout.setContentsMargins(20, 18, 20, 20)
        layout.setSpacing(10)
        self.pay_title = _label("Get Pro", "ProSection")
        self.price = _label("", "Price", wrap=False)
        self.price_term = _label("", "PriceTerm")
        price_row = QHBoxLayout()
        price_row.setSpacing(8)
        price_row.addWidget(self.price, 0, Qt.AlignmentFlag.AlignBaseline)
        price_row.addWidget(self.price_term, 1, Qt.AlignmentFlag.AlignBaseline)
        layout.addWidget(self.pay_title)
        layout.addLayout(price_row)
        layout.addSpacing(6)

        # One label per step: a single wrapped rich-text label was cut short at the bottom.
        self.steps = [_label("", "StepText") for _ in range(3)]
        for step in self.steps:
            step.setTextFormat(Qt.TextFormat.RichText)

        self._step(1, "Send the fee", layout)
        layout.addWidget(self.steps[0])
        receiver_box = QFrame(objectName="ReceiverBox")
        receiver_layout = QHBoxLayout(receiver_box)
        receiver_layout.setContentsMargins(14, 8, 8, 8)
        receiver_layout.setSpacing(8)
        receiver_text = QVBoxLayout()
        receiver_text.setSpacing(0)
        self.receiver = _label("", "Receiver", wrap=False)
        self.receiver.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.receiver_name = _label("", "FeatureNote")
        receiver_text.addWidget(self.receiver)
        receiver_text.addWidget(self.receiver_name)
        self.copy_button = QPushButton("Copy number", objectName="SecondaryButton")
        self.copy_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_button.setToolTip("Copy the mobile account number")
        receiver_layout.addLayout(receiver_text, 1)
        receiver_layout.addWidget(self.copy_button, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(receiver_box)
        layout.addSpacing(8)

        # ---- the form (hidden while a payment waits for review)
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
        self.submit_button = BusyButton("Submit payment", "Sending…")
        self.submit_button.setDefault(True)
        form = QVBoxLayout(self.form_box)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(10)
        self._step(2, "Tell us how you paid", form)
        form.addWidget(self.steps[1])
        form.addWidget(QLabel("Paid with", objectName="FieldLabel"))
        form.addWidget(self.method)
        form.addWidget(self.method_error)
        for field in self.fields.values():
            field.input.returnPressed.connect(self.submit)
            form.addWidget(field)
        form.addSpacing(4)
        form.addWidget(self.submit_button)
        layout.addWidget(self.form_box)
        layout.addSpacing(8)

        self._step(3, "An administrator confirms it", layout)
        layout.addWidget(self.steps[2])
        return box

    # ------------------------------------------------------------- fitting the screen
    def _fit_to_screen(self) -> None:
        """Open at a comfortable size that never exceeds the screen it appears on."""
        parent = self.parentWidget()
        screen = (parent.screen() if parent is not None else None) or QGuiApplication.primaryScreen()
        if screen is None:
            self.resize(980, 720)
            return
        area = screen.availableGeometry()
        width = min(1040, int(area.width() * 0.94))
        height = min(860, int(area.height() * 0.9))
        self.resize(max(width, self.minimumWidth()), max(height, self.minimumHeight()))
        self._arrange()

    def _arrange(self) -> None:
        """Side by side on a wide window, stacked on a narrow one; tighter margins when narrow."""
        wide = self.width() >= WIDE_WIDTH
        direction = QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.TopToBottom
        if self.body.direction() != direction:
            self.body.setDirection(direction)
        self.body.setSpacing(28 if wide else 20)
        self.body.setStretch(0, 3 if wide else 0)
        self.body.setStretch(1, 2 if wide else 0)
        side = 28 if self.width() >= 560 else 16
        self.content_layout.setContentsMargins(side, 22, side, 16)
        self.footer.setContentsMargins(side, 0, side, 0)

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().resizeEvent(event)
        self._arrange()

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

    def _status_css(self) -> str:
        return f"font-weight: 600; color: {getattr(theme, self._status_tone)};"

    def _show_plan(self, plan: ProPlanDTO, user) -> None:
        self._plan = plan
        self._pending = plan.pending_payment_id is not None
        lifetime = plan.lifetime or (user is not None and user.is_admin)
        has_pro = lifetime or plan.is_pro
        if lifetime:
            text, tone = "You have Pro for life as an administrator.", "SUCCESS"
        elif plan.is_pro and plan.pro_expires_at is not None:
            text = f"Pro is active until {format_date(plan.pro_expires_at)}. Paying again adds {plan.duration_days} days."
            tone = "SUCCESS"
        elif plan.pro_expires_at is not None:
            text, tone = f"Your Pro ended on {format_date(plan.pro_expires_at)}. You are on the free plan.", "ERROR"
        else:
            text, tone = "You are on the free plan.", "MUTED"
        self.status.setText(text)
        self._status_tone = tone
        self.status.setStyleSheet(self._status_css())

        self.plan_tags["Free"].setVisible(not has_pro)
        self.plan_tags["Pro"].setVisible(has_pro)
        self.plan_prices["Pro"].setText(f"{plan.price_pkr} PKR")
        self.plan_term.setText(f"per {plan.duration_days} days")
        self.benefit_texts[2].setText(f"One payment covers {plan.duration_days} days. Pro then ends by itself: "
                                      "nothing renews and nothing is charged again.")

        self.pay_title.setText("Extend Pro" if plan.is_pro else "Get Pro")
        self.price.setText(f"{plan.price_pkr} PKR")
        self.price_term.setText(f"for {plan.duration_days} days of Pro")
        self.receiver.setText(plan.local_receiver_number)
        self.receiver_name.setText(f"Account name: {plan.receiver_name}" if plan.receiver_name else "")
        self.receiver_name.setVisible(bool(plan.receiver_name))
        labels = ", ".join(label for _id, label in plan.methods[:-1])
        labels = f"{labels} or {plan.methods[-1][1]}" if len(plan.methods) > 1 else plan.methods[0][1]
        texts = (
            f"Open {labels} and use <b>Send money</b> to a mobile account. Send <b>{plan.price_pkr} PKR</b> to:",
            "Enter the number you paid from and the transaction ID (TID) from the confirmation SMS.",
            f"Usually within a few hours. Pro then lasts {plan.duration_days} days and stops by itself "
            f"until you pay again.",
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
        self.copy_button.setText("Copied")
        QTimer.singleShot(2000, self._reset_copy_button)

    def _reset_copy_button(self) -> None:
        try:
            self.copy_button.setText("Copy number")
        except RuntimeError:  # the dialog was closed meanwhile
            pass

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
                self._show_banner_error(" ".join(elsewhere))
            return
        for field in self.fields.values():
            field.set_text("")
        self._pending = True
        self.form_box.hide()
        self.submit_button.hide()
        self.banner.show_success(result.message)
        self.scroll.ensureWidgetVisible(self.banner)
        run_task(self, self._facade.list_my_payments, on_success=self._on_payments, on_error=lambda _exc: None)

    def _on_submit_error(self, exc: Exception) -> None:
        self.submit_button.set_busy(False)
        self._on_error(exc)

    def _show_banner_error(self, text: str) -> None:
        self.banner.show_error(text)
        self.scroll.ensureWidgetVisible(self.banner)

    def _on_error(self, exc: Exception) -> None:
        if isinstance(exc, SessionExpiredError):
            self.session_expired.emit()
        self._show_banner_error(_error_text(exc))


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
