"""Resize and input handling shared by the frameless overlays."""
from math import sqrt

from PySide6.QtCore import QLineF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QMenu, QWidget


MIN_SCALE, MAX_SCALE = 70, 130
BUFF_SIZE_PREFERENCE = 'buff_monitor_size'
BUFF_CONTENT_SCALE_PREFERENCE = 'buff_monitor_content_scale'
MIN_CONTENT_SCALE, MAX_CONTENT_SCALE = 55, 200


def saved_content_scale(value, default):
    if type(value) is int and MIN_CONTENT_SCALE <= value <= MAX_CONTENT_SCALE:
        return value
    return default


def set_overlay_input_transparent(widget, enabled):
    # Changing QWidget flags hides and shows the layered tool window. Change
    # the existing platform window's input flag without mapping it again.
    handle = widget.windowHandle()
    if handle is not None and bool(handle.flags() & Qt.WindowTransparentForInput) != enabled:
        handle.setFlag(Qt.WindowTransparentForInput, enabled)
        widget.update()


def saved_window_size(value):
    if (isinstance(value, (list, tuple)) and len(value) == 2
            and all(type(dimension) is int and 0 < dimension <= 100000 for dimension in value)):
        return QSize(*value)
    return None


class OverlayResizeGrip(QWidget):
    size_requested = Signal(QSize)
    resize_finished = Signal()
    reset_requested = Signal()

    def __init__(self, window):
        super().__init__(window)
        self.setAccessibleName('悬浮窗尺寸手柄')
        self.setToolTip('横拖调宽度，竖拖调高度，文字随尺寸变化；方向键微调，双击复原')
        self.setCursor(Qt.SizeFDiagCursor)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.TabFocus)
        self._drag = None
        self._pending = None
        self._changed = False
        self._frame = QTimer(self, singleShot=True, interval=16)
        self._frame.timeout.connect(self._apply_pending)
        self._ink = QColor()
        self._accent = QColor()

    def set_theme(self, palette):
        self._ink = QColor(palette['subtle'])
        self._accent = QColor(palette['accent_text'])
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            color = self._accent if self.underMouse() or self._drag or self.hasFocus() else self._ink
            painter.setPen(QPen(color, 1.1))
            end_x, end_y = self.width() - 2.5, self.height() - 2.5
            step = min(3., (min(end_x, end_y) - .5) / 3)
            for i in range(1, 4):
                length = i * step
                painter.drawLine(QLineF(end_x - length, end_y, end_x, end_y - length))

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return super().mousePressEvent(event)
        window = self.window()
        self._drag = (event.globalPosition().toPoint(), window.size(), window.pos(),
                      window.content_percent)
        self._changed = False
        self.update()
        event.accept()

    @property
    def resize_origin(self):
        return self._drag[2] if self._drag is not None else None

    def content_scale_for(self, size):
        if self._drag is None:
            reference, percent = self.window().size(), self.window().content_percent
        else:
            _, reference, _, percent = self._drag
        # Either axis can change the font, while a diagonal drag that doubles
        # both gives twice the text size. Use the gesture origin to avoid drift.
        area = max(1, size.width()) * max(1, size.height())
        reference_area = max(1, reference.width()) * max(1, reference.height())
        return max(MIN_CONTENT_SCALE, min(MAX_CONTENT_SCALE,
                   round(percent * sqrt(area / reference_area))))

    def _queue_size(self, point):
        origin, size, _, _ = self._drag
        delta = point.toPoint() - origin
        self._pending = size + QSize(delta.x(), delta.y())
        if not self._frame.isActive():
            self._frame.start()

    def _apply_pending(self):
        value, self._pending = self._pending, None
        if value is not None:
            self._changed |= self._apply_size(value)

    def _apply_size(self, size):
        before = self.window().size()
        if size != before:
            self.size_requested.emit(size)
        return self.window().size() != before

    def mouseMoveEvent(self, event):
        if self._drag is not None and event.buttons() & Qt.LeftButton:
            self._queue_size(event.globalPosition())
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._drag is not None and event.button() == Qt.LeftButton:
            self._queue_size(event.globalPosition())
            self.finish()
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def finish(self):
        self._frame.stop()
        self._apply_pending()
        self._drag = None
        if self._changed:
            self._changed = False
            self.resize_finished.emit()
        self.update()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.finish()
            self.reset_requested.emit()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def _nudge(self, dx, dy):
        if self._apply_size(self.window().size() + QSize(dx, dy)):
            self.resize_finished.emit()

    def keyPressEvent(self, event):
        directions = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0),
                      Qt.Key_Up: (0, -1), Qt.Key_Down: (0, 1)}
        if event.key() in directions:
            dx, dy = directions[event.key()]
            step = 24 if event.modifiers() & Qt.ShiftModifier else 6
            self._nudge(dx * step, dy * step)
            event.accept()
        elif event.key() == Qt.Key_Home:
            self.reset_requested.emit()
            event.accept()
        else:
            super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        for label, dx, dy in (('加宽', 24, 0), ('收窄', -24, 0), ('加高', 0, 24), ('降低', 0, -24)):
            menu.addAction(label, lambda x=dx, y=dy: self._nudge(x, y))
        menu.addSeparator()
        menu.addAction('恢复默认尺寸', self.reset_requested.emit)
        menu.exec(event.globalPos())
        menu.deleteLater()
        event.accept()
