"""Presentation and shared controls for the local desktop assistant."""

from PySide6.QtCore import Qt, Signal, QRectF, QPointF, QSignalBlocker, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QFrame,
    QPushButton,
    QAbstractButton,
    QButtonGroup,
    QSlider,
    QSpinBox,
    QSizePolicy,
    QAbstractSpinBox,
    QStyle,
)
from yylogs.icons import icon
from yylogs.ui_theme import section_rule


def studio_styles(p):
    return f"""
    QFrame#sidebar {{border-right:1px solid {p["divider"]};}}
    QLabel[kind='brand'] {{font-size:17px;font-weight:700;}}
    QLabel[kind='navGroup'] {{font-size:13px;font-weight:600;color:{p["subtle"]};padding:4px 12px;}}
    QLabel[kind='title'] {{font-size:20px;font-weight:700;}}
    QLabel[kind='headline'] {{font-size:18px;font-weight:700;}}
    QLabel[kind='heading'] {{font-size:16px;font-weight:600;}}
    QLabel[kind='caption'],QLabel[kind='draft'] {{font-size:13px;color:{p["subtle"]};}}
    QLabel[kind='small'] {{font-size:13px;}}
    QLabel[kind='value'] {{font-weight:600;font-size:15px;}}
    QLabel[kind='recordTitle'] {{font-size:17px;}}
    QPushButton[sectionNav='true'] {{font-size:15px;padding:8px 10px;text-align:left;border-radius:9px;}}
    QPushButton[sectionNav='true']:checked {{font-weight:600;border:none;background:{p["tint"]};color:{p["accent_text"]};}}
    QPushButton[sectionNav='true']:focus {{border:1px solid {p["accent"]};}}
    QPushButton#studioPrimary {{font-size:14px;font-weight:600;background:{p["primary"]};color:{p["primary_text"]};
        border:none;border-radius:8px;padding:8px 18px;min-height:20px;}}
    QPushButton#studioPrimary:hover {{background:{p["primary_hover"]};}}
    QPushButton#studioPrimary:pressed {{background:{p["accent_text"]};}}
    QPushButton#studioPrimary:disabled {{background:{p["tint"]};color:{p["accent_text"]};}}
    QPushButton#studioPrimary:focus {{border:1px solid {p["accent_label"]};}}
    QPushButton[studioLink='true'] {{background:transparent;color:{p["accent_text"]};border:1px solid transparent;padding:5px 9px;}}
    QPushButton[studioLink='true']:hover {{background:{p["tint"]};}}
    QPushButton[studioLink='true']:focus {{border:1px solid {p["accent"]};}}
    QFrame[studioCard='true'],QFrame#helpSheet {{background:{p["panel"]};border:1px solid {p["divider"]};border-radius:14px;}}
    QFrame[seg='true'] {{background:{p["raised"]};border:1px solid {p["divider"]};border-radius:9px;}}
    QPushButton[seg='true'] {{font-size:14px;color:{p["muted"]};background:transparent;border-radius:6px;padding:3px 12px;border:1px solid transparent;}}
    QPushButton[seg='true']:hover {{color:{p["accent_text"]};}}
    QPushButton[seg='true']:checked {{color:{p["accent_text"]};background:{p["panel"]};font-weight:600;border:1px solid {p["line"]};}}
    QPushButton[seg='true']:focus {{border-color:{p["accent"]};}}
    QFrame[studioCard='true'] QSpinBox#numberInput {{background:{p["raised"]};border:1px solid {p["line"]};
        border-radius:7px;padding:4px 6px;font-size:14px;}}
    QFrame[studioCard='true'] QSpinBox#numberInput:focus {{border-color:{p["accent"]};}}
    QSlider#studioSlider::groove:horizontal {{height:5px;background:{p["line"]};border-radius:2px;}}
    QSlider#studioSlider::sub-page:horizontal {{background:{p["accent"]};border-radius:2px;}}
    QSlider#studioSlider::handle:horizontal {{width:14px;margin:-6px 0;background:{p["panel"]};border:2px solid {p["accent"]};border-radius:8px;}}
    QSlider#studioSlider::handle:horizontal:hover {{background:{p["tint"]};}}
    QSlider#studioSlider:disabled {{background:transparent;}}
    QFrame[studioCard='true'] QLineEdit[searchBox='true'] {{background:{p["raised"]};}}
    QPushButton[recentRow='true'] {{background:transparent;border:1px solid transparent;border-radius:8px;padding:0;}}
    QPushButton[recentRow='true']:hover {{background:{p["raised"]};}}
    QPushButton[recentRow='true']:focus {{border-color:{p["accent"]};}}
    QScrollBar:vertical {{width:10px;background:transparent;margin:0;}}
    QScrollBar::handle:vertical {{background:{p["line"]};min-height:30px;border-radius:4px;}}
    QScrollBar::handle:vertical:hover {{background:{p["faint"]};}}
    QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {{height:0;}}
    QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {{background:transparent;}}
    """


def label(value, kind="", wrap=False):
    t = QLabel(value)
    t.setTextFormat(Qt.PlainText)
    t.setWordWrap(wrap)
    if kind:
        t.setProperty("kind", kind)
    return t


def row(box, gap=12):
    h = QHBoxLayout()
    h.setSpacing(gap)
    box.addLayout(h)
    return h


def card(parent=None, pad=22, gap=14):
    c = QFrame(parent)
    c.setProperty("studioCard", True)
    l = QVBoxLayout(c)
    l.setContentsMargins(pad, pad, pad, pad)
    l.setSpacing(gap)
    return c, l


def link(title, fn):
    b = QPushButton(title)
    b.setProperty("studioLink", True)
    b.clicked.connect(fn)
    b.setCursor(Qt.PointingHandCursor)
    b.setMinimumHeight(32)
    return b


class Switch(QAbstractButton):
    """A checkable, focusable switch with a normal keyboard action."""

    def __init__(self, w, name):
        super().__init__()
        self.w = w
        self.setCheckable(True)
        self.setAccessibleName(name)
        self.setFixedSize(42, 28)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)

    def paintEvent(self, e):
        p = self.w.p
        on = self.isChecked()
        with QPainter(self) as q:
            q.setRenderHint(QPainter.Antialiasing)
            if not self.isEnabled():
                q.setOpacity(0.45)
            if self.hasFocus() and self.focusPolicy() != Qt.NoFocus:
                q.setPen(QPen(QColor(p["accent"]), 1))
                q.drawRoundedRect(QRectF(1, 1, 40, 26), 13, 13)
            col = QColor(
                p["accent"] if on else ("#525b6d" if self.w.dark else "#c1c7d3")
            )
            if self.underMouse():
                col = col.darker(109)
            q.setBrush(col)
            q.setPen(Qt.NoPen)
            q.drawRoundedRect(QRectF(3, 4, 36, 20), 10, 10)
            q.setBrush(QColor("#ffffff" if not self.w.dark or not on else "#2a1a26"))
            q.drawEllipse(QPointF(29 if on else 13, 14), 7.2, 7.2)


class Segment(QFrame):
    changed = Signal(int)

    def __init__(self, options):
        super().__init__()
        self.setProperty("seg", True)
        self.g = QButtonGroup(self)
        l = QHBoxLayout(self)
        l.setContentsMargins(3, 3, 3, 3)
        l.setSpacing(2)
        for i, title in enumerate(options):
            b = QPushButton(title)
            b.setCheckable(True)
            b.setProperty("seg", True)
            b.setMinimumHeight(29)
            b.setCursor(Qt.PointingHandCursor)
            self.g.addButton(b, i)
            l.addWidget(b)
        self.g.idClicked.connect(self.changed)
        self.setIndex(0)

    def setIndex(self, i):
        (self.g.button(i) or self.g.button(0)).setChecked(True)

    def index(self):
        return self.g.checkedId()


class Slider(QSlider):
    def wheelEvent(self, e):
        if self.hasFocus():
            super().wheelEvent(e)
        else:
            e.ignore()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            val = QStyle.sliderValueFromPosition(
                self.minimum(),
                self.maximum(),
                round(e.position().x()) - 9,
                max(1, self.width() - 18),
            )
            self.setValue(val)
        super().mousePressEvent(e)


class Field(QSpinBox):
    def wheelEvent(self, e):
        if self.hasFocus():
            super().wheelEvent(e)
        else:
            e.ignore()


class NumberRow(QWidget):
    changed = Signal(int)

    def __init__(self, name, low, high, unit="", step=1, caption=84):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(18)
        t = label(name)
        t.setMinimumWidth(caption)
        self.slider = Slider(Qt.Horizontal)
        self.slider.setObjectName("studioSlider")
        self.slider.setCursor(Qt.PointingHandCursor)
        self.slider.setMinimumHeight(26)
        self.field = Field()
        self.field.setObjectName("numberInput")
        self.field.setAlignment(Qt.AlignCenter)
        self.field.setFixedSize(92, 34)
        self.field.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.field.setSuffix(unit)
        self.field.setKeyboardTracking(False)
        for el in (self.slider, self.field):
            el.setRange(low, high)
            el.setSingleStep(step)
            el.setAccessibleName(name)
        t.setBuddy(self.field)
        layout.addWidget(t)
        layout.addWidget(self.slider, 1)
        layout.addWidget(self.field)
        self.field.valueChanged.connect(self.slider.setValue)
        self.slider.valueChanged.connect(self.field.setValue)
        self.slider.valueChanged.connect(self.changed)

    def setValue(self, value):
        with QSignalBlocker(self):
            self.field.setValue(value)
            self.slider.setValue(value)

    def value(self):
        return self.slider.value()


def toolbar_state(w):
    key = w.active_section
    edit = key in ("layout", "tracking", "alerts")
    dirty = edit and w.editor_pages[key].dirty
    w.cancel_edit.setVisible(bool(dirty))
    w.apply_edit.setVisible(edit)
    w.apply_edit.setText({"layout": "应用布局", "tracking": "保存监控"}.get(key, "保存提醒"))
    w.apply_edit.setEnabled(bool(dirty))
    w.mode_badge.setText(
        "尚未应用"
        if dirty
        else (getattr(w.editor_pages.get(key), "message", "") if edit else "")
    )
    w.mode_badge.setVisible(bool(w.mode_badge.text()))


class EditPage(QWidget):
    def __init__(self, w):
        super().__init__()
        self.w = w
        self.dirty = False
        self.message = ""
        self.feedback = QTimer(self)
        self.feedback.setSingleShot(True)
        self.feedback.timeout.connect(self.clear_message)

    def clear_message(self):
        self.message = ""
        toolbar_state(self.w)

    def modified(self, changed):
        self.message = ""
        self.dirty = bool(changed)
        toolbar_state(self.w)

    def saved(self, message):
        self.dirty = False
        self.message = message
        toolbar_state(self.w)
        self.feedback.start(3200)

    def retheme(self):
        self.update()

    def activate(self):
        if not self.dirty:
            self.revert()


def new_page(w, key):
    if key == "tracking":
        from yylogs.studio_tracking import TrackingPage

        return TrackingPage(w)
    if key == "layout":
        from yylogs.studio_layout import LayoutPage

        return LayoutPage(w)
    from yylogs.studio_guides import AlertPage, SkillsPage

    return (AlertPage if key == "alerts" else SkillsPage)(w)


def capture_home(w, box):
    box.setSpacing(14)
    recent, stack = card(pad=20, gap=5)
    w.recent_sheet = recent
    h = row(stack)
    h.addWidget(label("最近战斗", "headline"))
    h.addStretch()
    h.addWidget(link("全部记录   ›", lambda: w.navigate("records")))
    w.recent_rows = QVBoxLayout()
    w.recent_rows.setSpacing(0)
    stack.addLayout(w.recent_rows)
    box.addWidget(recent)


def refresh_recent(w):
    if not hasattr(w, "recent_rows"):
        return
    # Rebuilding a playback selector also resets the idle connection lights.
    # Leave it alone on navigation and on a refresh with unchanged records.
    records_key = tuple((r['id'], r.get('timestamp'), r.get('duration'),
                         r.get('display_name'), r.get('display_name_is_custom'),
                         r.get('encounter_label')) for r in w.reports)
    if records_key != getattr(w,'_playback_records_key',None):
        c = w.recording_controls
        c.update_records()
        w._playback_records_key = records_key
        if (getattr(c,'read_enabled',False) and not c.controller.busy
                and not c.loading and getattr(c,'_last_report',None) and c._last_report[0]):
            c.title.setText('YYLOGS 已连接')
    from yylogs.app import local_record_datetime

    l = w.recent_rows
    while l.count():
        old = l.takeAt(0).widget()
        if old:
            old.hide()
            old.deleteLater()
    records = sorted(w.reports, key=lambda r: r.get("timestamp", ""), reverse=True)[:4]
    if not records:
        note = label("保存第一场战斗后，这里会显示最近的记录。", "muted")
        note.setMinimumHeight(72)
        l.addWidget(note)
        return
    for r in records:
        title = (
            (r.get("display_name") if r.get("display_name_is_custom") else "")
            or r.get("encounter_label")
            or r.get("display_name")
            or "副本记录"
        )
        btn = QPushButton()
        btn.setProperty("recentRow", True)
        btn.setFixedHeight(54)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setAccessibleName("查看战斗分析 " + title)
        btn.clicked.connect(lambda _, key=r["id"]: w.open_record_id(key))
        line = QHBoxLayout(btn)
        line.setContentsMargins(8, 0, 12, 0)
        line.setSpacing(16)
        badge = label("")
        badge.setPixmap(icon("swords", w.p["accent_text"], 19).pixmap(19, 19))
        line.addWidget(badge)
        name = label(title, "value")
        name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        name.setToolTip(title)
        line.addWidget(name, 1)
        stamp = local_record_datetime(r["timestamp"])
        secs = r.get("duration")
        duration = (
            "%d 分 %02d 秒" % divmod(int(secs), 60)
            if isinstance(secs, (float, int))
            else "—"
        )
        outcome = r.get("record_outcome")
        if r.get("kill_verified") or r.get("dungeon_complete_verified"):
            outcome = "boss_kill"
        result, tone = {
            "boss_kill": ("击杀", "good"),
            "instance_reset": ("副本重开", "warn"),
            "scene_exit": ("中途离场", "muted"),
        }.get(outcome, ("未确认", "subtle"))
        for text, width in [
            (stamp.strftime("%m 月 %d 日   %H:%M"), 152),
            (duration, 110),
            (result, 108),
        ]:
            t = label(text, "muted")
            t.setFixedWidth(width)
            t.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            line.addWidget(t)
            if text == result:
                t.setStyleSheet(f"color:{w.p[tone]};font-weight:500")
        end = label("")
        end.setPixmap(icon("chevron-right", w.p["subtle"], 16).pixmap(16, 16))
        line.addWidget(end)
        for t in btn.findChildren(QLabel):
            t.setAttribute(Qt.WA_TransparentForMouseEvents)
        l.addWidget(btn)
