"""Configure shared effects, boss debuffs, personal effects and estimated cooldowns."""

import logging
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from itertools import islice
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QColorDialog,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from yylogs.studio_render import box, font, words
from yylogs.studio_shell import EditPage, Segment, Switch, card, label, link, row
from yylogs.tracking_history import (
    PRIORITY,
    evidence,
    from_cache,
    index,
    replay_info,
    suggestion,
    summarize,
    title,
)
from yylogs.tracking_paint import example, grid, render
from yylogs.tracking_profile import (
    BASE_CD,
    DEFAULTS,
    EXTRA,
    HINTS,
    NOTES,
    PALETTE,
    PANELS,
    SISHI,
    THEMES,
    TITLES,
    VISIBLE,
    check,
    family,
    ids_for,
    label_key,
    rec,
    recommended,
    valid_id,
    valid_name,
    watch_selection,
)
from yylogs.ui_theme import section_rule
from yylogs.status_journal import RECENT
from yylogs.status_catalog import FOCUS, SCOPES

L = Qt.AlignVCenter | Qt.AlignLeft
R = Qt.AlignVCenter | Qt.AlignRight
USER = Qt.UserRole


class Preview(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setMinimumHeight(111)
        self.setMaximumHeight(132)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def paintEvent(self, event):
        page = self.owner
        k = page.key
        w, h = self.width(), self.height()
        data = example(k, page.data)
        with QPainter(self) as q:
            q.setRenderHint(QPainter.Antialiasing)
            box(q, self.rect(), "#131c2b", 12)
            q.setPen(QPen(QColor("#1e2b3e"), 1.5))
            for i in range(12, w, 18):
                for j in range(12, h, 18):
                    q.drawPoint(i, j)
            words(
                q, QRectF(17, 8, 205, 21), "浮窗预览   ·   模拟数据", 13, "#acbed6", QFont.Medium, L
            )
            if not data:
                words(q, QRectF(0, 15, w, h - 15), "勾选下方项目后，这里会显示预览", 15, "#c9d5e7")
                return
            strip = page.w.meow.tracking.windows()[k]
            scale = strip.content_percent
            sw, sh = strip.width(), strip.height()
            _, _, _, cols, lines, _, _ = grid(sw, sh, scale)
            cap = cols * lines
            note = f"{sw} × {sh}    ·    {len(data)} 项"
            fixed=page.keep.isChecked() and k in ("team","boss")
            if k in ("team", "boss", "own"):
                if fixed and len(data)>1:
                    data=data[::2]
                    note="亮起为已生效   ·   淡色为保留位置"
                elif not fixed:
                    data=data[:min(cap, 3)]
                    note="只显示生效项   ·   无效果时整行隐藏"
            if k=="cd" and page.keep.isChecked() and cap>1:
                free=[(n,name) for n,name in RECENT.items() if not page.get(n)]
                if free:
                    recent=[dict(id=n,name=name,key=n,usedAt=-1000*(2+i*5),cast=True)
                            for i,(n,name) in enumerate(free[:min(2,cap-1)])]
                    data=data[:max(1,cap-len(recent))]+recent
                    note="约几秒为估算冷却   ·   几秒前为最近施放"
            if len(data) > cap:
                note = f"最多 {cap} 格，超出时按顺序折叠"
            words(
                q,
                QRectF(236, 8, w - 253, 21),
                note,
                13,
                "#f6bf82" if len(data) > cap else "#acbed6",
                QFont.Medium,
                R,
            )
            factor = min(1.0, (w - 36) / sw, (h - 41) / sh)
            q.translate((w - sw * factor) / 2, 26 + (h - 26 - sh * factor) / 2)
            q.scale(factor, factor)
            render(q,k,data,sw,sh,scale,now=0,pinned=page.data[k] if fixed else None)


class EffectLine(QStyledItemDelegate):
    def __init__(self, page):
        super().__init__(page)
        self.page = page

    def sizeHint(self, option, index):
        return QSize(240, 45)

    def paint(self, painter, option, idx):
        p = self.page.w.p
        k = self.page.key
        n = idx.data(USER)
        selected = self.page.get(n)
        current = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)
        area = QRectF(option.rect).adjusted(0, 2, -1, -2)
        x, y, width, height = area.x(), area.y(), area.width(), area.height()
        painter.save()
        painter.setClipRect(area)
        painter.setRenderHint(QPainter.Antialiasing)
        if current or hovered:
            box(painter, area, p["tint"] if current else p["hover"], 7)
        cy = area.center().y()
        rect = QRectF(x + 11, cy - 8, 16, 16)
        box(
            painter,
            rect,
            p["primary"] if selected else p["panel"],
            4,
            None if selected else p["muted"],
        )
        if selected:
            painter.setPen(
                QPen(QColor(p["primary_text"]), 1.9, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            )
            painter.drawLine(QPointF(x + 15, cy), QPointF(x + 18, cy + 3))
            painter.drawLine(QPointF(x + 18, cy + 3), QPointF(x + 23, cy - 3))
        text = self.page.display(n)
        info = evidence(k, n, self.page.stats)
        if self.page.filters.index() == 3:
            hint = suggestion(k, n, self.page.stats)
            if hint and text.startswith("#"):
                text += "   ·   " + hint
        subtitle = idx.data(USER + 1)
        if subtitle:
            info = subtitle
        if self.page.query.text().strip() or idx.data(USER + 2):
            info = f"#{n}"
        gap = min(width * 0.49, QFontMetrics(font(13)).horizontalAdvance(info) + 20)
        name_width = max(20, int(width - gap - 52))
        name = QFontMetrics(font(15, QFont.DemiBold)).elidedText(text, Qt.ElideRight, name_width)
        ink = p["accent_text"] if current else p["text"]
        words(painter, QRectF(x + 40, y, name_width, height), name, 15, ink, QFont.DemiBold, L)
        info = QFontMetrics(font(13)).elidedText(info, Qt.ElideRight, max(10, int(gap) - 8))
        words(
            painter,
            QRectF(area.right() - gap - 12, y, gap, height),
            info,
            13,
            p["good"] if info.startswith(("浮窗", "多人", "回放")) else p["subtle"],
            QFont.Medium,
            R,
        )
        painter.restore()


class WatchList(QListWidget):
    toggled = Signal(int)

    def mousePressEvent(self, event):
        item = self.itemAt(event.position().toPoint())
        if item and event.button() == Qt.LeftButton and event.position().x() <= 37:
            self.setCurrentItem(item)
            self.toggled.emit(self.row(item))
            event.accept()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter) and self.currentRow() >= 0:
            self.toggled.emit(self.currentRow())
            event.accept()
            return
        super().keyPressEvent(event)


class Duration(QDoubleSpinBox):
    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()


class PaletteButton(QPushButton):
    def __init__(self, shade, page):
        super().__init__()
        self.shade, self.page = shade, page
        self.setFixedSize(26, 26)
        self.setCursor(Qt.PointingHandCursor)
        self.setCheckable(True)
        self.setAccessibleName("选择颜色 " + shade)
        self.clicked.connect(lambda: page.set_color(shade))

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(self.shade))
            p.drawEllipse(QPointF(13, 13), 8.2, 8.2)
            if self.isChecked() or self.hasFocus():
                p.setPen(QPen(QColor(self.page.w.p["text"]), 1.5))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(QPointF(13, 13), 11.5, 11.5)


class SampleHistory(QWidget):
    """Each block is one archived battle in time order, oldest on the left."""

    def __init__(self, owner):
        super().__init__()
        self.page = owner
        self.setFixedHeight(48)
        self.setToolTip(
            "从左向右为较早到较新的战斗。亮色表示这场战报或浮窗诊断里出现过。空格不代表未触发。"
        )

    def paintEvent(self, event):
        page = self.page
        n = page.current_id()
        if not n:
            return
        stats = page.recent().get(str(n), {})
        total = page.stats["battles"]
        seen = stats.get("rounds", [])
        if not total:
            return
        w = self.width()
        p = page.w.p
        with QPainter(self) as q:
            q.setRenderHint(QPainter.Antialiasing)
            words(q, QRectF(0, 1, w, 19), f"最近 {total} 场记录", 13, p["muted"], QFont.Medium, L)
            note = f"{len(seen)} 场出现" if seen else "暂无样本"
            words(q, QRectF(0, 1, w, 19), note, 13, p["subtle"], QFont.Medium, R)
            bw = (w - 5 * (total - 1)) / total
            for i in range(total):
                box(
                    q,
                    QRectF(i * (bw + 5), 27, bw, 9),
                    p["primary"] if i + 1 in seen else p["line"],
                    3,
                )


class TrackingPage(EditPage):
    def __init__(self, w):
        super().__init__(w)
        self.hub = w.meow.tracking
        self.key = "team"
        self.base = deepcopy(self.hub.profile)
        self.data = deepcopy(self.base)
        self.aliases = dict(self.hub.labels)
        self.stats = from_cache(self.hub.home)
        self.busy = False
        self.job = None
        self.scan_check = QTimer(self)
        self.scan_check.setInterval(120)
        self.scan_check.timeout.connect(self.scan_done)
        self.coalesce = QTimer(self)
        self.coalesce.setSingleShot(True)
        self.coalesce.timeout.connect(self.populate)
        self.drafts = {}
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        root = QVBoxLayout(body)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        line = row(root, 10)
        self.group = Segment(list(TITLES.values()))
        self.group.changed.connect(lambda i: self.select(PANELS[i]))
        line.addWidget(self.group)
        line.addStretch()
        self.archive = label("", "caption")
        line.addWidget(self.archive)
        self.scan = link("重扫战报", self.rescan)
        self.scan.setToolTip("只读取本地最近 8 场战报，刷新样本标注。")
        line.addWidget(self.scan)
        self.preview = Preview(self)
        root.addWidget(self.preview)
        pair = QHBoxLayout()
        pair.setSpacing(13)
        root.addLayout(pair, 1)
        table, left = card(pad=17, gap=10)
        table.setMinimumWidth(376)
        pair.addWidget(table, 5)
        head = row(left, 6)
        self.count = label("", "heading")
        head.addWidget(self.count)
        head.addStretch()
        self.filters = Segment(["全部", "已选", "有记录", "待标注"])
        self.filters.setStyleSheet("QPushButton[seg='true']{padding:3px 8px;}")
        self.filters.changed.connect(lambda _: self.populate())
        head.addWidget(self.filters)
        self.query = QLineEdit()
        self.query.setMinimumHeight(34)
        self.query.setClearButtonEnabled(True)
        self.query.setAccessibleName("按名称或编号搜索")
        self.query.textChanged.connect(lambda _: self.coalesce.start(100))
        self.query.returnPressed.connect(self.populate)
        self.query.setMaxLength(64)
        left.addWidget(self.query)
        self.listing = WatchList()
        self.listing.setAccessibleName("监控项，空格键切换勾选")
        self.listing.setMouseTracking(True)
        self.listing.setFrameShape(QFrame.NoFrame)
        self.listing.setStyleSheet(
            "QListWidget{border:0;background:transparent;outline:0;padding:0;}"
        )
        self.listing.setUniformItemSizes(True)
        self.listing.setItemDelegate(EffectLine(self))
        self.listing.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.listing.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.listing.setMinimumHeight(143)
        self.listing.currentRowChanged.connect(self.inspect)
        self.listing.toggled.connect(self.flip)
        self.listing.itemDoubleClicked.connect(lambda item: self.flip(self.listing.row(item)))
        self.nothing = label("没有匹配的项目", "caption")
        self.nothing.setAlignment(Qt.AlignCenter)
        self.results = QStackedWidget()
        self.results.addWidget(self.listing)
        self.results.addWidget(self.nothing)
        left.addWidget(self.results, 1)
        bottom = row(left, 6)
        self.limit = label("", "caption")
        bottom.addWidget(self.limit, 1)
        self.focus_link = link("竞速重点", lambda: self.restore_panel(focus=True))
        self.focus_link.setToolTip("只选常用的输出增益、易伤和破防。点击保存监控后生效。")
        bottom.addWidget(self.focus_link)
        self.reset = link("恢复本栏推荐", self.restore_panel)
        bottom.addWidget(self.reset)

        editor, right = card(pad=18, gap=9)
        editor.setMinimumWidth(336)
        pair.addWidget(editor, 4)
        title_line = row(right, 4)
        self.category_label = label("", "heading")
        title_line.addWidget(self.category_label)
        title_line.addStretch()
        self.keep_title = label("", "small")
        self.keep = Switch(w, "固定栏位")
        self.keep.toggled.connect(self.set_behavior)
        title_line.addWidget(self.keep_title)
        title_line.addWidget(self.keep)
        self.layout_link = link("位置与尺寸  ›", self.layout_view)
        title_line.addWidget(self.layout_link)
        self.note = label("", "caption", True)
        right.addWidget(self.note)
        right.addWidget(section_rule())
        self.detail = QWidget()
        settings = QVBoxLayout(self.detail)
        settings.setContentsMargins(0, 0, 0, 0)
        settings.setSpacing(8)
        right.addWidget(self.detail)
        h = row(settings, 6)
        self.name = label("", "headline")
        self.name.setTextFormat(Qt.PlainText)
        self.name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        h.addWidget(self.name, 1)
        h.addWidget(label("追踪", "small"))
        self.enable = Switch(w, "追踪当前监控项")
        self.enable.toggled.connect(self.toggle)
        h.addWidget(self.enable)
        self.hint = label("", "caption", True)
        self.hint.setTextFormat(Qt.PlainText)
        self.hint.setTextInteractionFlags(Qt.TextSelectableByMouse)
        settings.addWidget(self.hint)
        tags = row(settings, 8)
        tags.addWidget(label("本地标注", "small"))
        self.alias = QLineEdit()
        self.alias.setMaxLength(16)
        self.alias.setMinimumHeight(30)
        self.alias.setClearButtonEnabled(True)
        self.alias.setPlaceholderText("自定义简称，留空用原名")
        self.alias.setAccessibleName("本地标注")
        self.alias.setToolTip("最多 16 个字符。只改变助手中的简称，保留原始战报和编号。")
        self.alias.textEdited.connect(self.rename)
        self.alias.returnPressed.connect(self.populate)
        tags.addWidget(self.alias, 1)
        self.use_hint = link("用建议名", self.take_suggestion)
        self.use_hint.setToolTip("填入推测简称。点击保存监控才会生效。")
        tags.addWidget(self.use_hint)
        self.timing_box = QWidget()
        timed = QHBoxLayout(self.timing_box)
        timed.setContentsMargins(0, 0, 0, 0)
        self.time_title = label("估算冷却", "value")
        timed.addWidget(self.time_title)
        timed.addStretch()
        self.duration = Duration()
        self.duration.setRange(0.0, 1800.0)
        self.duration.setDecimals(1)
        self.duration.setSuffix(" 秒")
        self.duration.setSpecialValueText("请填写")
        self.duration.setAccessibleName("估算冷却秒数")
        self.duration.setMinimumHeight(31)
        self.duration.setMinimumWidth(120)
        self.duration.setKeyboardTracking(False)
        self.duration.valueChanged.connect(self.seconds_changed)
        timed.addWidget(self.duration)
        settings.addWidget(self.timing_box)
        self.tone_box = QWidget()
        tone = QHBoxLayout(self.tone_box)
        tone.setContentsMargins(0, 0, 0, 0)
        tone.setSpacing(3)
        tone.addWidget(label("颜色", "small"))
        tone.addStretch()
        self.palette_buttons = [PaletteButton(color, self) for color in PALETTE]
        for button in self.palette_buttons:
            tone.addWidget(button)
        self.color_more = link("自选", self.custom_color)
        tone.addWidget(self.color_more)
        settings.addWidget(self.tone_box)
        self.move_box = QWidget()
        controls = QHBoxLayout(self.move_box)
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(6)
        self.rank = label("", "small")
        controls.addWidget(self.rank)
        controls.addStretch()
        self.up = link("上移", lambda: self.move_item(-1))
        self.down = link("下移", lambda: self.move_item(1))
        controls.addWidget(self.up)
        controls.addWidget(self.down)
        settings.addWidget(self.move_box)
        self.history = SampleHistory(self)
        right.addWidget(self.history)
        self.clues = label("", "caption", True)
        self.clues.setTextFormat(Qt.PlainText)
        right.addWidget(self.clues)
        right.addSpacing(5)
        self.message_line = label("", "caption", True)
        self.message_line.setTextFormat(Qt.PlainText)
        right.addWidget(self.message_line)
        right.addStretch()
        self.select("team")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "clues"):
            self.history.setVisible(bool(self.current_id()) and self.height() >= 655)
            self.clues.setVisible(
                bool(self.current_id() and self.clues.text()) and self.height() >= 718
            )

    def get(self, n):
        return next((row for row in self.data[self.key] if row["id"] == n), None)

    def current_id(self):
        current = self.listing.currentItem()
        return current.data(USER) if current else None

    def display(self, n):
        return self.aliases.get(label_key(self.key, n)) or title(self.key, n)

    def take_suggestion(self):
        n = self.current_id()
        proposed = n and suggestion(self.key, n, self.stats)
        if proposed:
            self.alias.setText(proposed)
            self.rename(proposed)
            self.alias.setFocus()
            self.alias.selectAll()

    def rename(self, value):
        n = self.current_id()
        if self.busy or not n:
            return
        k = self.key
        tag = label_key(k, n)
        value = value.strip()
        if value and valid_name(value):
            self.aliases[tag] = value
        else:
            self.aliases.pop(tag, None)
        for panel in PANELS:
            for r in self.data[panel]:
                if label_key(panel, r["id"]) == tag:
                    r["name"] = self.aliases.get(tag) or title(panel, r["id"])[:64]
            old = self.drafts.get((panel, n))
            if old and label_key(panel, n) == tag:
                old["name"] = self.aliases.get(tag) or title(panel, n)[:64]
        self.name.setText(
            QFontMetrics(font(18, QFont.Bold)).elidedText(
                self.display(n), Qt.ElideRight, max(162, self.detail.width() - 94)
            )
        )
        self.name.setToolTip(self.display(n))
        self.listing.currentItem().setText(self.display(n))
        self.listing.currentItem().setData(
            Qt.AccessibleTextRole, ("已选 " if self.get(n) else "未选 ") + self.display(n)
        )
        self.listing.viewport().update()
        self.preview.update()
        self.update_dirty()

    def update_dirty(self):
        self.modified(self.base != self.data or self.aliases != self.hub.labels)

    def set_behavior(self,on):
        if self.key not in ("team","boss","cd"):return
        prop="recent" if self.key=="cd" else "fixed"
        self.hub.meow.pref.setValue(f"tracks/{self.key}/{prop}",on)
        self.preview.update()
        self.coalesce.start(25)
        win=self.hub.w.buff_monitors.get(self.key)
        if win:
            setattr(win,prop,on)
            win.present(win._active)
            win.update()

    def select(self, key):
        self.key = key
        self.focus_link.setVisible(key in FOCUS)
        self.reset.setText("全面推荐" if key in FOCUS else "恢复本栏推荐")
        prop="recent" if key=="cd" else "fixed"
        name="最近施放" if key=="cd" else "固定栏位"
        self.keep_title.setText(name)
        self.keep.setAccessibleName(name)
        self.keep.setToolTip("未设秒数的鸾鹤舞翅、凌波滴露和不尽春生，显示距上次施放的时间。" if key=="cd"
                             else "默认只显示生效项。打开后保留淡色名称，生效时原位亮起。")
        with QSignalBlocker(self.keep):
            self.keep.setChecked(self.hub.meow.value(f"tracks/{key}/{prop}",key=="cd"))
        for widget in (self.keep,self.keep_title):widget.setVisible(key!="own")
        self.group.setIndex(PANELS.index(key))
        self.filters.setIndex(0)
        self.query.clear()
        self.query.setPlaceholderText(
            "搜索技能名或施放编号" if key == "cd" else "搜索 Buff 名称或编号"
        )
        self.note.setText(NOTES[key])
        self.populate()

    def recent(self):
        return self.stats["panels"][self.key]

    def matches(self):
        k = self.key
        records = self.recent()
        default = [r["id"] for r in self.data[k]]
        if k=="cd" and self.keep.isChecked():
            default = [*RECENT,*default]
        default += [*DEFAULTS[k], *EXTRA[k]]
        kind = "skill" if k == "cd" else "buff"
        bank = index()[kind]
        ranked = sorted(
            (int(n) for n in records if n.isascii() and n.isdecimal() and valid_id(int(n))),
            key=lambda n: (-records[str(n)]["fights"], -records[str(n)]["count"], n),
        )
        default += ranked
        default += [
            int(key.split(":")[1])
            for key in self.aliases
            if label_key(k, int(key.split(":")[1])) == key
        ]
        query = self.query.text().strip().casefold().lstrip("#")
        wanted = []
        if query.isascii() and query.isdecimal():
            n = int(query)
            if valid_id(n):
                wanted = [family(k, n)]
        elif query:
            local = [n for n in default if query in self.display(n).casefold()
                     or query in SCOPES.get(k, {}).get(n, ("", "", ""))[1].casefold()
                     or (query=="鼓" and n in (200216,200225,200223,200243))]
            matches = [family(k, n) for n, name in bank.items() if query in name.casefold()]
            wanted = local + sorted(
                matches,
                key=lambda n: (
                    self.display(n).casefold() != query,
                    not self.display(n).casefold().startswith(query),
                    len(self.display(n)),
                    n,
                ),
            )
        else:
            wanted = default
        which = self.filters.index()
        if which == 3 and not query:
            wanted = [*PRIORITY[k], *wanted]
        for n in dict.fromkeys(family(k, item) for item in wanted):
            if n == SISHI and k != "cd":
                continue
            if which == 1 and not self.get(n):
                continue
            if which in (2, 3) and str(n) not in records:
                continue
            if which == 3 and (not title(k, n).startswith("#") or label_key(k, n) in self.aliases):
                continue
            if which == 0 and not query and self.display(n).startswith("#") and not self.get(n):
                continue
            yield n

    def populate(self, preferred=None):
        self.coalesce.stop()
        k = self.key
        self.busy = True
        n = self.current_id() if preferred is None else preferred
        self.archive.setText(
            f"最近 {self.stats['battles']} 场  ·  确认本人 {self.stats['identified']} 场"
        )
        self.archive.setToolTip(
            "回放是把本批记录交给显示组件复现。浮窗显示来自历史诊断。多人表示同一来源在 0.6 秒内施加给不同队员。"
        )
        self.category_label.setText(TITLES[k])
        self.count.setText(f"已选 {len(self.data[k])} 项")
        enabled = self.w.meow.wanted[VISIBLE[k]]
        self.layout_link.setText("位置与尺寸  ›" if enabled else "浮窗已关 · 去开启  ›")
        with QSignalBlocker(self.listing):
            self.listing.clear()
            target = 0
            visible = list(islice(self.matches(), 80))
            names = Counter(self.display(item) for item in visible)
            for i, item in enumerate(visible):
                row_item = QListWidgetItem(self.display(item))
                row_item.setData(USER, item)
                duplicate = names[self.display(item)] > 1
                row_item.setData(USER + 2, duplicate)
                tooltip = f"{self.display(item)}  ·  {' / '.join(map(str, ids_for(k, item)))}"
                row_item.setToolTip(tooltip + "\n" + evidence(k, item, self.stats))
                if item in SCOPES.get(k, {}):
                    _, role, detail = SCOPES[k][item]
                    seen = self.recent().get(str(item), {}).get("fights", 0)
                    row_item.setData(USER + 1, role + (f" · {seen} 场" if seen else ""))
                    row_item.setToolTip(f"{detail}\n{evidence(k,item,self.stats)}\n{tooltip}")
                row_item.setData(
                    Qt.AccessibleTextRole,
                    ("已选 " if self.get(item) else "未选 ")
                    + self.display(item)
                    + (f" #{item}" if duplicate else ""),
                )
                if k == "cd" and item != SISHI:
                    duration = (self.get(item) or {}).get("seconds", BASE_CD.get(item))
                    row_item.setData(USER + 1, f"约 {duration:g} 秒" if duration else
                                     ("自动 · 秒前" if item in RECENT and self.keep.isChecked() else "自定秒数"))
                self.listing.addItem(row_item)
                if item == n:
                    target = i
            if self.listing.count():
                self.listing.setCurrentRow(target)
        self.results.setCurrentIndex(0 if self.listing.count() else 1)
        self.nothing.setText(
            "请到「我的 CD」里找四时无常调息"
            if self.query.text().strip() in ("四时无常调息", "10208233") and k != "cd"
            else "没有匹配项目，试试切到「全部」或输入编号"
        )
        if self.filters.index() == 3 and not self.query.text().strip():
            self.nothing.setText("这批记录里没有未命名的项目")
        if self.query.text().strip():
            self.limit.setText(
                "最多显示 80 项"
                if self.listing.count() == 80
                else f"找到 {self.listing.count()} 项"
            )
        elif self.filters.index() == 3:
            self.limit.setText(f"待标注 {self.listing.count()} 项")
        elif k == "cd":
            self.limit.setText("按施放编号区分同名技能")
        else:
            self.limit.setText(f"已选 {len(self.data[k])} / 24")
        self.preview.update()
        self.busy = False
        self.inspect()

    def inspect(self, *_):
        if self.busy:
            return
        n = self.current_id()
        self.detail.setVisible(n is not None)
        self.history.setVisible(bool(n) and self.height() >= 655)
        self.history.update()
        self.clues.clear()
        self.clues.hide()
        self.message_line.setText("")
        if n is None:
            return
        k = self.key
        current = self.get(n)
        row = current or self.drafts.get((k, n)) or rec(k, n, self.display(n))
        name = self.display(n)
        self.alias.setText(self.aliases.get(label_key(k, n), ""))
        propose = suggestion(k, n, self.stats)
        self.alias.setPlaceholderText("建议  " + propose if propose else "自定义简称，留空用原名")
        self.use_hint.setVisible(bool(propose))
        self.name.setText(
            QFontMetrics(font(18, QFont.Bold)).elidedText(
                name, Qt.ElideRight, max(162, self.detail.width() - 94)
            )
        )
        self.name.setToolTip(name)
        with QSignalBlocker(self.enable):
            self.enable.setChecked(bool(current))
        ids = " / ".join(map(str, ids_for(k, n)))
        summary = evidence(k, n, self.stats)
        raw_name = title(k, n)
        base = raw_name + "   ·   " if raw_name != name and not raw_name.startswith("#") else ""
        self.hint.setText(
            f"{base}{summary}   ·   #{ids}"
            if not name.startswith("#")
            else f"{summary}   ·   名称待核对"
        )
        entry = self.recent().get(str(n), {})
        replay = replay_info(k, n, self.stats)
        clues = []
        if entry.get("shown"):
            clues.append(f"历史浮窗显示过 {entry['shown']} 场")
        if k == "cd" and entry.get("fights"):
            if entry.get("gaps"):
                clues.append(f"同场施放间隔 {entry['gaps']} 组")
                clues.append(f"最短 {entry['minGap']:.2f} 秒")
            else:
                clues.append(f"在 {entry['fights']} 场确认了本人施放")
        if k != "cd" and entry.get("seconds"):
            clues.append(f"常见标称时长 {entry['seconds']:g} 秒")
        if entry.get("skills") and not raw_name.startswith("#"):
            key = entry["skills"][0][0]
            clues.append("关联技能 " + title("cd", key))
        if replay.get("samples") and not replay.get("timed"):
            clues.append("只确认层数")
        if clues:
            self.clues.setText("  ·  ".join(clues))
            self.clues.setVisible(self.height() >= 718)
        self.timing_box.setVisible(k == "cd" and n != SISHI)
        with QSignalBlocker(self.duration):
            self.duration.setSpecialValueText("" if current else "请填写")
            self.duration.setMinimum(0.1 if current else 0.0)
            self.duration.setValue(row.get("seconds") or 0)
        self.tone_box.setVisible(bool(current))
        self.move_box.setVisible(bool(current))
        if current:
            idx = self.data[k].index(current)
            self.rank.setText(f"显示顺序  {idx + 1} / {len(self.data[k])}")
            self.up.setEnabled(idx > 0)
            self.down.setEnabled(idx + 1 < len(self.data[k]))
            self.highlight_color(row)
        if k == "cd" and n != SISHI:
            msg = self.adjustment_tip(n)
        elif k == "team":
            msg = HINTS.get(n, "人数只计已收到效果的队员。").rstrip("。") + "。绿点表示你也有。"
        else:
            msg = HINTS.get(n, "有有效时长时显示倒计时，只有层数时显示层数。")
        if raw_name.startswith("#"):
            ref = entry.get("skills") or []
            basis = "、".join(f"{title('cd', v)} {c} 次" for v, c in ref[:2])
            nominal = entry.get("seconds")
            info = f"标称 {nominal:g} 秒。" if nominal and self.height() < 718 else ""
            if n == 3115012:
                msg = "本机效果说明提到对气竭目标额外增伤 5%，持续 5 秒。名称待核对。"
            elif n == 200122 and basis:
                msg = f"关联施放 {basis}。{info}状态可能提前移除，请与技能 CD 分开看。"
            elif basis:
                msg = f"关联施放 {basis}。{info}仅作命名线索，不能据此确定冷却。"
            else:
                msg = info + "暂无可靠名称。可先写标注保存，确认用途后再追踪。"
        self.message_line.setText(msg)

    def adjustment_tip(self, n):
        if n in RECENT and self.keep.isChecked() and not self.get(n):
            return "已显示最近施放，无需勾选。要改成倒计时，请填写估算秒数再开启追踪。"
        gap = self.recent().get(str(n), {}).get("minGap")
        if gap and self.duration.value() > gap + 0.5:
            return f"同场最短施放间隔为 {gap:.2f} 秒，短于当前设定。请核对多段施放、充能或重置。"
        if n in BASE_CD:
            return "可按当前流派调整。施放间隔包含等候时间，无法确认充能或提前重置。"
        return "请输入冷却秒数再开启。只计本人施放，无法自动确认充能或提前重置。"

    def flip(self, index):
        if index >= 0:
            self.toggle(not self.get(self.current_id()))

    def toggle(self, on):
        k, n = self.key, self.current_id()
        if n is None or self.busy:
            return
        current = self.get(n)
        changed = deepcopy(self.data)
        if on and not current:
            r = deepcopy(self.drafts.get((k, n)) or rec(k, n, self.display(n)))
            if k == "cd" and n != SISHI:
                r["seconds"] = self.duration.value()
            changed[k].append(r)
        elif current and not on:
            self.drafts[k, n] = deepcopy(current)
            changed[k].remove(current)
        try:
            check(changed)
        except ValueError as exc:
            self.inspect()
            self.message_line.setText(str(exc))
            if k == "cd" and n != SISHI and not self.duration.value():
                self.duration.setFocus()
                self.duration.selectAll()
            return
        self.data = changed
        self.changed(n)

    def seconds_changed(self, value):
        n = self.current_id()
        if self.key != "cd" or not n or n == SISHI or self.busy:
            return
        self.message_line.setText(self.adjustment_tip(n))
        current = self.get(n)
        if current and value > 0:
            current["seconds"] = value
            self.listing.currentItem().setData(USER + 1, f"约 {value:g} 秒")
            self.preview.update()
            self.update_dirty()
        elif not current:
            self.drafts[self.key, n] = dict(rec("cd", n, self.display(n)), seconds=value)

    def highlight_color(self, r):
        for btn in self.palette_buttons:
            btn.setChecked(btn.shade == r.get("color", THEMES[self.key]).lower())
            btn.update()

    def set_color(self, shade):
        current = self.get(self.current_id())
        if not current:
            return
        if shade == THEMES[self.key]:
            current.pop("color", None)
        else:
            current["color"] = shade
        self.highlight_color(current)
        self.preview.update()
        self.update_dirty()

    def custom_color(self):
        current = self.get(self.current_id())
        if not current:
            return
        color = QColorDialog.getColor(
            QColor(current.get("color", THEMES[self.key])), self, "选择状态颜色"
        )
        if color.isValid():
            self.set_color(color.name())

    def move_item(self, step):
        k, n = self.key, self.current_id()
        current = self.get(n)
        if current is None:
            return
        rows = self.data[k]
        idx = rows.index(current)
        if 0 <= idx + step < len(rows):
            rows.insert(idx + step, rows.pop(idx))
            self.changed(n)

    def changed(self, n):
        self.update_dirty()
        self.populate(n)

    def restore_panel(self, checked=False, *, focus=False):
        draft = deepcopy(self.data)
        previous = {r["id"]:r for r in draft[self.key]}
        draft[self.key] = ([rec(self.key,n) for n in FOCUS[self.key]]
                           if focus and self.key in FOCUS else recommended(self.key))
        for item in draft[self.key]:
            item.update(previous.get(item["id"], {}))
            item["name"] = self.display(item["id"])[:64]
        try:
            check(draft)
        except ValueError as exc:
            self.message_line.setText(str(exc))
            return
        self.data = draft
        self.query.clear()
        self.filters.setIndex(0)
        self.changed(self.data[self.key][0]["id"])

    def layout_view(self):
        self.w.navigate("layout")
        self.w.editor_pages["layout"].select(self.key)

    def retheme(self):
        if hasattr(self, "listing"):
            self.listing.viewport().update()
            self.enable.update()
            self.preview.update()
            for b in self.palette_buttons:
                b.update()

    def rescan(self):
        if self.job:
            return
        if self.w.recording_controls.controller.busy:
            self.message_line.setText("正在战斗或回放，先使用上次标注。结束后可重新扫描。")
            return
        base = Path(self.w.repo.workspace) / "logs_research" / "yylogs_imported"
        self.scan.setEnabled(False)
        self.scan.setText("扫描中…")
        pool = ThreadPoolExecutor(1, thread_name_prefix="meow-history")
        self.job = pool.submit(summarize, base)
        pool.shutdown(wait=False)
        self.scan_check.start()

    def scan_done(self):
        if not self.job or not self.job.done():
            return
        self.scan_check.stop()
        self.scan.setEnabled(True)
        self.scan.setText("重扫战报")
        try:
            from yylogs.manual_recording import atomic_json

            stats = self.job.result()
            if stats["battles"]:
                if self.stats.get("replay") and stats == {
                    key: value for key, value in self.stats.items() if key != "replay"
                }:
                    stats["replay"] = self.stats["replay"]
                atomic_json(self.hub.home / "status-observed.json", stats)
                self.stats = stats
                self.populate()
                self.message_line.setText("已更新战报标注，监控选择保持不变。")
            else:
                self.message_line.setText("当前目录没有可用战报，保留上次标注。")
        except Exception:
            logging.getLogger(__name__).exception("status archive review")
            self.message_line.setText("本次没有读到完整记录，保留上次标注。")
        finally:
            self.job = None

    def revert(self):
        self.drafts.clear()
        self.aliases = dict(self.hub.labels)
        self.base = deepcopy(self.hub.profile)
        self.data = deepcopy(self.base)
        self.modified(False)
        self.populate()

    def activate(self):
        if not self.dirty:
            self.revert()
        else:
            self.populate()

    def commit(self):
        if not self.dirty:
            return
        try:
            self.hub.commit(self.data, self.aliases)
        except (ValueError, OSError, TypeError) as exc:
            QMessageBox.warning(self, "监控项保存失败", str(exc))
            return
        self.base = deepcopy(self.data)
        self.saved("已保存，下次战斗或回放时生效" if self.hub.pending else "监控已保存")
        self.populate()
