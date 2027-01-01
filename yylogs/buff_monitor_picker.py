"""Selectable watch list and card colors, independent of capture controls."""
from PySide6.QtCore import QEvent, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox,
    QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMenu, QPushButton, QStackedWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from yylogs import APP_DISPLAY_NAME
from yylogs.icons import app_icon, decorate, refresh_icons
from yylogs.live_buff_monitor import (
    BOSS_DEBUFF_PRESETS, BOSS_NAME_HINTS, BUFF_SLOTS, MAX_BOSS_DEBUFFS, MAX_CUSTOM_BUFFS,
    PRESET_BY_ID, BuffSelection, boss_preset_color_key, boss_preset_colors, boss_slot, buff_search, buff_title,
    custom_slot, normalize_buff_color, request_buff_names,
)
from yylogs.ui_theme import base_theme_palette, native_palette, workbench_styles


QUICK_COLORS = (
    ('蓝色', '#3b82f6'), ('青色', '#0891b2'), ('绿色', '#218267'), ('金色', '#b07918'),
    ('橙色', '#cc622f'), ('玫红', '#bc496b'), ('紫色', '#8056c7'), ('灰蓝', '#62758c'),
)
COLOR_BUTTON_WIDTH = 36
COLOR_BUTTON_HEIGHT = 26
COLOR_COLUMN_WIDTH = COLOR_BUTTON_WIDTH + 10


def _swatch_icon(color, palette, dpr, *, menu_hint=False):
    width, height = (24 if menu_hint else 16), 16
    pixmap = QPixmap(round(width * dpr), round(height * dpr))
    pixmap.setDevicePixelRatio(dpr)
    pixmap.fill(Qt.transparent)
    with QPainter(pixmap) as painter:
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(palette['muted']), 1))
        painter.setBrush(QColor(color))
        painter.drawRoundedRect(QRectF(1.5, 1.5, 12, 12), 3, 3)
        if menu_hint:
            painter.drawLine(17, 6, 20, 9)
            painter.drawLine(20, 9, 23, 6)
    return QIcon(pixmap)


class _ColorButton(QPushButton):
    def __init__(self, label, default_token, *, self_preset=False):
        super().__init__()
        self.label = label
        self.default_token = default_token
        self.self_preset = self_preset
        self.setObjectName('buffColorButton')
        self.setAutoDefault(False)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(COLOR_BUTTON_WIDTH, COLOR_BUTTON_HEIGHT)
        self.setIconSize(QSize(24, 16))

    def default_color(self, palette):
        colors = base_theme_palette(palette) if self.self_preset else palette
        return colors[self.default_token]

    def set_swatch(self, custom, palette, *, inherited=None):
        color = custom or inherited or self.default_color(palette)
        self.setIcon(_swatch_icon(color, palette, self.devicePixelRatioF(), menu_hint=True))
        kind = '自选' if custom else '预设' if inherited else '默认'
        detail = f'{kind}颜色 {color.upper()}'
        self.setAccessibleName(f'更改 {self.label} 的颜色')
        self.setAccessibleDescription(detail)
        self.setToolTip(f'{self.label} · {detail}\n点击更改颜色')


class BuffMonitorPicker(QDialog):
    def __init__(self, selection, palette, on_apply, parent=None):
        super().__init__(parent, Qt.Dialog | Qt.WindowStaysOnTopHint
                         | Qt.WindowTitleHint | Qt.WindowCloseButtonHint)
        self.setAttribute(Qt.WA_DeleteOnClose)
        # The overlay entry can have no native transient parent on Windows.
        # Closing this settings window while the workbench is in the tray
        # must not trigger lastWindowClosed and QApplication's quit sequence.
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.setWindowTitle(f'{APP_DISPLAY_NAME} · 自选 Buff')
        self.setWindowIcon(app_icon())
        self.setAccessibleName('自选 Buff')
        self.on_apply = on_apply
        self.custom = list(selection.custom_ids)
        self.boss = list(selection.boss_ids)
        self.colors = dict(selection.colors)
        self.theme_palette = palette
        self.color_buttons = {}
        self.picked_color_buttons = {}
        self.color_menu = None
        self.color_dialog = None
        self.names = {}
        self.boss_names = BOSS_NAME_HINTS
        self.name_job = request_buff_names()
        self.name_timer = QTimer(self, interval=60)
        box = QVBoxLayout(self)
        box.setContentsMargins(16, 14, 16, 14)
        box.setSpacing(8)

        hint = QLabel('本人 Buff 与当前 Boss Debuff 可同时监控。倒计时和层数以实测为准；无倒计时的效果只显示层数。')
        hint.setProperty('kind', 'muted')
        hint.setWordWrap(True)
        box.addWidget(hint)
        scope_row = QHBoxLayout()
        scope_label = QLabel('自选范围')
        self.scope = QComboBox()
        self.scope.setAccessibleName(scope_label.text())
        self.scope.addItems(('本人 Buff', 'Boss Debuff'))
        self.scope.setCurrentIndex(int(bool(selection.boss_watch_ids and not self.custom)))
        scope_label.setBuddy(self.scope)
        scope_row.addWidget(scope_label)
        scope_row.addWidget(self.scope)
        scope_row.addStretch(1)
        box.addLayout(scope_row)

        self.preset_pages = QStackedWidget()
        self.checks = self._add_preset_page(
            '本人常用预设', {slot: (name, ids) for slot, (name, ids, _) in BUFF_SLOTS.items()},
            selection.presets, boss=False)
        self.boss_checks = self._add_preset_page(
            'Boss 常用预设', BOSS_DEBUFF_PRESETS, selection.boss_presets, boss=True)
        self.preset_pages.setCurrentIndex(self.scope.currentIndex())
        box.addWidget(self.preset_pages)

        self.query = QLineEdit()
        self.query.setAccessibleName('按名称或 ID 搜索')
        self.query.setMaxLength(160)
        self.query.setPlaceholderText('输入名称，或精确 ID 自选')
        self.query.setClearButtonEnabled(True)
        box.addWidget(self.query)

        grid = QGridLayout()
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        self.results_label = QLabel('搜索结果')
        grid.addWidget(self.results_label, 0, 0)
        self.picked_label = QLabel()
        grid.addWidget(self.picked_label, 0, 1)
        self.results = QListWidget()
        self.results.setUniformItemSizes(True)
        self.picked = QTreeWidget()
        self.picked.setObjectName('buffPicked')
        self.picked.setColumnCount(2)
        self.picked.setHeaderHidden(True)
        self.picked.setRootIsDecorated(False)
        self.picked.setItemsExpandable(False)
        self.picked.setIndentation(0)
        self.picked.setUniformRowHeights(True)
        self.picked.setAlternatingRowColors(True)
        self.picked.setVerticalScrollMode(QAbstractItemView.ScrollPerItem)
        self.picked.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.picked.setTabKeyNavigation(False)
        # Give the color control its own fixed column. A full-width itemWidget
        # in a QListWidget can retain the old width when the viewport shrinks.
        header = self.picked.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.resizeSection(1, COLOR_COLUMN_WIDTH)
        self._configure_list(self.results, '搜索结果')
        self._configure_list(self.picked, '已添加的效果')
        grid.addWidget(self.results, 1, 0)
        grid.addWidget(self.picked, 1, 1)
        self.add_button = QPushButton('添加所选')
        self.remove_button = QPushButton('移除所选')
        grid.addWidget(self.add_button, 2, 0)
        grid.addWidget(self.remove_button, 2, 1)
        box.addLayout(grid, 1)

        self.help = QLabel()
        self.help.setWordWrap(True)
        self.help.setProperty('kind', 'small')
        self.help.setTextFormat(Qt.PlainText)
        # Two lines are reserved so changing a search does not shift controls.
        self.help.setMinimumHeight(self.help.fontMetrics().lineSpacing() * 2 + 2)
        box.addWidget(self.help)
        self.error = QLabel()
        self.error.setWordWrap(True)
        self.error.setTextFormat(Qt.PlainText)
        self.error.setProperty('tone', 'danger')
        self.error.hide()
        box.addWidget(self.error)
        footer = QHBoxLayout()
        footer.addStretch()
        self.cancel_button = QPushButton('取消')
        self.apply_button = decorate(QPushButton('保存并应用'), 'check')
        self.apply_button.setObjectName('primary')
        for button in (self.cancel_button, self.apply_button):
            footer.addWidget(button)
        box.addLayout(footer)
        for button in (self.add_button, self.remove_button, self.cancel_button, self.apply_button):
            button.setAutoDefault(False)

        self.query.textChanged.connect(self._search)
        self.scope.currentIndexChanged.connect(self._scope_changed)
        for check in self.boss_checks.values():
            check.toggled.connect(self._search)
            check.toggled.connect(self._refresh_swatches)
        self.results.currentItemChanged.connect(self._update_buttons)
        self.picked.currentItemChanged.connect(self._update_buttons)
        self.add_button.clicked.connect(self._add_selected)
        self.remove_button.clicked.connect(self._remove_selected)
        self.results.itemActivated.connect(self._add_selected)
        self.picked.itemActivated.connect(self._remove_selected)
        self.query.returnPressed.connect(self._add_selected)
        self.apply_button.clicked.connect(self._apply)
        self.cancel_button.clicked.connect(self.reject)

        self.name_timer.timeout.connect(self._load_names)
        self.name_timer.start()
        self._render_picked()
        if self.name_job.done():
            self._load_names()
        else:
            self._search()
        self.apply_theme(palette)
        self.resize(552, 524)
        self.query.setFocus(Qt.OtherFocusReason)

    def _add_preset_page(self, heading, choices, selected, *, boss):
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(4)
        title = QLabel(heading)
        title.setProperty('kind', 'heading')
        box.addWidget(title)
        presets = QGridLayout()
        presets.setVerticalSpacing(2)
        presets.setHorizontalSpacing(12)
        checks = {}
        for i, (slot, (name, ids)) in enumerate(choices.items()):
            check = QCheckBox(name)
            check.setToolTip('ID：' + '、'.join(map(str, sorted(ids))))
            check.setChecked(slot in selected)
            check.setMinimumHeight(COLOR_BUTTON_HEIGHT)
            color_key = boss_preset_color_key(slot) if boss else slot
            button = self._color_button(name, color_key, 'danger' if boss else BUFF_SLOTS[slot][2])
            self.color_buttons[color_key] = button
            row = QHBoxLayout()
            row.setSpacing(4)
            row.addWidget(check)
            row.addStretch()
            row.addWidget(button)
            presets.addLayout(row, i // 3, i % 3)
            checks[slot] = check
        for col in range(3):
            presets.setColumnStretch(col, 1)
        box.addLayout(presets)
        self.preset_pages.addWidget(page)
        return checks

    @staticmethod
    def _configure_list(view, name):
        view.setAccessibleName(name)
        view.setTextElideMode(Qt.ElideRight)
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        view.setSelectionMode(QAbstractItemView.SingleSelection)
        view.setMinimumHeight(126)

    def apply_theme(self, p):
        self.theme_palette = p
        self.setPalette(native_palette(self.palette(), p))
        self.setStyleSheet(workbench_styles(p) + f"""
            QPushButton#buffColorButton {{
                padding:0; background:transparent; border:1px solid transparent; border-radius:4px;
            }}
            QPushButton#buffColorButton:hover {{ border-color:{p['line']}; background:{p['hover']}; }}
            QPushButton#buffColorButton:pressed {{ background:{p['tint']}; }}
            QPushButton#buffColorButton:focus {{ border-color:{p['accent']}; }}
            QTreeWidget#buffPicked {{
                background:{p['panel']}; alternate-background-color:{p['raised']};
                selection-background-color:{p['tint']}; selection-color:{p['text']};
                border:1px solid {p['line']}; border-radius:6px; outline:0;
            }}
            QTreeWidget#buffPicked:focus {{ border-color:{p['accent']}; }}
            QTreeWidget#buffPicked::item {{ padding-left:6px; }}
            QTreeWidget#buffPicked::item:hover:!selected {{ background:{p['hover']}; }}
            QMenu#buffColorMenu::item {{ padding:5px 18px 5px 28px; }}
        """)
        self._refresh_swatches()
        refresh_icons(self, p)

    def _color_button(self, label, key, token):
        button = _ColorButton(label, token, self_preset=key in BUFF_SLOTS)
        button.clicked.connect(lambda: self._open_color_menu(button, key))
        return button

    def _refresh_swatches(self):
        for key, button in self.color_buttons.items():
            button.set_swatch(self.colors.get(key), self.theme_palette)
        inherited = self._inherited_colors()
        for key, button in self.picked_color_buttons.items():
            button.set_swatch(self.colors.get(key), self.theme_palette, inherited=inherited.get(key))

    def _inherited_colors(self):
        if not self._boss_scope():
            return {}
        return boss_preset_colors(self._selected_boss_presets(), self.colors)

    def _set_color(self, key, value):
        if value is None:
            self.colors.pop(key, None)
        elif (color := normalize_buff_color(value)) is not None:
            self.colors[key] = color
        self._refresh_swatches()

    def _open_color_menu(self, button, key):
        if self.color_menu is not None:
            self.color_menu.close()
        menu = QMenu(self)
        menu.setObjectName('buffColorMenu')
        menu.setAccessibleName(f'{button.label} 的调色盘')
        menu.setAttribute(Qt.WA_QuitOnClose, False)
        menu.aboutToHide.connect(menu.deleteLater)
        menu.aboutToHide.connect(self._close_color_menu)
        self.color_menu = menu
        selected = self.colors.get(key)
        p, dpr = self.theme_palette, button.devicePixelRatioF()
        for name, color in QUICK_COLORS:
            choice = menu.addAction(_swatch_icon(color, p, dpr), name)
            choice.setCheckable(True)
            choice.setChecked(selected == color)
            choice.triggered.connect(lambda checked=False, color=color: self._set_color(key, color))
        menu.addSeparator()
        current = selected or self._inherited_colors().get(key) or button.default_color(p)
        menu.addAction('更多颜色…', lambda: self._open_color_dialog(key, button.label, current))
        default = menu.addAction('恢复默认', lambda: self._set_color(key, None))
        default.setEnabled(selected is not None)
        menu.popup(button.mapToGlobal(button.rect().bottomLeft()))

    def _close_color_menu(self):
        self.color_menu = None

    def _open_color_dialog(self, key, label, current):
        # The Qt dialog stays owned by the settings window, not by a
        # transparent/non-activating overlay and not by the color popup.
        if self.color_dialog is not None:
            return
        dialog = QColorDialog(self)
        dialog.setOptions(QColorDialog.DontUseNativeDialog | QColorDialog.NoEyeDropperButton)
        dialog.setWindowTitle(f'{APP_DISPLAY_NAME} · 选择颜色')
        dialog.setAccessibleName(f'{label}配色')
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.setAttribute(Qt.WA_QuitOnClose, False)
        dialog.setCurrentColor(QColor(current))
        buttons = dialog.findChild(QDialogButtonBox)
        if buttons is not None:
            buttons.button(QDialogButtonBox.Ok).setText('确认颜色')
            buttons.button(QDialogButtonBox.Cancel).setText('取消')
        dialog.colorSelected.connect(lambda value: self._set_color(key, value.name()))
        dialog.finished.connect(self._close_color_dialog)
        self.color_dialog = dialog
        dialog.open()

    def _close_color_dialog(self, *_):
        self.color_dialog = None

    def _load_names(self):
        if self.name_job.done():
            self.name_timer.stop()
            self.names, self.boss_names = self.name_job.result()
            slot_for = boss_slot if self._boss_scope() else custom_slot
            for row in range(self.picked.topLevelItemCount()):
                item = self.picked.topLevelItem(row)
                buff_id = item.data(0, Qt.UserRole)
                text = self._item_text(buff_id)
                item.setText(0, text)
                item.setData(0, Qt.AccessibleTextRole, text)
                item.setToolTip(0, text)
                button = self.picked_color_buttons[slot_for(buff_id)]
                button.label = text
            self._refresh_swatches()
            self._search()

    def _boss_scope(self):
        return self.scope.currentIndex() == 1

    def _watch_list(self):
        return (self.boss, MAX_BOSS_DEBUFFS) if self._boss_scope() else (self.custom, MAX_CUSTOM_BUFFS)

    def _selection(self):
        return BuffSelection(tuple(slot for slot, check in self.checks.items() if check.isChecked()),
                             tuple(self.custom), tuple(self.boss),
                             self._selected_boss_presets()).with_colors(self.colors)

    def _selected_boss_presets(self):
        return tuple(slot for slot, check in self.boss_checks.items() if check.isChecked())

    def _scope_changed(self, *_):
        self.preset_pages.setCurrentIndex(self.scope.currentIndex())
        self._render_picked()
        self._search()

    def _item_text(self, buff_id):
        boss = self._boss_scope()
        title = buff_title(buff_id, self.names, boss=boss)
        known = buff_id in self.names or buff_id in (BOSS_NAME_HINTS if boss else PRESET_BY_ID)
        return f'{title} · {buff_id}' if known else title

    def _item(self, buff_id, suffix=''):
        text = self._item_text(buff_id) + suffix
        item = QListWidgetItem(text)
        item.setData(Qt.UserRole, buff_id)
        item.setData(Qt.AccessibleTextRole, text)
        item.setToolTip(text)
        item.setSizeHint(QSize(0, max(28, self.fontMetrics().height() + 10)))
        return item

    def _search(self, *_):
        last = self._current_id(self.results)
        self.results.clear()
        query = self.query.text().strip()
        boss = self._boss_scope()
        watch, _ = self._watch_list()
        monitored = self._selection().boss_watch_ids if boss else watch
        result = buff_search(query, self.boss_names if boss else self.names, boss=boss)
        self.results_label.setText('其他常用 Boss Debuff' if boss and not query else '搜索结果')
        self.results.setAccessibleName(self.results_label.text())
        for buff_id in result:
            suffix = (' · 已添加' if buff_id in watch else ' · 预设已选' if buff_id in monitored
                      else ' · 预设' if not boss and buff_id in PRESET_BY_ID else '')
            self.results.addItem(self._item(buff_id, suffix))
        if result:
            row = result.index(last) if last in result else 0
            self.results.setCurrentRow(row)
        self._update_buttons()

    @staticmethod
    def _current_id(view):
        return view.currentIndex().siblingAtColumn(0).data(Qt.UserRole)

    def _update_buttons(self, *_):
        buff_id = self._current_id(self.results)
        boss = self._boss_scope()
        watch, limit = self._watch_list()
        monitored = self._selection().boss_watch_ids if boss else watch
        preset = not boss and buff_id in PRESET_BY_ID
        self.add_button.setEnabled(preset or (
            buff_id is not None and buff_id not in monitored and len(monitored) < limit))
        self.remove_button.setEnabled(self._current_id(self.picked) is not None)
        query = self.query.text().strip()
        if boss and len(monitored) > limit:
            text = f'已选 {len(monitored)} 个 ID，超过 {limit} 个的上限。请取消一项预设或移除手动 ID。'
        elif preset:
            text = '该 ID 属于常用预设，可直接勾选对应项。'
        elif buff_id in watch:
            text = '此效果已添加。'
        elif buff_id in monitored:
            text = '此 ID 已包含在勾选的预设中，不需要重复添加。'
        elif len(monitored) >= limit:
            text = ('已达到 ID 上限。请取消一项预设或移除手动 ID。' if boss
                    else '自选列表已满。移除一项后可继续添加。')
        elif self.name_timer.isActive() and query and not (query.isascii() and query.isdecimal()):
            text = '正在加载 Buff 名称…也可直接输入 ID。'
        elif query and self.results.count() == 0:
            text = '没有匹配项。请换个名称，或输入精确的 Buff ID。'
        elif self.results.count() == 40:
            text = '最多显示 40 个结果。可输入更完整的名称或使用精确 ID。'
        elif boss:
            text = '只观测当前 Boss。新添加的 Debuff 从收到有效施加或刷新时开始显示。'
        else:
            text = '新添加的 Buff 从收到有效施加或刷新时开始显示，无需重启采集。'
        self.help.setText(text)

    def _render_picked(self, selected=None):
        watch, limit = self._watch_list()
        if selected is None:
            selected = self._current_id(self.picked)
        self.picked_color_buttons.clear()
        self.picked.clear()
        boss = self._boss_scope()
        previous = self.picked
        for buff_id in watch:
            text = self._item_text(buff_id)
            item = QTreeWidgetItem([text])
            item.setData(0, Qt.UserRole, buff_id)
            item.setData(0, Qt.AccessibleTextRole, text)
            item.setToolTip(0, text)
            item.setSizeHint(0, QSize(0, max(COLOR_BUTTON_HEIGHT + 4, self.fontMetrics().height() + 10)))
            self.picked.addTopLevelItem(item)
            key = boss_slot(buff_id) if boss else custom_slot(buff_id)
            button = self._color_button(text, key, 'danger' if boss else 'accent_text')
            self._install_row_color(item, buff_id, button)
            self.picked_color_buttons[key] = button
            QWidget.setTabOrder(previous, button)
            previous = button
        if watch:
            self.picked.setCurrentItem(self.picked.topLevelItem(watch.index(selected) if selected in watch else 0))
        if self._boss_scope():
            self.picked_label.setText(f'手动添加 {len(watch)} 项')
            self.picked.setAccessibleName('手动添加的 Boss Debuff')
        else:
            self.picked_label.setText(f'已添加 {len(watch)} / {limit}')
            self.picked.setAccessibleName('已添加的本人 Buff')
        self._refresh_swatches()
        self._update_buttons()

    def _install_row_color(self, item, buff_id, button):
        cell = QWidget()
        layout = QHBoxLayout(cell)
        layout.setContentsMargins(0, 0, 5, 0)
        layout.addWidget(button, 0, Qt.AlignRight | Qt.AlignVCenter)
        self.picked.setItemWidget(item, 1, cell)
        button.setProperty('pickedBuffId', buff_id)
        button.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.FocusIn and isinstance(watched, _ColorButton):
            buff_id = watched.property('pickedBuffId')
            watch, _ = self._watch_list()
            if buff_id in watch:
                self.picked.scrollToItem(self.picked.topLevelItem(watch.index(buff_id)))
        return super().eventFilter(watched, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        screen = self.screen()
        if self.isVisible() and screen is not None:
            from yylogs.capture_floating import CaptureFloatingWindow
            frame = self.frameGeometry()
            point = CaptureFloatingWindow.clamp_position(
                frame.topLeft(), screen.availableGeometry(), frame.size())
            if point != frame.topLeft():
                self.move(point)

    def _add_selected(self, *_):
        buff_id = self._current_id(self.results)
        if not self._boss_scope() and buff_id in PRESET_BY_ID:
            self.checks[PRESET_BY_ID[buff_id]].setChecked(True)
            self.help.setText('已勾选对应预设，保存后生效。')
        elif self.add_button.isEnabled():
            self._watch_list()[0].append(buff_id)
            self._render_picked(buff_id)
            self._search()

    def _remove_selected(self, *_):
        buff_id = self._current_id(self.picked)
        if buff_id is not None:
            self._watch_list()[0].remove(buff_id)
            self._render_picked()
            self._search()

    def _apply(self):
        selection = self._selection()
        if len(selection.boss_watch_ids) > MAX_BOSS_DEBUFFS:
            self.scope.setCurrentIndex(1)
            self.help.setText(f'Boss Debuff 最多监控 {MAX_BOSS_DEBUFFS} 个 ID。请减少选项后再保存。')
            return
        try:
            self.on_apply(selection)
        except (OSError, ValueError, TypeError, RecursionError) as exc:
            self.error.setText(f'{exc}。请检查目录权限后重试。')
            self.error.show()
        else:
            self.accept()

    def done(self, result):
        if self.color_menu is not None:
            self.color_menu.close()
        if self.color_dialog is not None:
            self.color_dialog.reject()
        super().done(result)
