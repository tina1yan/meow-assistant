"""Isolated, zoom-to-fit and drag-placement views. Desktop pixels are never sampled."""

from math import ceil, floor

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QHBoxLayout,
    QPushButton,
    QSizePolicy,
    QWidget,
)

from yylogs.studio_model import NAMES, bounds_for
from yylogs.studio_render import box, sample_panel, words
from yylogs.tracking_profile import PANELS


class Canvas(QWidget):
    dragged = Signal(int, int)

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumSize(250, 170)
        self.setMaximumHeight(450)
        self._sample = None
        self.cache_key = None
        self._bg = None
        self.screenrect = QRectF()
        self.hit = QRectF()
        self.ratio = 1
        self.offset = None
        self.setAccessibleName("浮窗模拟预览")
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setToolTip("屏幕位置模式下，按住 Shift 再按方向键可移动 10 像素。")

        self.examples = QWidget(self)
        self.examples.setObjectName("barExamples")
        self.examples.setStyleSheet("""
            QWidget#barExamples {background: transparent}
            QWidget#barExamples QPushButton {
              padding: 0; margin: 0; border: 1px solid transparent; border-radius: 5px;
              background: transparent; font-size: 13px; color: #c9d2e1;
            }
            QWidget#barExamples QPushButton:hover { background: #384157; color: #ffffff; }
            QWidget#barExamples QPushButton:checked { background: #424c65; color: #ffffff; }
            QWidget#barExamples QPushButton:focus { border-color: #f9b3d0; }
        """)
        self.scenes = QButtonGroup(self)
        row = QHBoxLayout(self.examples)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(3)
        for i, title in (
            (0, "常规"),
            (4, "护盾"),
            (1, "虚血"),
            (2, "气竭"),
            (3, "等待"),
        ):
            button = QPushButton(title)
            button.setFixedSize(42, 26)
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            button.setAccessibleName("预览" + title + "状态")
            self.scenes.addButton(button, i)
            row.addWidget(button)
        self.scenes.button(0).setChecked(True)
        self.scenes.idClicked.connect(lambda _: self.update())
        self.examples.setFixedSize(222, 26)
        self.examples.move(82, 9)
        self.examples.hide()

    def sync_examples(self):
        self.examples.setVisible(self.owner.key == "hp" and not self.owner.mode.index())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.examples.move(82 if self.width() >= 460 else 13, 9)

    def sizeHint(self):
        return QSize(360, 170)

    def render_bg(self):
        size = self.size()
        dpr = self.devicePixelRatioF()
        if self._bg and self._bg.size() == size * dpr and self._bg.devicePixelRatio() == dpr:
            return
        self._bg = QPixmap(size * dpr)
        self._bg.setDevicePixelRatio(dpr)
        self._bg.fill(Qt.transparent)
        w = self.width()
        h = self.height()
        with QPainter(self._bg) as p:
            p.setRenderHint(QPainter.Antialiasing)
            grad = QLinearGradient(0, 0, w * 0.5, h)
            grad.setColorAt(0, QColor("#282d40"))
            grad.setColorAt(1, QColor("#1c2130"))
            p.setPen(Qt.NoPen)
            p.setBrush(grad)
            p.drawRoundedRect(QRectF(self.rect()), 10, 10)
            p.setPen(QPen(QColor("#31475368"), 1.8, Qt.SolidLine, Qt.RoundCap))
            p.drawPoints(
                [
                    QPointF(x + 0.5, y + 0.5)
                    for x in range(w // 2 % 18 + 9, w - 6, 18)
                    for y in range(h // 2 % 18 + 9, h - 6, 18)
                ]
            )

    def paintEvent(self, event):
        o = self.owner
        if not getattr(o, "data", None):
            return
        key = o.key
        s = o.data[key]
        places = o.mode.index()
        self.render_bg()
        w = self.width()
        h = self.height()
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawPixmap(0, 0, self._bg)
            if places:
                self.paint_desktop(p, s, key, w, h)
            else:
                self.paint_preview(p, s, key, w, h)

    def paint_preview(self, p, s, key, w, h):
        scene = self.scenes.checkedId() if key == "hp" else 0
        token = (
            key,
            scene,
            tuple(s.get(k) for k in ("width", "height", "scale", "style", "font")),
            self.devicePixelRatioF(),
        )
        if token != self.cache_key:
            self._sample = sample_panel(key, s, scene, self.owner.w.meow.tracking.profile)
            if key == "hp":
                self._sample.setDevicePixelRatio(self.devicePixelRatioF())
            self.cache_key = token
        sample = self._sample
        sw, sh = (
            sample.width() / sample.devicePixelRatio(),
            sample.height() / sample.devicePixelRatio(),
        )
        f = min((w - 44) / sw, (h - 78) / sh, 1)
        r = QRectF((w - sw * f) / 2, (h - sh * f) / 2, sw * f, sh * f)
        p.save()
        if key == "hp" and f == 1:
            dpr = self.devicePixelRatioF()
            p.translate(round(r.x() * dpr) / dpr, round(r.y() * dpr) / dpr)
        else:
            p.translate(r.topLeft())
        p.scale(f, f)
        p.setOpacity(s["opacity"] / 100)
        p.drawPixmap(0, 0, sample)
        p.restore()
        note = ("模拟数据" if w >= 460 else "") if key == "hp" else "样式示意"
        scale_text = "原始大小" if f == 1 else f"预览比例 {f:.0%}"
        if not s["on"]:
            scale_text = "未开启   ·   " + scale_text if w >= 460 else "未开启"
        words(
            p,
            QRectF(18, 11, w - 36, 22),
            note,
            13,
            "#c3cbdc",
            align=Qt.AlignLeft | Qt.AlignVCenter,
        )
        words(
            p,
            QRectF(18, 11, w - 36, 22),
            scale_text,
            13,
            "#aebace",
            align=Qt.AlignRight | Qt.AlignVCenter,
        )
        if key in ("hp", "own", "boss", "team", "cd"):
            txt = f"{s['width']}  ×  {s['height']} px"
        elif key == "calls":
            txt = f"{s['font']} pt"
        else:
            txt = f"{s['scale']}%"
        words(p, QRectF(12, h - 34, w - 24, 21), txt, 13, "#b6c1d5")

    def status_obstacles(self):
        """Project the other windows, including physical HP pixels, to the selected strip."""
        key = self.owner.key
        if key not in PANELS:
            return {}
        data = self.owner.data
        s = data[key]
        area = bounds_for(s)
        boxes = {}
        for other in NAMES:
            item = data[other]
            if other == key or not item["on"] or item["screen"] != s["screen"]:
                continue
            bounds = bounds_for(item)
            fx, fy = area.width() / bounds.width(), area.height() / bounds.height()
            boxes[NAMES[other]] = QRectF(
                item["x"] * fx, item["y"] * fy, item["width"] * fx, item["height"] * fy
            )
        return boxes

    def overlap_names(self):
        s = self.owner.data[self.owner.key]
        r = QRectF(s["x"], s["y"], s["width"], s["height"])
        return [name for name, box in self.status_obstacles().items() if box.intersects(r)]

    def nearest_space(self):
        s = self.owner.data[self.owner.key]
        area = bounds_for(s)
        left, top, w, h = (s[k] for k in ("x", "y", "width", "height"))
        xmax, ymax = area.width() - w, area.height() - h
        obstacles = list(self.status_obstacles().values())
        for gap in (8, 0):
            xs, ys = {0, left, xmax}, {0, top, ymax}
            for r in obstacles:
                xs.update([floor(r.left()) - w - gap, ceil(r.right()) + gap])
                ys.update([floor(r.top()) - h - gap, ceil(r.bottom()) + gap])
            positions = []
            for x in xs:
                for y in ys:
                    if 0 <= x <= xmax and 0 <= y <= ymax:
                        frame = QRectF(x - gap, y - gap, w + 2 * gap, h + 2 * gap)
                        if not any(frame.intersects(r) for r in obstacles):
                            positions.append((x, y))
            if positions:
                return min(
                    positions,
                    key=lambda pt: (
                        (pt[0] - left) ** 2 + (pt[1] - top) ** 2,
                        abs(pt[0] - left),
                        pt,
                    ),
                )
        return None

    def paint_desktop(self, p, s, key, w, h):
        bounds = bounds_for(s)
        f = min((w - 36) / bounds.width(), (h - 52) / bounds.height())
        self.ratio = f
        sw, sh = bounds.width() * f, bounds.height() * f
        rect = QRectF((w - sw) / 2, (h - sh) / 2 - 10, sw, sh)
        self.screenrect = rect
        box(p, rect, "#1a1e2c", 4, "#65708a")
        p.setPen(QPen(QColor("#4a576c"), 1, Qt.DashLine))
        p.drawLine(rect.center().x(), rect.top(), rect.center().x(), rect.bottom())
        p.drawLine(rect.left(), rect.center().y(), rect.right(), rect.center().y())
        p.save()
        p.setClipRect(rect)
        for k in [k for k in NAMES if k != key] + [key]:
            item = self.owner.data[k]
            if k != key and (not item["on"] or item["screen"] != s["screen"]):
                continue
            local = bounds_for(item)
            fx, fy = sw / local.width(), sh / local.height()
            r = QRectF(
                rect.x() + item["x"] * fx,
                rect.y() + item["y"] * fy,
                min(item["width"], local.width()) * fx,
                min(item["height"], local.height()) * fy,
            )
            if k == key:
                box(p, r, "#c84c79", min(3, r.height() / 3), "#ffd3e3")
                self.hit = r.adjusted(-5, -8, 5, 8)
                tx = min(rect.right() - 82, max(rect.left() + 2, r.center().x() - 40))
                ty = r.bottom() + 4 if r.bottom() + 27 < rect.bottom() else r.top() - 24
                if r.left() - rect.left() > 88:
                    tx, ty = r.left() - 86, r.center().y() - 10
                elif rect.right() - r.right() > 88:
                    tx, ty = r.right() + 6, r.center().y() - 10
                ty = min(rect.bottom() - 22, max(rect.top() + 1, ty))
                label = QRectF(tx, ty, 80, 21)
                box(p, label, "#853659", 5)
                words(p, label, NAMES[k], 12, "#fff")
                self.hit = self.hit.united(label)
            else:
                box(p, r, "#404b63", min(3, r.height() / 3), "#657188")
                if r.width() > 52 and r.height() >= 12:
                    words(p, r, NAMES[k], 11 if r.height() > 16 else 10, "#e0e5f0")
        note = f"{bounds.width()} × {bounds.height()}    ·    拖动粉色区域摆放，方向键微调"
        ink = "#b9c5d9"
        if key in PANELS:
            overlaps = self.overlap_names()
            if overlaps:
                ink = "#ffcf78"
                note = "与" + "、".join(overlaps[:2]) + "重叠，点击「避开重叠」或拖动调整"
        p.restore()
        words(p, QRectF(8, h - 31, w - 16, 22), note, 12, ink)

    def mousePressEvent(self, e):
        if self.owner.mode.index() and e.button() == Qt.LeftButton:
            pos = e.position()
            s = self.owner.data[self.owner.key]
            if self.hit.contains(pos):
                self.offset = (
                    pos
                    - self.screenrect.topLeft()
                    - QPointF(s["x"] * self.ratio, s["y"] * self.ratio)
                )
            elif self.screenrect.contains(pos):
                self.offset = QPointF(s["width"] * self.ratio / 2, s["height"] * self.ratio / 2)
                self.drag(pos)
            if self.offset is not None:
                self.setCursor(Qt.ClosedHandCursor)
                self.setFocus()
                e.accept()
                return
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        self.offset = None
        self.setCursor(Qt.OpenHandCursor if self.owner.mode.index() else Qt.ArrowCursor)

    def mouseMoveEvent(self, e):
        if self.offset is not None and e.buttons() & Qt.LeftButton:
            self.drag(e.position())
        elif self.owner.mode.index():
            self.setCursor(Qt.OpenHandCursor if self.hit.contains(e.position()) else Qt.CrossCursor)

    def drag(self, pos):
        rel = (pos - self.screenrect.topLeft() - self.offset) / self.ratio
        s = self.owner.data[self.owner.key]
        bounds = bounds_for(s)
        x, y = rel.x(), rel.y()
        cx = (bounds.width() - s["width"]) / 2
        cy = (bounds.height() - s["height"]) / 2
        if abs(cx - x) * self.ratio < 4:
            x = cx
        if abs(cy - y) * self.ratio < 4:
            y = cy
        self.dragged.emit(round(x), round(y))

    def keyPressEvent(self, e):
        if self.owner.mode.index():
            step = 10 if e.modifiers() & Qt.ShiftModifier else 1
            move = {
                Qt.Key_Left: (-step, 0),
                Qt.Key_Right: (step, 0),
                Qt.Key_Up: (0, -step),
                Qt.Key_Down: (0, step),
            }.get(e.key())
            if move:
                s = self.owner.data[self.owner.key]
                self.dragged.emit(s["x"] + move[0], s["y"] + move[1])
                e.accept()
                return
        super().keyPressEvent(e)
