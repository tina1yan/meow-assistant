"""The only screen that edits overlay geometry. All values here are drafts."""

from copy import deepcopy

from PySide6.QtCore import QRectF, QSignalBlocker, Qt
from PySide6.QtGui import QFont, QGuiApplication, QPainter
from PySide6.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLayout,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from yylogs import studio_render
from yylogs.bar_geometry import ScreenWatcher, WorkArea
from yylogs.icons import icon
from yylogs.studio_canvas import Canvas
from yylogs.studio_model import (
    GLYPHS,
    NAMES,
    apply_layout,
    bounds_for,
    clamp,
    defaults,
    relocate_hp,
    size_for,
    snapshot,
)
from yylogs.studio_render import box, words
from yylogs.studio_shell import (
    EditPage,
    NumberRow,
    Segment,
    Switch,
    card,
    label,
    link,
    row,
)
from yylogs.tracking_profile import PANELS
from yylogs.ui_theme import section_rule


class Item(QAbstractButton):
    def __init__(self, w, key):
        super().__init__()
        self.w = w
        self.key = key
        self.setCheckable(True)
        self.setAccessibleName("编辑" + NAMES[key])
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(40)
        self.switch = Switch(w, "显示" + NAMES[key])
        self.switch.setParent(self)

    def resizeEvent(self, e):
        self.switch.move(self.width() - 50, (self.height() - 28) // 2)

    def paintEvent(self, event):
        p = self.w.p
        on = self.isChecked()
        with QPainter(self) as q:
            q.setRenderHint(QPainter.Antialiasing)
            c = p["tint"] if on else p["hover"] if self.underMouse() else p["panel"]
            box(
                q,
                QRectF(self.rect()).adjusted(1, 1, -1, -1),
                c,
                9,
                p["accent"] if self.hasFocus() else None,
            )
            fg = p["accent_text"] if on else p["text"]
            icon(GLYPHS[self.key], fg if on else p["muted"], 19, self.devicePixelRatioF()).paint(
                q, 12, 10, 19, 19
            )
            words(
                q,
                QRectF(40, 0, self.width() - 90, self.height()),
                NAMES[self.key],
                15,
                fg,
                QFont.DemiBold if on else QFont.Normal,
                Qt.AlignLeft | Qt.AlignVCenter,
            )

    def enterEvent(self, e):
        self.update()

    def leaveEvent(self, e):
        self.update()


class LayoutPage(EditPage):
    def __init__(self, w):
        super().__init__(w)
        # The tracking page may already have cached the previous painter during
        # an in-place upgrade. Refresh only that stateless module on first open.
        if not hasattr(studio_render, "shield_badge"):
            from importlib import reload

            reload(studio_render)
        self.key = "hp"
        self.data = {}
        self.base = {}
        self.items = {}
        # A short desktop may have fewer logical pixels than the form requires.
        # Keep the toolbar fixed and scroll the editor before any rows overlap.
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.viewport = QScrollArea()
        self.viewport.setFrameShape(QFrame.NoFrame)
        self.viewport.setWidgetResizable(True)
        outer.addWidget(self.viewport)
        content = QWidget()
        self.viewport.setWidget(content)
        root = QHBoxLayout(content)
        root.setSizeConstraint(QLayout.SetMinimumSize)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(16)
        side = QVBoxLayout()
        side.setSpacing(14)
        root.addLayout(side)
        self.inventory, inventory = card(pad=12, gap=1)
        self.inventory.setFixedWidth(216)
        side.addWidget(self.inventory)
        h = row(inventory)
        h.setContentsMargins(10, 6, 8, 9)
        h.addWidget(label("浮窗列表", "heading"))
        h.addStretch()
        self.count = label("", "caption")
        h.addWidget(self.count)
        self.group = QButtonGroup(self)
        for key in NAMES:
            b = Item(w, key)
            self.group.addButton(b)
            self.items[key] = b
            inventory.addWidget(b)
            b.clicked.connect(lambda _, k=key: self.select(k))
            b.switch.toggled.connect(lambda v, k=key: self.toggle(k, v))
        self.items["hp"].setChecked(True)
        inventory.addSpacing(7)
        inventory.addWidget(section_rule())
        inventory.addSpacing(4)
        self.quiet = link("只留提示", self.only_tips)
        inventory.addWidget(self.quiet)
        self.quiet.setToolTip("只显示转镜指引和机制提示。应用前可以撤销。")
        extras, s = card(pad=16, gap=6)
        extras.setFixedWidth(216)
        side.addWidget(extras)
        h = row(s, 3)
        h.addWidget(label("启动时显示浮窗", "value"), 1)
        self.during = Switch(w, "打开喵喵就显示已选浮窗")
        self.during.toggled.connect(self.set_during)
        h.addWidget(self.during)
        s.addWidget(label("开启后，已选浮窗随喵喵显示。关闭后，仅实战或回放时显示。", "caption", True))
        s.addSpacing(4)
        s.addWidget(section_rule())
        s.addSpacing(4)
        h = row(s, 3)
        h.addWidget(label("鼠标穿透", "value"), 1)
        self.passthrough = Switch(w, "浮窗鼠标穿透")
        self.passthrough.toggled.connect(self.set_pass)
        h.addWidget(self.passthrough)
        s.addWidget(label("穿透血气条、排行和状态图标。", "caption", True))
        side.addStretch()
        self.right, right = card(pad=22, gap=15)
        root.addWidget(self.right, 1)
        top = row(right)
        self.title = label("", "headline")
        top.addWidget(self.title)
        top.addStretch()
        self.mode = Segment(["外观预览", "屏幕位置"])
        self.mode.changed.connect(self.switch_mode)
        top.addWidget(self.mode)
        self.canvas = Canvas(self)
        self.canvas.setMaximumHeight(345)
        self.canvas.dragged.connect(self.position)
        self.canvas.scenes.idClicked.connect(self.update_bar_note)
        right.addWidget(self.canvas, 2)
        self.section = row(right)
        self.heading = label("尺寸与样式", "heading")
        self.section.addWidget(self.heading)
        self.section.addStretch()
        self.avoid_button = link("避开重叠", self.avoid_overlap)
        self.avoid_button.setToolTip("把当前状态栏移到附近的空处，其他浮窗保持原位。")
        self.section.addWidget(self.avoid_button)
        self.watch_button = link("选择监控项", self.edit_tracking)
        self.section.addWidget(self.watch_button)
        self.section.addSpacing(6)
        self.reset_button = link("恢复默认", self.reset_item)
        self.section.addWidget(self.reset_button)
        self.reset_button.setToolTip("仅重置当前浮窗的外观或位置")
        self.form = QVBoxLayout()
        self.form.setSpacing(12)
        right.addLayout(self.form)
        self.fields = {}
        self.note = label("", "caption", True)
        right.addWidget(self.note)
        right.addStretch(0)
        self.rebuilding = False
        self._display_changes = ScreenWatcher(self, self.screen_change)

    def screen_change(self):
        if not self.data:
            return
        available = {v.name() for v in QGuiApplication.screens()}
        primary = QGuiApplication.primaryScreen().name()
        hp = self.data["hp"]
        live = snapshot(self.w)["hp"]
        if all(hp[k] == self.base["hp"][k] for k in ("screen", "x", "y", "width", "height")):
            for k in ("screen", "x", "y", "width", "height"):
                hp[k] = live[k]
        else:
            name = hp["screen"] if hp["screen"] in available else primary
            relocate_hp(hp, self._hp_bounds, name)
        for k in ("screen", "x", "y", "width", "height"):
            self.base["hp"][k] = live[k]
        for key in NAMES:
            if self.data[key]["screen"] not in available:
                self.data[key]["screen"] = primary
            clamp(self.data[key])
        self.rebuild()
        self.refresh()

    def sync_live(self):
        if not self.isVisible() or not self.base:
            return
        live = snapshot(self.w)
        old_row = self.data[self.key].copy()
        for key in NAMES:
            for name, v in live[key].items():
                if self.data[key][name] == self.base[key][name]:
                    self.base[key][name] = v
                    self.data[key][name] = v
        if self.data["passthrough"] == self.base["passthrough"]:
            self.base["passthrough"] = self.data["passthrough"] = live["passthrough"]
        if old_row != self.data[self.key]:
            self.rebuild()
        self.refresh()

    def revert(self):
        self.base = snapshot(self.w)
        if not hasattr(self, "_connected"):
            self._connected = True
            for widget in [
                self.w.capture_floating,
                self.w.boss_resource,
                *self.w.buff_monitors.values(),
            ]:
                widget.visibility_changed.connect(self.w.meow.notify_layout)
            self.w.boss_resource.placement_changed.connect(self.w.meow.notify_layout)
            self.w.capture_floating.click_through_changed.connect(self.w.meow.notify_layout)
        self.data = deepcopy(self.base)
        self.rebuild()
        self.refresh()

    def retheme(self):
        for b in self.items.values():
            b.update()
            b.switch.update()
        self.canvas.update()
        self.passthrough.update()

    def select(self, key):
        self.key = key
        self.items[key].setChecked(True)
        self.rebuild()
        self.refresh()

    def switch_mode(self, i):
        self.canvas.setCursor(Qt.OpenHandCursor if i else Qt.ArrowCursor)
        self.canvas.setAccessibleName("屏幕位置，方向键移动当前浮窗" if i else "浮窗外观预览")
        self.rebuild()
        self.refresh()

    def toggle(self, k, on):
        self.data[k]["on"] = on
        if self.key != k:
            self.select(k)
        else:
            self.refresh()

    def set_during(self, on):
        self.data["during"] = not on
        self.refresh()

    def set_pass(self, on):
        self.data["passthrough"] = on
        self.refresh()

    def only_tips(self):
        for key in NAMES:
            self.data[key]["on"] = key in ("mirror", "calls")
        self.select("calls")

    def refresh(self):
        for key, item in self.items.items():
            with QSignalBlocker(item.switch):
                item.switch.setChecked(self.data[key]["on"])
        with QSignalBlocker(self.during):
            self.during.setChecked(not self.data["during"])
        with QSignalBlocker(self.passthrough):
            self.passthrough.setChecked(self.data["passthrough"])
        self.count.setText(f"{sum(self.data[k]['on'] for k in NAMES)} / {len(NAMES)}")
        self.title.setText("首领血量与真气" if self.key == "hp" else NAMES[self.key])
        self._hp_bounds = bounds_for(self.data["hp"])
        self.avoid_button.setVisible(
            bool(self.key in PANELS and self.mode.index() and self.canvas.overlap_names())
        )
        self.watch_button.setVisible(self.key in PANELS)
        self.canvas.sync_examples()
        self.canvas.update()
        self.modified(self.base != self.data)

    def update_bar_note(self, *_):
        if self.key == "hp" and not self.mode.index():
            if self.canvas.scenes.checkedId() == 4:
                self.note.setText(
                    "金条显示 YYLOGS 提供的盾量。「约」表示按 YYLOGS 事件估算。仅有开盾状态时显示盾标。"
                )
            else:
                self.note.setText("血量与真气按实际像素固定。气竭时下排显示倒计时。")

    def edit_tracking(self):
        self.w.navigate("tracking")
        self.w.editor_pages["tracking"].select(self.key)

    def reset_item(self):
        s = self.data[self.key]
        default = defaults()[self.key]
        if self.mode.index():
            r = bounds_for(s)
            if self.key in ("hp", "calls", *PANELS):
                s["x"] = (r.width() - s["width"]) // 2
            elif self.key == "mirror":
                s["x"] = round(0.63 * r.width())
            else:
                s["x"] = 24
            s["y"] = (
                round(0.73 * r.height() - s["height"] / 2) if self.key == "calls" else default["y"]
            )
        else:
            old_width = s["width"]
            for k, v in default.items():
                if k not in ("x", "y", "screen", "on"):
                    s[k] = v
            size_for(self.key, s)
            self.keep_center(s, old_width)
        clamp(s)
        self.rebuild()
        self.refresh()

    def avoid_overlap(self):
        if self.key not in PANELS:
            return
        point = self.canvas.nearest_space()
        if point:
            self.position(*point)
        else:
            self.note.setText("附近没有足够空间。可缩小状态栏，或关闭不需要的浮窗。")
            self.note.show()

    def position(self, x, y):
        s = self.data[self.key]
        s["x"] = x
        s["y"] = y
        clamp(s)
        for k in ("x", "y"):
            self.fields[k].setValue(s[k])
        self.refresh()

    def keep_center(self, s, old_width):
        if self.key not in ("hp", *PANELS) or s["width"] == old_width:
            return
        width = bounds_for(s).width()
        if abs(2 * s["x"] + old_width - width) <= 1:
            s["x"] = (width - s["width"]) // 2

    def set_value(self, field, value):
        if self.rebuilding:
            return
        s = self.data[self.key]
        if s[field] == value:
            return
        before = s["width"], s["height"]
        s[field] = value
        if field in ("scale", "font"):
            size_for(self.key, s)
        self.keep_center(s, before[0])
        if self.key == "calls":
            s["x"] += round((before[0] - s["width"]) / 2)
            s["y"] += round((before[1] - s["height"]) / 2)
        clamp(s)
        self.refresh()

    def add_field(self, field, name, low, hi, unit=" px", step=1):
        value = self.data[self.key][field]
        control = NumberRow(name, low, max(value, hi), unit, step)
        control.setValue(value)
        control.changed.connect(lambda v: self.set_value(field, v))
        self.form.addWidget(control)
        self.fields[field] = control

    def widget_line(self, name, widget):
        panel = QWidget()
        layout = QHBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(18)
        t = label(name)
        t.setMinimumWidth(84)
        layout.addWidget(t)
        layout.addWidget(widget)
        layout.addStretch()
        self.form.addWidget(panel)

    def move_screen(self, name):
        s = self.data[self.key]
        if self.key == "hp":
            relocate_hp(s, bounds_for(s), name)
        else:
            s["screen"] = name
        clamp(s)
        self.rebuild()
        self.refresh()

    def place(self, h, v):
        s = self.data[self.key]
        r = bounds_for(s)
        self.position(round((r.width() - s["width"]) * h), round((r.height() - s["height"]) * v))

    def rebuild(self):
        self.rebuilding = True
        while self.form.count():
            widget = self.form.takeAt(0).widget()
            if widget:
                widget.hide()
                widget.deleteLater()
        self.fields = {}
        s = self.data[self.key]
        r = bounds_for(s)
        self.note.hide()
        if self.mode.index():
            self.heading.setText("摆放位置")
            if len(QGuiApplication.screens()) > 1:
                monitors = QComboBox()
                for i, m in enumerate(QGuiApplication.screens()):
                    g = WorkArea.of(m).pixels if self.key == "hp" else m.availableGeometry()
                    monitors.addItem(f"显示器 {i + 1}    {g.width()} × {g.height()}", m.name())
                monitors.setCurrentIndex(max(0, monitors.findData(s["screen"])))
                monitors.activated.connect(lambda i: self.move_screen(monitors.itemData(i)))
                self.widget_line("显示器", monitors)
            self.add_field("x", "距左侧", 0, max(0, r.width() - s["width"]))
            self.add_field("y", "距顶部", 0, max(0, r.height() - s["height"]))
            buttons = QWidget()
            line = QHBoxLayout(buttons)
            line.setSpacing(6)
            line.setContentsMargins(0, 0, 0, 0)
            for name, h, v in [
                ("左上", 0.02, 0.04),
                ("顶部居中", 0.5, 0.05),
                ("正中", 0.5, 0.5),
                ("底部居中", 0.5, 0.90),
            ]:
                b = QPushButton(name)
                b.setCursor(Qt.PointingHandCursor)
                line.addWidget(b)
                b.clicked.connect(lambda _, x=h, y=v: self.place(x, y))
            self.widget_line("快速定位", buttons)
        else:
            self.heading.setText("显示设置")
            if self.key == "hp":
                self.style_choice = Segment(["简洁", "经典"])
                self.style_choice.setIndex(s["style"])
                self.style_choice.changed.connect(lambda i: self.set_value("style", i))
                self.widget_line("显示样式", self.style_choice)
                self.add_field("width", "宽度", 240, min(3200, r.width()), step=10)
                self.add_field("height", "总高度", 44, 200)
            if self.key == "meter":
                self.add_field("scale", "排行缩放", 70, 130, " %")
            if self.key in PANELS:
                self.add_field("width", "宽度", 125, min(1600, r.width()), step=10)
                self.add_field("height", "高度", 44, min(600, r.height()))
                self.add_field("scale", "状态缩放", 55, 200, " %")
            if self.key == "mirror":
                self.add_field("scale", "指引缩放", 75, 160, " %")
            if self.key == "calls":
                self.add_field("font", "文字大小", 10, 36, " pt")
            self.add_field("opacity", "不透明度", 30, 100, " %")
            desc = {
                "hp": "血量与真气按实际像素固定。有盾时上排显示金色盾值，气竭时下排倒计时。",
                "meter": "YYLOGS 显示本场统计。窄窗优先显示队员和主要数值。",
                "team": "所有流派共用。默认只显示生效项、人数和最早到期时间。可在「团队共享」开启固定栏位。",
                "cd": "只计本人。「约」为估算倒计时，「秒前」为最近施放。可在「我的 CD」关闭最近施放。",
                "own": "只显示你身上生效的状态。可单独调整顺序、字号和颜色。",
                "boss": "只显示当前首领已有的减益。可在「首领减益」开启固定栏位，保留未生效的名称。",
                "mirror": "妙算实战通过镜位、朝向和送货事件计算转数。回放缺少镜位时只提示阶段。",
                "calls": "这里只调整提示条的外观。提醒内容和提前时间可在「机制提醒」里修改。",
            }
            self.note.setText(desc[self.key])
            self.update_bar_note()
            self.note.show()
        self.rebuilding = False

    def commit(self):
        if not self.dirty:
            return
        try:
            apply_layout(self.w, self.base, self.data)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "部分设置未能保存", str(exc))
            return
        self.base = deepcopy(self.data)
        self.saved(
            "布局已保存，实战或回放时显示"
            if self.w.meow.during and not self.w.meow.live
            else "已应用到桌面"
        )
