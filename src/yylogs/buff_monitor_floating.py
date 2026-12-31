"""Independent, no-activation overlay for own Buffs and the current Boss's Debuffs."""
from functools import lru_cache
from html import escape
from math import floor
import time

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, QSize, Qt, QThreadPool, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QLayout, QPushButton,
    QSizePolicy, QVBoxLayout, QWidget,
)

from yylogs import APP_DISPLAY_NAME
from yylogs.capture_floating import CaptureFloatingWindow, OverlaySnapshotRead, OverlaySnapshotResult, zzj_overlay_palette
from yylogs.chart_paint import mix
from yylogs.icons import app_icon, decorate, refresh_icons
from yylogs.live_buff_monitor import (
    BUFF_SLOTS, MAX_BOSS_DEBUFFS, MAX_CUSTOM_BUFFS, MAX_SNAPSHOT_AGE_MS,
    BuffSelection, LiveBuffReader, boss_preset_colors,
    boss_slot, buff_title, custom_slot, request_buff_names,
)
from yylogs.overlay_resize import (
    BUFF_CONTENT_SCALE_PREFERENCE, BUFF_SIZE_PREFERENCE, MAX_SCALE, MIN_SCALE,
    OverlayResizeGrip, saved_content_scale, saved_window_size, set_overlay_input_transparent,
)
from yylogs.ui_theme import LIGHT, floating_styles, native_palette, set_visual_property


TIMING_HINT = '剩余时间按收到施加或刷新事件的时刻及同步时长估算。'
POSITION_PREFERENCE = 'buff_monitor_position'
PANELS = {
    # panel: (位置偏好键, 尺寸偏好键, 内容缩放偏好键, 标题)
    'both': (POSITION_PREFERENCE, BUFF_SIZE_PREFERENCE, BUFF_CONTENT_SCALE_PREFERENCE, 'Buff 监控'),
    'boss': ('boss_debuff_position', 'boss_debuff_size', 'boss_debuff_content_scale', 'Boss Debuff'),
    'own': ('own_buff_position', 'own_buff_size', 'own_buff_content_scale', '自身 Buff'),
}
MAX_SAVED_COORDINATE = 100000
BLOOD_PHASES = {
    None: ('达标未确认', '缺少明确的治疗达标观测，不按受疗量推断。'),
    False: ('治疗未达标', '已观测到仍有剩余治疗需求。'),
    True: ('治疗已达标', '血祭增伤已生效。'),
}
# 官方 0.5.7 overlay-buffs 变体文案：同一个槽位里的不同档位分开写清楚
BUFF_VARIANTS = {
    200216: '+6% 攻击', 200228: '+12% 攻击',
    200229: '自身强化 +12% 攻击', 200230: '自身强化 +18% 攻击',
    240000094: '烁鼓·绝', 1058032: '+24% 增伤',
}


def _screen_ratio(screen):
    ratio = getattr(screen, 'devicePixelRatio', None) if screen is not None else None
    return max(1., float(ratio())) if callable(ratio) else 1.


def _overlay_size_for_scale(scale, pixel_ratio, panel='both'):
    # The reference red box was captured with the DPS window set to 77%.
    factor = scale / 77
    height = 205 if panel == 'both' else 112
    return tuple(max(1, floor(round(dim * factor) / pixel_ratio)) for dim in (378, height))


def _free_areas(frame, work_area, spacing):
    # Limit each strip to the available geometry of the Buff window's screen.
    for side, area in (
        ('below', work_area.adjusted(0, max(0, frame.bottom() + 1 + spacing - work_area.top()), 0, 0)),
        ('above', work_area.adjusted(0, 0, 0, min(0, frame.top() - 1 - spacing - work_area.bottom()))),
        ('right', work_area.adjusted(max(0, frame.right() + 1 + spacing - work_area.left()), 0, 0, 0)),
        ('left', work_area.adjusted(0, 0, min(0, frame.left() - 1 - spacing - work_area.right()), 0)),
    ):
        if not area.isEmpty():
            yield side, area


def _avoid_meter_overlap(point, size, frame, work_area, gap):
    """Find the closest full-size placement, or None if the overlay must shrink."""
    preferred = CaptureFloatingWindow.clamp_position(point, work_area, size)
    if not QRect(preferred, size).intersects(frame):
        return preferred
    for spacing in (gap, 0):
        targets = [CaptureFloatingWindow.clamp_position(preferred, area, size)
                   for _, area in _free_areas(frame, work_area, spacing)
                   if area.width() >= size.width() and area.height() >= size.height()]
        if targets:
            return min(targets, key=lambda target: (target - preferred).manhattanLength())
    return None


def _font(base, ratio=1., bold=False):
    font = QFont(base)
    if base.pointSizeF() > 0:
        font.setPointSizeF(base.pointSizeF() * ratio)
    else:
        font.setPixelSize(max(1, round(base.pixelSize() * ratio)))
    if bold:
        font.setWeight(QFont.Bold)
    return font


def _scaled_px(value):
    return lambda n: max(1, round(n * value / 100))


class _FitLabel(QLabel):
    def __init__(self, parent=None, alignment=Qt.AlignLeft | Qt.AlignVCenter):
        super().__init__(parent)
        self.full_text = ''
        self.setTextFormat(Qt.PlainText)
        self.setAlignment(alignment)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

    def set_full_text(self, text):
        if text != self.full_text:
            self.full_text = text
            self.setAccessibleName(text)
            self._fit()

    def _fit(self):
        text = self.fontMetrics().elidedText(self.full_text, Qt.ElideRight, self.width())
        if text != self.text():
            self.setText(text)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.FontChange:
            self._fit()


@lru_cache(maxsize=1024)
def _fit_label_font(font, height, *, width=0, text='', minimum=6):
    fitted = QFont(font)
    size = font.pixelSize() if font.pixelSize() > 0 else QFontMetrics(font).height()
    for size in range(min(size, max(minimum, height)), minimum - 1, -1):
        fitted.setPixelSize(size)
        metrics = QFontMetrics(fitted)
        if metrics.height() <= height and (not width or
                max(metrics.boundingRect(text).width(), metrics.horizontalAdvance(text)) <= width):
            break
    return fitted


class _BuffCard(QWidget):
    # 槽位色令牌 → 玄金 / 素瓷 色板里的键；Boss Debuff 一律走红色系
    SLOT_TOKENS = {'accent_text': 'gold', 'warn': 'diff', 'hps': 'good',
                   'hp': 'red', 'primary': 'blue', 'danger': 'red', 'good': 'green'}

    def __init__(self, slot, name, color_token):
        super().__init__()
        self.slot = slot
        self.is_boss = slot.startswith('boss:')
        self.color_token = color_token
        self.custom_color = None
        self.theme_palette = LIGHT
        self.qualified = False
        self.ratio = 0.
        self._progress_pixels = 0
        self.has_timer = True
        self.has_stacks = False
        self.fonts = None
        self.cell_size = None
        self.size_ratio = 1.
        self.paint_geometry = None
        self.name = _FitLabel(self, Qt.AlignCenter)
        self.timer_value = QLabel('—', self)
        self.timer_value.setAlignment(Qt.AlignCenter)
        self.timer_value.setAccessibleName('剩余时间（秒）')
        self.caption = _FitLabel(self, Qt.AlignCenter)
        self.caption.setObjectName('meterLabel')
        self.stack_value = _FitLabel(self, Qt.AlignCenter)
        self.stack_value.setObjectName('buffStackValue')
        self.stack_value.hide()
        for label in (self.name, self.timer_value, self.caption, self.stack_value):
            label.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.set_name(name)
        self.hide()

    def set_name(self, name):
        self.full_name = name
        self.name.set_full_text(name)
        self.setAccessibleName(name)
        self.details_key = None

    def set_scale(self, fonts, size_ratio):
        if self.fonts == fonts and self.size_ratio == size_ratio:
            return
        self.fonts = fonts
        self.size_ratio = size_ratio
        self.cell_size = None

    def set_cell(self, width, height):
        if self.cell_size == (width, height):
            return
        self.cell_size = width, height
        self.setFixedSize(width, height)
        self._layout_labels()
        self._set_timer(self.timer_value.text())

    def _layout_labels(self):
        if self.fonts is None:
            return
        width, height = self.width(), self.height()
        pad = min(max(1, round(5 / self.size_ratio)), max(1, width // 16))
        inner = max(1, width - 2 * pad)
        caption_h = max(1, round(height * .25))
        name_h = max(1, round(height * .30))
        # Dense grids still have to fit every number inside its own label.
        minimum_font = 1
        top = 1
        value_top = top + name_h
        value_h = max(1, height - value_top - caption_h - 1)
        name_font, caption_font, value_font = self.fonts
        self.name.setGeometry(pad, top, inner, name_h)
        # Keep names as large as space permits. Full long names remain in the tooltip.
        self.name.setFont(_fit_label_font(name_font, name_h, width=inner,
                                          text=self.full_name if len(self.full_name) <= 12 else '',
                                          minimum=minimum_font))
        self.caption.setGeometry(pad, height - caption_h - 1, inner, caption_h)
        self.caption.setFont(_fit_label_font(caption_font, caption_h, width=inner,
                                             text=self.caption.full_text,
                                             minimum=minimum_font))
        self.caption.setVisible(True)

        stack_width = 0
        if self.has_stacks and self.has_timer:
            stack_width = max(1, min(inner // 2, max(inner // 4, round(21 / self.size_ratio))))
        stack_font = _font(value_font, .66, True) if self.has_timer else value_font
        if stack_width:
            # Treat the countdown and stack count as one compact unit. Center
            # that unit in the card's assigned cell instead of centering two
            # wide, edge-to-edge label regions independently.
            timer_metrics = QFontMetrics(value_font)
            stack_metrics = QFontMetrics(stack_font)
            timer_label_w = max(1, timer_metrics.horizontalAdvance('888.8'))
            stack_label_w = max(1, stack_metrics.horizontalAdvance('×888'))
            gap = max(1, round(2 / self.size_ratio))
            available = max(2, inner - gap)
            if timer_label_w + stack_label_w > available:
                timer_label_w = max(1, round(available * timer_label_w /
                                              (timer_label_w + stack_label_w)))
                stack_label_w = max(1, available - timer_label_w)
            group_width = timer_label_w + gap + stack_label_w
            group_left = pad + max(0, (inner - group_width) // 2)
            self.timer_value.setGeometry(group_left, value_top, timer_label_w, value_h)
            self.stack_value.setGeometry(group_left + timer_label_w + gap, value_top,
                                         stack_label_w, value_h)
        else:
            self.timer_value.setGeometry(pad, value_top, inner, value_h)
            self.stack_value.setGeometry(pad, value_top, inner, value_h)
        self.stack_value.setFont(_fit_label_font(stack_font, value_h, width=self.stack_value.width(),
                                                 text=self.stack_value.full_text, minimum=minimum_font))

    def _set_timer(self, value):
        if self.fonts is not None and value:
            font = _fit_label_font(self.fonts[2], self.timer_value.height(),
                                   width=self.timer_value.width(), text=value, minimum=1)
            if font != self.timer_value.font():
                self.timer_value.setFont(font)
        if value != self.timer_value.text():
            self.timer_value.setText(value)

    def apply_theme(self, palette):
        self.theme_palette = palette
        # Keep the green qualification cue even when the user gives Blood a
        # custom color. Only the card accent changes, not names or timing text.
        custom = self.custom_color if not self.qualified else None
        token = 'good' if self.qualified else self.SLOT_TOKENS.get(
            self.color_token, 'gold' if self.slot in BUFF_SLOTS else 'danger')
        color = custom or palette.get(token, palette['accent'])
        self.fill = mix(color, palette['raised'], .11)      # 面板色淡染槽位色
        self.border = mix(palette['line'], color, .42)      # 描边掺 42% 槽位色
        self.accent = QColor(color)
        self.progress = QColor(color)
        # 层数「×N」跟槽位色走；倒计时和名字保持主文字色
        self.stack_value.setStyleSheet(f'color:{self.accent.name()};')
        set_visual_property(self.caption, 'customTint', bool(custom))
        self.update()

    def set_value(self, row, now):
        blood_state = row.get('healing_qualified') if self.slot == 'blood' else None
        qualified = blood_state is True
        if self.qualified != qualified:
            self.qualified = qualified
            set_visual_property(self.caption, 'healingQualified', qualified)
            self.apply_theme(self.theme_palette)
        if self.is_boss:
            text, detail = row.get('provider') or '施加者未识别', ''
        elif self.slot == 'blood':
            text, detail = BLOOD_PHASES[blood_state]
        elif self.slot == 'sishi' and row.get('estimated'):
            text, detail = '估算 · 30秒调息', ''
        elif self.slot == 'bengjie':
            text, detail = '层数', ''
        else:
            text, detail = BUFF_VARIANTS.get(row['id'], '持续中'), ''
        expires = row['expires']
        stacks = row.get('stacks')
        timed, stacked = expires is not None, stacks is not None
        layout_changed = (timed, stacked) != (self.has_timer, self.has_stacks)
        if layout_changed:
            self.has_timer, self.has_stacks = timed, stacked
            self.timer_value.setVisible(timed)
            self.stack_value.setVisible(stacked)
        key = (row['id'], text, detail, timed, stacks)
        if key != self.details_key:
            self.details_key = key
            self.caption.set_full_text(text)
            self.stack_value.set_full_text(f'×{stacks}' if stacked else '')
            self._layout_labels()
            stack_hint = f'{stacks} 层' if stacked else ''
            if stacked:
                self.stack_value.setAccessibleName(f'层数：{stacks}')
            scope = 'Boss Debuff' if self.is_boss else '自身 Buff'
            timing_hint = TIMING_HINT if timed else '此效果没有倒计时。'
            description = '。'.join(part for part in (scope, text, stack_hint, detail,
                                                        '' if timed else timing_hint) if part)
            self.setAccessibleDescription(description)
            hint = (f"{self.full_name} · ID {row['id']}", f'{scope} · {text}', stack_hint, timing_hint, detail)
            self.setToolTip('<qt>' + '<br>'.join(escape(part) for part in hint if part) + '</qt>')
        remaining = (expires - now) / 1000 if timed else 0.
        value = f'{max(.1, remaining):.1f}' if timed else ''
        if layout_changed or value != self.timer_value.text():
            self._set_timer(value)
        self.ratio = max(0., min(1., remaining / row['duration'])) if timed else 0.
        # Keep the countdown clock and text independent of the progress bar.
        # A subpixel change in the bar should not repaint the entire card.
        pixels = self._progress_device_width(self.width() - 1, self.devicePixelRatioF()) if timed else 0
        if pixels != self._progress_pixels or layout_changed:
            self._progress_pixels = pixels
            self.update()

    def _progress_device_width(self, width, dpr):
        return round(max(0., width) * dpr * self.ratio)

    def paintEvent(self, event):
        geometry_key = self.size(), self.size_ratio
        if self.paint_geometry is None or self.paint_geometry[0] != geometry_key:
            rect = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
            radius = min(rect.height() / 2, max(1., 8 / self.size_ratio))
            shape = QPainterPath()
            shape.addRoundedRect(rect, radius, radius)
            self.paint_geometry = geometry_key, rect, shape
        _, rect, shape = self.paint_geometry
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.fillPath(shape, QColor(self.fill))
            # 方案 A：剩余时间画成贴底的 3px 进度条（跟圆角裁），整卡只做淡染；
            # 没有计时的效果条满宽，表示常驻。
            if self.has_timer and self.ratio < 1.:
                dpr = self.devicePixelRatioF()
                width = min(rect.width(), self._progress_device_width(rect.width(), dpr) / dpr)
            else:
                width = rect.width()
            if width > 0:
                painter.save()
                painter.setClipPath(shape)
                accent = QColor(self.accent)
                accent.setAlphaF(.82)
                painter.setPen(Qt.NoPen)
                painter.setBrush(accent)
                bar_height = max(2., 3 / self.size_ratio)
                painter.drawRect(QRectF(rect.x(), rect.bottom() - bar_height + .5, width, bar_height + 1))
                painter.restore()
            painter.strokePath(shape, QPen(QColor(self.border), 1))


class _BuffSection(QWidget):
    def __init__(self, caption, style_name, show_header=True):
        super().__init__()
        self.show_header = show_header
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(0, 0, 0, 0)
        header = QHBoxLayout()
        self.header = header
        self.bar = QFrame()
        self.bar.setObjectName('ownBuffBar' if style_name == 'ownBuffTitle' else 'bossDebuffBar')
        self.bar.setAttribute(Qt.WA_StyledBackground)
        self.bar.setFixedSize(3, 12)
        self.title = QLabel(caption)
        self.title.setObjectName(style_name)
        self.setAccessibleName(caption)
        self.status = _FitLabel(alignment=Qt.AlignRight | Qt.AlignVCenter)
        self.status.setObjectName('meterLabel')
        header.addWidget(self.bar, 0, Qt.AlignVCenter)
        header.addWidget(self.title)
        header.addWidget(self.status, 1)
        if show_header:
            self.box.addLayout(header)
        else:
            for widget in (self.bar, self.title, self.status):
                widget.hide()

        self.body = QWidget()
        self.box.addWidget(self.body)
        self.box.addStretch(1)
        self.body.hide()
        self.plan = None
        self.placed_cards = ()
        self.heading_height = 0

    def set_scale(self, base, px):
        self.box.setSpacing(px(2) if self.show_header else 0)
        self.header.setSpacing(px(6))
        self.bar.setFixedSize(px(3), px(12))
        self.title.setFont(_font(base, .94, True))
        self.status.setFont(_font(base, .88))
        if self.show_header:
            self.heading_height = max(self.title.fontMetrics().height(), self.status.fontMetrics().height()) + px(1)
            self.title.setFixedHeight(self.heading_height)
            self.status.setFixedHeight(self.heading_height)
        else:
            self.heading_height = 0
        self.plan = None

    def set_status(self, status, count):
        tooltip = f'{self.title.text()} · {status}'
        if tooltip != self.status.toolTip():
            self.status.setToolTip(tooltip)
        display = f'{count} 项生效' if count else status
        self.status.set_full_text(display)
        set_visual_property(self.status, 'effectsActive', bool(count))
        return display

    def place_cards(self, cards, width, height, rows, gap):
        plan = (cards, width, height, rows, gap)
        if plan == self.plan:
            return
        self.plan = plan
        self.placed_cards = cards
        self.body.setVisible(bool(cards))
        if not cards:
            return
        self.body.setFixedHeight(height)
        row_height, extra_height = divmod(height - (rows - 1) * gap, rows)
        count, extra_cards = divmod(len(cards), rows)
        y = index = 0
        for row in range(rows):
            columns = count + (row < extra_cards)
            h = row_height + (row < extra_height)
            cell_width, extra_width = divmod(width - (columns - 1) * gap, columns)
            x = 0
            for col in range(columns):
                w = cell_width + (col < extra_width)
                cards[index].set_cell(w, h)
                cards[index].move(x, y)
                x += w + gap
                index += 1
            y += h + gap


class BuffMonitorFloatingWindow(QWidget):
    visibility_changed = Signal(bool)
    user_hidden = Signal()
    selection_changed = Signal(object)

    def __init__(self, controller, parent=None, *, preferences_path=None, theme_palette=None, panel='both'):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowDoesNotAcceptFocus)
        if panel not in PANELS:
            raise ValueError(f'unknown Buff monitor panel: {panel!r}')
        self.panel = panel
        self._single_panel = panel != 'both'
        (self.position_preference, self.size_preference,
         self.content_scale_preference, self.panel_title) = PANELS[panel]
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        if parent is not None:
            parent.destroyed.connect(self.deleteLater)
        self.setWindowTitle(f'{APP_DISPLAY_NAME} · {self.panel_title}')
        self.setAccessibleName({'both': 'Buff 与 Boss Debuff 监控', 'own': '自身 Buff 监控',
                                'boss': 'Boss Debuff 监控'}[panel])
        self.setWindowIcon(app_icon())
        self.controller = controller
        self.preferences_path = preferences_path
        self.selection = BuffSelection.load(preferences_path)
        self.reader = LiveBuffReader(preferences_path, self.selection)
        self._snapshot_pending = False
        self._display_scope = None
        self._snapshot_result = OverlaySnapshotResult()
        self._snapshot_result.ready.connect(self._snapshot_ready, Qt.QueuedConnection)
        self.picker = None
        self.names = {}
        self.name_job = request_buff_names() if self.selection.custom_ids or self.selection.boss_watch_ids else None
        self.selection_sync_pending = False
        self.status_text = '未采集'
        self.diagnostic_label = None
        self.rows = {}
        self.scale = 100
        self.content_percent = 100
        self.theme_palette = LIGHT
        self.drag_offset = None
        self.drag_start = None
        self.placed = False
        self.stack_reference = None
        self.manual_position = self._load_manual_position()
        from yylogs.observation_preferences import preferences
        saved = preferences({'_ui_preferences_path': preferences_path})
        self.manual_size = saved_window_size(saved.get(self.size_preference))
        self._manual_content_percent = (saved_content_scale(saved.get(self.content_scale_preference), None)
                                        if self.manual_size is not None else None)
        self._dock_anchor = None
        self._dock_side = None
        self._dock_align_end = False
        self.meter = None
        self.click_through = False
        self.position_timer = QTimer(self)
        self.position_timer.setSingleShot(True)
        self.position_timer.timeout.connect(self._position_overlay)

        self.box = QVBoxLayout(self)
        self.box.setSizeConstraint(QLayout.SetFixedSize)
        self.header_widget = QWidget(self)
        self.header = QHBoxLayout(self.header_widget)
        self.header.setContentsMargins(0, 0, 0, 0)
        self._header_style_key = None
        self.header_bar = QFrame()
        self.header_bar.setObjectName('ownBuffBar' if panel == 'own' else 'bossDebuffBar')
        self.header_bar.setAttribute(Qt.WA_StyledBackground)
        self.header_bar.setFixedSize(3, 12)
        self.header_bar.setVisible(self._single_panel)
        self.title = QLabel(self.panel_title)
        self.title.setObjectName({'both': 'meterTitle', 'own': 'ownBuffTitle', 'boss': 'bossDebuffTitle'}[panel])
        self.title.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        self.title.setToolTip(
            '默认跟随队员 DPS 悬浮窗。拖动可自由摆放，重叠时仍会避让。打开此窗不会启动采集。'
            if not self._single_panel else
            ('显示本人已确认生效的 Buff 与倒计时。拖动可自由摆放，右下角可缩放。' if panel == 'own'
             else '显示当前 Boss 已确认生效的 Debuff 与倒计时。拖动可自由摆放，右下角可缩放。'))
        self.status = _FitLabel(alignment=Qt.AlignRight | Qt.AlignVCenter)
        self.status.setObjectName('meterLabel')
        from yylogs.observation_preferences import OWN_NAME_HELP
        self.status_help = '显示本人及当前 Boss 已确认生效的层数和倒计时；没有倒计时的效果只显示层数。' + OWN_NAME_HELP
        self.select_button = decorate(QPushButton('自选 Buff'), 'list-checks')
        self.select_button.setObjectName('buffSelectButton')
        self.select_button.setToolTip('选择本人 Buff 或 Boss Debuff，不影响采集与战斗记录')
        self.select_button.clicked.connect(self.open_picker)
        self.select_button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        self.close_button = decorate(QPushButton(), 'x', icon_only=True,
                                     label=f'隐藏{self.panel_title}')
        self.close_button.clicked.connect(self.hide_by_user)
        self.close_button.setToolTip(f'隐藏{self.panel_title}，不停止采集')
        self.header.addWidget(self.header_bar, 0, Qt.AlignVCenter)
        self.header.addWidget(self.title)
        self.header.addWidget(self.status, 1)
        self.header.addWidget(self.select_button)
        self.header.addWidget(self.close_button)
        self.box.addWidget(self.header_widget)

        if self._single_panel:
            caption, style_name = (('自身 Buff', 'ownBuffTitle') if panel == 'own'
                                   else ('Boss Debuff', 'bossDebuffTitle'))
            self.sections = (_BuffSection(caption, style_name, show_header=False),)
            self.body = QWidget()
            self.sections_layout = QVBoxLayout(self.body)
            self.sections_layout.setContentsMargins(0, 0, 0, 0)
            self.sections_layout.setAlignment(Qt.AlignTop)
            self.sections_layout.addWidget(self.sections[0])
            self.rule = None
            self.active_slots = ((),)
        else:
            self.sections = (
                _BuffSection('自身 Buff', 'ownBuffTitle'),
                _BuffSection('Boss Debuff', 'bossDebuffTitle'),
            )
            self.body = QWidget()
            self.sections_layout = QVBoxLayout(self.body)
            self.sections_layout.setContentsMargins(0, 0, 0, 0)
            self.sections_layout.setAlignment(Qt.AlignTop)
            self.sections_layout.addWidget(self.sections[1])
            self.rule = QFrame()
            self.rule.setObjectName('buffSectionRule')
            self.rule.setAttribute(Qt.WA_StyledBackground)
            self.rule.setFixedHeight(1)
            self.sections_layout.addWidget(self.rule)
            self.sections_layout.addWidget(self.sections[0])
            self.active_slots = ((), ())
        self.box.addWidget(self.body)
        self.resize_grip = OverlayResizeGrip(self)
        self.resize_grip.size_requested.connect(self._apply_drag_size)
        self.resize_grip.resize_finished.connect(self._finish_resize)
        self.resize_grip.reset_requested.connect(self._reset_drag_size)
        self.cards = {}
        self._build_cards()

        self.poll_timer = QTimer(self)
        self.poll_timer.setInterval(250)
        self.poll_timer.timeout.connect(self._poll_snapshot)
        self.countdown_timer = QTimer(self)
        self.countdown_timer.setInterval(33)
        self.countdown_timer.setTimerType(Qt.PreciseTimer)
        self.countdown_timer.timeout.connect(self.render_countdown)
        self._refresh_scale_layout()
        self.apply_theme(theme_palette if theme_palette is not None else self.theme_palette)
        self.render_countdown()

    def set_scale(self, value, fixed=False):
        value = max(MIN_SCALE, min(MAX_SCALE, value))
        restore_size = fixed and self.manual_size is not None
        if restore_size:
            self.manual_size = None
            self._manual_content_percent = None
        if self.scale != value or restore_size:
            self.scale = value
            self._refresh_scale_layout()

    def _refresh_scale_layout(self):
        self._size_cards()
        self._apply_header_scale()
        self._position_overlay()
        self.update()

    def _apply_drag_size(self, size):
        before = self.size()
        previous = self.manual_size, self._manual_content_percent
        screen = self._placement_screen()
        if screen is not None:
            size = size.boundedTo(screen.availableGeometry().size())
        self.manual_size = size
        self._manual_content_percent = self.resize_grip.content_scale_for(size)
        if self._manual_content_percent != self.content_percent:
            self._size_cards(screen)
        self._position_overlay()
        if self.size() != before:
            self.manual_size = QSize(self.size())
        else:
            self.manual_size, self._manual_content_percent = previous
            if self.content_percent != (self._manual_content_percent or self.scale):
                self._refresh_scale_layout()

    def _finish_resize(self):
        if self.meter is not None and self.meter._dock_adjusted:
            self.meter._keep_on_screen()
        self._position_overlay()
        self._save_manual_size()

    def _reset_drag_size(self):
        self.manual_size = None
        self._manual_content_percent = None
        self._refresh_scale_layout()
        self._save_manual_size()

    def _save_manual_size(self):
        if self.preferences_path is None:
            return
        from yylogs.observation_preferences import save_preferences
        try:
            size = self.manual_size
            save_preferences({'_ui_preferences_path': self.preferences_path}, {
                self.size_preference: [size.width(), size.height()] if size is not None else None,
                self.content_scale_preference: self.content_percent if size is not None else None,
            })
        except (OSError, ValueError, TypeError, RecursionError):
            pass

    def _build_cards(self):
        items = {}
        if self.panel in ('both', 'own'):
            items.update({slot: (name, token) for slot, (name, _, token) in BUFF_SLOTS.items()})
            items.update({custom_slot(buff_id): (buff_title(buff_id, self.names), 'accent_text')
                          for buff_id in self.selection.custom_ids})
        if self.panel in ('both', 'boss'):
            items.update({boss_slot(buff_id): (buff_title(buff_id, self.names, boss=True), 'danger')
                          for buff_id in self.selection.boss_watch_ids})
        for slot in self.cards.keys() - items.keys():
            card = self.cards[slot]
            card.hide()
            card.deleteLater()
        cards = {}
        for slot, (name, token) in items.items():
            card = self.cards.get(slot)
            if card is None:
                card = _BuffCard(slot, name, token)
                parent_section = self.sections[0] if self._single_panel else self.sections[card.is_boss]
                card.setParent(parent_section.body)
                card.apply_theme(self.theme_palette)
            elif card.full_name != name:
                card.set_name(name)
            cards[slot] = card
        self.cards = cards
        self._apply_card_colors()
        self.active_slots = tuple(tuple(slot for slot in group if slot in cards)
                                  for group in self.active_slots)

    def _apply_card_colors(self):
        colors = dict(self.selection.colors)
        colors = boss_preset_colors(self.selection.boss_presets, colors) | colors
        for slot, card in self.cards.items():
            color = colors.get(slot)
            if color != card.custom_color:
                card.custom_color = color
                card.apply_theme(self.theme_palette)

    def _size_cards(self, screen=None):
        screen = screen or self.screen() or QGuiApplication.primaryScreen()
        self.pixel_ratio = _screen_ratio(screen)
        self.max_overlay_width, self.max_overlay_height = _overlay_size_for_scale(
            self.scale, self.pixel_ratio, self.panel)
        px = _scaled_px(self.scale / self.pixel_ratio)
        self.content_percent = self._manual_content_percent or self.scale
        font_px = _scaled_px(self.content_percent / self.pixel_ratio)
        base = _font(QApplication.font(), self.content_percent / (100 * self.pixel_ratio))
        if self._single_panel:
            self.title.setFont(_font(base, .94, True))
            self.status.setFont(_font(base, .88))
        else:
            self.title.setFont(_font(base, 1., True))
            self.status.setFont(_font(base, .9))
        self.select_button.setFont(base)
        self.close_button.setFont(base)
        self.header_bar.setFixedSize(max(1, px(3)), max(1, px(12)))
        self.resize_grip.setFixedSize(max(12, px(16)), max(8, px(11)))
        # The bottom inset is chrome for the grip. Neither half loses any
        # space to an input overlay on top of its last card or countdown.
        self.box.setContentsMargins(px(8), px(7), px(8), self.resize_grip.height() + 1)
        self.box.setSpacing(px(4))
        self.header.setSpacing(px(6))
        self.sections_layout.setSpacing(1)
        for section in self.sections:
            section.set_scale(base, px)
        self.close_button.setFixedSize(px(26), px(26))
        self.close_button.setIconSize(QSize(px(15), px(15)))
        self.select_button.setMinimumHeight(px(24))
        self.select_button.setIconSize(QSize(px(13), px(13)))
        fonts = QFont(base), QFont(base), QFont(base)
        for font, size in zip(fonts, (13, 11, 24)):
            font.setPixelSize(font_px(size))
        fonts[0].setWeight(QFont.Bold)
        fonts[1].setWeight(QFont.Normal)
        fonts[2].setFamily('Bahnschrift')
        fonts[2].setWeight(QFont.DemiBold)
        for card in self.cards.values():
            card.set_scale(fonts, self.pixel_ratio)

    def _zzj_qss(self, px) -> str:
        """Buff 监控接本地主题：衬线标题、描边胶囊按钮、分区色条、按槽位色着色的层数。"""
        p = zzj_overlay_palette(self.theme_palette)
        return f"""
            QLabel#meterTitle {{ color:{p['text']}; font-family:"Noto Serif SC"; font-weight:700; }}
            QLabel#meterLabel {{ color:{p['muted']}; font-weight:500; }}
            QLabel#meterLabel[healingQualified='true'] {{ color:{p['good']}; }}
            QLabel#meterLabel[customTint='true'] {{ color:{p['muted']}; }}
            QLabel#meterLabel[effectsActive='true'] {{ color:{p['text']}; }}
            QLabel#buffStackValue {{ color:{p['accent']}; font-family:"Bahnschrift"; font-weight:700; }}
            QLabel#ownBuffTitle {{ color:{p['gold']}; font-weight:700; }}
            QLabel#bossDebuffTitle {{ color:{p['red']}; font-weight:700; }}
            QFrame#ownBuffBar {{ background:{p['gold']}; border:none; border-radius:{px(1)}px; }}
            QFrame#bossDebuffBar {{ background:{p['red']}; border:none; border-radius:{px(1)}px; }}
            QFrame#buffSectionRule {{ background:{p['line']}; }}
            QPushButton#buffSelectButton {{ color:{p['subtle']}; background:transparent; font-weight:500;
                border:1px solid {p['line']}; border-radius:{px(12)}px;
                padding:{px(2)}px {px(9)}px; }}
            QPushButton#buffSelectButton:hover {{ color:{p['text']}; border-color:{p['accent']}; }}
            QPushButton#buffSelectButton:pressed {{ background:{p['tint']}; }}
            QPushButton#iconButton {{ background:transparent; border:none; }}
            QPushButton#iconButton:hover {{ background:{p['hover']}; }}
            QPushButton#iconButton:pressed, QPushButton#iconButton:checked {{ background:{p['tint']}; }}
        """

    def apply_theme(self, palette):
        palette = zzj_overlay_palette(palette)
        self.theme_palette = palette
        self.setStyleSheet(floating_styles(palette, _scaled_px(100)) + self._zzj_qss(_scaled_px(100)))
        self._header_style_key = None
        self._apply_header_scale()
        self.setPalette(native_palette(self.palette(), palette))
        self.resize_grip.set_theme(palette)
        for card in self.cards.values():
            card.apply_theme(palette)
        if self.picker is not None:
            self.picker.apply_theme(palette)
        self.update()

    def _apply_header_scale(self):
        # Only the two header buttons need scale-specific style metrics.
        # Changing the root stylesheet repolishes every live card and label.
        px = _scaled_px(self.scale / self.pixel_ratio)
        key = tuple(px(size) for size in (4, 6, 8))
        if key == self._header_style_key:
            return
        self._header_style_key = key
        self.header_widget.setStyleSheet(floating_styles(self.theme_palette, px) + self._zzj_qss(px))
        refresh_icons(self.header_widget, self.theme_palette)

    def changeEvent(self, event):
        super().changeEvent(event)
        if not hasattr(self, 'poll_timer'):
            return
        if event.type() == QEvent.ApplicationFontChange:
            _fit_label_font.cache_clear()
            self._refresh_scale_layout()
        elif event.type() in (QEvent.ScreenChangeInternal, QEvent.DevicePixelRatioChange):
            self._queue_position()

    def set_opacity(self, percent):
        self.setWindowOpacity(percent / 100)

    def set_click_through(self, enabled):
        if self.click_through == enabled:
            return
        self.click_through = enabled
        self.select_button.setEnabled(not enabled)
        self.resize_grip.finish()
        self.resize_grip.setEnabled(not enabled)
        self.drag_offset = self.drag_start = None
        set_overlay_input_transparent(self, enabled)

    def paintEvent(self, event):
        radius = round(12 * self.scale / 100)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setBrush(QColor(self.theme_palette['panel']))
            painter.setPen(QPen(QColor(self.theme_palette['line'])))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), radius, radius)

    def _refresh_names(self):
        if self.name_job is not None and self.name_job.done():
            self.names, _ = self.name_job.result()
            self.name_job = None
            self._build_cards()
            self._refresh_scale_layout()

    def _snapshot_scope(self):
        state = self.controller.status.get('state')
        if state in ('preparing', 'recording') and self.controller.folder is not None:
            return self.controller.folder, 'recording'
        return None, 'stopping' if state == 'stopping' else 'idle'

    def refresh(self):
        # Explicit show and selection actions can render immediately when the
        # reader is idle. Never access its file cache while a poll owns it.
        if self._snapshot_pending:
            self._poll_snapshot()
            return
        self._refresh_names()
        scope = self._snapshot_scope()
        self._present_snapshot(scope, self.reader.read_snapshot(*scope))

    def _poll_snapshot(self):
        self._refresh_names()
        scope = self._snapshot_scope()
        if scope[0] is None:
            if self._display_scope != scope:
                # This branch of read_snapshot returns without touching files or its cache.
                self._present_snapshot(scope, self.reader.read_snapshot(*scope))
            return
        if self._display_scope != scope:
            self._present_snapshot(scope, (None, None, '等待 Buff 数据', 'missing'))
        if self._snapshot_pending:
            source = self.reader.display_source
            if source and time.time() * 1000 - source[2] > MAX_SNAPSHOT_AGE_MS:
                self._present_snapshot(scope, (None, None, 'Buff 数据暂不可用', 'stale'))
            return
        self._snapshot_pending = True
        QThreadPool.globalInstance().start(OverlaySnapshotRead(self.reader.read_snapshot, scope,
                                                              self._snapshot_result))

    @Slot(object, object)
    def _snapshot_ready(self, scope, loaded):
        self._snapshot_pending = False
        if not self.isVisible():
            return
        if scope != self._snapshot_scope():
            self._poll_snapshot()
            return
        if loaded is not None:
            self._present_snapshot(scope, loaded)

    def _present_snapshot(self, scope, loaded):
        now = time.time() * 1000
        self._display_scope = scope
        self.status_text, self.rows = self.reader.present_snapshot(loaded, now=now)
        self.render_countdown(now)

    def _section_display_status(self, index, group):
        watched = (bool(self.selection.presets or self.selection.custom_ids) if index == 0
                   else bool(self.selection.boss_watch_ids))
        empty = '暂无生效 Buff' if index == 0 else '暂无生效 Debuff'
        unselected = '未选择 Buff' if index == 0 else '未选择 Debuff'
        state = self.reader.section_statuses[index]
        status = (state or self.status_text) if watched else unselected
        if status.startswith('实时观测') and not group:
            status = empty
        return status

    def render_countdown(self, now=None):
        now = time.time() * 1000 if now is None else now
        slots = ([], [])
        reveal = []
        timed = False
        # The reader never does disk work on this faster countdown timer.
        for slot, card in self.cards.items():
            row = self.rows.get(slot)
            show = row is not None and (row['expires'] is None or now < row['expires'])
            if show:
                slots[card.is_boss].append(slot)
                card.set_value(row, now)
                timed |= row['expires'] is not None
                if card.isHidden():
                    reveal.append(card)
            elif not card.isHidden():
                card.hide()
        if self._single_panel:
            index = 0 if self.panel == 'own' else 1
            group = tuple(slots[index])
            active_slots = (group,)
            layout_changed = active_slots != self.active_slots
            self.active_slots = active_slots
            status = self._section_display_status(index, group)
            display = self.sections[0].set_status(status, len(group))
            self.status.set_full_text(display)
            message = status
            if not self.selection.enabled:
                message = '未选择 Buff'
            if message != self.diagnostic_label:
                self.status.setToolTip(f'{message}。' + self.status_help)
                self.diagnostic_label = message
        else:
            own, boss = active_slots = tuple(tuple(group) for group in slots)
            active = bool(own or boss)
            layout_changed = active_slots != self.active_slots
            self.active_slots = active_slots
            message = self.status_text
            if message.startswith('实时观测'):
                if own and boss:
                    message = '实时观测'
                elif active:
                    message = ('暂无生效 Buff' if self.selection.presets or self.selection.custom_ids
                               else '实时观测 · Boss') if boss else '实时观测 · 仅本人'
                elif self.selection.presets or self.selection.custom_ids:
                    message = '暂无生效 Buff'
                else:
                    message = '暂无生效 Debuff'
            if not self.selection.enabled:
                message = '未选择 Buff'
            # Retain the established single diagnostic label; the section labels
            # below are presentation-only and do not change the archive schema.
            header_status = '实时观测' if active else message
            self.status.set_full_text(header_status)
            if message != self.diagnostic_label:
                self.status.setToolTip(f'{message}。' + self.status_help)
                self.diagnostic_label = message
            for section, group, state, watched, empty, unselected in zip(
                    self.sections, active_slots, self.reader.section_statuses,
                    (bool(self.selection.presets or self.selection.custom_ids), bool(self.selection.boss_watch_ids)),
                    ('暂无生效 Buff', '暂无生效 Debuff'), ('未选择 Buff', '未选择 Debuff')):
                status = (state or self.status_text) if watched else unselected
                if status.startswith('实时观测') and not group:
                    status = empty
                section.set_status(status, len(group))
        if layout_changed:
            # Effect changes only reflow the fixed content area. They do not
            # renegotiate the frame or docking position on the first tick.
            self._layout_sections(self.body.width(), self.body.height())
        # New effects enter at their final grid size, without first showing
        # each card at the geometry left by the previous pull.
        for card in reveal:
            card.show()
        if timed and self.isVisible():
            if not self.countdown_timer.isActive():
                self.countdown_timer.start()
        else:
            self.countdown_timer.stop()
        # The layout changes only on visible slot changes (not per countdown).

    def diagnostic_state(self, latest, session, start_ms):
        from yylogs.overlay_diagnostics import buff_state, window_state
        window = window_state(self)
        options = {'selection_pending': self.selection_sync_pending}
        if window != 'visible':
            return buff_state(window, selection=self.selection, **options)
        evidence = self.reader.display_evidence
        source = self.reader.display_source
        own, boss = [], []
        for slot, row in self.rows.items():
            card = self.cards.get(slot)
            if card is not None and card.isVisible():
                (boss if card.is_boss else own).append(row['id'])
        if source and source[:2] != (latest, session):
            # Preserve what Qt was showing, but don't credit the old snapshot
            # to the new decoder session.
            evidence, source = {'snapshot': 'different_session'}, None
        return buff_state(window, self.diagnostic_label, self.selection, evidence=evidence,
                          shown_self=own, shown_boss=boss, before_pull=source[2] < start_ms if source else None,
                          **options)

    def _grid_metrics(self, width):
        gap = max(1, round(2 / self.pixel_ratio))
        columns = max(1, (width + gap) // (max(1, floor(26 / self.pixel_ratio)) + gap))
        return gap, columns, max(8, round(15 / self.pixel_ratio))

    def _minimum_grid_height(self, width):
        # Reserve enough room for the supported card count up front, without
        # resizing when a different selection or active effect set arrives.
        gap, columns, min_cell = self._grid_metrics(width)
        if self._single_panel:
            section = self.sections[0]
            count = (len(BUFF_SLOTS) + MAX_CUSTOM_BUFFS if self.panel == 'own'
                     else MAX_BOSS_DEBUFFS)
            rows = (count + columns - 1) // columns
            cards_height = section.box.spacing() + rows * min_cell + (rows - 1) * gap if rows else 0
            return section.heading_height + cards_height
        divider = 2 * self.sections_layout.spacing() + self.rule.height()
        counts = (len(BUFF_SLOTS) + MAX_CUSTOM_BUFFS, MAX_BOSS_DEBUFFS)
        minimum = []
        for section, count in zip(self.sections, counts):
            rows = (count + columns - 1) // columns
            cards_height = section.box.spacing() + rows * min_cell + (rows - 1) * gap if rows else 0
            minimum.append(section.heading_height + cards_height)
        return 2 * max(minimum) + divider

    def _layout_sections(self, width, content_height):
        gap, columns, min_cell = self._grid_metrics(width)
        if self._single_panel:
            section, slots = self.sections[0], self.active_slots[0]
            rows = 0
            heading = section.heading_height + (section.box.spacing() if slots else 0)
            available = content_height - heading
            if slots:
                options = []
                min_rows = (len(slots) + columns - 1) // columns
                for n in range(min_rows, len(slots) + 1):
                    row = (available - (n - 1) * gap) // n
                    if row < min_cell:
                        break
                    cols = (len(slots) + n - 1) // n
                    cell = (width - (cols - 1) * gap) // cols
                    score = min(cell * self.pixel_ratio / 62, row * self.pixel_ratio / 32)
                    options.append((score, -n))
                rows = -max(options)[1]
            section.setFixedHeight(content_height)
            section.place_cards(tuple(self.cards[slot] for slot in slots), width, available, rows, gap)
            return
        divider = 2 * self.sections_layout.spacing() + self.rule.height()
        half, extra = divmod(content_height - divider, 2)
        for section, slots, height in zip(self.sections, self.active_slots, (half, half + extra)):
            rows = 0
            heading = section.heading_height + (section.box.spacing() if slots else 0)
            available = height - heading
            if slots:
                options = []
                min_rows = (len(slots) + columns - 1) // columns
                for n in range(min_rows, len(slots) + 1):
                    row = (available - (n - 1) * gap) // n
                    if row < min_cell:
                        break
                    cols = (len(slots) + n - 1) // n
                    cell = (width - (cols - 1) * gap) // cols
                    score = min(cell * self.pixel_ratio / 62, row * self.pixel_ratio / 32)
                    options.append((score, -n))
                rows = -max(options)[1]
            section.setFixedHeight(height)
            section.place_cards(tuple(self.cards[slot] for slot in slots), width, available, rows, gap)

    def open_picker(self, *, owner=None, anchor=None):
        if self.picker is not None:
            self.picker.show()
            self.picker.raise_()
            self.picker.activateWindow()
            return
        from yylogs.buff_monitor_picker import BuffMonitorPicker
        picker = BuffMonitorPicker(self.selection, self.theme_palette, self.apply_selection, owner or self)
        self.picker = picker
        picker.finished.connect(self._close_picker)
        target = anchor or self.select_button
        if target.screen() is not None:
            picker.setScreen(target.screen())
        picker.show()
        if target.screen() is not None:
            frame = picker.frameGeometry()
            point = target.mapToGlobal(QPoint(0, target.height() + 6))
            bounds = target.screen().availableGeometry()
            picker.move(CaptureFloatingWindow.clamp_position(point, bounds, frame.size()))
        picker.raise_()
        picker.activateWindow()
        picker.query.setFocus(Qt.OtherFocusReason)

    def _close_picker(self, *_):
        self.picker = None

    def close_picker(self):
        if self.picker is not None:
            self.picker.reject()

    def apply_selection(self, selection):
        old = self.selection
        if self.preferences_path is not None and selection != old:
            selection.save(self.preferences_path)
        self.selection = self.reader.selection = selection
        if (not self.selection_sync_pending and
                (selection.presets, selection.custom_ids, selection.boss_ids, selection.boss_presets)
                == (old.presets, old.custom_ids, old.boss_ids, old.boss_presets)):
            self._apply_card_colors()
            self.selection_changed.emit(selection)
            return  # No change to the watch list, reader, layout, or capture.
        state, folder = self.controller.status.get('state'), self.controller.folder
        changed_ids = (selection.custom_ids, selection.boss_watch_ids) != (old.custom_ids, old.boss_watch_ids)
        if ((changed_ids or self.selection_sync_pending)
                and folder and state in ('preparing', 'recording')):
            try:
                selection.write_capture_selection(folder)
            except (OSError, ValueError):
                self.selection_sync_pending = True
            else:
                self.selection_sync_pending = False
        else:
            self.selection_sync_pending = False
        if changed_ids:
            self.name_job = request_buff_names() if selection.custom_ids or selection.boss_watch_ids else None
            self._build_cards()
            self._refresh_scale_layout()
        else:
            self._apply_card_colors()
        self.refresh()
        self.selection_changed.emit(selection)
        if self.selection_sync_pending:
            # Leave the dialog open so the same selection can be retried.
            raise ValueError('设置已保存，但当前采集未能更新自选 ID')

    def adopt_selection(self, selection, *, sync_pending=False):
        """Mirror a selection saved by the sibling split window, without rewriting capture."""
        old = self.selection
        if selection == old:
            self.selection_sync_pending = sync_pending
            return
        self.selection = self.reader.selection = selection
        self.selection_sync_pending = sync_pending
        if (selection.custom_ids, selection.boss_watch_ids) != (old.custom_ids, old.boss_watch_ids):
            self.name_job = request_buff_names() if selection.custom_ids or selection.boss_watch_ids else None
            self._build_cards()
            self._refresh_scale_layout()
        else:
            self._apply_card_colors()
        self.refresh()

    def bind_meter(self, meter):
        self.meter = meter
        meter.installEventFilter(self)

    def eventFilter(self, watched, event):
        if (watched is self.meter and self.isVisible()
                and event.type() in (QEvent.Move, QEvent.Resize, QEvent.Show, QEvent.Hide,
                                     QEvent.ScreenChangeInternal, QEvent.DevicePixelRatioChange)):
            self._queue_position()
        return super().eventFilter(watched, event)

    def _queue_position(self):
        # Move/resize/show and layout notifications can arrive together.
        if not self.position_timer.isActive():
            self.position_timer.start()

    def show_on_desktop(self):
        screen = self._placement_screen()
        if screen is not None and screen != self.screen():
            self.setScreen(screen)
        self._position_overlay()
        self.placed = True
        previous = QApplication.activeWindow()
        self.show()
        # ``WA_ShowWithoutActivating`` is honored by native windows, but some
        # Qt backends (notably the offscreen test backend) still make the tool
        # window active.  Restore the workbench's focus without touching the
        # overlay's visibility or click-through state.
        if previous is not None and previous is not self and previous.isVisible():
            previous.raise_()
            previous.activateWindow()

    def _visible_meter(self):
        if self.meter is not None and self.meter.isVisible():
            return self.meter
        return None

    def _placement_screen(self):
        if self.manual_position is not None:
            return QGuiApplication.screenAt(self.manual_position) or self.screen() or QGuiApplication.primaryScreen()
        meter = self._visible_meter()
        return (meter.screen() if meter is not None else self.screen()) or QGuiApplication.primaryScreen()

    def _load_manual_position(self):
        if self.preferences_path is None:
            return None
        from yylogs.observation_preferences import preferences
        try:
            value = preferences({'_ui_preferences_path': self.preferences_path}).get(self.position_preference)
        except (OSError, ValueError, TypeError, RecursionError):
            return None
        if (not isinstance(value, (list, tuple)) or len(value) != 2
                or any(type(coordinate) is not int
                       or abs(coordinate) > MAX_SAVED_COORDINATE for coordinate in value)):
            return None
        return QPoint(*value)

    def _save_manual_position(self):
        if self.preferences_path is None or self.manual_position is None:
            return
        from yylogs.observation_preferences import save_preference
        point = self.manual_position
        if any(abs(coordinate) > MAX_SAVED_COORDINATE for coordinate in (point.x(), point.y())):
            return
        try:
            save_preference({'_ui_preferences_path': self.preferences_path},
                            self.position_preference, [point.x(), point.y()])
        except (OSError, ValueError, TypeError, RecursionError):
            pass

    def _make_room_beside_meter(self, meter, size, work, gap, screen, manual):
        """When a fixed Buff frame cannot dock, adapt the DPS frame instead."""
        if meter.drag_offset is not None or meter.resize_grip.resize_origin is not None:
            return
        main = meter.frameGeometry()
        rows = meter.party.rowCount()
        header = meter.party.horizontalHeader().height()
        chrome = main.height() - meter.meter.height()
        min_height = chrome + meter.empty.fontMetrics().height() + 4
        tight_height = (chrome + header + rows * (meter.party.fontMetrics().height() + 2)
                        if rows else min_height)
        min_width = min(main.width(), meter._minimum_content_width)
        if rows:
            min_height = chrome + header + meter.party.fontMetrics().height() + 2
        best = None
        origin = self.manual_position if manual else self.pos()
        for spacing in (gap, 0):
            for side, bounds in (
                ('below', work.adjusted(0, 0, 0, -size.height() - spacing)),
                ('above', work.adjusted(0, size.height() + spacing, 0, 0)),
                ('right', work.adjusted(0, 0, -size.width() - spacing, 0)),
                ('left', work.adjusted(size.width() + spacing, 0, 0, 0)),
            ):
                if bounds.width() < min_width or bounds.height() < min_height:
                    continue
                room = next((pane for edge, pane in _free_areas(bounds, work, spacing)
                             if edge == side and pane.width() >= size.width()
                             and pane.height() >= size.height()), None)
                if room is None:
                    continue
                destination = CaptureFloatingWindow.clamp_position(origin, room, size)
                cost = (bounds.height() < tight_height,
                        not manual and side != self._dock_side,
                        spacing == 0,
                        (destination - origin).manhattanLength())
                if best is None or cost < best[0]:
                    best = cost, side, bounds
        if best is not None:
            _, side, bounds = best
            meter._apply_geometry(screen=screen, dock_bounds=bounds)
            return side

    def _position_overlay(self, *, point=None, screen=None):
        # Keep the window under the pointer throughout a drag. Snap clear only on release.
        if point is None and self.drag_offset is not None:
            return
        screen = screen or self._placement_screen()
        if screen is None:
            return
        # A direct placement already includes any queued meter movement.
        self.position_timer.stop()
        ratio = _screen_ratio(screen)
        if self.pixel_ratio != ratio:
            self._size_cards(screen)
            self._apply_header_scale()
        work_area = screen.availableGeometry()
        margins = self.box.contentsMargins()
        h_padding = margins.left() + margins.right()
        # Use the exact same header height in the outer layout and in the
        # fixed-frame calculation; a layout minimum can exceed its size hint.
        header_height = max(self.header.minimumSize().height(), self.header.sizeHint().height())
        if self.header_widget.minimumHeight() != header_height:
            self.header_widget.setFixedHeight(header_height)
        v_padding = margins.top() + margins.bottom() + header_height + self.box.spacing()
        meter = self._visible_meter()
        manual = point is not None or self.manual_position is not None
        frame = meter.frameGeometry() if meter is not None else None
        gap = max(3, round(12 / ratio))
        area, side = work_area, None
        if frame is not None and not manual:
            anchor = meter.preferred_position()
            dock_anchor = work_area, anchor
            if dock_anchor != self._dock_anchor:
                self._dock_anchor = dock_anchor
                self._dock_side = None
                self._dock_align_end = frame.center().x() > work_area.center().x()

        min_width = self.header.minimumSize().width() + h_padding
        wanted = (self.manual_size if self.manual_size is not None else
                  QSize(self.max_overlay_width, self.max_overlay_height))

        width = max(1, min(work_area.width(), max(min_width, wanted.width())) - h_padding)
        height = max(self._minimum_grid_height(width), min(work_area.height(), wanted.height()) - v_padding)
        size = QSize(width + h_padding, height + v_padding)
        target = None
        resize_origin = self.resize_grip.resize_origin
        if point is None and resize_origin is not None:
            candidate = QRect(resize_origin, size)
            if work_area.contains(candidate) and (frame is None or not frame.intersects(candidate)):
                target = resize_origin
        sibling = self.stack_reference
        if (point is None and resize_origin is None and target is None and not manual
                and sibling is not None and sibling is not self and sibling.isVisible()
                and sibling.screen() is screen):
            sib = sibling.frameGeometry()
            for candidate in (
                QPoint(sib.left(), sib.bottom() + 1 + gap),
                QPoint(sib.left(), sib.top() - gap - size.height()),
                QPoint(sib.right() + 1 + gap, sib.top()),
                QPoint(sib.left() - gap - size.width(), sib.top()),
            ):
                rect = QRect(candidate, size)
                if not work_area.contains(rect):
                    continue
                if frame is not None and rect.intersects(frame):
                    continue
                target = candidate
                break
        if frame is not None and point is None and target is None:
            if manual:
                target = _avoid_meter_overlap(self.manual_position, size, frame, work_area, gap)
            else:
                # Placement may change, but docking must never resize the
                # Buff frame when the DPS window grows.
                options = [(edge, pane) for edge, pane in (*_free_areas(frame, work_area, gap),
                                                         *_free_areas(frame, work_area, 0))
                           if pane.width() >= size.width() and pane.height() >= size.height()]
                if options:
                    side, area = next((item for item in options if item[0] == self._dock_side), options[0])
                    if self._dock_side is None:
                        self._dock_side = side

            if target is None and side is None:
                side = self._make_room_beside_meter(meter, size, work_area, gap, screen, manual)
                if side is not None:
                    frame = meter.frameGeometry()
                    pane = next((pane for spacing in (gap, 0)
                                 for edge, pane in _free_areas(frame, work_area, spacing)
                                 if edge == side and pane.width() >= size.width()
                                 and pane.height() >= size.height()), None)
                    if pane is None:
                        side = None
                    else:
                        area = pane

        self._layout_sections(width, height)
        self.body.setFixedSize(width, height)
        self.box.activate()
        self._place_resize_grip()
        # The layout can emit a resize while it is being applied. Its final
        # size is already used below, so that resize needs no second pass.
        self.position_timer.stop()
        if manual:
            if point is not None:  # This position, not an automatic adjustment, becomes the anchor.
                self.manual_position = CaptureFloatingWindow.clamp_position(point, work_area, self.size())
            if target is None:
                target = CaptureFloatingWindow.clamp_position(self.manual_position, area, self.size())
        elif target is None:
            if side == 'right':
                point = QPoint(area.left(), frame.top())
            elif side == 'left':
                point = QPoint(area.right() - self.width() + 1, frame.top())
            elif side in ('below', 'above'):
                x = frame.right() + 1 - self.width() if self._dock_align_end else frame.left()
                y = area.top() if side == 'below' else area.bottom() - self.height() + 1
                point = QPoint(x, y)
            else:
                point = (self.pos() if self.placed else
                         work_area.topRight() + QPoint(-self.width() - 11, 12))
            target = CaptureFloatingWindow.clamp_position(point, area, self.size())
        if target != self.pos():
            self.move(target)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_resize_grip()
        if self.isVisible():
            self._queue_position()

    def _place_resize_grip(self):
        grip = self.resize_grip
        position = QPoint(self.width() - grip.width() - 3, self.height() - grip.height() - 1)
        if grip.pos() != position:
            grip.move(position)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.drag_start = event.globalPosition().toPoint()
            self.drag_offset = self.drag_start - self.pos()
            event.accept()

    def mouseMoveEvent(self, event):
        if self.drag_offset is not None and event.buttons() & Qt.LeftButton:
            point = event.globalPosition().toPoint()
            if self.drag_start is not None:
                if (point - self.drag_start).manhattanLength() < QApplication.startDragDistance():
                    event.accept()
                    return
                self.drag_start = None
            self._position_overlay(point=point - self.drag_offset, screen=QGuiApplication.screenAt(point))
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.drag_offset is not None:
            self.drag_offset = self.drag_start = None
            self._position_overlay()
            self._save_manual_position()
        super().mouseReleaseEvent(event)

    def hide_by_user(self):
        if self.picker is not None and self.picker.parentWidget() is self:
            self.picker.reject()
        self.hide()
        self.user_hidden.emit()

    def closeEvent(self, event):
        event.ignore()
        self.hide_by_user()

    def showEvent(self, event):
        super().showEvent(event)
        if self.click_through:
            set_overlay_input_transparent(self, True)
        self.refresh()
        self._queue_position()
        self.poll_timer.start()
        self.visibility_changed.emit(True)

    def hideEvent(self, event):
        self.resize_grip.finish()
        self.poll_timer.stop()
        self.countdown_timer.stop()
        self.position_timer.stop()
        self.drag_offset = self.drag_start = None
        self._save_manual_position()
        super().hideEvent(event)
        if self.meter is not None and self.meter._dock_adjusted:
            self.meter._keep_on_screen()
        self.visibility_changed.emit(False)
