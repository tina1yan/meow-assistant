"""The HP/qi pair uses one physical-pixel rectangle relative to a work area.

Qt window geometry is in logical pixels. Only this boundary converts coordinates.
The saved fractions refer to available travel, so center and both edges survive
resolution changes. A small screen only constrains the current view.
"""

from dataclasses import dataclass
from math import ceil, isfinite
from PySide6.QtCore import QPoint, QRect, QSize, QTimer, Slot
from PySide6.QtGui import QGuiApplication

MIN_WIDTH, MIN_HEIGHT = 240, 44
DEFAULT_WIDTH, DEFAULT_HEIGHT = 720, 64


def screen_for(name):
    return next(
        (s for s in QGuiApplication.screens() if s.name() == name),
        QGuiApplication.primaryScreen(),
    )


def bounded(value, maximum):
    return min(max(0, value), max(0, maximum))


def anchor(x, y, width, height, bounds):
    def ratio(pos, span):
        return bounded(pos, span) / span if span > 0 else 0.5

    return ratio(x, bounds.width() - width), ratio(y, bounds.height() - height)


def place(fractions, width, height, bounds):
    return (
        round(max(0, bounds.width() - width) * fractions[0]),
        round(max(0, bounds.height() - height) * fractions[1]),
    )


@dataclass(frozen=True)
class WorkArea:
    name: str
    rect: QRect
    dpr: float

    @classmethod
    def of(cls, screen):
        return cls(screen.name(), screen.availableGeometry(), screen.devicePixelRatio())

    @property
    def pixels(self):
        return QSize(
            round(self.rect.width() * self.dpr), round(self.rect.height() * self.dpr)
        )

    def pixel_offset(self, point):
        p = point - self.rect.topLeft()
        return round(p.x() * self.dpr), round(p.y() * self.dpr)

    def logical_size(self, width, height):
        # The last fraction of a logical pixel stays completely transparent.
        return QSize(ceil(width / self.dpr), ceil(height / self.dpr))

    def logical_rect(self, x, y, width, height):
        size = self.logical_size(width, height).boundedTo(self.rect.size())
        offset = QPoint(
            bounded(round(x / self.dpr), self.rect.width() - size.width()),
            bounded(round(y / self.dpr), self.rect.height() - size.height()),
        )
        return QRect(self.rect.topLeft() + offset, size)


@dataclass(frozen=True)
class Placement:
    screen: str
    width: int
    height: int
    fractions: tuple

    @classmethod
    def from_pixels(cls, area, x, y, width, height):
        w, h = max(MIN_WIDTH, width), max(MIN_HEIGHT, height)
        return cls(area.name, w, h, anchor(x, y, w, h, area.pixels))

    @classmethod
    def restore(cls, data):
        if not isinstance(data, dict):
            return None
        try:
            name = data["screen"]
            w, h = data["pixels"]
            rx, ry = data["anchor"]
            if (
                isinstance(name, str)
                and type(w) is int
                and type(h) is int
                and MIN_WIDTH <= w <= 100000
                and MIN_HEIGHT <= h <= 100000
                and all(
                    isinstance(n, (int, float)) and isfinite(n) and 0 <= n <= 1
                    for n in (rx, ry)
                )
            ):
                return cls(name, w, h, (rx, ry))
        except (KeyError, TypeError, ValueError, OverflowError):
            pass
        return None

    def dump(self):
        return dict(
            screen=self.screen,
            pixels=[self.width, self.height],
            anchor=list(self.fractions),
        )

    def at(self, area):
        bounds = area.pixels
        w, h = min(self.width, bounds.width()), min(self.height, bounds.height())
        x, y = place(self.fractions, w, h, bounds)
        return x, y, w, h


class ScreenWatcher(QTimer):
    """Coalesce taskbar, scale and resolution changes. No polling."""

    def __init__(self, owner, slot):
        super().__init__(owner)
        self.setSingleShot(True)
        self.setInterval(60)
        self.timeout.connect(slot)
        app = QGuiApplication.instance()
        for screen in app.screens():
            self.register(screen)
        self.stop()
        app.screenAdded.connect(self.register)
        app.screenRemoved.connect(self.request)

    def register(self, screen):
        for signal in (
            screen.geometryChanged,
            screen.availableGeometryChanged,
            screen.logicalDotsPerInchChanged,
        ):
            signal.connect(self.request)
        self.request()

    @Slot()
    def request(self):
        self.start()
