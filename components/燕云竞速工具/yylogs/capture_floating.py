"""Small desktop capture switch that reuses the main recording controller."""
from PySide6.QtCore import QEasingCurve, QEvent, QObject, QPoint, QPropertyAnimation, QRect, QRectF, QRunnable, QSignalBlocker, QSize, Qt, QThreadPool, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QCursor, QFont, QGuiApplication, QPainter, QPen
from shiboken6 import isValid
import time

from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QHeaderView, QHBoxLayout, QSlider,
                              QFrame, QLabel, QPushButton, QSizePolicy, QStackedWidget,
                              QTableWidgetItem, QVBoxLayout, QWidget)
from yylogs.icons import AppMark, app_icon, decorate, refresh_icons
from yylogs.live_party_dps import LivePartyDps
from yylogs.overlay_resize import (
    BUFF_CONTENT_SCALE_PREFERENCE, BUFF_SIZE_PREFERENCE, MAX_SCALE, MIN_SCALE,
    OverlayResizeGrip, saved_content_scale, saved_window_size, set_overlay_input_transparent,
)
from yylogs.ui_theme import LIGHT, DataTable, capture_tone, floating_styles, native_palette, set_visual_property


SIZE_PREFERENCE = 'capture_floating_size'
CONTENT_SCALE_PREFERENCE = 'capture_floating_content_scale'
# 手动拖拽缩小时字号下限：55% 会把正文压到约 5pt，几乎看不清。
MIN_READABLE_CONTENT_SCALE = 90


def _zzj_dark_mode(palette) -> bool:
    """黑白跟燕云竞速工具走；内核被单独拿去用时退回调色板的明暗。"""
    try:
        from app.theme import Theme  # noqa: PLC0415

        return bool(Theme.dark)
    except Exception:
        return QColor(palette.get('panel', '#ffffff')).lightness() < 128


def _zzj_theme_tokens(palette):
    """玄金 / 素瓷 的色键与明暗；内核脱离竞速工具单独跑时返回 ({}, None)。

    明暗优先看传入的调色板本身（app 切深浅色时不一定同步 app.theme.Theme.dark，
    只看全局状态会把深色模式错配成素瓷），实在看不出来再退回 Theme.dark。
    """
    try:
        from app.theme import DARK as DARK_TOKENS, LIGHT as LIGHT_TOKENS, Theme  # noqa: PLC0415
    except Exception:
        return {}, None
    sample = palette.get('CardBg') or palette.get('Bg') or palette.get('panel')
    if sample:
        dark = QColor(sample).lightness() < 128
        return dict(DARK_TOKENS if dark else LIGHT_TOKENS), dark
    return dict(Theme.hex), bool(Theme.dark)


def _zzj_shift(value, *, lighter=None, darker=None) -> str:
    color = QColor(value)
    if lighter is not None:
        color = color.lighter(lighter)
    elif darker is not None:
        color = color.darker(darker)
    return color.name()


def zzj_overlay_palette(palette):
    """把 1.87 的浅/深两套配色换成竞速工具的玄金（深）/ 素瓷（浅）令牌。

    只覆盖悬浮窗用得到的键，其余沿用原调色板；独跑内核时退回同一套暖色常量。
    重复调用是幂等的。
    """
    p = dict(palette)
    tokens, app_dark = _zzj_theme_tokens(p)
    dark = _zzj_dark_mode(p) if app_dark is None else app_dark
    if tokens:
        h = tokens.get
        p.update(
            panel=h('CardBg'), raised=h('Card2'), hover=h('Hover'), tint=h('Sel'),
            line=h('Line'), grid=h('GridLine'), divider=h('Line'),
            text=h('Txt'), muted=h('Sub'), subtle=h('Sub'), faint=h('Dim'),
            accent=h('Gold'), accent_text=h('Gold'), accent_label=h('Gold'),
            primary=h('Gold'), primary_hover=h('GoldHi'), primary_text=h('GoldDark'),
            track=h('Card2'), white=h('Txt'),
            boss_meter_hp=h('Red'), boss_meter_virtual=('#C99A9E' if dark else '#B48C86'),
            qi=('#7FA7E8' if dark else h('Blue')),
            good=h('Green'), warn=h('Diff'), danger=h('Red'),
            good_bg=('#15281F' if dark else '#E3F3EA'),
            warn_bg=('#2E2617' if dark else '#FBF0DA'),
            danger_bg=('#31191A' if dark else '#FBEAE7'),
            gold=h('Gold'), gold_hi=h('GoldHi'), gold_deep=h('GoldDark'),
            green=h('Green'), red=h('Red'), blue=h('Blue'), diff=h('Diff'),
            btn_top=h('BtnTop'), btn_bot=h('BtnBot'), btn_text=h('BtnText'),
        )
    elif dark:
        p.update(panel='#151412', raised='#1E1C18', hover='#24211C', tint='#2A2618',
                 line='#2B2822', grid='#23211B', divider='#2B2822',
                 text='#F3EEE4', muted='#C2BBAD', subtle='#C2BBAD', faint='#9F9789',
                 accent='#DFBE7D', accent_text='#DFBE7D', accent_label='#DFBE7D',
                 primary='#DFBE7D', primary_hover='#F3D8A3', primary_text='#1A1409',
                 track='#1E1C18', white='#F3EEE4',
                 boss_meter_hp='#E0645A', boss_meter_virtual='#C99A9E', qi='#7FA7E8',
                 good='#5CD08A', good_bg='#15281F', warn='#D2B57C', warn_bg='#2E2617',
                 danger='#E0645A', danger_bg='#31191A',
                 gold='#DFBE7D', gold_hi='#F3D8A3', gold_deep='#1A1409',
                 green='#5CD08A', red='#E0645A', blue='#6C8FE8', diff='#D2B57C',
                 btn_top='#F0D59E', btn_bot='#C39957', btn_text='#1A1409')
    else:
        p.update(panel='#FDFCF9', raised='#F4F1E9', hover='#F1ECE1', tint='#EFE7D6',
                 line='#E2DCD0', grid='#EAE4D8', divider='#E2DCD0',
                 text='#1B1B1D', muted='#4B4840', subtle='#4B4840', faint='#625E55',
                 accent='#835D1F', accent_text='#835D1F', accent_label='#835D1F',
                 primary='#835D1F', primary_hover='#5E4114', primary_text='#FFFDF6',
                 track='#F4F1E9', white='#1B1B1D',
                 boss_meter_hp='#B93D30', boss_meter_virtual='#B48C86', qi='#2C60C2',
                 good='#137040', good_bg='#E3F3EA', warn='#6B4E1A', warn_bg='#FBF0DA',
                 danger='#B93D30', danger_bg='#FBEAE7',
                 gold='#835D1F', gold_hi='#5E4114', gold_deep='#FFFDF6',
                 green='#137040', red='#B93D30', blue='#2C60C2', diff='#6B4E1A',
                 btn_top='#2E2D2E', btn_bot='#161617', btn_text='#F8F3E9')
    p['btn_hover_top'] = _zzj_shift(p['btn_top'], lighter=106 if dark else 118)
    p['btn_hover_bot'] = _zzj_shift(p['btn_bot'], lighter=104 if dark else 118)
    p['btn_pressed'] = (_zzj_shift(p['btn_bot'], darker=108) if dark
                        else _zzj_shift(p['btn_top'], lighter=118))
    p['zzj_dark'] = dark
    return p


class OverlaySnapshotResult(QObject):
    ready = Signal(object, object)


class OverlaySnapshotRead(QRunnable):
    def __init__(self, read, request, result):
        super().__init__()
        self.read, self.request, self.result = read, request, result

    def run(self):
        value = None
        try:
            value = self.read(*self.request)
        except (OSError, ValueError, RecursionError):
            pass
        finally:
            self.result.ready.emit(self.request, value)


class PartyDamageTable(DataTable):
    """Paint each continuous damage bar once while keeping the native table model."""
    SUB_COLUMNS = frozenset((1, 3, 4))  # 流派 / RDPS / 总伤害 走次级色
    LEADER_COLUMNS = frozenset((0, 2))  # 第一名：队员名 + DPS 用金色

    def __init__(self):
        super().__init__(0, 5)
        self.scale = 1.
        self._wheel_accum = 0
        self.set_theme(zzj_overlay_palette(LIGHT))

    def wheelEvent(self, event):
        """滚轮一次翻一名；滚动条到底或人数不足五名时不吞事件。"""
        bar = self.verticalScrollBar()
        if bar.maximum() <= 0:
            event.ignore()
            return
        pixel = event.pixelDelta().y()
        if pixel:
            steps = -1 if pixel > 0 else 1
        else:
            self._wheel_accum += event.angleDelta().y()
            notches = int(self._wheel_accum / 120)
            self._wheel_accum -= notches * 120
            steps = -notches
        if steps:
            bar.setValue(bar.value() + steps)
        event.accept()

    def set_theme(self, palette):
        self.backgrounds = QColor(palette['panel']), QColor(palette['hover'])
        self.text_color = QColor(palette['text'])
        self.sub_color = QColor(palette['subtle'])
        self.leader_color = QColor(palette['gold_hi'] if palette.get('zzj_dark') and palette.get('gold_hi')
                                   else palette.get('gold', palette['accent']))
        self.leader_row = QColor(palette.get('gold', palette['accent']))
        self.leader_row.setAlphaF(.09)
        self.leader_bar = QColor(palette.get('gold', palette['accent']))
        self.leader_bar.setAlphaF(.16)
        self.bar = QColor(palette['text'])
        self.bar.setAlphaF(.055)
        self.viewport().update()

    def paintEvent(self, event):
        dirty = event.rect()
        viewport = self.viewport()
        padding = max(3, round(6 * self.scale))
        inset = max(2, round(3 * self.scale))
        radius = 3 * self.scale
        metrics = self.fontMetrics()
        columns = [(column, self.columnViewportPosition(column) + padding,
                    self.columnWidth(column) - 2 * padding)
                   for column in range(self.columnCount())]
        first = self.rowAt(dirty.top())
        with QPainter(viewport) as painter:
            painter.fillRect(dirty, self.backgrounds[0])
            if first < 0:
                return
            painter.setFont(self.font())
            painter.setRenderHint(QPainter.Antialiasing)
            for row in range(first, self.rowCount()):
                top, height = self.rowViewportPosition(row), self.rowHeight(row)
                if top > dirty.bottom():
                    break
                if self.isRowHidden(row):
                    continue
                leader = row == 0
                hovered = row == self.hover_row
                if leader:
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(self.leader_row)
                    painter.drawRoundedRect(QRectF(0.5, top + 1, viewport.width() - 1, height - 2),
                                            radius + 2, radius + 2)
                elif hovered:
                    painter.fillRect(0, top, viewport.width(), height, self.backgrounds[1])
                item = self.item(row, 0)
                ratio = (item.data(Qt.UserRole) or 0) if item else 0
                if ratio > 0:
                    # 条只铺在「队员」那一列：整行铺色太抢，读数字的时候晃眼
                    left, text_width = columns[0][1], columns[0][2]
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(self.leader_bar if leader else self.bar)
                    bar = QRectF(left - padding * .5, top + inset * 1.4,
                                 max(1., (text_width + padding) * min(1, ratio)),
                                 max(1., height - 2.8 * inset))
                    painter.drawRoundedRect(bar, radius, radius)
                for column, left, text_width in columns:
                    item = self.item(row, column)
                    if item is None:
                        continue
                    if leader and column in self.LEADER_COLUMNS:
                        painter.setPen(self.leader_color)
                    elif column in self.SUB_COLUMNS:
                        painter.setPen(self.sub_color)
                    else:
                        painter.setPen(self.text_color)
                    rect = QRect(left, top, text_width, height)
                    text = metrics.elidedText(item.text(), Qt.ElideRight, rect.width())
                    painter.drawText(rect, int(item.textAlignment()), text)


class _StatusDot(QWidget):
    """页脚状态圆点：颜色跟采集状态走（运行中绿、已保存绿、告警琥珀、异常红）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.color = QColor()
        self.setFixedSize(8, 8)

    def set_color(self, color):
        color = QColor(color)
        if color != self.color:
            self.color = color
            self.update()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(self.color)
            painter.drawEllipse(QRectF(self.rect()))


class CaptureFloatingWindow(QWidget):
    visibility_changed = Signal(bool)
    user_hidden = Signal()
    open_main_requested = Signal()
    opacity_changed = Signal(int)
    scale_changed = Signal(int, bool)  # Display ratio and whether to restore standard dimensions.
    click_through_changed = Signal(bool)
    COLUMN_TEXT = {1: '99,999,999', 2: '99,999,999', 3: '999,999,999,999', 4: '待判定'}
    SCALE_PRESETS = tuple(range(MIN_SCALE, MAX_SCALE + 1, 10))
    VISIBLE_PARTY_ROWS = 5

    def __init__(self, controls, parent=None):
        # A native owned tool window activates its owner on Windows clicks.
        super().__init__(None, Qt.Tool | Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        if parent is not None:
            parent.destroyed.connect(self._detach_from_parent)
        self.controls = controls
        self.preferences_path = (parent.repo.workspace / 'logs_research/ui_preferences.json'
                                 if parent is not None and getattr(getattr(parent,'repo',None),'workspace',None) else None)
        self.preference_timer=QTimer(self);self.preference_timer.setSingleShot(True)
        self.preference_timer.setInterval(200);self.preference_timer.timeout.connect(self.save_opacity)
        self.packet_meter = getattr(controls, 'backend', 'hook') == 'packet'
        self.live_dps = LivePartyDps()
        self._meter_request = None
        self._meter_read_pending = False
        self._meter_closed = False
        self.overlay_journal = self.buff_diagnostic = None
        if self.packet_meter:
            from yylogs.overlay_diagnostics import OverlayJournal
            self.overlay_journal = OverlayJournal(background=True)
            self._meter_result = OverlaySnapshotResult()
            self._meter_result.ready.connect(self._meter_snapshot_ready, Qt.QueuedConnection)
        self.meter_signature = None
        self.meter_value = None
        self._elapsed_base = None
        self._elapsed_anchor = None
        self._elapsed_live = False
        self.drag_offset = None
        self._moved_by_drag = False
        self._screen_watchers = set()
        self._bounds_timer = QTimer(self)
        self._bounds_timer.setSingleShot(True)
        self._bounds_timer.setInterval(16)
        self._bounds_timer.timeout.connect(self._keep_on_screen)
        self.click_through=False
        self.external_input_recovery=False
        self.scale_percent=100
        self.content_percent = 100
        self._manual_content_percent = None
        self._scale_metrics = None
        self.saved_position=None
        self.manual_size = None
        self._preferred_position = None
        self._layout_position = None
        self.theme_palette=LIGHT
        from yylogs.global_hotkey import GlobalHotkey
        self.hotkey=GlobalHotkey(self)
        self.hotkey.activated.connect(self.toggle_click_through)
        self.setWindowTitle("战鉴 · 实时战况")
        self.setWindowIcon(app_icon())
        self.setObjectName("captureFloating")
        self.setAttribute(Qt.WA_TranslucentBackground)

        root = QVBoxLayout(self)
        self.root_layout = root
        header = QHBoxLayout()
        self.header_layout = header
        self.brand_mark = AppMark(20)
        header.addWidget(self.brand_mark)
        title = QLabel("战鉴")
        title.setObjectName("meterTitle")
        self.title_label = title
        header.addWidget(title)
        subtitle = QLabel("· 实时战况" if self.packet_meter else "· 采集")
        subtitle.setObjectName("meterSubtitle")
        self.subtitle_label = subtitle
        header.addWidget(subtitle)
        self.meter_status = QLabel()
        self.meter_status.setObjectName("captureHint")
        self.meter_status.setTextFormat(Qt.PlainText)
        self.meter_status.setWordWrap(True)
        self.meter_status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        header.addSpacing(8)
        header.addWidget(self.meter_status, 1)
        if not self.packet_meter:
            self.meter_status.hide()
            header.addStretch()
        self._drag_widgets = (self.brand_mark, self.title_label, self.subtitle_label, self.meter_status)
        for widget in self._drag_widgets:
            widget.installEventFilter(self)
        self.scale_picker = QComboBox()
        self.scale_picker.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.scale_picker.setAccessibleName('悬浮窗缩放比例')
        self.scale_picker.setToolTip('按所选比例恢复两窗的标准尺寸；拖动右下角可自由调整宽高')
        for value in self.SCALE_PRESETS:self.scale_picker.addItem(f'{value}%', value)
        self.scale_picker.setCurrentIndex(self.scale_picker.findData(100))
        header.addWidget(self.scale_picker)
        self.open_main = decorate(QPushButton(), "panel-top", icon_only=True, label="打开主界面")
        self.open_main.clicked.connect(self.open_main_requested.emit)
        header.addWidget(self.open_main)
        self.passthrough=decorate(QPushButton(),'mouse-pointer-2',icon_only=True,label='鼠标穿透（Alt+F8）')
        self.passthrough.setCheckable(True);self.passthrough.clicked.connect(self.set_click_through)
        self.passthrough.setEnabled(self.hotkey.registered)
        if not self.hotkey.registered:self.passthrough.setToolTip(self.hotkey.error)
        header.addWidget(self.passthrough)
        # 锁定后整窗不接鼠标，按钮自己也点不到：这里盯一下光标是否压在这个按钮上，
        # 压上去就临时收回穿透，让人能再点一次解锁（也仍可 Alt+F8）
        self._lock_hover = False
        self._lock_watch = QTimer(self)
        self._lock_watch.setInterval(70)
        self._lock_watch.timeout.connect(self._watch_lock_hover)
        close = decorate(QPushButton(), "x", icon_only=True, label="隐藏悬浮控件")
        close.setToolTip("隐藏悬浮控件，不会停止采集")
        close.clicked.connect(self.hide_by_user)
        header.addWidget(close)
        root.addLayout(header)

        # Boss 血量 / 真气已拆成独立悬浮窗（yylogs.boss_resource_floating），
        # 这里只保留队伍实时战况，不再嵌血条行。
        self.team_summary = QFrame()
        self.team_summary.setObjectName("meterStats")
        summary = QHBoxLayout(self.team_summary)
        self.summary_layout = summary
        self.team_dps = QLabel("—")
        self.team_damage = QLabel("—")
        self.elapsed = QLabel("00:00.00")
        self._stat_blocks = []
        self._stat_dividers = []
        for index, (caption, value, emphasis) in enumerate((
                ("本场用时", self.elapsed, False), ("全队 DPS", self.team_dps, True),
                ("总伤害", self.team_damage, False))):
            if index:
                separator = QFrame()
                separator.setObjectName("statDivider")
                separator.setAttribute(Qt.WA_StyledBackground)
                summary.addWidget(separator, 0, Qt.AlignVCenter)
                self._stat_dividers.append(separator)
            block = QVBoxLayout()
            block.setSpacing(1)
            label = QLabel(caption)
            label.setObjectName("meterLabel")
            value.setObjectName("meterValue")
            if emphasis:
                value.setProperty("emphasis", True)
            value.setAccessibleName(caption)
            block.addWidget(label)
            block.addWidget(value)
            summary.addLayout(block, 1)
            self._stat_blocks.append(block)
        self.elapsed.setAccessibleName("本场战斗用时")
        root.addWidget(self.team_summary)

        self.meter = QStackedWidget()
        self.empty = QLabel("等待队员伤害数据")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setObjectName("captureHint")
        self.empty.setTextFormat(Qt.PlainText)
        self.empty.setWordWrap(True)
        self.meter.addWidget(self.empty)
        self.party = PartyDamageTable()
        self.party.setAccessibleName("队员实时 DPS 排行，默认显示前 5 名，可用鼠标滚轮查看其他队员；数据条表示相对最高 DPS 的比例")
        self.party.setHorizontalHeaderLabels(["队员", "DPS", "RDPS", "总伤害", "流派"])
        self.party.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for column in self.COLUMN_TEXT:
            self.party.horizontalHeader().setSectionResizeMode(column, QHeaderView.Fixed)
        self.party.align_columns(numbers=(1, 3), centered=(2, 4))
        self.party.horizontalHeader().moveSection(4, 1)
        self.party.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.party.setSelectionMode(QAbstractItemView.NoSelection)
        self.party.setFocusPolicy(Qt.NoFocus)
        self.party.setShowGrid(False)
        self.party.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.party.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.party.setVerticalScrollMode(QAbstractItemView.ScrollPerItem)
        self.meter.addWidget(self.party)
        root.addWidget(self.meter)
        if not self.packet_meter:
            self.team_summary.hide()
            self.meter.hide()

        self.footer_rule = QWidget()
        self.footer_rule.setObjectName("meterRule")
        self.footer_rule.setAttribute(Qt.WA_StyledBackground)
        self.footer_rule.setFixedHeight(1)
        root.addWidget(self.footer_rule)
        self.status = QLabel()
        self.status.setObjectName("captureStatus")
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

        actions = QHBoxLayout()
        self.actions_layout = actions
        self.mode = QComboBox(self)
        self.mode.addItem("副本 PVE", "pve")
        self.mode.addItem("木桩训练", "training")
        self.mode.setAccessibleName("悬浮控件采集模式")
        self.status_dot = _StatusDot()
        self.status_dot.hide()
        if self.packet_meter:
            self.mode.removeItem(self.mode.findData('training'))
            self.mode.hide()
            actions.addWidget(self.status_dot, 0, Qt.AlignVCenter)
            actions.addWidget(self.status, 1)
        else:
            root.addWidget(self.status)
            actions.addWidget(self.mode, 1)
        self.toggle = QPushButton("开始采集")
        self.toggle.setObjectName("captureToggle")
        self.toggle.setAccessibleName("开始或停止并保存采集")
        self.toggle.clicked.connect(self.toggle_capture)
        actions.addWidget(self.toggle)
        self.actions_layout = actions
        root.addLayout(actions)
        self.round_choices = None
        if getattr(controls, 'round_choices', None) is not None:
            from yylogs.round_choice_controls import RoundChoiceControls
            self.round_choices = RoundChoiceControls(controls, self)
            root.addWidget(self.round_choices)

        opacity_row=QHBoxLayout()
        self.opacity_layout = opacity_row
        self.opacity_label = QLabel('不透明度')
        opacity_label = self.opacity_label
        opacity_label.setObjectName('meterLabel')
        opacity_row.addWidget(opacity_label)
        self.opacity_slider=QSlider(Qt.Horizontal)
        self.opacity_slider.setRange(30,100);self.opacity_slider.setValue(100)
        self.opacity_slider.setAccessibleName('悬浮窗不透明度')
        self.opacity_slider.setToolTip('调整悬浮窗不透明度')
        self.opacity_value=QLabel('100%')
        self.opacity_value.setObjectName('meterLabel')
        self.opacity_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        opacity_row.addWidget(self.opacity_slider,1);opacity_row.addWidget(self.opacity_value)
        self.resize_grip = OverlayResizeGrip(self)
        opacity_row.addWidget(self.resize_grip, 0, Qt.AlignBottom)
        self.resize_grip.size_requested.connect(self._apply_drag_size)
        self.resize_grip.resize_finished.connect(self._save_resize)
        self.resize_grip.reset_requested.connect(self._reset_drag_size)
        root.addLayout(opacity_row)
        self.opacity_slider.valueChanged.connect(self.set_opacity)
        self.scale_picker.activated.connect(lambda index: self.apply_fixed_scale(self.scale_picker.itemData(index)))
        self._zzj_restyle()
        self.apply_theme(self.theme_palette)
        self.set_scale(100, persist=False)
        if self.preferences_path:
            from yylogs.manual_recording import read_json
            saved=read_json(self.preferences_path) or {}
            opacity=saved.get('floating_opacity',100) if isinstance(saved,dict) else 100
            if type(opacity) is int:self.set_opacity(opacity,persist=False)
            scale=saved.get('floating_scale',100) if isinstance(saved,dict) else 100
            self.manual_size = saved_window_size(saved.get(SIZE_PREFERENCE)) if isinstance(saved, dict) else None
            if self.manual_size is not None:
                self._manual_content_percent = saved_content_scale(saved.get(CONTENT_SCALE_PREFERENCE), None)
                if self._manual_content_percent is not None:
                    self._manual_content_percent = max(MIN_READABLE_CONTENT_SCALE, self._manual_content_percent)
            if type(scale) is int:self.set_scale(scale,persist=False)
            if self.manual_size is not None:
                self._apply_geometry()
            position=saved.get('capture_floating_position') if isinstance(saved,dict) else None
            if (isinstance(position,(list,tuple)) and len(position)==2
                    and all(type(value) is int and abs(value)<=100000 for value in position)):
                self.saved_position=QPoint(*position)

        self.elapsed_timer = QTimer(self)
        self.elapsed_timer.setInterval(33)
        self.elapsed_timer.setTimerType(Qt.PreciseTimer)
        self.elapsed_timer.timeout.connect(self._render_elapsed)
        self.timer = QTimer(self)
        self.timer.setInterval(50 if self.packet_meter else 250)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self.refresh()
        QGuiApplication.instance().screenAdded.connect(self._watch_screen)
        for screen in QGuiApplication.screens():
            self._watch_screen(screen)

    def _watch_screen(self, screen):
        if screen is None or id(screen) in self._screen_watchers:
            return
        self._screen_watchers.add(id(screen))
        try:
            # 用绑定方法而不是 lambda：窗口销毁后 Qt 能正常断开；回调里再加 isValid 兜底。
            screen.availableGeometryChanged.connect(self._on_screen_geometry_changed)
        except (RuntimeError, TypeError):
            pass

    def _on_screen_geometry_changed(self, *_args):
        if not isValid(self):
            return
        try:
            self._queue_bounds_check()
        except RuntimeError:
            pass

    def _release_screen_watchers(self):
        app = QGuiApplication.instance()
        if app is not None:
            try:
                app.screenAdded.disconnect(self._watch_screen)
            except (RuntimeError, TypeError):
                pass
        for screen in QGuiApplication.screens():
            try:
                screen.availableGeometryChanged.disconnect(self._on_screen_geometry_changed)
            except (RuntimeError, TypeError):
                pass
        self._screen_watchers.clear()

    def _queue_bounds_check(self):
        if not isValid(self):
            return
        try:
            if self.isVisible() and not self._bounds_timer.isActive():
                self._bounds_timer.start()
        except RuntimeError:
            pass

    def _keep_on_screen(self):
        """Recover a floating panel after display changes or content growth."""
        if not self.isVisible() or self.drag_offset is not None:
            return
        self._apply_geometry()

    def preferred_position(self):
        if self._layout_position is not None and self.pos() != self._layout_position:
            return self.pos()  # An explicit move outside automatic layout.
        return self._preferred_position if self._preferred_position is not None else self.pos()

    def _apply_geometry(self, *, anchor=None, screen=None, dock_bounds=None):
        anchor = self.preferred_position() if anchor is None else anchor
        screen = (screen or QGuiApplication.screenAt(anchor) or self.screen()
                  or QGuiApplication.primaryScreen())
        if screen is None:
            return
        self._dock_adjusted = dock_bounds is not None
        self._preferred_position = QPoint(anchor)
        bounds = screen.availableGeometry() if dock_bounds is None else dock_bounds
        width = self.manual_size.width() if self.manual_size is not None else self._natural_width
        width = max(self._minimum_content_width, min(width, bounds.width()))
        if self.minimumWidth() != width:
            self.setFixedWidth(width)

        if self.manual_size is not None:
            self.root_layout.activate()
        hint = self.root_layout.totalHeightForWidth(width)
        if hint < 0:
            hint = self.root_layout.sizeHint().height()
        if self.packet_meter:
            chrome = hint - self.meter.minimumHeight()
            count = self.party.rowCount()
            header = self.party.horizontalHeader().height()
            rows_header = self.party.verticalHeader()
            normal_row = self._party_row_height
            row = normal_row
            budget = bounds.height() - chrome
            full = self._leaderboard_height()
            preferred = self.manual_size.height() - chrome if self.manual_size is not None else full
            visible_limit = min(count, self.VISIBLE_PARTY_ROWS)
            if count:
                if header + visible_limit * normal_row > budget:
                    # Keep the default five visible rows on short displays;
                    # the rest stay reachable by wheel/scrollbar.
                    min_row = min(normal_row, self.party.fontMetrics().height() + 2)
                    row = max(min_row, (budget - header) // max(1, visible_limit))
                full = header + visible_limit * row
                # A hand-sized window is a preference, not a cap on the
                # party; otherwise default shows five rows and scrolls.
                body = max(full, preferred)
                if body > budget:
                    rows = max(1, (budget - header) // row)
                    body = min(body, header + rows * row)
            elif self.manual_size is not None:
                body = max(self.empty.fontMetrics().height() + 4, min(preferred, budget))
            else:
                body = full
            if rows_header.defaultSectionSize() != row:
                rows_header.setDefaultSectionSize(row)
            self._set_leaderboard_height(body)
            height = chrome + body
        else:
            height = (max(hint, min(self.manual_size.height(), bounds.height()))
                      if self.manual_size is not None else hint)
        self.root_layout.activate()
        self.resize(width, height)
        target = self.clamp_position(anchor, bounds, self.size())
        self._layout_position = QPoint(target)
        if target != self.pos():
            self.move(target)

    def _zzj_restyle(self) -> None:
        """把 1.87 的采集小窗收成战鉴自己的观测面板。

        品牌图标、缩放下拉、不透明度、自动保存/保存本场/清除本场这些归属主程序的控件，
        战鉴页头已经有同一份；压在悬浮窗上既重复又占高，这里全部撤掉，
        悬窗只留：血量/真气、本场用时·DPS·总伤害、队员排行、一个采集按钮、三个图标。
        """
        self.brand_mark.hide()
        self.scale_picker.hide()
        self.opacity_label.hide()
        self.opacity_slider.hide()
        self.opacity_value.hide()
        self.opacity_layout.setSpacing(0)
        # 缩放抓手从这一行里摘出来，单独钉在右下角
        self.opacity_layout.removeWidget(self.resize_grip)
        self.resize_grip.setParent(self)
        self._pin_grip()
        if self.round_choices is not None:
            self.round_choices.hide()
        if self.packet_meter:
            self.status_dot.show()
        else:
            self.mode.hide()

    def _zzj_qss(self, px) -> str:
        """战鉴（玄金 / 素瓷）补齐样式：衬线标题、卡边数据块、渐变主按钮，接在 1.87 样式后盖掉。"""
        p = self.theme_palette
        return f"""
            QLabel#meterTitle {{ color:{p['text']}; font-family:"Noto Serif SC"; font-weight:700; }}
            QLabel#meterSubtitle {{ color:{p['subtle']}; font-weight:500; }}
            QLabel#captureHint {{ color:{p['faint']}; }}
            QLabel#meterLabel {{ color:{p['muted']}; font-weight:500; }}
            QLabel#meterValue {{ color:{p['text']}; font-family:"Bahnschrift"; font-weight:700; }}
            QLabel#meterValue[emphasis='true'] {{ color:{p['accent']}; }}
            QLabel#meterResourceText {{ color:{p['muted']}; }}
            QLabel#meterResourceValue {{ color:{p['muted']}; font-family:"Bahnschrift"; font-weight:600; }}
            QLabel#captureStatus {{ color:{p['muted']}; background:transparent; border:none; padding:0; }}
            QLabel#captureStatus[tone='success'] {{ color:{p['good']}; }}
            QLabel#captureStatus[tone='warn'] {{ color:{p['warn']}; }}
            QLabel#captureStatus[tone='danger'] {{ color:{p['danger']}; }}
            QFrame#meterStats {{ background:{p['raised']}; border:1px solid {p['line']};
                                border-radius:{px(9)}px; }}
            QFrame#statDivider {{ background:{p['divider']}; border:none; border-radius:0; }}
            QFrame#meterRule {{ background:{p['line']}; }}
            QHeaderView {{ background:{p['panel']}; border:none; }}
            QHeaderView::section {{ background:{p['panel']}; color:{p['faint']}; font-weight:500;
                                   border:none; border-bottom:1px solid {p['line']};
                                   padding:{px(4)}px {px(6)}px; }}
            QTableView {{ background:{p['panel']}; border:none; }}
            QPushButton#iconButton {{ background:transparent; border:none; }}
            QPushButton#iconButton:hover {{ background:{p['hover']}; }}
            QPushButton#iconButton:pressed, QPushButton#iconButton:checked {{ background:{p['tint']}; }}
            QPushButton#captureToggle {{ color:{p['btn_text']}; border:none; border-radius:{px(8)}px;
                padding:{px(6)}px {px(14)}px; font-weight:700;
                background:qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {p['btn_top']}, stop:1 {p['btn_bot']}); }}
            QPushButton#captureToggle:hover {{
                background:qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {p['btn_hover_top']}, stop:1 {p['btn_hover_bot']}); }}
            QPushButton#captureToggle:pressed {{ background:{p['btn_pressed']}; }}
            QPushButton#captureToggle:disabled {{ background:{p['raised']}; color:{p['faint']};
                                                 border:1px solid {p['line']}; }}
        """

    def apply_theme(self, palette):
        palette = zzj_overlay_palette(palette)
        recolored = palette != self.theme_palette
        self.theme_palette = palette
        self._apply_scale_style(lambda value: max(1, round(value * (self.scale_percent / 100))))
        self.setPalette(native_palette(self.palette(), palette))
        self.party.set_theme(palette)
        self.resize_grip.set_theme(palette)
        self._update_status_dot(self.status.property('tone') or 'neutral')
        refresh_icons(self, palette)
        if recolored and self.isVisible():
            self._soft_recolor()

    def _update_status_dot(self, tone):
        dot = getattr(self, 'status_dot', None)
        if dot is None:
            return
        p = self.theme_palette
        color = {'info': p['good'], 'success': p['good'], 'warn': p['warn'],
                 'danger': p['danger']}.get(tone, p['faint'])
        dot.set_color(color)

    def _soft_recolor(self) -> None:
        """换配色时让整块板淡一下再亮回来，避免颜色「啪」地跳过去。"""
        anim = QPropertyAnimation(self, b"windowOpacity", self)
        anim.setDuration(220)
        anim.setStartValue(1.0)
        anim.setKeyValueAt(0.5, 0.82)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self._recolor_anim = anim
        anim.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)

    def _apply_scale_style(self, px):
        font = QApplication.font()

        def font_size_at(scale):
            if font.pointSizeF() > 0:
                return f'font-size:{font.pointSizeF() * scale:.2f}pt;'
            if font.pixelSize() > 0:
                return f'font-size:{max(1, round(font.pixelSize() * scale))}px;'
            return ''

        scale = self.content_percent / 100
        base_size = font_size_at(scale) if self.content_percent != 100 else ''
        style = floating_styles(self.theme_palette, px, base_size)
        style += f'\nQLabel#meterValue {{ {font_size_at(scale * 1.25)} }}'
        subtitle = font_size_at(scale * .86)
        if subtitle:
            style += f'\nQLabel#meterSubtitle {{ {subtitle} }}'
            style += f'\nQLabel#meterResourceValue {{ {font_size_at(scale * 1.1)} }}'
        style += self._zzj_qss(px)
        if self.content_percent != 100:
            # Qt 对 QHeaderView::section 的字号继承跟普通 QWidget 不一致（打包版会退回
            # 9.5pt 默认字号，跟 5pt 的正文差出一倍），这里显式钉住表头字号。
            header_size = font_size_at(scale)
            if header_size:
                style += f'\nQHeaderView, QHeaderView::section {{ {header_size} }}'
        if style != self.styleSheet():
            self.setStyleSheet(style)

    def paintEvent(self, event):
        radius = round(12 * self.scale_percent / 100)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setBrush(QColor(self.theme_palette['panel']))
            painter.setPen(QPen(QColor(self.theme_palette['line'])))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), radius, radius)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._pin_grip()

    def _pin_grip(self) -> None:
        """缩放抓手钉在右下角：这一行别的控件都撤了，留在布局里会被挤到中间。"""
        grip = getattr(self, "resize_grip", None)
        if grip is None or grip.parent() is not self:
            return
        pad = max(3, round(4 * self.scale_percent / 100))
        grip.move(self.width() - grip.width() - pad, self.height() - grip.height() - pad)
        grip.raise_()
        # 底部那一行给抓手让出右角，按钮别压在手柄上
        actions = getattr(self, "actions_layout", None)
        if actions is not None:
            actions.setContentsMargins(0, 0, grip.width() + pad, 0)

    def save_state(self):
        """退出时落盘当前位置、尺寸、缩放与透明度，避免防抖定时器还没跑完。"""
        self.resize_grip.finish()
        if self.preference_timer.isActive():
            self.preference_timer.stop()
        if self.isVisible():
            self.saved_position = self._preferred_position = self._layout_position = QPoint(self.pos())
        self.save_opacity()

    def shutdown(self):
        self.hotkey.close()
        self._lock_watch.stop()
        self.save_state()
        self.timer.stop()
        self.elapsed_timer.stop()
        self._meter_closed = True
        self._release_screen_watchers()
        if self.overlay_journal is not None:
            self.overlay_journal.close()
        self.hide()

    def _detach_from_parent(self, *_args):
        """主窗销毁时先停掉定时刷新，避免定时器访问已经删掉的 controls。"""
        self._meter_closed = True
        self._release_screen_watchers()
        for name in ("timer", "elapsed_timer", "_lock_watch", "_bounds_timer", "preference_timer"):
            timer = getattr(self, name, None)
            if timer is not None:
                try:
                    timer.stop()
                except RuntimeError:
                    pass
        try:
            self.hide()
        except RuntimeError:
            pass
        try:
            self.deleteLater()
        except RuntimeError:
            pass

    def toggle_click_through(self):
        self.set_click_through(not self.click_through)

    def _lock_rect(self) -> QRect:
        """穿透按钮在屏幕上的范围，稍微放大一点，手抖也能压上去。"""
        button = self.passthrough
        origin = button.mapToGlobal(QPoint(0, 0))
        return QRect(origin, button.size()).adjusted(-8, -8, 8, 8)

    def _watch_lock_hover(self) -> None:
        """穿透状态下光标压在解锁按钮上时临时恢复可点击，否则按钮跟着一起被透过去。"""
        if not self.click_through:
            self._lock_watch.stop()
            return
        inside = self.isVisible() and self._lock_rect().contains(QCursor.pos())
        if inside == self._lock_hover:
            return
        self._lock_hover = inside
        set_overlay_input_transparent(self, not inside)

    def set_click_through(self,enabled):
        enabled=bool(enabled)
        if enabled and not (self.hotkey.registered or self.external_input_recovery):return
        if self.click_through==enabled:return
        self.click_through=enabled;self.drag_offset=None
        self.resize_grip.finish()
        self.resize_grip.setEnabled(not enabled)
        set_overlay_input_transparent(self, enabled)
        self._lock_hover = False
        if enabled:
            self._lock_watch.start()
        else:
            self._lock_watch.stop()
        self.passthrough.setChecked(enabled)
        # 已经锁上了就一定要能解锁：热键没注册成功时这颗按钮也不许灰掉
        self.passthrough.setEnabled(True if enabled else self.hotkey.registered)
        self.passthrough.setToolTip(
            '鼠标穿透已开启：光标移到这个按钮上再点一次即可取消（也可按 Alt+F8）'
            if enabled else '鼠标穿透（Alt+F8）')
        self.click_through_changed.emit(enabled)

    def set_opacity(self,value,*,persist=True):
        value=max(30,min(100,int(value)))
        self.opacity_slider.blockSignals(True);self.opacity_slider.setValue(value)
        self.opacity_slider.blockSignals(False)
        self.opacity_value.setText(f'{value}%')
        self.setWindowOpacity(value/100)
        self.opacity_changed.emit(value)
        if persist and self.preferences_path:self.preference_timer.start()

    def apply_fixed_scale(self, value):
        self.set_scale(value, fixed=True)

    def preview_fixed_scale(self, value):
        self.preference_timer.stop()
        self.set_scale(value, persist=False, fixed=True)

    def commit_fixed_scale(self):
        self._save_fixed_scale()

    def set_scale(self, value, *, persist=True, fixed=False):
        if type(value) is not int:return
        value=max(MIN_SCALE,min(MAX_SCALE,value))
        changed = value != self.scale_percent
        restore_size = fixed and self.manual_size is not None
        if fixed:
            self.manual_size = None
            self._manual_content_percent = None
        self.scale_percent=value
        if changed or self._scale_metrics is None:
            with QSignalBlocker(self.scale_picker):
                if self.scale_picker.count() > len(self.SCALE_PRESETS):
                    self.scale_picker.removeItem(len(self.SCALE_PRESETS))
                index=self.scale_picker.findData(value)
                if index<0:
                    self.scale_picker.addItem(f'{value}%',value)
                    index=self.scale_picker.count()-1
                self.scale_picker.setCurrentIndex(index)
        if self._apply_scale_metrics() or restore_size:
            self._apply_geometry()
        if changed or fixed:
            self.scale_changed.emit(value, fixed)
        if fixed and persist:
            self._save_fixed_scale()
        elif persist and self.preferences_path:
            self.preference_timer.start()

    @staticmethod
    def _content_font(scale):
        font = QFont(QApplication.font())
        if font.pointSizeF() > 0:
            font.setPointSizeF(max(1.0, font.pointSizeF() * scale))
        elif font.pixelSize() > 0:
            font.setPixelSize(max(1, round(font.pixelSize() * scale)))
        return font

    def _apply_scale_metrics(self):
        self.content_percent = (max(MIN_READABLE_CONTENT_SCALE, self._manual_content_percent)
                                if self._manual_content_percent is not None else self.scale_percent)
        key = self.scale_percent, self.content_percent
        if self._scale_metrics == key:
            return False
        self._scale_metrics = key
        scale = self.scale_percent / 100
        px = lambda size: max(1, round(size * scale))
        self.root_layout.setContentsMargins(px(14),px(11),px(14),px(11))
        self.root_layout.setSpacing(px(7))
        for layout in (self.header_layout, self.actions_layout, self.opacity_layout):
            layout.setSpacing(px(6))
        self.summary_layout.setContentsMargins(px(12),px(9),px(12),px(9))
        self.summary_layout.setSpacing(0)
        for index, block in enumerate(self._stat_blocks):
            block.setContentsMargins(px(12) if index else 0, 0, 0, 0)
            block.setSpacing(px(2))
        for separator in self._stat_dividers:
            separator.setFixedSize(max(1, px(1)), px(38))
        self.status_dot.setFixedSize(px(8), px(8))
        self.brand_mark.setFixedSize(px(20), px(20))
        self.resize_grip.setFixedSize(max(13, px(15)), max(12, px(14)))
        self._pin_grip()
        icon_size = QSize(px(16), px(16))
        refresh_scale_icons = False
        for button in self.findChildren(QPushButton):
            if button.objectName()=='iconButton':
                button.setFixedSize(px(28),px(28))
            if button.iconSize() != icon_size:
                button.setIconSize(icon_size)
                refresh_scale_icons |= bool(button.property('uiIcon'))
        if refresh_scale_icons:
            refresh_icons(self, self.theme_palette)
        self.party.scale = scale
        self._apply_scale_style(px)
        self.ensurePolished()
        # 表头分段属于 QHeaderView 的子控件，部分 Qt 版本不继承 QWidget 的字号；
        # 显式设置表头字体，保证它和正文按同一个比例缩放。
        self.party.horizontalHeader().setFont(self._content_font(self.content_percent / 100))
        # Reserve room for live values before they replace the idle placeholders.
        for label, sample in ((self.elapsed, '888:88.88'), (self.team_dps, '888,888,888'),
                              (self.team_damage, '88,888,888,888')):
            label.setMinimumWidth(label.fontMetrics().horizontalAdvance(sample) + px(2))
        self.toggle.setMinimumHeight(max(px(28), self.toggle.fontMetrics().height() + px(8)))
        self.toggle.setMinimumWidth(self.toggle.fontMetrics().horizontalAdvance('停止并保存') + 2*px(9))
        if self.round_choices is not None:
            for button in (self.round_choices.auto_save,self.round_choices.save,self.round_choices.discard):
                button.setMinimumHeight(max(px(28),button.fontMetrics().height()+px(8)))
            self.round_choices.layout().setSpacing(px(8))
        self.opacity_value.setFixedWidth(self.opacity_value.fontMetrics().horizontalAdvance('100%') + px(2))
        fm = self.party.fontMetrics()
        header = self.party.horizontalHeader()
        header.setMinimumSectionSize(px(24))
        self.party.verticalHeader().setMinimumSectionSize(1)
        self._party_row_height = max(px(25), fm.height() + px(8))
        self.party.verticalHeader().setDefaultSectionSize(self._party_row_height)
        for column, sample in self.COLUMN_TEXT.items():
            title = self.party.horizontalHeaderItem(column).text()
            width = max(fm.horizontalAdvance(sample), header.fontMetrics().horizontalAdvance(title))
            self.party.setColumnWidth(column, width + 2 * px(7))
        header.setFixedHeight(max(px(24), header.fontMetrics().height() + px(10)))
        name_width = fm.horizontalAdvance('角色名称样例') + px(16)
        numeric_width = sum(self.party.columnWidth(c) for c in self.COLUMN_TEXT)
        table_width = numeric_width + name_width + px(34)
        minimum = self.root_layout.minimumSize().width()
        if self.packet_meter:
            # Allow the name column to elide first; keep every numerical
            # column intact and leave room for the vertical scrollbar.
            name_min = fm.horizontalAdvance('队员…') + px(16)
            scroll = self.party.verticalScrollBar().sizeHint().width()
            minimum = max(minimum, numeric_width + name_min + scroll + px(22))
            natural = max(px(464), table_width)
        else:
            natural = px(302)
        self._minimum_content_width = minimum
        self._natural_width = max(natural, minimum)
        if self.packet_meter and not self.meter.minimumHeight():
            self._set_leaderboard_height(self._leaderboard_height())
        return True

    def _save_fixed_scale(self):
        # Commit both resets together, even if Buff has not been opened yet.
        # A window created immediately afterwards must read the new preference.
        self.preference_timer.stop()
        self.save_opacity(clear_buff_size=True)

    def _apply_drag_size(self, size):
        if not self.isVisible():
            return
        before = self.size()
        previous = self.manual_size, self._manual_content_percent
        size = size.boundedTo(self.screen().availableGeometry().size())
        self.manual_size = size
        self._manual_content_percent = max(MIN_READABLE_CONTENT_SCALE,
                                           self.resize_grip.content_scale_for(size))
        self._apply_scale_metrics()
        self._apply_geometry()
        if self.size() != before:
            # Extra room for the current party is transient. Keep the size
            # requested by the grip as the resting size after rows disappear.
            height = (size.height() if self.packet_meter and self.party.rowCount() and
                      size.height() < self.height() else self.height())
            self.manual_size = QSize(self.width(), max(1, height))
        else:
            self.manual_size, self._manual_content_percent = previous
            if self._apply_scale_metrics():
                self._apply_geometry()

    def _save_resize(self):
        if self.preferences_path:
            self.preference_timer.start()

    def _reset_drag_size(self):
        self.manual_size = None
        self._manual_content_percent = None
        self._apply_scale_metrics()
        self._keep_on_screen()
        self._save_resize()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.ApplicationFontChange and hasattr(self, 'timer'):
            self._scale_metrics = None
            self._apply_scale_metrics()
            self._apply_geometry()
        if event.type() == QEvent.WindowStateChange and hasattr(self, 'elapsed_timer'):
            self._sync_elapsed_timer()

    def empty_leaderboard_height(self):
        return max(self.empty.fontMetrics().height() * 2 + 8, round(49 * self.scale_percent / 100))

    def sizeHint(self):
        hint = super().sizeHint()
        # The packet meter has a fixed width. Let wrapped status text
        # contribute its height at that width, not at the narrower default
        # layout hint (where the live DPS hint can wrap to one glyph per line).
        if self.packet_meter and self.minimumWidth() == self.maximumWidth():
            width = self.width()
            height = self.root_layout.totalHeightForWidth(width)
            if height >= 0:
                return QSize(width, height)
        return hint

    def compact_height(self):
        """The dock's height reference, even while the DPS table is expanded."""
        height = self.sizeHint().height()
        if not self.packet_meter:
            return height
        # Remove the table height and any wrapped live DPS hint from the
        # measurement. Do not resize the real window or switch its stack.
        margins = self.root_layout.contentsMargins()
        width = self.width() - margins.left() - margins.right()
        header = self.header_layout
        header_height = header.totalHeightForWidth(width)
        if header_height < 0:
            header_height = header.sizeHint().height()
        compact_header = max(item.sizeHint().height() for item in
                             (header.itemAt(i) for i in range(header.count()))
                             if item.widget() is not self.meter_status)
        return (height - self.meter.height() + self.empty_leaderboard_height()
                - max(0, header_height - compact_header))

    def _leaderboard_height(self):
        count = self.party.rowCount()
        # 默认最多露出前 5 名；其余队员通过滚轮或竖向滚动条查看。
        visible = min(count, self.VISIBLE_PARTY_ROWS)
        # 表头带 1px 分隔线时视口会比 section 高度少 1px，补回来免得最后一行被挤出 1px 滚动
        return (self.party.horizontalHeader().height() + visible * self._party_row_height + 1
                if count else self.empty_leaderboard_height())

    def fit_leaderboard(self):
        return self._set_leaderboard_height(self._leaderboard_height())

    def _set_leaderboard_height(self, height):
        if self.meter.minimumHeight() == height and self.meter.maximumHeight() == height:
            return False
        self.meter.setFixedHeight(height)
        self.root_layout.invalidate()
        return True

    def save_opacity(self, *, clear_buff_size=False):
        if self.preferences_path:
            from yylogs.manual_recording import read_json,atomic_json
            values=read_json(self.preferences_path) or {}
            if not isinstance(values,dict):values={}
            values['floating_opacity']=self.opacity_slider.value()
            values['floating_scale']=self.scale_percent
            if clear_buff_size:
                values.pop(BUFF_SIZE_PREFERENCE, None)
                values.pop(BUFF_CONTENT_SCALE_PREFERENCE, None)
            if self.manual_size is None:
                values.pop(SIZE_PREFERENCE, None)
                values.pop(CONTENT_SCALE_PREFERENCE, None)
            else:
                values[SIZE_PREFERENCE] = [self.manual_size.width(), self.manual_size.height()]
                values[CONTENT_SCALE_PREFERENCE] = self.content_percent
            if self.saved_position is not None:
                values['capture_floating_position']=[self.saved_position.x(),self.saved_position.y()]
            try:
                self.preferences_path.parent.mkdir(parents=True,exist_ok=True)
                atomic_json(self.preferences_path,values)
            except OSError:self.opacity_slider.setToolTip('当前透明度已生效，但偏好保存失败')

    def show_at_primary_top_left(self):
        screen = (QGuiApplication.screenAt(self.saved_position) if self.saved_position is not None else None)
        screen = screen or self.screen() or QGuiApplication.primaryScreen()
        if screen:
            rect = screen.availableGeometry()
            point=self.saved_position if self.saved_position is not None else rect.topLeft() + QPoint(12, 12)
            self._apply_geometry(anchor=point, screen=screen)
        self.show()
        self.raise_()

    def toggle_capture(self):
        index = self.controls.mode.findData(self.mode.currentData())
        if index >= 0:
            self.controls.mode.setCurrentIndex(index)
        self.controls.on_toggle()
        self.refresh()

    def refresh(self):
        if self._meter_closed:
            return
        try:
            alive = isValid(self.controls) and isValid(self.controls.toggle)
        except (RuntimeError, TypeError):
            alive = False
        if not alive:
            self._detach_from_parent()
            return
        state = getattr(self.controls, 'capture_state', None)
        if state is None:
            state = self.controls.controller.poll()
        if self.packet_meter and not self._meter_closed:
            folder = getattr(self.controls.controller, 'folder', None)
            previous = self._meter_request
            meter_keys = ('state', 'latest_round_key', 'saved_round_keys', 'discarded_round_keys')
            meter_state = {key: state[key] for key in meter_keys if key in state}
            self._meter_request = folder, meter_state
            if not self._meter_read_pending and (folder is not None or (previous and previous[0] is not None)):
                self._start_meter_read()
        busy = self.controls.controller.busy
        from yylogs.capture_status_text import capture_status_text
        tone = capture_tone(state)
        message = capture_status_text(state)
        if (getattr(self.controls,'backend','hook')=='packet' and not busy
                and not (state.get('round_choice_offline') or state.get('deferred_round_saving')
                         or state.get('deferred_round_notice'))
                and not self.controls.dependencies.current.ready):
            message = self.controls.dependencies.current.message+'；请打开主界面安装或重新检测'
            tone = 'warn'
        if self.status.text() != message:
            self.status.setText(message)
        set_visual_property(self.status, 'tone', tone)
        self._update_status_dot(tone)
        command = "停止并保存" if busy else "开始采集"
        if self.toggle.text() != command:
            self.toggle.setText(command)
        self.toggle.setEnabled(self.controls.toggle.isEnabled())
        if self.round_choices is not None:
            self.round_choices.refresh(state)
        self.mode.setEnabled(not busy)

    def _start_meter_read(self):
        # File reads and snapshot projection may wait during a burst of writes.
        # Keep one read in flight and release the reader only after diagnostics.
        self._meter_read_pending = True
        QThreadPool.globalInstance().start(OverlaySnapshotRead(self.live_dps.poll, self._meter_request,
                                                               self._meter_result))

    @Slot(object, object)
    def _meter_snapshot_ready(self, request, value):
        self._meter_read_pending = False
        if self._meter_closed:
            return
        if request != self._meter_request:
            # A new capture, pull or save/discard decision arrived during the read.
            self._start_meter_read()
            return
        if value is None:
            return
        from yylogs.overlay_diagnostics import window_state
        self.overlay_journal.observe(self.live_dps, request[1].get('state'), window_state(self), value,
                                     self.buff_diagnostic)
        if value is not self.meter_value and not self.isHidden() and not self.isMinimized():
            self.update_meter(value)

    def update_meter(self, value):
        previous = self.meter_value
        previous_key = previous.get('key') if isinstance(previous, dict) else None
        self.meter_value = value
        duration = value.get('duration')
        seconds = duration if isinstance(duration, (int, float)) else None
        active = bool(seconds is not None and (value.get('members') or value.get('counting'))
                      and not value.get('finished') and not value.get('stale'))
        now = time.monotonic()
        same_pull = previous and value.get('key') and previous.get('key') == value['key']
        if active and self._elapsed_live and same_pull:
            # Delivery jitter can make a new sample lag behind the visible clock.
            seconds = max(seconds, self._elapsed_base + max(0., now - self._elapsed_anchor))
        self._elapsed_base, self._elapsed_anchor, self._elapsed_live = seconds, now, active
        self._render_elapsed()
        self._sync_elapsed_timer()
        members = value['members']
        signature = (value.get('key'), value['message'], value.get('boss_name'), value['duration'], value.get('team_damage'), value.get('team_dps'),
                     tuple((row['id'], row['name'], row['damage'], row['dps'],row.get('rdps_estimate'),
                            row.get('rd_given_dps'),row.get('rd_taken_dps'),row.get('style'),
                            tuple((row.get('style_observation') or {}).get('evidence', [])),
                            (row.get('style_observation') or {}).get('truncated')) for row in members))
        if signature == self.meter_signature:
            return
        self.meter_signature = signature
        status = value['message'] if members else ''
        if members and value.get('boss_name'):
            status = f"{value['boss_name']} · {status}"
        status_changed = self.meter_status.text() != status
        if status_changed:
            self.meter_status.setText(status)
        if not members and self.empty.text() != value['message']:
            self.empty.setText(value['message'] or '等待队员伤害数据')
        if members:
            total=value.get('team_damage',sum(row['damage'] for row in members))
            dps=value.get('team_dps',total/value['duration'] if value['duration'] else 0)
            self.team_dps.setText(f"{dps:,.0f}" if dps is not None else '—')
            self.team_damage.setText(f"{total:,.0f}")
        else:
            self.team_dps.setText('—')
            self.team_damage.setText('—')
        had_members = self.party.rowCount() > 0
        if had_members and not members:
            self.meter.setCurrentWidget(self.empty)
        count_changed = self.party.rowCount() != len(members)
        if count_changed:
            self.party.setRowCount(len(members))
        if members:
            duration = value['duration']
            self._update_party_rows(members, 'dps' if isinstance(duration, (int, float)) and duration > 0 else 'damage')
            if value.get('key') != previous_key:
                self.party.verticalScrollBar().setValue(0)
            if not had_members:
                self.meter.setCurrentWidget(self.party)
        if len(members) > self.VISIBLE_PARTY_ROWS:
            self.party.setToolTip(f'共 {len(members)} 名队员，当前显示前 {self.VISIBLE_PARTY_ROWS} 名；滚动鼠标滚轮查看其余队员')
        elif self.party.toolTip():
            self.party.setToolTip('')
        if count_changed or status_changed:
            self._apply_geometry()
            if count_changed:
                # 人数回到 5 人以内时让 QTableView 立即收掉空滚动条
                self.party.updateGeometries()

    def _update_party_rows(self, members, bar_metric):
        from yylogs.rdps_estimate import estimate_tooltip
        from yylogs.skill_styles import style_tooltip

        highest = max(row[bar_metric] for row in members)
        model = self.party.model()
        first_changed, last_changed = len(members), -1
        # The table shows a complete snapshot. Notify the view once per batch
        # so the first counters do not invalidate each cell independently.
        with QSignalBlocker(model):
            for index, row in enumerate(members):
                dps, rd = row['dps'], row.get('rdps_estimate')
                ratio = row[bar_metric] / highest if highest > 0 else 0
                dps_detail = f"{dps:,.2f}" if dps is not None else '—'
                detail = f"{row['name']}\nDPS: {dps_detail}\n总伤害: {row['damage']:,.2f}"
                texts = (row['name'], f"{dps:,.0f}" if dps is not None else '—',
                         f'{rd:,.0f}' if rd is not None else '—',
                         f"{row['damage']:,.0f}", row.get('style', '待判定'))
                tips = (detail, detail, estimate_tooltip(row, {'supported': rd is not None}), detail,
                        style_tooltip(row.get('style_observation') or {}))
                for column, (text, tip) in enumerate(zip(texts, tips)):
                    item = self.party.item(index, column)
                    if item is None:
                        item = QTableWidgetItem(text)
                        alignment = (Qt.AlignCenter if column in (2, 4)
                                     else Qt.AlignLeft if column == 0 else Qt.AlignRight)
                        item.setTextAlignment(alignment | Qt.AlignVCenter)
                        item.setData(Qt.UserRole, ratio)
                        item.setToolTip(tip)
                        self.party.setItem(index, column, item)
                    else:
                        changes = {}
                        if (item.data(Qt.UserRole) or 0) != ratio:
                            changes[Qt.UserRole.value] = ratio
                        if item.text() != text:
                            changes[Qt.DisplayRole.value] = text
                        if item.toolTip() != tip:
                            changes[Qt.ToolTipRole.value] = tip
                        if not changes:
                            continue
                        model.setItemData(model.index(index, column), changes)
                    first_changed = min(first_changed, index)
                    last_changed = index
        if last_changed >= 0:
            model.dataChanged.emit(model.index(first_changed, 0),
                                   model.index(last_changed, self.party.columnCount() - 1), [])

    def _render_elapsed(self):
        """Advance the displayed encounter clock smoothly between snapshots."""
        if self._elapsed_base is None:
            seconds = 0.0
        elif self._elapsed_live and self._elapsed_anchor is not None:
            seconds = self._elapsed_base + max(0.0, time.monotonic() - self._elapsed_anchor)
        else:
            seconds = self._elapsed_base
        centiseconds = max(0, int(seconds * 100 + 0.5))
        minutes, remainder = divmod(centiseconds, 6000)
        text = f"{minutes:02d}:{remainder / 100:05.2f}"
        if self.elapsed.text() != text:
            self.elapsed.setText(text)

    def _sync_elapsed_timer(self):
        active = self._elapsed_live
        if active and self.isVisible() and not self.isMinimized():
            if not self.elapsed_timer.isActive():
                self.elapsed_timer.start()
        else:
            self.elapsed_timer.stop()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._moved_by_drag = False
            event.accept()

    def mouseMoveEvent(self, event):
        if self.drag_offset is not None and event.buttons() & Qt.LeftButton:
            point = event.globalPosition().toPoint()
            screen = QGuiApplication.screenAt(point) or self.screen()
            point -= self.drag_offset
            if screen:
                rect = screen.availableGeometry()
                point = self.clamp_position(point, rect, self.size())
            self._move_from_drag(point)
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._finish_move()
        super().mouseReleaseEvent(event)

    def _move_from_drag(self, point):
        if point != self.pos():
            self._moved_by_drag = True
            self.move(point)

    def _finish_move(self):
        if self.drag_offset is not None and self._moved_by_drag:
            self.saved_position = self._preferred_position = self._layout_position = QPoint(self.pos())
            self.preference_timer.start()
        self.drag_offset = None
        self._moved_by_drag = False

    def eventFilter(self, watched, event):
        # The floating DPS window is frameless. Its title and status labels
        # used to swallow drags, so users could move it only from empty pixels
        # and the saved position appeared not to work.
        if watched in self._drag_widgets and not self.click_through:
            if event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                self.drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                self._moved_by_drag = False
                return True
            if (event.type() == QEvent.MouseMove and self.drag_offset is not None
                    and event.buttons() & Qt.LeftButton):
                point = event.globalPosition().toPoint() - self.drag_offset
                screen = QGuiApplication.screenAt(event.globalPosition().toPoint()) or self.screen()
                if screen:
                    point = self.clamp_position(point, screen.availableGeometry(), self.size())
                self._move_from_drag(point)
                return True
            if (event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton
                    and self.drag_offset is not None):
                self._finish_move()
                return True
        return super().eventFilter(watched, event)

    def hide_by_user(self):
        self.hide()
        self.user_hidden.emit()

    def closeEvent(self, event):
        event.ignore()
        self.hide_by_user()

    @staticmethod
    def clamp_position(point, available, size):
        x = max(available.left(), min(point.x(), available.right() - size.width() + 1))
        y = max(available.top(), min(point.y(), available.bottom() - size.height() + 1))
        return QPoint(x, y)

    def showEvent(self, event):
        super().showEvent(event)
        if self.click_through:
            set_overlay_input_transparent(self, True)
            self._lock_hover = False
            self._lock_watch.start()
        self.timer.start()
        self._sync_elapsed_timer()
        self.refresh()
        self._watch_screen(self.screen())
        self._queue_bounds_check()
        self._pin_grip()
        self.visibility_changed.emit(True)

    def hideEvent(self, event):
        self.resize_grip.finish()
        self._lock_watch.stop()
        self._lock_hover = False
        super().hideEvent(event)
        self.timer.stop()
        self.elapsed_timer.stop()
        self.visibility_changed.emit(False)
