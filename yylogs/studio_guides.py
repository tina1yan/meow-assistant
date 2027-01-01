"""Event choices and reference data. Neither view edits screen geometry."""

from PySide6.QtCore import QSignalBlocker, Qt, QSettings
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLineEdit,
    QComboBox,
    QPushButton,
    QCheckBox,
    QTableWidgetItem,
    QHeaderView,
    QAbstractItemView,
    QStackedWidget,
    QScrollArea,
    QFrame,
    QMessageBox,
)
from yylogs.studio_shell import (
    EditPage,
    Switch,
    NumberRow,
    link,
    label,
    row,
    card,
    section_rule,
)
from yylogs.ui_theme import DataTable
from yylogs.icons import decorate


class AlertPage(EditPage):
    def __init__(self, w):
        super().__init__(w)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        viewport = QScrollArea()
        viewport.setWidgetResizable(True)
        viewport.setFrameShape(QFrame.NoFrame)
        layout.addWidget(viewport)
        inner = QWidget()
        viewport.setWidget(inner)
        boxes = QVBoxLayout(inner)
        boxes.setContentsMargins(0, 0, 0, 0)
        boxes.setSpacing(16)
        self.switches = {}
        page, l = card(pad=24, gap=16)
        boxes.addWidget(page)
        h = row(l)
        h.addWidget(label("首领机制 · 自动识别", "headline"))
        h.addStretch()
        self.status = link("", self.open_layout)
        h.addWidget(self.status)
        l.addWidget(section_rule())
        self.add_toggle(
            l, "cast", "妙算 · 技能应对", "首圈和多圈分开预警。转镜小地图按左上金、右上蓝、左下红、右下绿标记。"
        )
        l.addWidget(section_rule())
        self.add_toggle(
            l,
            "predict",
            "妙算 · 算珠倒计时",
            "YYLOGS 实时数据和战报回放均可使用。单猫开镜后约 17 或 21 秒提示，双猫不倒数。",
        )
        self.lead = NumberRow("提前提醒", 1, 12, " 秒", caption=84)
        self.lead.changed.connect(self.edited)
        l.addWidget(self.lead)
        preview = QFrame()
        preview.setObjectName("cueSample")
        preview.setStyleSheet("QFrame#cueSample{background:#292537;border-radius:9px;}")
        p = QHBoxLayout(preview)
        p.setContentsMargins(18, 16, 18, 16)
        hint = label("示例")
        hint.setStyleSheet("color:#bcb3ca;font-size:13px;")
        p.addWidget(hint)
        self.demo = label("")
        self.demo.setStyleSheet("color:#ffe4ef;font-size:17px;font-weight:600;")
        self.demo.setAlignment(Qt.AlignCenter)
        p.addWidget(self.demo, 1)
        p.addSpacing(26)
        self.preview = preview
        l.addWidget(preview)
        l.addWidget(section_rule())
        self.add_toggle(
            l, "xuCast", "虚妄身 · 全队高危",
            "按实际起手计时，约 18 秒后首波命中。最后 8 秒倒数，机制持续时再提示两波，间隔约 4 秒。"
        )
        other, body = card(pad=24, gap=15)
        boxes.addWidget(other)
        body.addWidget(label("团队状态", "headline"))
        body.addWidget(section_rule())
        self.add_toggle(
            body, "death", "队友血量归零", "YYLOGS 或回放中，队友血量变为零时提示。倒地也可能触发。"
        )
        body.addWidget(section_rule())
        h = row(body)
        desc = QVBoxLayout()
        desc.setSpacing(4)
        desc.addWidget(label("Buff 与冷却", "value"))
        desc.addWidget(
            label("团队、首领、我的状态和技能冷却可分开设置。", "caption", True)
        )
        h.addLayout(desc, 1)
        self.picker = decorate(QPushButton("选择监控项"), "list-checks")
        self.picker.setCursor(Qt.PointingHandCursor)
        self.picker.setMinimumHeight(34)
        self.picker.clicked.connect(lambda: w.navigate("tracking"))
        h.addWidget(self.picker)
        help_sheet, opts = card(pad=18, gap=12)
        boxes.addWidget(help_sheet)
        self.more = link("高级设置   ▾", self.show_advanced)
        self.more.setCheckable(True)
        opts.addWidget(self.more, 0, Qt.AlignLeft)
        self.freq = NumberRow("刷新间隔", 60, 500, " ms", 20)
        self.freq.changed.connect(self.edited)
        self.detail = label(
            "显示刷新间隔默认 80 毫秒。实战还取决于 YYLOGS 发布数据的频率，调低间隔会增加系统占用。",
            "caption",
            True,
        )
        opts.addWidget(self.freq)
        opts.addWidget(self.detail)
        self.show_advanced(False)
        boxes.addStretch()

    def add_toggle(self, l, key, title, detail):
        h = row(l)
        info = QVBoxLayout()
        info.setSpacing(5)
        info.addWidget(label(title, "value"))
        info.addWidget(label(detail, "caption", True))
        h.addLayout(info, 1)
        b = Switch(self.w, title)
        self.switches[key] = b
        h.addWidget(b)
        b.toggled.connect(self.edited)

    def show_advanced(self, on):
        self.more.setText("高级设置   ▴" if on else "高级设置   ▾")
        self.freq.setVisible(on)
        self.detail.setVisible(on)

    def open_layout(self):
        self.w.navigate("layout")
        if self.w.active_section == "layout":
            self.w.editor_pages["layout"].select("calls")

    def activate(self):
        self.status.setText(
            ("提示条已开启" if self.w.meow.value("calls", True) else "提示条已关闭")
            + "  ·  浮窗布局   ›"
        )
        super().activate()

    def state(self):
        return {
            **{k: b.isChecked() for k, b in self.switches.items()},
            "lead": self.lead.value(),
            "interval": self.freq.value(),
        }

    def revert(self):
        m = self.w.meow
        for key, b in self.switches.items():
            with QSignalBlocker(b):
                b.setChecked(m.value(key, m.value("cast", True) if key == "xuCast" else True))
        self.lead.setValue(m.value("lead", 5))
        self.freq.setValue(m.value("interval", 80))
        self.base = self.state()
        self.edited()

    def edited(self, *_):
        v = self.state()
        self.lead.setVisible(v["predict"])
        self.preview.setVisible(v["predict"] or v["cast"])
        self.demo.setText(
            f"预计算珠  {v['lead']} 秒   ·   被点离群"
            if v["predict"]
            else "算珠点名   ·   被点离群"
        )
        self.modified(self.base != v)

    def commit(self):
        m = self.w.meow
        for key, v in self.state().items():
            m.pref.setValue(key, v)
        m.pref.sync()
        if m.pref.status() != QSettings.NoError:
            QMessageBox.warning(
                self, "提醒未保存", "无法写入本地设置，请检查应用目录。"
            )
            return
        self.base = self.state()
        m.update_feed()
        self.saved("提醒已保存")


class SkillsPage(QWidget):
    dirty = False

    def __init__(self, w):
        super().__init__()
        self.w = w
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        sheet, l = card(pad=24, gap=15)
        v.addWidget(sheet)
        h = row(l)
        h.addWidget(label("流派与武学", "headline"))
        h.addStretch()
        self.count = label("", "caption")
        h.addWidget(self.count)
        h = row(l)
        self.combo = QComboBox()
        self.combo.setMinimumWidth(272)
        self.combo.setMinimumHeight(38)
        self.combo.setAccessibleName("筛选流派")
        h.addWidget(self.combo)
        self.query = QLineEdit()
        self.query.setMinimumHeight(38)
        self.query.setClearButtonEnabled(True)
        self.query.setPlaceholderText("搜索武学、技能或编号")
        self.query.setAccessibleName("查找技能")
        h.addWidget(self.query, 1)
        self.ids = QCheckBox("显示编号")
        h.addWidget(self.ids)
        self.table = DataTable(0, 4)
        self.table.setHorizontalHeaderLabels(["流派", "武学", "技能名称", "技能编号"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setFocusPolicy(Qt.StrongFocus)
        self.table.setAccessibleName("按流派分组的技能")
        self.table.setWordWrap(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(40)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.resizeSection(0, 80)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.resizeSection(1, 170)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        header.resizeSection(3, 212)
        self.table.setColumnHidden(3, True)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.table)
        self.empty = label("没有匹配的技能，试试其他名称或编号。", "muted")
        self.empty.setAlignment(Qt.AlignCenter)
        self.stack.addWidget(self.empty)
        l.addWidget(self.stack, 1)
        self.note = label(
            "只列出归属明确的技能。记录里没有可靠的冷却重置信号。", "caption", True
        )
        l.addWidget(self.note)
        self.rows = []
        self.loaded = False
        self.combo.currentIndexChanged.connect(self.render)
        self.query.textChanged.connect(self.render)
        self.ids.toggled.connect(self.render)

    def activate(self):
        if self.loaded:
            return
        from yylogs.skill_styles import catalog
        from yylogs.game_names import skill_metadata

        data = catalog()
        mapping = {}
        self.combo.addItem("全部流派", "")
        for key, mids in data["rules"].items():
            pair = [data["martial_names"][str(n)] for n in mids]
            self.combo.addItem(f"{key}    {pair[0]} / {pair[1]}", key)
            for mid, weapon in zip(mids, pair):
                mapping[mid] = (key, weapon)
        import re

        grouped = {}
        for id, meta in data["skills"].items():
            if meta["martial_id"] not in mapping:
                continue
            style, weapon = mapping[meta["martial_id"]]
            name = skill_metadata(int(id)).get("name") or "未标名"
            name = re.sub(r"#[A-Za-z]", "", name).strip() or "未标名"
            grouped.setdefault((style, weapon, name), []).append(str(id))
        order = {v: i for i, v in enumerate(mapping.values())}
        self.rows = sorted(
            [(a, b, c, "、".join(ids)) for (a, b, c), ids in grouped.items()],
            key=lambda r: (order[r[:2]], r[2] == "未标名", r[2]),
        )
        self.loaded = True
        self.render()

    def render(self, *_):
        if not self.loaded:
            return
        query = self.query.text().strip().casefold()
        style = self.combo.currentData()
        show_id = self.ids.isChecked() or query.isdecimal()
        hits = [
            r
            for r in self.rows
            if (not style or r[0] == style)
            and (not query or query in " ".join(r).casefold())
            and (show_id or r[2] != "未标名")
        ]
        t = self.table
        t.setUpdatesEnabled(False)
        try:
            t.setRowCount(len(hits))
            t.setColumnHidden(3, not show_id)
            for n, items in enumerate(hits):
                for j, value in enumerate(items):
                    cell = QTableWidgetItem(value)
                    cell.setToolTip(value if j != 2 else value + "\n" + items[3])
                    t.setItem(n, j, cell)
            t.scrollToTop()
        finally:
            t.setUpdatesEnabled(True)
        self.stack.setCurrentIndex(0 if hits else 1)
        self.count.setText(f"{len(hits)} 组技能")

    def retheme(self):
        self.update()
