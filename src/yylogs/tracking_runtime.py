"""Independent status strips. All use the same strictly scoped, asynchronous feed."""

from copy import deepcopy
from time import monotonic, time

from PySide6.QtCore import (
    QObject,
    QPoint,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QGuiApplication, QPainter
from PySide6.QtWidgets import QWidget

from yylogs.overlay_resize import set_overlay_input_transparent
from yylogs.tracking_paint import example, render
from yylogs.tracking_profile import (
    PANELS,
    TITLES,
    VISIBLE,
    aliases_at,
    load,
    store,
    watch_selection,
)

SIZES = {"team": 524, "boss": 622, "own": 718, "cd": 432}


def initial_box(key, area):
    w = min(area.width(), SIZES[key])
    step = 68
    upper = max(146, round(area.height() * 0.15))
    lower = min(area.height() - 150, round(area.height() * 0.79))
    y = {"team": upper, "boss": upper + step, "own": lower, "cd": lower + step}[key]
    return ((area.width() - w) // 2, max(0, y), w, 60)


class StatusStrip(QWidget):
    visibility_changed = Signal(bool)
    user_hidden = Signal()

    def __init__(self, hub, key):
        # Windows hides owned tool windows when the owner is minimized, even
        # while QWidget.isVisible() stays true. TrackingHub owns their lifetime.
        super().__init__(
            None,
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.hub, self.panel = hub, key
        self.setWindowTitle("喵喵小助手 · " + TITLES[key])
        self.setAccessibleName(TITLES[key] + "浮窗")
        self.prefix = f"tracks/{key}/"
        m, meter = hub.meow, hub.w.capture_floating
        target = m.value(self.prefix + "screen", "")
        screen = next(
            (s for s in QGuiApplication.screens() if s.name() == target),
            QGuiApplication.primaryScreen(),
        )
        r = screen.availableGeometry()
        x, y, width, height = initial_box(key, r)
        self.manual_position = r.topLeft() + QPoint(
            m.value(self.prefix + "x", x), m.value(self.prefix + "y", y)
        )
        self.manual_size = QSize(
            max(125, min(1600, m.value(self.prefix + "width", width))),
            max(44, min(600, m.value(self.prefix + "height", height))),
        )
        self._manual_content_percent = max(55, min(200, m.value(self.prefix + "scale", 100)))
        self.content_percent = self._manual_content_percent
        self._opacity = max(30, min(100, m.value(key + "/opacity", 100)))
        self.click_through = meter.click_through
        self.adjust_mode = False
        self._empty_hidden = True
        self._active = []
        self.fixed = key in ("team","boss") and m.value(self.prefix+"fixed",False)
        self.recent = key=="cd" and m.value(self.prefix+"recent",True)
        self._painted = []
        self._drag = None
        self._adjust = QTimer(self)
        self._adjust.setSingleShot(True)
        self._adjust.timeout.connect(self.end_adjust_mode)
        self.setWindowOpacity(0)
        self._refresh_scale_layout()
        self._position_overlay(screen=screen)
        meter.click_through_changed.connect(self.set_click_through)
        self.user_hidden.connect(lambda: hub.w.save_overlay_visibility(VISIBLE[key], False))
        self.visibility_changed.connect(m.notify_layout)

    @property
    def selection(self):
        return self.hub.selection

    def _refresh_scale_layout(self):
        self.content_percent = self._manual_content_percent
        self.resize(self.manual_size)
        self.update()

    def _position_overlay(self, point=None, screen=None):
        point = self.manual_position if point is None else point
        screen = screen or QGuiApplication.screenAt(point) or QGuiApplication.primaryScreen()
        r = screen.availableGeometry()
        self.manual_position = QPoint(
            max(r.left(), min(point.x(), r.right() + 1 - self.width())),
            max(r.top(), min(point.y(), r.bottom() + 1 - self.height())),
        )
        self.move(self.manual_position)

    def _save_manual_position(self):
        m = self.hub.meow
        if not self.hub.w.remember_overlays:
            return
        screen = QGuiApplication.screenAt(self.manual_position) or QGuiApplication.primaryScreen()
        diff = self.manual_position - screen.availableGeometry().topLeft()
        for prop, value in (("x", diff.x()), ("y", diff.y()), ("screen", screen.name())):
            m.pref.setValue(self.prefix + prop, value)

    def _save_manual_size(self):
        if not self.hub.w.remember_overlays:
            return
        for prop, value in (
            ("width", self.width()),
            ("height", self.height()),
            ("scale", self.content_percent),
        ):
            self.hub.meow.pref.setValue(self.prefix + prop, value)

    def set_click_through(self, on):
        self.click_through = bool(on)
        self._drag = None
        set_overlay_input_transparent(
            self, self._empty_hidden or (self.click_through and not self.adjust_mode)
        )

    def set_opacity(self, value):
        self._opacity = max(30, min(100, value))
        if not self._empty_hidden:
            self.setWindowOpacity(self._opacity / 100.0)

    def present(self, items, now=None):
        now = time() * 1000 if now is None else now
        if self.panel=="cd" and not self.recent:
            items=[r for r in items if not r.get('usedAt')]
        # Live recipients have different deadlines. A short delay delivering
        # the UI frame must not hide the remaining players' shared buff.
        if self.panel=="team":
            from yylogs.tracking_feed import advance_team
            items=[v for row in items if (v:=(advance_team(row,now) if row.get("recipients") else row))]
        self._active = [r for r in items if r.get("expires") is None or r["expires"] > now]
        if self._active and self.adjust_mode:
            self._adjust.stop()
            self.adjust_mode = False
        # An empty transparent strip stays subscribed and mouse-transparent.
        # Only show placeholders when explicitly pinned or editing the layout.
        hide = not (self._active or self.adjust_mode or
                    (self.fixed and self.hub.meow.should_show()))
        if hide != self._empty_hidden:
            self._empty_hidden = hide
            self.setWindowOpacity(0.0 if hide else self._opacity / 100.0)
            self.set_click_through(self.click_through)
            if hide:
                self._painted = []
        idle = not (self._active or self.adjust_mode or hide)
        if not hide and (not idle or not getattr(self, '_idle', False)):
            self.update()
        self._idle = idle

    def paintEvent(self, event):
        with QPainter(self) as q:
            q.setCompositionMode(QPainter.CompositionMode_Source)
            q.fillRect(self.rect(), Qt.transparent)
            q.setCompositionMode(QPainter.CompositionMode_SourceOver)
            if self.adjust_mode:
                render(
                    q,
                    self.panel,
                    example(self.panel, self.hub.profile),
                    self.width(),
                    self.height(),
                    self.content_percent,
                    now=0,
                )
            else:
                self._painted = render(
                    q, self.panel, self._active, self.width(), self.height(), self.content_percent,
                    pinned=self.hub.profile[self.panel] if self.fixed else None
                )

    def show_on_desktop(self):
        self._position_overlay()
        self.present(self._active)
        self.show()

    def showEvent(self, event):
        super().showEvent(event)
        self.set_click_through(self.click_through)
        self.visibility_changed.emit(True)

    def hideEvent(self, event):
        self._drag = None
        self._adjust.stop()
        self.adjust_mode = False
        self.present([])
        super().hideEvent(event)
        self.visibility_changed.emit(False)

    def begin_adjust_mode(self, seconds=10):
        if self._active:
            return
        self.adjust_mode = True
        self.present([])
        self._adjust.start(round(1000 * seconds))

    def end_adjust_mode(self):
        self.adjust_mode = False
        self._adjust.stop()
        self.present(self._active)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and (not self.click_through or self.adjust_mode):
            self._drag = event.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, event):
        if self._drag is not None:
            self._position_overlay(point=event.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, event):
        if self._drag is not None:
            self._drag = None
            self._save_manual_position()
            self.hub.meow.notify_layout()

    def hide_by_user(self):
        self.hide()
        self.user_hidden.emit()

    def closeEvent(self, event):
        event.ignore()
        self.hide_by_user()

    def close_picker(self):
        pass

    def apply_theme(self, palette):
        self.update()

    def save_state(self):
        if self._drag is not None:
            self._save_manual_position()
            self._drag = None

    def diagnostic_state(self, latest, session, start_ms):
        from yylogs.overlay_diagnostics import buff_state, window_state

        source = self.hub.source
        current = source and source[0] == latest and source[1] == session and source[2] >= start_ms
        visible = not self._empty_hidden and self.isVisible()
        nums = [r["id"] for r in self._painted if not r.get("cast")] if current and visible else []
        return buff_state(
            window=window_state(self),
            label="实时观测" if nums else None,
            selection=self.selection,
            evidence=self.hub.evidence if current else None,
            shown_self=nums if self.panel in ("own", "cd") else (),
            shown_boss=nums if self.panel == "boss" else (),
            selection_pending=self.hub.pending,
        )


class TrackingHub(QObject):

    def __init__(self, meow, home):
        super().__init__(meow)
        self.meow, self.w, self.home = meow, meow.w, home
        self.controller = self.w.recording_controls.controller
        self.profile = load(home)
        self.labels = aliases_at(home)
        self.selection = watch_selection(self.profile)
        self.pending=False
        self.evidence, self.source = {}, None
        self.scope = None
        self.revision = 0
        for key in PANELS:
            meow.wanted[VISIBLE[key]] = meow.value(f"tracks/{key}/on", True)

    def windows(self):
        panels = self.w.buff_monitors
        if not panels:
            for k in PANELS:
                panels[k] = StatusStrip(self, k)
            self.w.buff_monitor, self.w.boss_debuff = panels["own"], panels["boss"]
            for key in ("own", "boss"):
                panels[key].visibility_changed.connect(
                    lambda visible, k=key: self.w.update_buff_monitor_label(k, visible)
                )
        return panels

    def enabled(self):
        scoped=getattr(self.meow,'_session_values',{})
        return tuple(k for k in PANELS if scoped.get(k,self.meow.wanted[VISIBLE[k]]) and self.profile[k])

    def sync(self):
        if self.meow.closing:
            return
        allowed = self.enabled() if self.meow.should_show() else ()
        if allowed:
            self.windows()
        for k, widget in self.w.buff_monitors.items():
            if k in allowed and not widget.isVisible():
                widget.show_on_desktop()
            elif k not in allowed and widget.isVisible():
                widget.hide()
        for k, widget in self.w.buff_monitors.items():
            if k in allowed:
                widget.present(widget._active if self.meow.live else [])

    def recheck(self):
        if not self.meow.live:
            for widget in self.w.buff_monitors.values():widget.present([])

    def commit(self, draft, labels):
        store(self.home, draft, labels)
        self.labels = dict(labels)
        self.profile = deepcopy(draft)
        self.selection = watch_selection(draft)
        self.w._unopened_buff_selection = self.selection
        self.revision += 1
        self.sync()
        for win in self.w.buff_monitors.values():
            win.update()
        layout = self.w.editor_pages.get("layout")
        if layout:
            layout.canvas.cache_key = None
            layout.canvas.update()

    def stop(self):
        for widget in self.w.buff_monitors.values():
            widget.present([])
            widget.hide()
