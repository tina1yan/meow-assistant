"""独立自身 Buff 悬浮窗：仿 Boss Debuff 方框样式。

- 无标题栏、无关闭按钮、无进度条：只保留圆角深色底板 + 每个 Buff 一个独立方框；
- 框内居中显示名称，框正下方居中显示剩余倒计时，多层 Buff 在框右上角显示 ×N；
- 每个 Buff 独立配色，只显示当前获取到的 Buff；全部失效时整窗视觉隐藏且不拦截鼠标；
- 整窗可拖动，四个角都可缩放，位置与尺寸写入 ui_preferences.json。
"""
from __future__ import annotations

from dataclasses import replace
from math import ceil, floor, sqrt
import time

from PySide6.QtCore import (
    QEvent, QLineF, QPoint, QRect, QRectF, QSize, Qt, QThreadPool, QTimer, Signal, Slot,
)
from PySide6.QtGui import (
    QColor, QCursor, QFont, QFontMetricsF, QGuiApplication, QLinearGradient, QPainter, QPen,
)
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from yylogs import APP_DISPLAY_NAME
from yylogs.boss_resource_floating import BossResourceBar, CornerResizeGrip
from yylogs.capture_floating import (
    CaptureFloatingWindow, OverlaySnapshotRead, OverlaySnapshotResult, zzj_overlay_palette,
)
from yylogs.live_buff_monitor import (
    BUFF_SLOTS, MAX_SNAPSHOT_AGE_MS, BuffSelection, LiveBuffReader,
    boss_slot, buff_title, custom_slot, request_buff_names,
)
from yylogs.overlay_resize import (
    MAX_CONTENT_SCALE, MAX_SCALE, MIN_CONTENT_SCALE, MIN_SCALE,
    saved_content_scale, saved_window_size, set_overlay_input_transparent,
)

POSITION_PREFERENCE = 'own_buff_position'
SIZE_PREFERENCE = 'own_buff_box_size'
CONTENT_SCALE_PREFERENCE = 'own_buff_box_content_scale'
BOSS_POSITION_PREFERENCE = 'boss_debuff_box_position'
BOSS_SIZE_PREFERENCE = 'boss_debuff_box_size'
BOSS_CONTENT_SCALE_PREFERENCE = 'boss_debuff_box_content_scale'
MAX_SAVED_COORDINATE = 100000
OWN_DEFAULT_SCALE_FACTOR = 0.6
TIMING_HINT = '剩余时间按收到施加或刷新事件的时刻及同步时长估算。'

# 每个槽位的默认配色（与效果图一致，边框 / 暗玻璃底 / 顶部淡染 / 倒计时同色系）
OWN_BUFF_COLORS = {
    'qishi': '#e8a04c',
    'zengshang': '#de6a57',
    'qiangren': '#5b9be3',
    'buzhihan': '#56c0b0',
    'bengjie': '#a47edb',
    'lin': '#e07b8f',
    'drum': '#d7a44b',
    'sishi': '#6fb7e8',
    'yinyang': '#4bb5a5',
    'blood': '#d85a68',
    'pohe-control': '#6e8ee8',
    'pohe-team': '#8f7de0',
}
FALLBACK_COLORS = ('#5bb4c4', '#d39b55', '#8fbf6a', '#c678dd', '#e06c75',
                   '#61afef', '#e5c07b', '#4cb985')
QUALIFIED_GREEN = '#58c48c'
PANEL_BG = QColor(17, 21, 26, 246)
PANEL_LINE = QColor(42, 48, 56, 255)
SHADOW = QColor(0, 0, 0, 78)


def _blend(base, target, weight):
    """Return target*weight + base*(1-weight) as an RGB QColor."""
    return QColor(
        max(0, min(255, round(base.red() * (1 - weight) + target.red() * weight))),
        max(0, min(255, round(base.green() * (1 - weight) + target.green() * weight))),
        max(0, min(255, round(base.blue() * (1 - weight) + target.blue() * weight))),
    )


def _scheme(base_hex):
    base = QColor(base_hex)
    if not base.isValid():
        base = QColor('#61afef')
    border = QColor(base)
    border.setAlpha(190)
    wash = QColor(base)
    wash.setAlpha(56)
    timer = _blend(base, QColor('#ffffff'), 0.22)
    name = _blend(base, QColor('#ffffff'), 0.88)
    return {
        'base': base, 'border': border, 'wash': wash,
        'top': _blend(base, QColor('#1b1e24'), 0.82),
        'mid': _blend(base, QColor('#14181d'), 0.88),
        'bottom': _blend(base, QColor('#0d1014'), 0.93),
        'name': name, 'timer': timer,
    }


class OwnBuffFloatingWindow(QWidget):
    visibility_changed = Signal(bool)
    user_hidden = Signal()
    selection_changed = Signal(object)

    def __init__(self, controller, parent=None, *, preferences_path=None, theme_palette=None, panel='own'):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowDoesNotAcceptFocus)
        self.panel = 'boss' if panel == 'boss' else 'own'
        if self.panel == 'boss':
            self.position_preference = BOSS_POSITION_PREFERENCE
            self.size_preference = BOSS_SIZE_PREFERENCE
            self.content_scale_preference = BOSS_CONTENT_SCALE_PREFERENCE
            self.panel_title = 'Boss Debuff'
            self.setAccessibleName('Boss Debuff 悬浮窗')
        else:
            self.position_preference = POSITION_PREFERENCE
            self.size_preference = SIZE_PREFERENCE
            self.content_scale_preference = CONTENT_SCALE_PREFERENCE
            self.panel_title = '自身 Buff'
            self.setAccessibleName('自身 Buff 悬浮窗')
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        if parent is not None:
            parent.destroyed.connect(self.deleteLater)
        self.setWindowTitle(f'{APP_DISPLAY_NAME} · {self.panel_title}')
        self.controller = controller
        self.preferences_path = preferences_path
        self.selection = BuffSelection.load(preferences_path)
        self.reader = LiveBuffReader(preferences_path, self._reader_selection(self.selection))
        self._snapshot_pending = False
        self._display_scope = None
        self._snapshot_result = OverlaySnapshotResult()
        self._snapshot_result.ready.connect(self._snapshot_ready, Qt.QueuedConnection)
        self.picker = None
        self.names = {}
        self.name_job = (request_buff_names()
                         if (self.selection.boss_watch_ids if self.panel == 'boss'
                             else self.selection.custom_ids) else None)
        self.selection_sync_pending = False
        self.status_text = '未采集'
        self.diagnostic_label = None
        self.rows = {}
        self._active = []
        self._rendered_slots = ()
        self.scale = 100
        self.content_percent = 100
        self.pixel_ratio = 1.0
        self.theme_palette = zzj_overlay_palette(theme_palette if theme_palette is not None else {'panel': '#11151a'})
        self.drag_offset = None
        self.drag_start = None
        self.placed = False
        self.manual_position = self._load_manual_position()
        from yylogs.observation_preferences import preferences
        saved = preferences({'_ui_preferences_path': preferences_path})
        self.manual_size = saved_window_size(saved.get(self.size_preference))
        self._manual_content_percent = (
            saved_content_scale(saved.get(self.content_scale_preference), None)
            if self.manual_size is not None else None)
        self.meter = None
        self.reference = None
        self.click_through = False
        self._user_opacity = 1.0
        self._empty_hidden = None
        self._resize_screen = None
        self._corner_changed = False
        self._resize_context_size = None
        self._scheme_cache = {}

        # Hidden compatibility control for existing callers/tests; never rendered.
        self.close_button = QPushButton(self)
        self.close_button.hide()
        self.close_button.clicked.connect(self.hide_by_user)
        self.cards = {}

        self._grips = {corner: CornerResizeGrip(corner, self)
                       for corner in ('tl', 'tr', 'bl', 'br')}
        for grip in self._grips.values():
            grip.set_theme(self.theme_palette)

        self.poll_timer = QTimer(self)
        self.poll_timer.setInterval(250)
        self.poll_timer.timeout.connect(self._poll_snapshot)
        self.countdown_timer = QTimer(self)
        self.countdown_timer.setInterval(33)
        self.countdown_timer.setTimerType(Qt.PreciseTimer)
        self.countdown_timer.timeout.connect(self.render_countdown)
        self.adjust_mode = False
        self.adjust_timer = QTimer(self)
        self.adjust_timer.setSingleShot(True)
        self.adjust_timer.timeout.connect(self._end_adjust_timeout)

        self._build_watch_slots()
        self._refresh_scale_layout()
        self.apply_theme(theme_palette if theme_palette is not None else None)
        self.render_countdown()

    # ── scale / size preferences ─────────────────────────────────────────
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
        default_percent = max(MIN_CONTENT_SCALE,
                              min(MAX_CONTENT_SCALE, round(self.scale * OWN_DEFAULT_SCALE_FACTOR)))
        self.content_percent = self._manual_content_percent or default_percent
        self._sync_geometry()
        self._position_grips()
        self.update()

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

    # ── picker / selection ───────────────────────────────────────────────
    def _reader_selection(self, selection):
        if self.panel == 'boss':
            return replace(selection, presets=(), custom_ids=())
        return selection

    @property
    def _watched(self):
        if self.panel == 'boss':
            return bool(self.selection.boss_watch_ids)
        return bool(self.selection.presets or self.selection.custom_ids)

    @property
    def _unselected_text(self):
        return '未选择 Debuff' if self.panel == 'boss' else '未选择 Buff'

    @property
    def _empty_text(self):
        return '暂无生效 Debuff' if self.panel == 'boss' else '暂无生效 Buff'

    def _build_watch_slots(self):
        if self.panel == 'boss':
            slots = []
            for buff_id in self.selection.boss_watch_ids:
                slot = boss_slot(buff_id)
                if slot not in slots:
                    slots.append(slot)
            self.cards = {slot: True for slot in slots}
            self._slot_order = tuple(slots)
            return
        slots = list(BUFF_SLOTS)
        for buff_id in self.selection.custom_ids:
            slot = custom_slot(buff_id)
            if slot not in slots:
                slots.append(slot)
        self.cards = {slot: True for slot in slots}
        self._slot_order = tuple(slots)

    def _refresh_names(self):
        if self.name_job is not None and self.name_job.done():
            self.names, _ = self.name_job.result()
            self.name_job = None
            self._build_watch_slots()
            self._refresh_scale_layout()

    def _display_name(self, slot, row):
        if self.panel == 'boss':
            if slot.startswith('boss:'):
                try:
                    buff_id = int(slot.split(':', 1)[1])
                except ValueError:
                    buff_id = None
                if buff_id is not None:
                    name = buff_title(buff_id, self.names, boss=True)
                    if name:
                        return name
            return str(row.get('name') or slot)
        if slot in BUFF_SLOTS:
            return BUFF_SLOTS[slot][0]
        if slot.startswith('custom:'):
            try:
                buff_id = int(slot.split(':', 1)[1])
            except ValueError:
                buff_id = None
            if buff_id is not None:
                return buff_title(buff_id, self.names)
        return str(row.get('name') or slot)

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
        target = anchor or self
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
        self.selection = selection
        self.reader.selection = self._reader_selection(selection)
        if (not self.selection_sync_pending and
                (selection.presets, selection.custom_ids, selection.boss_ids, selection.boss_presets)
                == (old.presets, old.custom_ids, old.boss_ids, old.boss_presets)):
            self.selection_changed.emit(selection)
            self.update()
            return
        state, folder = self.controller.status.get('state'), self.controller.folder
        changed_ids = ((selection.boss_watch_ids != old.boss_watch_ids) if self.panel == 'boss'
                       else ((selection.custom_ids, selection.boss_watch_ids)
                             != (old.custom_ids, old.boss_watch_ids)))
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
        wants_names = selection.boss_watch_ids if self.panel == 'boss' else selection.custom_ids
        if changed_ids:
            self.name_job = request_buff_names() if wants_names else None
        self._build_watch_slots()
        self._refresh_scale_layout()
        self.refresh()
        self.selection_changed.emit(selection)
        if self.selection_sync_pending:
            raise ValueError('设置已保存，但当前采集未能更新自选 ID')

    def adopt_selection(self, selection, *, sync_pending=False):
        old = self.selection
        if selection == old:
            self.reader.selection = self._reader_selection(selection)
            self.selection_sync_pending = sync_pending
            return
        self.selection = selection
        self.reader.selection = self._reader_selection(selection)
        self.selection_sync_pending = sync_pending
        if self.panel == 'boss':
            changed_ids = selection.boss_watch_ids != old.boss_watch_ids
            wants_names = selection.boss_watch_ids
        else:
            changed_ids = ((selection.custom_ids, selection.boss_watch_ids)
                           != (old.custom_ids, old.boss_watch_ids))
            wants_names = selection.custom_ids
        if changed_ids:
            self.name_job = request_buff_names() if wants_names else None
        self._build_watch_slots()
        self._refresh_scale_layout()
        self.refresh()

    # ── snapshot polling ─────────────────────────────────────────────────
    def _snapshot_scope(self):
        state = self.controller.status.get('state')
        if state in ('preparing', 'recording') and self.controller.folder is not None:
            return self.controller.folder, 'recording'
        return None, 'stopping' if state == 'stopping' else 'idle'

    def refresh(self):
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

    def _section_status(self, active):
        watched = self._watched
        empty = self._empty_text
        unselected = self._unselected_text
        statuses = getattr(self.reader, 'section_statuses', ()) or ()
        if self.panel == 'boss':
            state = statuses[1] if len(statuses) > 1 else None
        else:
            state = statuses[0] if statuses else None
        status = (state or self.status_text) if watched else unselected
        if status.startswith('实时观测') and not active:
            status = empty
        return status

    def render_countdown(self, now=None):
        now = time.time() * 1000 if now is None else now
        active = []
        for slot in getattr(self, '_slot_order', ()):
            row = self.rows.get(slot)
            if row is not None and (row['expires'] is None or now < row['expires']):
                active.append((slot, row))
        self._active = active
        if active and self.adjust_mode:
            self.end_adjust_mode()
        self._rendered_slots = tuple(slot for slot, _ in active)
        status = self._section_status(active)
        self.diagnostic_label = self._unselected_text if not self._watched else status
        self.setToolTip(f'{self.panel_title} · {self.diagnostic_label}')
        self._apply_visual_hidden(not active and not self.adjust_mode)
        if active or self.adjust_mode:
            self._sync_geometry()
        timed = any(row.get('expires') is not None for _, row in active)
        if timed and self.isVisible():
            if not self.countdown_timer.isActive():
                self.countdown_timer.start()
        else:
            self.countdown_timer.stop()
        self.update()

    def diagnostic_state(self, latest, session, start_ms):
        from yylogs.overlay_diagnostics import buff_state, window_state
        window = window_state(self)
        options = {'selection_pending': self.selection_sync_pending}
        if window != 'visible':
            return buff_state(window, selection=self.selection, **options)
        evidence = self.reader.display_evidence
        source = self.reader.display_source
        if self.panel == 'boss':
            boss = [row['id'] for slot, row in self.rows.items()
                    if slot.startswith('boss:') and slot in self._rendered_slots]
            shown_self, shown_boss = [], boss
        else:
            shown_self = [row['id'] for slot, row in self.rows.items()
                          if not slot.startswith('boss:') and slot in self._rendered_slots]
            shown_boss = []
        if source and source[:2] != (latest, session):
            evidence, source = {'snapshot': 'different_session'}, None
        return buff_state(window, self.diagnostic_label, self.selection, evidence=evidence,
                          shown_self=shown_self, shown_boss=shown_boss,
                          before_pull=source[2] < start_ms if source else None, **options)

    # ── geometry / layout ────────────────────────────────────────────────
    def _metrics(self):
        s = max(0.2, self.content_percent / 100.0)
        return {
            's': s,
            'pad_x': max(4, round(28 * s)),
            'pad_top': max(4, round(24 * s)),
            'pad_bottom': max(4, round(22 * s)),
            'box_h': max(18, round(62 * s)),
            'timer_gap': max(2, round(12 * s)),
            'timer_h': max(17, round(24 * s)),
            'col_gap': max(4, round(22 * s)),
            'row_gap': max(4, round(18 * s)),
            'radius': max(2.0, round(9 * s)),
            'pad_text': max(6, round(14 * s)),
        }

    def _name_px(self, s):
        return max(15, round(20 * s))

    def _timer_px(self, s):
        return max(14, round(20 * s))

    def _badge_px(self, s):
        return max(11, round(13 * s))

    def _font(self, px, weight=QFont.Weight.DemiBold, family='Microsoft YaHei UI'):
        font = QFont(family)
        font.setPixelSize(max(1, round(px)))
        font.setWeight(weight)
        return font

    def _fit_font(self, text, max_width, px, weight, family):
        size = max(1, round(px))
        font = self._font(size, weight, family)
        for _ in range(18):
            metrics = QFontMetricsF(font)
            if metrics.horizontalAdvance(text) <= max_width or size <= 8:
                break
            size -= 1
            font = self._font(size, weight, family)
        return font

    def _scheme_for(self, slot, row):
        if self.panel == 'boss':
            return BossResourceBar._debuff_scheme(row)
        custom = dict(self.selection.colors).get(slot)
        if slot == 'blood' and row.get('healing_qualified') is True:
            base_hex = QUALIFIED_GREEN
        else:
            base_hex = custom or OWN_BUFF_COLORS.get(slot)
            if not base_hex:
                if slot.startswith('custom:'):
                    try:
                        seed = int(slot.split(':', 1)[1])
                    except ValueError:
                        seed = sum(ord(ch) for ch in slot)
                else:
                    seed = sum(ord(ch) for ch in slot)
                base_hex = FALLBACK_COLORS[abs(seed) % len(FALLBACK_COLORS)]
        if base_hex not in self._scheme_cache:
            self._scheme_cache[base_hex] = _scheme(base_hex)
        return self._scheme_cache[base_hex]

    def _compute_layout(self, width=None):
        m = self._metrics()
        s = m['s']
        width = float(max(1, self.width() if width is None else width))
        inner_left = m['pad_x']
        x = inner_left
        y = float(m['pad_top'])
        row_height = m['box_h'] + m['timer_gap'] + m['timer_h']
        items = []
        max_right = x
        name_font = self._font(self._name_px(s), QFont.Weight.DemiBold)
        name_metrics = QFontMetricsF(name_font)
        min_box_w = max(24, round(88 * s))
        for index, (slot, row) in enumerate(self._active):
            name = self._display_name(slot, row)
            box_w = max(min_box_w, ceil(name_metrics.horizontalAdvance(name))
                        + 2 * m['pad_text'] + max(0, round(8 * s)))
            if x > inner_left and x + box_w > width - m['pad_x'] + 0.5:
                x = float(inner_left)
                y += row_height + m['row_gap']
            box = QRectF(x, y, box_w, m['box_h'])
            timer = QRectF(x, box.bottom() + m['timer_gap'], box_w, m['timer_h'])
            expires = row.get('expires')
            remaining = None if expires is None else max(0.0, (expires - float(self._now_ms)) / 1000.0)
            items.append({'slot': slot, 'row': row, 'name': name, 'box': box, 'timer': timer,
                          'remaining': remaining, 'scheme': self._scheme_for(slot, row)})
            x += box_w + m['col_gap']
            max_right = max(max_right, x - m['col_gap'])
        rows = 0 if not items else int((items[-1]['box'].top() - m['pad_top']) //
                                       max(1.0, row_height + m['row_gap'])) + 1
        content_h = (m['pad_top'] + rows * row_height + max(0, rows - 1) * m['row_gap'] + m['pad_bottom']) if items else 0
        single_w = (max_right + m['pad_x']) if items else 0
        return {'items': items, 'metrics': m, 'single_width': single_w,
                'height': content_h, 'rows': rows}

    @property
    def _now_ms(self):
        return time.time() * 1000.0

    def _target_size(self):
        m = self._metrics()
        if self.manual_size is not None:
            width = max(80, self.manual_size.width())
            height = max(40, self.manual_size.height())
        else:
            if self._active:
                probe = self._compute_layout(width=100000)
                natural = max(80, int(ceil(probe['single_width'])))
                max_w = max(140, round(660 * m['s']))
                width = min(natural, max_w)
                probe2 = self._compute_layout(width=width)
                width = max(width, min(natural, max_w))
                height = max(40, int(ceil(probe2['height'])))
            else:
                width = max(140, round(560 * m['s']))
                height = max(60, round(140 * m['s']))
        if self._active:
            layout = self._compute_layout(width=width)
            needed = max(40, int(ceil(layout['height'])))
            if self.manual_size is not None:
                height = max(height, needed)
            else:
                height = needed
        return QSize(max(40, int(round(width))), max(30, int(round(height))))

    def _sync_geometry(self):
        size = self._target_size()
        if self.size() != size:
            self.resize(size)
        self._position_grips()
        if self.isVisible() and not self._empty_hidden:
            self._clamp_to_screen()

    def _position_grips(self):
        size = 18
        w, h = self.width(), self.height()
        positions = {
            'tl': QPoint(0, 0),
            'tr': QPoint(max(0, w - size), 0),
            'bl': QPoint(0, max(0, h - size)),
            'br': QPoint(max(0, w - size), max(0, h - size)),
        }
        for corner, grip in self._grips.items():
            if grip.size() != QSize(size, size):
                grip.setFixedSize(size, size)
            if grip.pos() != positions[corner]:
                grip.move(positions[corner])
            grip.raise_()

    def _clamp_to_screen(self):
        screen = QGuiApplication.screenAt(self.frameGeometry().center()) or self.screen() or QGuiApplication.primaryScreen()
        if screen is None:
            return
        bounds = screen.availableGeometry()
        point = CaptureFloatingWindow.clamp_position(self.pos(), bounds, self.size())
        if point != self.pos():
            self.move(point)

    # ── four-corner resize (CornerResizeGrip contract) ───────────────────
    def begin_corner_resize(self, corner):
        self.drag_offset = None
        self._corner_changed = False
        self._resize_screen = (QGuiApplication.screenAt(QCursor.pos())
                               or self.screen() or QGuiApplication.primaryScreen())

    def resize_from_corner(self, corner, point, drag):
        start_global, start_rect, start_percent = drag
        screen = self._resize_screen or QGuiApplication.screenAt(point) or self.screen() or QGuiApplication.primaryScreen()
        bounds = screen.availableGeometry() if screen is not None else None
        s = max(0.2, start_percent / 100.0)
        min_w = max(120, round(180 * s))
        min_h = max(60, round(86 * s))
        dx = point.x() - start_global.x()
        dy = point.y() - start_global.y()
        rect = QRect(start_rect)
        if corner in ('tl', 'bl'):
            left = min(start_rect.left() + dx, start_rect.right() + 1 - min_w)
            if bounds is not None:
                left = max(left, bounds.left())
            rect.setLeft(left)
        else:
            right = max(start_rect.right() + dx, start_rect.left() + min_w - 1)
            if bounds is not None:
                right = min(right, bounds.right())
            rect.setRight(right)
        if corner in ('tl', 'tr'):
            top = min(start_rect.top() + dy, start_rect.bottom() + 1 - min_h)
            if bounds is not None:
                top = max(top, bounds.top())
            rect.setTop(top)
        else:
            bottom = max(start_rect.bottom() + dy, start_rect.top() + min_h - 1)
            if bounds is not None:
                bottom = min(bottom, bounds.bottom())
            rect.setBottom(bottom)
        if rect.size().isEmpty():
            return
        start_size = start_rect.size()
        area_ratio = sqrt(max(1, rect.width() * rect.height()) /
                          max(1, start_size.width() * start_size.height()))
        percent = max(MIN_CONTENT_SCALE, min(MAX_CONTENT_SCALE,
                                            round(start_percent * area_ratio)))
        self.manual_size = QSize(rect.width(), rect.height())
        self._manual_content_percent = self.content_percent = percent
        if self.geometry() != rect:
            self.setGeometry(rect)
            self._corner_changed = True
        self._position_grips()
        self._clamp_to_screen()
        self.update()

    def finish_corner_resize(self):
        self._resize_screen = None
        if self._corner_changed:
            if self.manual_size is not None:
                self.manual_size = QSize(self.width(), self.height())
            self.manual_position = QPoint(self.pos())
            self._save_manual_size()
            self._save_manual_position()
            if self.adjust_mode and not self._active:
                self._arm_adjust_timeout(2500)
        self._corner_changed = False

    def reset_size(self):
        self.manual_size = None
        self._manual_content_percent = None
        self._refresh_scale_layout()
        self._save_manual_size()
        self._clamp_to_screen()

    # ── input transparency / theme / opacity ────────────────────────────
    def set_opacity(self, percent):
        self._user_opacity = max(0.0, min(1.0, float(percent) / 100.0))
        if not self._empty_hidden:
            self.setWindowOpacity(self._user_opacity)

    def set_click_through(self, enabled):
        enabled = bool(enabled)
        if self.click_through == enabled:
            return
        self.click_through = enabled
        for grip in self._grips.values():
            grip.finish()
            grip.setEnabled((not enabled or self.adjust_mode) and not self._empty_hidden)
        self.drag_offset = self.drag_start = None
        if not self._empty_hidden:
            set_overlay_input_transparent(self, enabled and not self.adjust_mode)

    def apply_theme(self, palette):
        self.theme_palette = zzj_overlay_palette(palette if palette is not None else self.theme_palette)
        for grip in self._grips.values():
            grip.set_theme(self.theme_palette)
        if self.picker is not None:
            self.picker.apply_theme(self.theme_palette)
        self.update()

    def _apply_visual_hidden(self, hidden, force=False):
        hidden = bool(hidden)
        if self._empty_hidden == hidden and not force:
            return
        self._empty_hidden = hidden
        if hidden:
            self.setWindowOpacity(0.0)
            set_overlay_input_transparent(self, True)
            for grip in self._grips.values():
                grip.finish()
                grip.setEnabled(False)
        else:
            self.setWindowOpacity(self._user_opacity)
            set_overlay_input_transparent(self, self.click_through and not self.adjust_mode)
            for grip in self._grips.values():
                grip.setEnabled(not self.click_through or self.adjust_mode)
            if self.isVisible():
                self._position_overlay()
            self.raise_()

    def _arm_adjust_timeout(self, ms=10000):
        if self.adjust_mode:
            self.adjust_timer.start(max(800, int(ms)))

    def begin_adjust_mode(self, seconds=10):
        """临时显示可拖动的占位边框；没有 Buff 也能调位置和大小。"""
        if not self.isVisible():
            self.show_on_desktop()
        self.adjust_mode = True
        self._empty_hidden = None  # force visual state re-apply
        self._apply_visual_hidden(False, force=True)
        self._sync_geometry()
        self._position_overlay()
        self.raise_()
        self._arm_adjust_timeout(int(seconds * 1000))
        self.update()

    def end_adjust_mode(self):
        if not self.adjust_mode:
            return
        self.adjust_mode = False
        self.adjust_timer.stop()
        self._empty_hidden = None
        self._apply_visual_hidden(not self._active, force=True)
        self.update()

    def _end_adjust_timeout(self):
        if not self.adjust_mode:
            return
        if self._interaction_active():
            self._arm_adjust_timeout(3000)
            return
        self.end_adjust_mode()

    def _interaction_active(self):
        return (self.drag_offset is not None or self._resize_screen is not None
                or any(grip._drag is not None for grip in self._grips.values()))

    # ── painting ─────────────────────────────────────────────────────────
    def paintEvent(self, event):
        if self._empty_hidden or (not self._active and not self.adjust_mode):
            return
        if not self._active:
            self._paint_adjust_guide()
            return
        layout = self._compute_layout()
        m = layout['metrics']
        s = m['s']
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing, True)
            rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
            panel_radius = max(4.0, round(16 * s))
            painter.setPen(QPen(PANEL_LINE, max(1.0, 1.6 * s)))
            painter.setBrush(PANEL_BG)
            painter.drawRoundedRect(rect, panel_radius, panel_radius)
            # soft top inner highlight
            painter.setPen(QPen(QColor(255, 255, 255, 18), 1))
            painter.drawLine(QLineF(rect.left() + panel_radius, rect.top() + 1.5,
                                    rect.right() - panel_radius, rect.top() + 1.5))
            for item in layout['items']:
                self._paint_box(painter, item, m, s)

    def _paint_adjust_guide(self):
        """无 Buff 摆放模式：显示可拖动边框与操作提示，超时自动隐藏。"""
        m = self._metrics()
        s = m['s']
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing, True)
            rect = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
            radius = max(6.0, round(16 * s))
            painter.setBrush(QColor(17, 21, 26, 214))
            pen = QPen(QColor(232, 189, 105, 215), max(1.4, 1.7 * s))
            pen.setStyle(Qt.DashLine)
            painter.setPen(pen)
            painter.drawRoundedRect(rect, radius, radius)
            narrow = rect.width() < 360 * s
            title_px = max(16, round(16 * s))
            hint_px = max(13, round(12.5 * s))
            title_text = self.panel_title if rect.width() < 190 * s else f'{self.panel_title} 悬浮窗'
            title_y = rect.center().y() - (36 if narrow else 20)
            title_font = self._fit_font(title_text, max(24.0, rect.width() - 20), title_px,
                                        QFont.Weight.DemiBold, 'Microsoft YaHei UI')
            self._draw_text(painter, QRectF(rect.left() + 10, title_y,
                                            rect.width() - 20, 24),
                            Qt.AlignCenter, title_text, QColor('#efd192'), title_font)
            if narrow:
                for line, offset in (('按住拖动移动 · 拖四角缩放', 7), ('双击角落恢复默认', 27)):
                    line_font = self._fit_font(line, max(24.0, rect.width() - 18), hint_px,
                                               QFont.Weight.Medium, 'Microsoft YaHei UI')
                    self._draw_text(painter, QRectF(rect.left() + 9, rect.center().y() + offset,
                                                    rect.width() - 18, 20),
                                    Qt.AlignCenter, line, QColor('#c9c2b6'), line_font, shadow=False)
            else:
                hint = '按住拖动移动 · 拖四角缩放 · 双击角落恢复默认'
                hint_font = self._fit_font(hint, max(40.0, rect.width() - 24), hint_px,
                                           QFont.Weight.Medium, 'Microsoft YaHei UI')
                self._draw_text(painter, QRectF(rect.left() + 12, rect.center().y() + 8,
                                                rect.width() - 24, 20),
                                Qt.AlignCenter, hint, QColor('#c9c2b6'), hint_font, shadow=False)

    def _paint_box(self, painter, item, m, s):
        box, timer, row, scheme = item['box'], item['timer'], item['row'], item['scheme']
        radius = m['radius']
        # soft drop shadow
        painter.setPen(Qt.NoPen)
        painter.setBrush(SHADOW)
        painter.drawRoundedRect(box.translated(0, max(1.0, 1.6 * s)), radius, radius)
        # dark glass fill tinted by this buff's color
        fill = QLinearGradient(0, box.top(), 0, box.bottom())
        fill.setColorAt(0.0, scheme['top'])
        fill.setColorAt(0.58, scheme['mid'])
        fill.setColorAt(1.0, scheme['bottom'])
        painter.setBrush(fill)
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(box, radius, radius)
        # colored wash at the top edge
        wash = QLinearGradient(0, box.top(), 0, box.bottom())
        wash.setColorAt(0.0, scheme['wash'])
        wash.setColorAt(0.58, QColor(scheme['wash'].red(), scheme['wash'].green(),
                                     scheme['wash'].blue(), 0))
        painter.setBrush(wash)
        painter.drawRoundedRect(box, radius, radius)
        # colored top accent inside the box
        accent = QColor(scheme['border'])
        accent.setAlpha(232)
        accent_w = max(1.0, 1.8 * s)
        pen = QPen(accent, accent_w)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        inset = max(3.0, radius * 1.55)
        accent_y = box.top() + max(1.6, 1.8 * s)
        painter.drawLine(QLineF(box.left() + inset, accent_y, box.right() - inset, accent_y))
        # border
        border_w = max(1.0, 1.3 * s)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(scheme['border'], border_w))
        painter.drawRoundedRect(box.adjusted(border_w / 2.0, border_w / 2.0,
                                             -border_w / 2.0, -border_w / 2.0), radius, radius)
        # buff name centered inside the box
        name = item['name']
        pad = m['pad_text']
        max_w = max(1.0, box.width() - 2 * pad)
        name_font = self._fit_font(name, max_w, self._name_px(s), QFont.Weight.DemiBold, 'Microsoft YaHei UI')
        shown = QFontMetricsF(name_font).elidedText(name, Qt.ElideRight, max_w)
        self._draw_text(painter, box.adjusted(pad, 0, -pad, 0), Qt.AlignCenter,
                        shown, scheme['name'], name_font)
        # stack badge on the top-right corner (only when stacked > 1)
        stacks = row.get('stacks')
        if type(stacks) is int and stacks > 1:
            badge_font = self._font(self._badge_px(s), QFont.Weight.Bold, 'Bahnschrift')
            badge_text = f'×{stacks}'
            tw = QFontMetricsF(badge_font).horizontalAdvance(badge_text)
            bw = max(round(22 * s), int(ceil(tw)) + max(8, round(11 * s)))
            bh = max(17, round(18 * s))
            bx1 = box.right() - max(4.0, 7 * s)
            bx0 = bx1 - bw
            by0 = max(0.0, box.top() - bh * 0.62)
            badge = QRectF(bx0, by0, bw, bh)
            badge_bg = QColor(12, 14, 17, 236)
            painter.setPen(QPen(scheme['border'], max(1.0, 1.1 * s)))
            painter.setBrush(badge_bg)
            painter.drawRoundedRect(badge, max(2.0, 5 * s), max(2.0, 5 * s))
            self._draw_text(painter, badge, Qt.AlignCenter, badge_text,
                            scheme['timer'], badge_font, shadow=False)
        # countdown centered below the box
        remaining = item['remaining']
        if remaining is not None:
            countdown = f'{max(0.1, remaining):.1f}'
            timer_font = self._fit_font(countdown, max_w, self._timer_px(s), QFont.Weight.DemiBold, 'Bahnschrift')
            self._draw_text(painter, timer, Qt.AlignCenter, countdown,
                            scheme['timer'], timer_font)

    def _draw_text(self, painter, rect, flags, text, color, font, shadow=True):
        if not text:
            return
        painter.setFont(font)
        if shadow:
            painter.setPen(QColor(0, 0, 0, 150))
            shadow_rect = rect.translated(0, max(1.0, 1.2 * (self.content_percent / 100.0)))
            painter.drawText(shadow_rect, int(flags), text)
        painter.setPen(color)
        painter.drawText(rect, int(flags), text)

    def _box_at(self, point):
        for item in self._compute_layout()['items']:
            if item['box'].adjusted(-2, -2, 2, 2).contains(point):
                return item
        return None

    # ── placement / dragging ─────────────────────────────────────────────
    def bind_meter(self, meter):
        self.meter = meter
        if meter is not None:
            meter.installEventFilter(self)

    def bind_reference(self, widget):
        """Boss Debuff 窗绑定 Boss 血条作为默认摆放参照（用户拖动后仍按手动位置）。"""
        if self.reference is widget:
            return
        if self.reference is not None:
            try:
                self.reference.removeEventFilter(self)
            except RuntimeError:
                pass
        self.reference = widget
        if widget is not None:
            widget.installEventFilter(self)
            if self.isVisible() and not self._empty_hidden:
                self._position_overlay()

    def eventFilter(self, watched, event):
        if (watched is self.meter and self.isVisible() and not self._empty_hidden
                and event.type() in (QEvent.Move, QEvent.Resize, QEvent.Show, QEvent.Hide,
                                     QEvent.ScreenChangeInternal, QEvent.DevicePixelRatioChange)):
            self._position_overlay()
        elif (self.panel == 'boss' and watched is self.reference
              and self.isVisible() and not self._empty_hidden
              and event.type() in (QEvent.Move, QEvent.Resize, QEvent.Show, QEvent.Hide,
                                   QEvent.ScreenChangeInternal, QEvent.DevicePixelRatioChange)):
            self._position_overlay()
        return super().eventFilter(watched, event)

    def _visible_meter(self):
        if self.panel == 'boss':
            if self.reference is not None:
                return self.reference
            return None
        if self.meter is not None and self.meter.isVisible():
            return self.meter
        return None

    def _placement_screen(self):
        if self.manual_position is not None:
            return QGuiApplication.screenAt(self.manual_position) or self.screen() or QGuiApplication.primaryScreen()
        meter = self._visible_meter()
        return (meter.screen() if meter is not None else self.screen()) or QGuiApplication.primaryScreen()

    def _position_overlay(self, *, point=None, screen=None):
        if point is None and self.drag_offset is not None:
            return
        screen = screen or self._placement_screen()
        if screen is None:
            return
        work_area = screen.availableGeometry()
        size = self.size()
        if point is not None:
            self.manual_position = CaptureFloatingWindow.clamp_position(point, work_area, size)
        if self.manual_position is not None:
            target = CaptureFloatingWindow.clamp_position(self.manual_position, work_area, size)
        else:
            meter = self._visible_meter()
            frame = meter.frameGeometry() if meter is not None else None
            gap = max(3, round(12 / max(1.0, self.pixel_ratio)))
            target = None
            if frame is not None:
                if self.panel == 'boss':
                    candidates = (
                        QPoint(frame.left(), frame.bottom() + 1 + gap),
                        QPoint(frame.left(), frame.top() - gap - size.height()),
                    )
                else:
                    candidates = (
                        QPoint(frame.right() + 1 + gap, frame.top()),
                        QPoint(frame.left() - gap - size.width(), frame.top()),
                        QPoint(frame.left(), frame.bottom() + 1 + gap),
                        QPoint(frame.left(), frame.top() - gap - size.height()),
                    )
                for candidate in candidates:
                    rect = QRect(candidate, size)
                    if work_area.contains(rect):
                        target = candidate
                        break
                if target is None and self.panel == 'boss':
                    target = CaptureFloatingWindow.clamp_position(
                        QPoint(frame.left(), frame.bottom() + 1 + gap), work_area, size)
            if target is None:
                target = CaptureFloatingWindow.clamp_position(
                    work_area.topRight() + QPoint(-size.width() - 11, 12), work_area, size)
        if self.pos() != target:
            self.move(target)

    def show_on_desktop(self):
        screen = self._placement_screen()
        if screen is not None and screen != self.screen():
            self.setScreen(screen)
        self._position_overlay()
        self.placed = True
        previous = QApplication.activeWindow()
        self.show()
        if previous is not None and previous is not self and previous.isVisible():
            previous.raise_()
            previous.activateWindow()

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton or self.click_through:
            return super().mousePressEvent(event)
        self.drag_start = event.globalPosition().toPoint()
        self.drag_offset = self.drag_start - self.pos()
        event.accept()

    def mouseMoveEvent(self, event):
        if self.drag_offset is not None and event.buttons() & Qt.LeftButton and not self.click_through:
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
            self.manual_position = QPoint(self.pos())
            self._save_manual_position()
            if self.adjust_mode and not self._active:
                self._arm_adjust_timeout(2500)
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape and self.adjust_mode:
            self.end_adjust_mode()
            event.accept()
            return
        super().keyPressEvent(event)

    def save_state(self):
        """关闭程序时记住悬浮窗的大小与位置。"""
        if self._corner_changed:
            self.finish_corner_resize()
        if self.isVisible():
            self.manual_position = QPoint(self.pos())
        self._save_manual_size()
        self._save_manual_position()

    def hide_by_user(self):
        self.adjust_mode = False
        self.adjust_timer.stop()
        if self.picker is not None and self.picker.parentWidget() is self:
            self.picker.reject()
        self.hide()
        self.user_hidden.emit()

    def closeEvent(self, event):
        event.ignore()
        self.hide_by_user()

    def showEvent(self, event):
        super().showEvent(event)
        if self._empty_hidden:
            set_overlay_input_transparent(self, True)
        elif self.click_through:
            set_overlay_input_transparent(self, True)
        self._sync_geometry()
        self._position_overlay()
        self.refresh()
        self.poll_timer.start()
        self.visibility_changed.emit(True)

    def hideEvent(self, event):
        for grip in self._grips.values():
            grip.finish()
        self.poll_timer.stop()
        self.countdown_timer.stop()
        self.drag_offset = self.drag_start = None
        self._save_manual_position()
        super().hideEvent(event)
        self.visibility_changed.emit(False)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._position_grips()