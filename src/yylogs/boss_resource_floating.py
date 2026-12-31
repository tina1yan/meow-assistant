"""Boss 血量/真气悬浮窗（Boss Debuff 已拆成独立悬浮窗）。

- 无标题栏、无关闭按钮：上红「Boss 血量」条 + 下蓝「Boss 真气」条，同一窗口
  一起移动/缩放/隐藏，只留血量与真气百分比；
- 血量条有虚血观测时自动变成「真 / 假」左右双半条（真=红，假=蓝，中间分隔线），
  真气条始终整条蓝色填充，气竭时显示倒计时；
- Boss Debuff 由 ``OwnBuffFloatingWindow(panel='boss')`` 独立悬浮显示，默认摆在
  本窗正下方，两窗互不影响、各自保存位置与尺寸；
- 整窗拖动摆位，位置、尺寸都记到 ui_preferences.json；
- 四个角都能拖动调整大小（宽高独立），双击角手柄恢复默认尺寸；
- 血量/真气走实时 DPS 轮询里的 ``boss_resources`` / ``boss_qi_recovery``。
- 下方 ``BossResourceBar`` 仍保留旧版内嵌 Debuff 的绘制辅助方法供兼容测试使用，
  但主程序不再启用内嵌 Debuff。
"""
from __future__ import annotations

from dataclasses import replace
import math
import time

from PySide6.QtCore import (
    QEvent, QLineF, QPoint, QRect, QRectF, QSize, Qt, QThreadPool, QTimer, Signal, Slot,
)
from PySide6.QtGui import (
    QColor, QCursor, QFont, QFontMetricsF, QGuiApplication, QLinearGradient, QPainter, QPen,
)
from PySide6.QtWidgets import QLayout, QSizePolicy, QVBoxLayout, QWidget
from shiboken6 import isValid

from yylogs.capture_floating import OverlaySnapshotRead, OverlaySnapshotResult, zzj_overlay_palette
from yylogs.icons import app_icon
from yylogs.live_buff_monitor import (
    BuffSelection, LiveBuffReader, MAX_SNAPSHOT_AGE_MS, buff_title, request_buff_names,
)
from yylogs.live_party_dps import LivePartyDps
from yylogs.overlay_resize import (
    MAX_CONTENT_SCALE, MIN_CONTENT_SCALE, set_overlay_input_transparent,
)
from yylogs.ui_theme import LIGHT
from yylogs.bar_geometry import (
    MIN_WIDTH, MIN_HEIGHT, DEFAULT_WIDTH, DEFAULT_HEIGHT,
    Placement, WorkArea, ScreenWatcher, screen_for,
)


SIZE_PREFERENCE = 'boss_resource_size'
CONTENT_SCALE_PREFERENCE = 'boss_resource_content_scale'
POSITION_PREFERENCE = 'boss_resource_position'
VISIBILITY_PREFERENCE = 'boss_resource_visible'

# 经典双条以 60 个实际像素为设计基准。
DESIGN_HEIGHT = 60
PLACEMENT_PREFERENCE = 'meow_resource_layout_v2'

# 血条原色（固定暗色叠层，不随主界面浅色/深色主题改色）
TRACK_ACTIVE = QColor(12, 14, 20, 199)       # rgba(12,14,20,.78)
TRACK_IDLE = QColor(14, 17, 25, 184)         # rgba(14,17,25,.72)
BORDER_ACTIVE = QColor(235, 226, 212, 112)   # rgba(235,226,212,.44)
BORDER_IDLE = QColor(232, 189, 105, 158)     # rgba(232,189,105,.62) 虚线
GRIP_GOLD = QColor(232, 189, 105, 217)       # rgba(232,189,105,.85)
LABEL_WHITE = QColor(255, 255, 255)
LABEL_IDLE = QColor(230, 213, 184)           # #e6d5b8
PCT_HP = QColor(255, 232, 179)               # #ffe8b3
PCT_FAKE = QColor(203, 243, 255)             # #cbf3ff
PCT_QI = QColor(203, 243, 255)               # #cbf3ff
PILL_REAL_BG = QColor(54, 12, 14, 217)       # #360c0ed9
PILL_REAL_FG = QColor(255, 222, 209)         # #ffded1
PILL_FAKE_BG = QColor(9, 35, 57, 230)        # #092339e6
PILL_FAKE_FG = QColor(205, 244, 255)         # #cdf4ff
WEAK_BORDER = QColor(240, 188, 96)           # #f0bc60
WEAK_TEXT = QColor(255, 236, 172)            # #ffecac
SEAM_COLOR = QColor(255, 240, 200)           # #fff0c8
DEBUFF_BOX_BORDER = QColor(255, 173, 139, 118)
DEBUFF_BOX_FILL_TOP = QColor(25, 28, 37, 244)
DEBUFF_BOX_FILL_MID = QColor(16, 19, 26, 247)
DEBUFF_BOX_FILL_BOTTOM = QColor(10, 12, 18, 249)
DEBUFF_BOX_WASH = QColor(228, 96, 77, 30)
DEBUFF_NAME = QColor(244, 238, 227)          # #f4eee3
DEBUFF_TIMER = QColor(255, 226, 198)         # #ffe2c6

# 每个 Boss Debuff 使用自己的配色：边框、暗玻璃底色、顶部淡染、名称与倒计时同色系。
DEBUFF_SCHEMES = {
    'vulnerability': {
        'border': QColor(255, 158, 132, 185),
        'top': QColor(36, 22, 22, 244), 'mid': QColor(23, 15, 17, 247),
        'bottom': QColor(13, 9, 12, 249),
        'wash': QColor(238, 96, 78, 54),
        'name': QColor(255, 240, 232), 'timer': QColor(255, 186, 160),
    },
    'qingyimei': {
        'border': QColor(104, 226, 176, 185),
        'top': QColor(18, 36, 31, 244), 'mid': QColor(12, 24, 22, 247),
        'bottom': QColor(7, 15, 15, 249),
        'wash': QColor(72, 200, 146, 52),
        'name': QColor(232, 252, 240), 'timer': QColor(146, 242, 198),
    },
    'burn': {
        'border': QColor(255, 192, 104, 190),
        'top': QColor(40, 28, 15, 244), 'mid': QColor(25, 18, 12, 247),
        'bottom': QColor(14, 10, 8, 249),
        'wash': QColor(248, 152, 54, 56),
        'name': QColor(255, 245, 226), 'timer': QColor(255, 202, 122),
    },
    'dark-burn': {
        'border': QColor(205, 139, 255, 185),
        'top': QColor(32, 22, 38, 244), 'mid': QColor(20, 14, 26, 247),
        'bottom': QColor(11, 8, 16, 249),
        'wash': QColor(154, 86, 224, 54),
        'name': QColor(247, 234, 255), 'timer': QColor(214, 168, 255),
    },
    'qi-imbalance': {
        'border': QColor(126, 174, 255, 190),
        'top': QColor(19, 29, 42, 244), 'mid': QColor(12, 19, 28, 247),
        'bottom': QColor(7, 11, 18, 249),
        'wash': QColor(74, 132, 238, 54),
        'name': QColor(231, 242, 255), 'timer': QColor(160, 204, 255),
    },
    'fallback-0': {
        'border': QColor(96, 210, 224, 185),
        'top': QColor(17, 32, 36, 244), 'mid': QColor(11, 21, 25, 247),
        'bottom': QColor(7, 13, 16, 249),
        'wash': QColor(62, 178, 198, 52),
        'name': QColor(229, 249, 254), 'timer': QColor(150, 226, 238),
    },
    'fallback-1': {
        'border': QColor(240, 210, 112, 185),
        'top': QColor(34, 30, 17, 244), 'mid': QColor(22, 19, 12, 247),
        'bottom': QColor(13, 11, 8, 249),
        'wash': QColor(214, 176, 70, 52),
        'name': QColor(255, 248, 226), 'timer': QColor(246, 218, 138),
    },
    'fallback-2': {
        'border': QColor(238, 132, 196, 185),
        'top': QColor(36, 20, 30, 244), 'mid': QColor(23, 13, 20, 247),
        'bottom': QColor(13, 8, 12, 249),
        'wash': QColor(220, 86, 164, 52),
        'name': QColor(255, 234, 247), 'timer': QColor(255, 166, 214),
    },
}
DEBUFF_SCHEME_IDS = {
    'vulnerability': (200100,),
    'qingyimei': (10204212, 10204214, 10204218),
    'burn': (230003201, 230003202, 1162511, 1162512),
    'dark-burn': (230003203,),
    'qi-imbalance': (200200, 1160646, 1163508),
}
DEBUFF_FALLBACK_KEYS = ('fallback-0', 'fallback-1', 'fallback-2', 'qingyimei',
                        'burn', 'dark-burn')


class BossResourceBar(QWidget):
    """风格：上红 Boss 血量条 + 下蓝 Boss 真气条，同一窗口绑定显示。

    血量条有虚血时拆成真/假双半条；真气条整条蓝色，气竭时显示倒计时。
    """

    def __init__(self):
        super().__init__()
        self._hp = self._virtual = self._qi = None
        self.shield_ratio = None
        self.shield_active = self.shield_estimate = False
        self.hp_estimate = self.qi_estimate = False
        self._hp_numbers = self._virtual_numbers = None
        self._recovery_sample = self._recovery_deadline = None
        self.content_percent = 100
        self._base_height = 0
        self._pixel_width = 0
        self._debuffs = []
        self._debuff_now = time.time() * 1000.0
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setAccessibleName('Boss 血量真气悬浮条')
        self.setToolTip('上方血量，下方真气。拖动整组移动，拖四角调整大小，双击角标恢复默认尺寸。')

    # ── public state ────────────────────────────────────────────────────
    @property
    def hp_ratio(self):
        return self._hp

    @property
    def virtual_ratio(self):
        return self._virtual

    @property
    def hp_numbers(self):
        return self._hp_numbers

    @property
    def virtual_numbers(self):
        return self._virtual_numbers

    @property
    def qi_ratio(self):
        return self._qi

    @property
    def active(self):
        """有真实血量或虚血观测时才进入激活样式（实线边框 + 填充条）。"""
        return self._hp is not None or self._virtual is not None

    @property
    def split(self):
        """有虚血观测时拆成左右两条：左真（红，向中心收），右假（蓝，向中心收）。"""
        return self._virtual is not None

    @property
    def recovery_active(self):
        return self._recovery_deadline is not None

    @property
    def qi_active(self):
        """有真气观测或气竭倒计时时，真气条进入激活样式（实线边框 + 蓝色填充）。"""
        return self._qi is not None or self.recovery_active

    @staticmethod
    def format_ratio(ratio):
        if ratio is None:
            return '—'
        if ratio in (0, 1):
            return f'{ratio:.0%}'
        if ratio < .001:
            return '<0.1%'
        if ratio > .999:
            return '>99.9%'
        return f'{ratio:.1%}'

    @staticmethod
    def format_hp_numbers(pair):
        if not pair:
            return None
        current, maximum = pair
        return f'{round(current):,} / {round(maximum):,}'

    @staticmethod
    def format_hp_numbers_compact(pair):
        if not pair:
            return None

        def short(value):
            if value >= 100_000_000:
                return f'{value / 100_000_000:.2f}亿'
            if value >= 10_000:
                return f'{value / 10_000:.1f}万'
            return f'{value:.0f}'

        current, maximum = pair
        return f'{short(current)} / {short(maximum)}'

    @staticmethod
    def normalize_hp_numbers(value):
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            return None
        current, maximum = value
        if (type(current) not in (int, float) or type(maximum) not in (int, float)
                or not math.isfinite(current) or not math.isfinite(maximum)
                or current < 0 or maximum <= 0 or current > maximum):
            return None
        return (float(current), float(maximum))

    def hp_display(self, pair, ratio):
        pct = self.format_ratio(ratio)
        numbers = self.format_hp_numbers(pair)
        return f'{numbers} · {pct}' if numbers else pct

    def hp_display_compact(self, pair, ratio):
        pct = self.format_ratio(ratio)
        numbers = self.format_hp_numbers_compact(pair)
        return f'{numbers} · {pct}' if numbers else pct

    @staticmethod
    def _clamp_ratio(ratio):
        if ratio is None:
            return 0.0
        return max(0.0, min(1.0, float(ratio)))

    def _remaining(self):
        if not self.recovery_active:
            return 0.0
        duration = self._recovery_sample[1] if self._recovery_sample else 0.0
        return max(0.0, min(self._recovery_deadline - time.monotonic(), duration))

    def qi_display(self):
        """返回 (显示文字, 是否气竭态)；无数据时文字为 None。"""
        if self.recovery_active:
            remaining = self._remaining()
            if remaining > 0:
                prefix = '约' if self.qi_estimate else ''
                return f'气竭 {prefix}{math.ceil(remaining * 10) / 10:.1f}秒', True
        if self._qi is None:
            return None, False
        return f'真气 {self.format_ratio(self._qi)}', False

    # ── data feed ───────────────────────────────────────────────────────
    def apply_scale(self, percent):
        percent = max(MIN_CONTENT_SCALE, min(MAX_CONTENT_SCALE, int(percent)))
        if percent != self.content_percent:
            self.content_percent = percent
            self.update()

    def set_theme(self, palette):
        # 血条固定用的暗色叠层配色；保留接口给主窗口主题切换调用
        pass

    def set_ratios(self, ratios, sample=None, numbers=None):
        ratios = tuple(ratios or ())
        if len(ratios) == 2:
            hp, self._qi = ratios
            virtual_hp = None
        else:
            hp, virtual_hp, self._qi = (ratios + (None, None, None))[:3]
        self._hp, self._virtual = hp, virtual_hp
        hp_numbers = virtual_numbers = None
        if isinstance(numbers, (list, tuple)):
            if len(numbers) >= 1:
                hp_numbers = self.normalize_hp_numbers(numbers[0])
            if len(numbers) >= 2:
                virtual_numbers = self.normalize_hp_numbers(numbers[1])
        self._hp_numbers = hp_numbers if self._hp is not None else None
        self._virtual_numbers = virtual_numbers if self._virtual is not None else None
        if self._recovery_sample != sample:
            previous = self._recovery_sample
            if sample is None:
                self._recovery_deadline = None
            elif self.recovery_active and sample[0] == previous[0]:
                self._recovery_deadline += sample[1] - previous[1]
            else:
                started, duration = sample
                self._recovery_deadline = time.monotonic() + (started + duration - time.time())
            self._recovery_sample = sample
        self.render_recovery()

    def set_shield(self, ratio, *, active=False, estimated=False):
        if type(ratio) not in (int, float) or not 0 < ratio <= 1:
            ratio = None
        active=bool(active or ratio)
        if (self.shield_ratio,self.shield_active,self.shield_estimate)!=(ratio,active,estimated):
            self.shield_ratio = ratio
            self.shield_active=active
            self.shield_estimate=estimated
            self.update()

    def render_recovery(self):
        if self.recovery_active and self._remaining() <= 0:
            self._recovery_deadline = None
        self.update()

    # ── boss debuff boxes (name inside, countdown below) ─────────────────
    @property
    def debuff_count(self):
        return len(self.active_debuffs())

    def active_debuffs(self, now_ms=None):
        now = self._debuff_now if now_ms is None else float(now_ms)
        return [row for row in self._debuffs
                if row.get('expires') is None or now < row['expires']]

    def has_timed_debuffs(self, now_ms=None):
        now = self._debuff_now if now_ms is None else float(now_ms)
        return any(row.get('expires') is not None and row['expires'] > now
                   for row in self._debuffs)

    def set_base_height(self, height):
        height = max(1, int(round(height)))
        if height != self._base_height:
            self._base_height = height
            self.update()

    def set_debuffs(self, rows, now_ms=None):
        now = time.time() * 1000.0 if now_ms is None else float(now_ms)
        normalized = []
        for row in rows or ():
            if not isinstance(row, dict):
                continue
            expires = row.get('expires')
            if type(expires) not in (int, float) or not math.isfinite(expires):
                expires = None
            else:
                expires = float(expires)
            duration = row.get('duration')
            if type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0:
                duration = None
            else:
                duration = float(duration)
            normalized.append({
                'id': row.get('id'),
                'name': str(row.get('name') or 'Debuff'),
                'expires': expires,
                'duration': duration,
            })
        self._debuffs = normalized
        self._debuff_now = now
        self.update()

    def advance_debuff_clock(self, now_ms):
        self._debuff_now = float(now_ms)
        active = self.active_debuffs(self._debuff_now)
        changed = len(active) != len(self._debuffs)
        if changed:
            self._debuffs = active
        self.update()
        return changed

    def _debuff_metrics(self):
        scale = self.content_percent / 100.0
        return {
            'scale': scale,
            'pad': self._px(16),
            'box_w': self._px(58),
            'box_h': self._px(28),
            'top_gap': self._px(8),
            'col_gap': self._px(7),
            'row_gap': self._px(6),
            'timer_gap': self._px(3),
            'timer_h': self._px(17),
            'bottom_pad': self._px(7),
            'radius': max(1.0, round(4.0 * scale)),
        }

    def paint_width(self):
        return self._pixel_width or self.width()

    def _base_layout_height(self, base_height=None):
        if base_height is not None:
            return max(1.0, float(base_height))
        if self._base_height > 0:
            return float(self._base_height)
        return max(1.0, float(self.height()))

    def debuff_layout(self, width=None, base_height=None, now_ms=None):
        """Return active boxes, rows and extra window height below the qi bar."""
        m = self._debuff_metrics()
        active = self.active_debuffs(now_ms)
        if not active:
            return {'items': [], 'rows': 0, 'cols': 0, 'extra': 0.0, 'metrics': m}
        width = max(1.0, float(self.paint_width() if width is None else width))
        base_h = self._base_layout_height(base_height)
        bar_m = self._metrics()
        track_total = 2 * bar_m['track_h'] + bar_m['gap']
        bars_top = max(1.0, (base_h - track_total) / 2.0)
        qi_bottom = bars_top + track_total
        left = m['pad']
        avail = max(1.0, width - 2 * left)
        step = m['box_w'] + m['col_gap']
        cols = max(1, int((avail + m['col_gap']) // max(1, step)))
        item_h = m['box_h'] + m['timer_gap'] + m['timer_h']
        rows = (len(active) + cols - 1) // cols
        extra = float(m['top_gap'] + rows * item_h + (rows - 1) * m['row_gap'] + m['bottom_pad'])
        now = self._debuff_now if now_ms is None else float(now_ms)
        items = []
        for index, row in enumerate(active):
            r, c = divmod(index, cols)
            x = left + c * step
            y = qi_bottom + m['top_gap'] + r * (item_h + m['row_gap'])
            box = QRectF(x, y, m['box_w'], m['box_h'])
            timer = QRectF(x, box.bottom() + m['timer_gap'], m['box_w'], m['timer_h'])
            expires = row.get('expires')
            remaining = None if expires is None else max(0.0, (expires - now) / 1000.0)
            items.append({'row': row, 'box': box, 'timer': timer, 'remaining': remaining})
        return {'items': items, 'rows': rows, 'cols': cols, 'extra': extra, 'metrics': m}

    def debuff_extra_height(self, width=None, base_height=None, now_ms=None):
        return self.debuff_layout(width, base_height, now_ms)['extra']

    @staticmethod
    def _debuff_scheme(row):
        bid = row.get('id')
        if type(bid) is int:
            for key, ids in DEBUFF_SCHEME_IDS.items():
                if bid in ids:
                    return DEBUFF_SCHEMES[key]
        name = str(row.get('name') or '')
        for key, label in (('vulnerability', '易伤'), ('qingyimei', '青衣魅'),
                           ('burn', '爆燃'), ('dark-burn', '暗灼'),
                           ('qi-imbalance', '真气失衡')):
            if label in name:
                return DEBUFF_SCHEMES[key]
        seed = bid if type(bid) is int else sum(ord(char) for char in name)
        return DEBUFF_SCHEMES[DEBUFF_FALLBACK_KEYS[abs(seed) % len(DEBUFF_FALLBACK_KEYS)]]

    # ── geometry helpers (for painting / tests) ──────────────────────────
    def _px(self, value):
        return max(1, round(value * self.content_percent / 100.0))

    def _metrics(self):
        scale = self.content_percent / 100.0
        return {
            'scale': scale,
            'pad': self._px(16),
            'track_h': self._px(18),
            'gap': self._px(8),
            'radius': max(1, round(2 * scale)),
        }

    def _bar_rects(self):
        """返回上下两条同宽轨道的矩形：(血量条, 真气条)，随窗口宽高绑定。"""
        m = self._metrics()
        total = 2 * m['track_h'] + m['gap']
        top = max(1.0, (self._base_layout_height() - total) / 2.0)
        width = max(1.0, self.paint_width() - 2 * m['pad'])
        hp = QRectF(m['pad'], top, width, max(4.0, m['track_h']))
        qi = QRectF(m['pad'], hp.bottom() + m['gap'], width, max(4.0, m['track_h']))
        return hp, qi

    def track_rect(self):
        return self._bar_rects()[0]

    def qi_track_rect(self):
        return self._bar_rects()[1]

    # ── painting ────────────────────────────────────────────────────────
    @staticmethod
    def _font(pixel_size, weight=QFont.Weight.Bold, family='Microsoft YaHei UI'):
        font = QFont(family)
        font.setPixelSize(max(1, round(pixel_size)))
        font.setWeight(weight)
        font.setHintingPreference(QFont.PreferFullHinting)
        font.setStyleStrategy(QFont.NoSubpixelAntialias)
        return font

    @staticmethod
    def _draw_text(painter, rect, flags, text, color, font, *, shadow=True):
        painter.setFont(font)
        if shadow:
            shadow_color = QColor(0, 0, 0, 215)
            for dx, dy in ((0, 1), (0, 2), (1, 1)):
                painter.setPen(shadow_color)
                painter.drawText(rect.translated(dx, dy), flags, text)
        painter.setPen(color)
        painter.drawText(rect, flags, text)

    def _paint_bar_shell(self, painter, rect, *, active, border_color=None):
        m = self._metrics()
        scale = m['scale']
        radius = m['radius']
        # 阴影 + 底槽
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 64))
        painter.drawRoundedRect(rect.translated(0, max(1.0, 2 * scale)), radius, radius)
        painter.setBrush(TRACK_ACTIVE if active else TRACK_IDLE)
        painter.drawRoundedRect(rect, radius, radius)
        border_width = max(1.0, round(scale))
        color = border_color or (BORDER_ACTIVE if active else BORDER_IDLE)
        pen = QPen(color, border_width)
        if not active:
            pen.setStyle(Qt.DashLine)
            pen.setDashPattern([3.0, 2.4])
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(rect.adjusted(border_width / 2, border_width / 2,
                                              -border_width / 2, -border_width / 2), radius, radius)
        return rect.adjusted(border_width, border_width, -border_width, -border_width)

    def _paint_track(self, painter):
        m = self._metrics()
        scale = m['scale']
        rect = self.track_rect()
        active = self.active
        inner = self._paint_bar_shell(painter, rect, active=active)
        if active and inner.width() > 1 and inner.height() > 1:
            painter.save()
            painter.setClipRect(inner)
            painter.setPen(Qt.NoPen)
            if self.split:
                center = inner.left() + inner.width() / 2.0
                half = inner.width() / 2.0
                real_w = half * self._clamp_ratio(self._hp)
                fake_w = half * self._clamp_ratio(self._virtual)
                if real_w > 0:
                    grad = QLinearGradient(0, inner.top(), 0, inner.bottom())
                    grad.setColorAt(0.0, QColor('#de5851'))
                    grad.setColorAt(0.56, QColor('#b73634'))
                    grad.setColorAt(1.0, QColor('#8e2221'))
                    painter.setBrush(grad)
                    painter.drawRect(QRectF(center - real_w, inner.top(), real_w, inner.height()))
                    painter.setPen(QPen(QColor('#ffe6d9'), max(1.0, round(scale))))
                    painter.drawLine(center, inner.top(), center, inner.bottom())
                    painter.setPen(Qt.NoPen)
                if fake_w > 0:
                    grad = QLinearGradient(0, inner.top(), 0, inner.bottom())
                    grad.setColorAt(0.0, QColor('#418cb1'))
                    grad.setColorAt(0.56, QColor('#236488'))
                    grad.setColorAt(1.0, QColor('#194565'))
                    painter.setBrush(grad)
                    painter.drawRect(QRectF(center, inner.top(), fake_w, inner.height()))
                    painter.setPen(QPen(QColor('#d5f4ff'), max(1.0, round(scale))))
                    painter.drawLine(center + fake_w, inner.top(), center + fake_w, inner.bottom())
                    painter.setPen(Qt.NoPen)
            else:
                fill_w = inner.width() * self._clamp_ratio(self._hp)
                if fill_w > 0:
                    grad = QLinearGradient(0, inner.top(), 0, inner.bottom())
                    grad.setColorAt(0.0, QColor('#dc5650'))
                    grad.setColorAt(0.56, QColor('#b93532'))
                    grad.setColorAt(1.0, QColor('#8f2220'))
                    painter.setBrush(grad)
                    painter.drawRect(QRectF(inner.left(), inner.top(), fill_w, inner.height()))
                    painter.setPen(QPen(QColor(255, 232, 224, 224), max(1.0, round(scale))))
                    edge = inner.left() + max(0.0, fill_w - max(1.0, round(scale)))
                    painter.drawLine(edge, inner.top(), edge, inner.bottom())
            painter.restore()

            if self.split:
                seam_w = max(2.0, round(2 * scale))
                center = inner.left() + inner.width() / 2.0
                painter.setPen(Qt.NoPen)
                painter.setBrush(SEAM_COLOR)
                painter.drawRect(QRectF(center - seam_w / 2.0, inner.top(), seam_w, inner.height()))

    def _paint_qi_track(self, painter):
        """真气和血量同款轨道：整条蓝色填充，气竭时用琥珀边框 + 倒计时。"""
        m = self._metrics()
        scale = m['scale']
        rect = self.qi_track_rect()
        _, weak = self.qi_display()
        active = self.qi_active
        inner = self._paint_bar_shell(painter, rect, active=active,
                                      border_color=WEAK_BORDER if weak else None)
        if active and self._qi is not None and inner.width() > 1 and inner.height() > 1:
            fill_w = inner.width() * self._clamp_ratio(self._qi)
            if fill_w > 0:
                painter.save()
                painter.setClipRect(inner)
                painter.setPen(Qt.NoPen)
                grad = QLinearGradient(0, inner.top(), 0, inner.bottom())
                grad.setColorAt(0.0, QColor('#52bceb'))
                grad.setColorAt(0.56, QColor('#2a82b8'))
                grad.setColorAt(1.0, QColor('#1a5a87'))
                painter.setBrush(grad)
                painter.drawRect(QRectF(inner.left(), inner.top(), fill_w, inner.height()))
                painter.setPen(QPen(QColor(208, 243, 255, 224), max(1.0, round(scale))))
                edge = inner.left() + max(0.0, fill_w - max(1.0, round(scale)))
                painter.drawLine(edge, inner.top(), edge, inner.bottom())
                painter.restore()

    def _paint_bar_label(self, painter, inner, prefix, value_text, pct_color, compact_text=None):
        m = self._metrics()
        scale = m['scale']
        sep = '·'
        body_font = self._font(12 * scale)
        pct_font = self._font(12 * scale)
        fm_body = QFontMetricsF(body_font)
        fm_pct = QFontMetricsF(pct_font)
        gap = 6 * scale
        prefix_w = fm_body.horizontalAdvance(prefix)
        sep_w = fm_body.horizontalAdvance(sep)
        pct_w = fm_pct.horizontalAdvance(value_text)
        total = prefix_w + gap + sep_w + gap + pct_w
        rect = QRectF(inner.left(), inner.top(), inner.width(), inner.height())
        if total + 8 * scale <= inner.width():
            x = inner.center().x() - total / 2.0
            self._draw_text(painter, QRectF(x, inner.top(), prefix_w + 2, inner.height()),
                            Qt.AlignLeft | Qt.AlignVCenter, prefix, LABEL_WHITE, body_font)
            x += prefix_w + gap
            sep_color = QColor(255, 255, 255, 184)
            self._draw_text(painter, QRectF(x, inner.top(), sep_w + 2, inner.height()),
                            Qt.AlignLeft | Qt.AlignVCenter, sep, sep_color, body_font)
            x += sep_w + gap
            self._draw_text(painter, QRectF(x, inner.top(), pct_w + 4, inner.height()),
                            Qt.AlignLeft | Qt.AlignVCenter, value_text, pct_color, pct_font)
            return
        max_w = max(1.0, inner.width() - 8 * scale)
        for candidate in (value_text, compact_text):
            if not candidate:
                continue
            fitted = self._fit_font(candidate, max_w, 12 * scale, QFont.Weight.Bold)
            if QFontMetricsF(fitted).horizontalAdvance(candidate) <= max_w:
                self._draw_text(painter, rect, Qt.AlignCenter, candidate, pct_color, fitted)
                return
        self._draw_text(painter, rect, Qt.AlignCenter, value_text, pct_color, pct_font)

    def _paint_single_label(self, painter, inner):
        self._paint_bar_label(
            painter, inner, '血量 · 估' if self.hp_estimate else 'Boss 血量',
            self.hp_display(self._hp_numbers, self._hp), PCT_HP,
            self.hp_display_compact(self._hp_numbers, self._hp))

    def _paint_split_label(self, painter, center_x, inner, role, ratio, *, fake, numbers=None):
        m = self._metrics()
        scale = m['scale']
        value_text = self.hp_display(numbers, ratio)
        value_compact = self.hp_display_compact(numbers, ratio)
        compact_only = self.format_hp_numbers_compact(numbers) or value_compact
        value_color = PCT_FAKE if fake else PCT_HP
        half_width = inner.width() / 2.0
        role_font = self._font(11 * scale)
        value_font = self._font(12 * scale)
        fm_role = QFontMetricsF(role_font)
        pad = max(2.0, 3 * scale)
        gap = 6 * scale
        pill_w = fm_role.horizontalAdvance(role) + 2 * pad
        pill_h = max(12.0, 14 * scale)
        value_w = QFontMetricsF(value_font).horizontalAdvance(value_text)
        avail_with_pill = half_width - pill_w - gap - 6 * scale
        if avail_with_pill > 0 and value_w > avail_with_pill:
            value_font = self._fit_font(value_text, avail_with_pill, 12 * scale,
                                        QFont.Weight.Bold)
            value_w = QFontMetricsF(value_font).horizontalAdvance(value_text)
        total = pill_w + gap + value_w
        if total + 6 * scale <= half_width:
            start = center_x - total / 2.0
            pill_rect = QRectF(start, inner.top() + (inner.height() - pill_h) / 2.0, pill_w, pill_h)
            painter.setPen(Qt.NoPen)
            painter.setBrush(PILL_FAKE_BG if fake else PILL_REAL_BG)
            radius = max(1.0, 2 * scale)
            painter.drawRoundedRect(pill_rect, radius, radius)
            self._draw_text(painter, pill_rect, Qt.AlignCenter, role,
                            PILL_FAKE_FG if fake else PILL_REAL_FG, role_font, shadow=False)
            self._draw_text(painter, QRectF(start + pill_w + gap, inner.top(),
                                            value_w + 4, inner.height()),
                            Qt.AlignLeft | Qt.AlignVCenter, value_text,
                            value_color, value_font)
            return
        # 窄窗口放不下角色徽章时，优先保留 Boss 血量数值和百分比
        half_rect = QRectF(center_x - half_width / 2.0, inner.top(), half_width, inner.height())
        max_w = max(1.0, half_width - 4 * scale)
        for candidate in (value_text, value_compact, compact_only):
            if not candidate:
                continue
            fitted = self._fit_font(candidate, max_w, 12 * scale, QFont.Weight.Bold)
            if QFontMetricsF(fitted).horizontalAdvance(candidate) <= max_w:
                self._draw_text(painter, half_rect, Qt.AlignCenter, candidate,
                                value_color, fitted)
                return
        self._draw_text(painter, half_rect, Qt.AlignCenter, self.format_ratio(ratio),
                        value_color, value_font)

    def _paint_edge_grips(self, painter, hp_track, qi_track):
        m = self._metrics()
        scale = m['scale']
        pen = QPen(GRIP_GOLD, max(1.5, 2 * scale))
        pen.setCapStyle(Qt.FlatCap)
        painter.setPen(pen)
        inset = max(2.0, 4 * scale)
        over = max(1.0, 2 * scale)
        left_x = max(1.0, hp_track.left() - inset)
        right_x = min(self.paint_width() - 1.0, hp_track.right() + inset)
        top = hp_track.top() - over
        bottom = qi_track.bottom() + over
        painter.drawLine(QLineF(left_x, top, left_x, bottom))
        painter.drawLine(QLineF(right_x, top, right_x, bottom))

    def _fit_font(self, text, max_width, base_size, weight, family='Microsoft YaHei UI'):
        size = max(1, round(base_size))
        font = self._font(size, weight, family)
        for _ in range(16):
            if QFontMetricsF(font).horizontalAdvance(text) <= max_width or size <= 6:
                break
            size -= 1
            font = self._font(size, weight, family)
        return font

    def _paint_debuffs(self, painter):
        layout = self.debuff_layout()
        items = layout['items']
        if not items:
            return
        m = layout['metrics']
        scale = m['scale']
        radius = m['radius']
        for item in items:
            box, timer, row = item['box'], item['timer'], item['row']
            scheme = self._debuff_scheme(row)
            # soft drop shadow
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(0, 0, 0, 76))
            painter.drawRoundedRect(box.translated(0, max(1.0, 1.6 * scale)), radius, radius)

            # dark glass fill tinted by this debuff's color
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
            wash.setColorAt(0.55, QColor(scheme['wash'].red(), scheme['wash'].green(),
                                         scheme['wash'].blue(), 0))
            painter.setBrush(wash)
            painter.drawRoundedRect(box, radius, radius)

            # colored top accent inside the box
            accent = QColor(scheme['border'])
            accent.setAlpha(230)
            accent_w = max(1.0, 1.8 * scale)
            painter.setPen(QPen(accent, accent_w, Qt.SolidLine, Qt.RoundCap))
            inset = max(3.0, radius * 1.6)
            accent_y = box.top() + max(1.6, 1.8 * scale)
            painter.drawLine(QLineF(box.left() + inset, accent_y,
                                    box.right() - inset, accent_y))

            # colored border
            border_w = max(1.0, 1.1 * scale)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(scheme['border'], border_w))
            painter.drawRoundedRect(box.adjusted(border_w / 2.0, border_w / 2.0,
                                                 -border_w / 2.0, -border_w / 2.0), radius, radius)

            # buff name inside the box
            name = row['name']
            pad_x = max(2.0, 4.0 * scale)
            max_w = max(1.0, box.width() - 2 * pad_x)
            name_font = self._fit_font(name, max_w, 11.0 * scale, QFont.Weight.DemiBold)
            shown_name = QFontMetricsF(name_font).elidedText(name, Qt.ElideRight, max_w)
            self._draw_text(painter, box.adjusted(pad_x, 0, -pad_x, 0), Qt.AlignCenter,
                            shown_name, scheme['name'], name_font, shadow=True)

            # countdown centered below the box
            remaining = item['remaining']
            countdown = '—' if remaining is None else f'{max(0.1, remaining):.1f}'
            timer_font = self._fit_font(countdown, max_w, 13.0 * scale,
                                        QFont.Weight.DemiBold, 'Bahnschrift')
            self._draw_text(painter, timer, Qt.AlignCenter, countdown,
                            scheme['timer'], timer_font, shadow=True)

    def paintEvent(self, event):
        with QPainter(self) as painter:
            if self._pixel_width:
                scale = 1.0 / self.devicePixelRatioF()
                painter.scale(scale, scale)
            self.paint_layers(painter)

    def paint_layers(self, painter):
        from yylogs.studio_render import compact_bar, shield_labels
        if compact_bar(self, painter):
            return
        painter.setRenderHint(QPainter.Antialiasing)
        self._paint_track(painter)
        self._paint_qi_track(painter)
        m = self._metrics()
        scale = m['scale']
        border = max(1.0, round(scale))
        hp_inner = self.track_rect().adjusted(border, border, -border, -border)
        if (hp_inner.width() > 1 and hp_inner.height() > 1
                and not shield_labels(self, painter, hp_inner)):
            if not self.active:
                font = self._font(11 * scale, QFont.Weight.DemiBold)
                self._draw_text(painter, hp_inner, Qt.AlignCenter, 'Boss 血条 · 等待观测',
                                LABEL_IDLE, font, shadow=False)
            elif self.split:
                half = hp_inner.width() / 2.0
                self._paint_split_label(painter, hp_inner.left() + half / 2.0, hp_inner,
                                        '真', self._hp, fake=False, numbers=self._hp_numbers)
                self._paint_split_label(painter, hp_inner.left() + half * 1.5, hp_inner,
                                        '假', self._virtual, fake=True,
                                        numbers=self._virtual_numbers)
            else:
                self._paint_single_label(painter, hp_inner)
        qi_inner = self.qi_track_rect().adjusted(border, border, -border, -border)
        if qi_inner.width() > 1 and qi_inner.height() > 1:
            qi_text, weak = self.qi_display()
            if weak and qi_text:
                font = self._font(12 * scale, QFont.Weight.DemiBold)
                self._draw_text(painter, qi_inner, Qt.AlignCenter, qi_text,
                                WEAK_TEXT, font, shadow=True)
            elif self._qi is not None:
                self._paint_bar_label(painter, qi_inner, '真气 · 估' if self.qi_estimate else 'Boss 真气',
                                      self.format_ratio(self._qi), PCT_QI)
            else:
                font = self._font(11 * scale, QFont.Weight.DemiBold)
                waiting = 'Boss 真气 · —' if self.active else 'Boss 真气 · 等待观测'
                self._draw_text(painter, qi_inner, Qt.AlignCenter, waiting,
                                LABEL_IDLE, font, shadow=False)
        self._paint_debuffs(painter)
        self._paint_edge_grips(painter, self.track_rect(), self.qi_track_rect())


class CornerResizeGrip(QWidget):
    """透明的四角缩放手柄：悬停亮起，按住拖动即可从该角自由调整宽高。"""

    CURSORS = {'tl': Qt.SizeFDiagCursor, 'br': Qt.SizeFDiagCursor,
               'tr': Qt.SizeBDiagCursor, 'bl': Qt.SizeBDiagCursor}

    def __init__(self, corner, window):
        super().__init__(window)
        self.corner = corner
        self._window = window
        self._drag = None
        self._hover = False
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setMouseTracking(True)
        self.setCursor(self.CURSORS[corner])
        self.setToolTip('拖动调整大小，双击恢复默认尺寸')
        self.setAccessibleName('调整血量与真气的整组大小')
        self._ink = QColor()
        self._accent = QColor()

    def set_theme(self, palette):
        # 四角手柄固定用的金色，悬停/拖动时更亮
        self._ink = QColor(232, 189, 105, 150)
        self._accent = QColor(255, 209, 102)
        self.update()

    def _active(self):
        return self._hover or self._drag is not None

    def paintEvent(self, event):
        if not self._active() or self._window.click_through:
            return
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            pen = QPen(self._accent, 1.3)
            pen.setCapStyle(Qt.RoundCap)
            painter.setPen(pen)
            w, h = self.width(), self.height()
            inset = max(4.0, min(w, h) * 0.34)
            arm = max(4.0, min(w, h) * 0.36)
            left = self.corner in ('tl', 'bl')
            top = self.corner in ('tl', 'tr')
            x = inset if left else w - inset
            y = inset if top else h - inset
            dx = arm if left else -arm
            dy = arm if top else -arm
            painter.drawLine(QLineF(x, y, x + dx, y))
            painter.drawLine(QLineF(x, y, x, y + dy))

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton or not self._window.isVisible():
            return super().mousePressEvent(event)
        self._drag = (event.globalPosition().toPoint(), QRect(self._window.geometry()),
                      self._window.content_percent)
        self._window.begin_corner_resize(self.corner)
        self.update()
        event.accept()

    def mouseMoveEvent(self, event):
        if self._drag is not None and event.buttons() & Qt.LeftButton:
            self._window.resize_from_corner(self.corner, event.globalPosition().toPoint(), self._drag)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._drag is not None and event.button() == Qt.LeftButton:
            self._window.resize_from_corner(self.corner, event.globalPosition().toPoint(), self._drag)
            self._drag = None
            self._window.finish_corner_resize()
            self.update()
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.finish()
            self._window.reset_size()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def finish(self):
        if self._drag is not None:
            self._drag = None
            self._window.finish_corner_resize()
        self._hover = False
        self.update()


class BossResourceFloatingWindow(QWidget):
    visibility_changed = Signal(bool)
    user_hidden = Signal()
    debuff_visibility_changed = Signal(bool)
    placement_changed = Signal()

    def __init__(self, controls, parent=None, *, preferences_path=None, theme_palette=None,
                 debuff_enabled=False):
        super().__init__(None, Qt.Tool | Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        if parent is not None:
            parent.destroyed.connect(self._detach_from_parent)
        self.controls = controls
        self.preferences_path = preferences_path
        self._meter_closed = False
        self.live_dps = LivePartyDps()
        self._meter_request = None
        self._meter_read_pending = False
        self._meter_result = OverlaySnapshotResult()
        self._meter_result.ready.connect(self._meter_snapshot_ready, Qt.QueuedConnection)
        self.theme_palette = zzj_overlay_palette(theme_palette if theme_palette is not None else LIGHT)
        self.content_percent = 100
        self._metrics_applied = False
        self.manual_size = None
        self.saved_position = None
        self.drag_offset = None
        self._moved_by_drag = False
        self._resize_screen = None
        self._corner_changed = False
        self.click_through = False

        # Boss Debuff is rendered inside this same window, below the qi bar.
        self.debuff_enabled = bool(debuff_enabled)
        self._debuff_extra = 0
        self.buff_selection = BuffSelection.load(preferences_path)
        self.buff_selection_sync_pending = False
        self.buff_reader = LiveBuffReader(preferences_path,
                                          self._boss_only_selection(self.buff_selection))
        self.buff_names = {}
        self._name_job = (request_buff_names()
                          if self.debuff_enabled and self.buff_selection.boss_watch_ids else None)
        self.buff_rows = []
        self._buff_raw_rows = {}
        self.buff_status_text = '未采集'
        self._buff_scope = None
        self._buff_snapshot_pending = False
        self._buff_result = OverlaySnapshotResult()
        self._buff_result.ready.connect(self._buff_snapshot_ready, Qt.QueuedConnection)
        self._buff_folder = None
        self._buff_state = {}

        self.setWindowTitle('喵喵小助手 · 血量与真气')
        self.setWindowIcon(app_icon())
        self.setObjectName('bossResourceFloating')
        self.setMinimumSize(MIN_WIDTH, MIN_HEIGHT)

        root = QVBoxLayout(self)
        root.setSizeConstraint(QLayout.SetNoConstraint)
        root.setSpacing(0)
        self.root_layout = root

        self.boss_resources = BossResourceBar()
        from yylogs.shield_monitor import ShieldMonitor
        self.shields = ShieldMonitor(self)
        self.boss_resources.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        root.addWidget(self.boss_resources, 1)

        self._grips = {corner: CornerResizeGrip(corner, self)
                       for corner in ('tl', 'tr', 'bl', 'br')}
        self._drag_widgets = (self.boss_resources,)
        for widget in self._drag_widgets:
            widget.installEventFilter(self)

        self._placement = None
        self._load_preferences()
        self._display_changes = ScreenWatcher(self, self._reflow)
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.refresh)
        self.countdown_timer = QTimer(self)
        self.countdown_timer.setInterval(33)
        self.countdown_timer.setTimerType(Qt.PreciseTimer)
        self.countdown_timer.timeout.connect(self.render_countdown)

        self.apply_theme(theme_palette if theme_palette is not None else LIGHT)
        self._reflow()
        self._pin_grips()

    # ── preferences ──────────────────────────────────────────────────────
    @staticmethod
    def _scale_for_height(height):
        """血条高度决定内容缩放（宽度任意拉伸，不改变字大小）。"""
        return max(MIN_CONTENT_SCALE, min(MAX_CONTENT_SCALE,
                                          round(max(1, height) * 100 / DESIGN_HEIGHT)))

    def _load_preferences(self):
        self.manual_size = None
        self.content_percent = 100
        self.saved_position = None
        if self.preferences_path is None:
            return
        from yylogs.observation_preferences import preferences
        saved = preferences({'_ui_preferences_path': self.preferences_path})
        if not isinstance(saved, dict):
            return
        self._placement = Placement.restore(saved.get(PLACEMENT_PREFERENCE))
        if self._placement is not None:
            self.manual_size = QSize(self._placement.width, self._placement.height)
            return
        size = saved.get(SIZE_PREFERENCE)
        if (isinstance(size, (list, tuple)) and len(size) == 2
                and all(type(value) is int and 0 < value <= 100000 for value in size)):
            self.manual_size = QSize(max(MIN_WIDTH, size[0]), max(MIN_HEIGHT, size[1]))
            self.content_percent = self._scale_for_height(self.manual_size.height())
        position = saved.get(POSITION_PREFERENCE)
        if (isinstance(position, (list, tuple)) and len(position) == 2
                and all(type(value) is int and abs(value) <= 100000 for value in position)):
            self.saved_position = QPoint(*position)

    def _save_preferences(self):
        if self.preferences_path is None or self._placement is None:
            return
        from yylogs.observation_preferences import save_preferences
        updates = {
            PLACEMENT_PREFERENCE: self._placement.dump(),
            SIZE_PREFERENCE: ([self.manual_size.width(), self.manual_size.height()]
                              if self.manual_size is not None else None),
            CONTENT_SCALE_PREFERENCE: self.content_percent if self.manual_size is not None else None,
        }
        if self.saved_position is not None:
            updates[POSITION_PREFERENCE] = [self.saved_position.x(), self.saved_position.y()]
        try:
            save_preferences({'_ui_preferences_path': self.preferences_path}, updates)
        except (OSError, ValueError, TypeError, RecursionError):
            pass

    # ── layout / theme ───────────────────────────────────────────────────
    @staticmethod
    def _boss_only_selection(selection):
        return replace(selection, presets=(), custom_ids=())

    def _base_size(self):
        """Preferred physical size, including both tracks but no optional debuffs."""
        if self.manual_size is not None:
            return self.manual_size.width(), self.manual_size.height()
        return DEFAULT_WIDTH, DEFAULT_HEIGHT

    def _initial_placement(self):
        w, h = self._base_size()
        if self.saved_position is not None:
            # Existing preferences predate per-monitor anchors. Migrate once.
            screen = QGuiApplication.screenAt(self.saved_position) or QGuiApplication.primaryScreen()
            area = WorkArea.of(screen)
            offset = self.saved_position - area.rect.topLeft()
            x, y = offset.x(), offset.y()
        else:
            area = WorkArea.of(QGuiApplication.primaryScreen())
            x, y = (area.pixels.width() - w) // 2, 60
        return Placement.from_pixels(area, x, y, w, h)

    def pixel_geometry(self):
        placement = self._placement or self._initial_placement()
        area = WorkArea.of(screen_for(placement.screen))
        return area, placement.at(area)

    def set_pixel_placement(self, screen, x, y, width, height, *, save=True):
        area = WorkArea.of(screen)
        self._placement = Placement.from_pixels(area, x, y, width, height)
        self.manual_size = QSize(self._placement.width, self._placement.height)
        self._reflow()
        if save:
            self._save_preferences()
            self.placement_changed.emit()

    def _reflow(self):
        if self._meter_closed or self.drag_offset is not None or self._resize_screen is not None:
            return
        if self._placement is None:
            self._placement = self._initial_placement()
        area, (x, y, width, height) = self.pixel_geometry()
        self._area = area
        self.setMinimumSize(area.logical_size(MIN_WIDTH, MIN_HEIGHT).boundedTo(area.rect.size()))
        self._apply_metrics(self._scale_for_height(height), force=True)
        self._apply_size(area, width, height)
        target = area.logical_rect(x, y, width, height + self._debuff_extra)
        self.saved_position = target.topLeft()
        if self.pos() != self.saved_position:
            self.move(self.saved_position)

    def _apply_size(self, area, width, base_height, now=None):
        bar = self.boss_resources
        bar.apply_scale(self.content_percent)
        bar._pixel_width = width
        bar.set_base_height(base_height)
        extra = (round(bar.debuff_extra_height(width, base_height, now))
                 if self.debuff_enabled else 0)
        self._debuff_extra = extra
        size = area.logical_size(width, base_height + extra).boundedTo(area.rect.size())
        if self.size() != size:
            self.resize(size)
        self._pin_grips()
        bar.update()

    def _apply_metrics(self, percent, *, force=False):
        percent = max(MIN_CONTENT_SCALE, min(MAX_CONTENT_SCALE, int(percent)))
        if not force and self._metrics_applied and percent == self.content_percent:
            return False
        self.content_percent = percent
        self._metrics_applied = True
        self.root_layout.setContentsMargins(0, 0, 0, 0)
        self.boss_resources.apply_scale(percent)
        side = max(7, round(max(12, 14 * percent / 100) / self._area.dpr))
        for grip in self._grips.values():
            grip.setFixedSize(side, side)
        self._pin_grips()
        self.update()
        return True

    def apply_theme(self, palette):
        # 血条仿固定暗色叠层；仅记录主题色给外部/测试读取，不改血条配色
        palette = zzj_overlay_palette(palette)
        self.theme_palette = palette
        self.boss_resources.set_theme(palette)
        for grip in self._grips.values():
            grip.set_theme(palette)
        self.update()

    def _pin_grips(self):
        if not hasattr(self, '_grips'):
            return
        pad = 1
        w, h = self.width(), self.height()
        for corner, grip in self._grips.items():
            size = grip.size()
            x = pad if corner in ('tl', 'bl') else w - size.width() - pad
            y = pad if corner in ('tl', 'tr') else h - size.height() - pad
            if grip.pos() != QPoint(x, y):
                grip.move(x, y)
            grip.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Qt resizes in logical units. Never feed that rounded size back to the bar.
        self._pin_grips()

    def begin_corner_resize(self, corner):
        self.drag_offset = None
        self._corner_changed = False
        self._resize_screen = screen_for(self._area.name)
        self._resize_area, self._resize_pixels = self.pixel_geometry()

    def resize_from_corner(self, corner, point, drag):
        if self._resize_screen is None:
            return
        area = self._resize_area
        x, y, w, h = self._resize_pixels
        # Use the original physical rectangle plus mouse delta. An unmodified
        # axis must not drift by a pixel on fractional-DPI monitors.
        delta = point - drag[0]
        dx, dy = round(delta.x() * area.dpr), round(delta.y() * area.dpr)
        if corner in ('tl', 'bl'):
            left = max(0, min(x + dx, x + w - MIN_WIDTH))
            w, x = x + w - left, left
        else:
            w = min(area.pixels.width()-x, max(MIN_WIDTH, w+dx))
        if corner in ('tl', 'tr'):
            top = max(0, min(y + dy, y + h - MIN_HEIGHT))
            h, y = y + h - top, top
        else:
            h = min(area.pixels.height()-y, max(MIN_HEIGHT, h+dy))
        if not self._corner_changed and (x, y, w, h) == self._resize_pixels:
            return
        self._corner_changed = True
        self.manual_size = QSize(w, h)
        self._placement = Placement.from_pixels(area, x, y, w, h)
        self._apply_metrics(self._scale_for_height(h))
        self._apply_size(area, w, h)
        self.move(area.logical_rect(x, y, w, h + self._debuff_extra).topLeft())

    def finish_corner_resize(self):
        self._resize_screen = None
        self._reflow()
        if self._corner_changed:
            self._save_preferences()
            self.placement_changed.emit()
        self._corner_changed = False

    def reset_size(self):
        area, (x, y, width, height) = self.pixel_geometry()
        x += round((width - DEFAULT_WIDTH) / 2)
        self.set_pixel_placement(screen_for(area.name), x, y, DEFAULT_WIDTH, DEFAULT_HEIGHT)

    # ── window move ──────────────────────────────────────────────────────
    @staticmethod
    def _clamp_position(point, available, size):
        x = max(available.left(), min(point.x(), available.right() - size.width() + 1))
        y = max(available.top(), min(point.y(), available.bottom() - size.height() + 1))
        return QPoint(x, y)

    def mousePressEvent(self, event):
        if self.click_through:
            return super().mousePressEvent(event)
        if event.button() == Qt.LeftButton:
            self.drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._moved_by_drag = False
            event.accept()

    def mouseMoveEvent(self, event):
        if self.drag_offset is not None and event.buttons() & Qt.LeftButton and not self.click_through:
            cursor = event.globalPosition().toPoint()
            point = cursor - self.drag_offset
            screen = QGuiApplication.screenAt(cursor) or self.screen()
            if screen is not None:
                point = self._clamp_position(point, screen.availableGeometry(), self.size())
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
        moved = self.drag_offset is not None and self._moved_by_drag
        self.drag_offset = None
        self._moved_by_drag = False
        if moved:
            screen = QGuiApplication.screenAt(self.geometry().center()) or self.screen()
            area = WorkArea.of(screen)
            x, y = area.pixel_offset(self.pos())
            self.set_pixel_placement(screen, x, y, *self._base_size())
        else:
            self._reflow()

    def eventFilter(self, watched, event):
        if watched in self._drag_widgets and not self.click_through:
            if event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                self.drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                self._moved_by_drag = False
                return True
            if (event.type() == QEvent.MouseMove and self.drag_offset is not None
                    and event.buttons() & Qt.LeftButton):
                cursor = event.globalPosition().toPoint()
                point = cursor - self.drag_offset
                screen = QGuiApplication.screenAt(cursor) or self.screen()
                if screen is not None:
                    point = self._clamp_position(point, screen.availableGeometry(), self.size())
                self._move_from_drag(point)
                return True
            if (event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton
                    and self.drag_offset is not None):
                self._finish_move()
                return True
        return super().eventFilter(watched, event)

    def show_on_desktop(self, *, beside=None):
        """Use the same placement as the editor, independent of other overlays."""
        self._reflow()
        self.show()
        self.raise_()

    def event(self, event):
        if event.type() == QEvent.DevicePixelRatioChange and hasattr(self, '_display_changes'):
            self._display_changes.request()
        return super().event(event)

    # ── appearance / input passthrough ───────────────────────────────────
    def set_opacity(self, value):
        value = max(30, min(100, int(value)))
        self.setWindowOpacity(value / 100)

    def set_click_through(self, enabled):
        enabled = bool(enabled)
        if self.click_through == enabled:
            return
        self.click_through = enabled
        self.drag_offset = None
        self._moved_by_drag = False
        for grip in self._grips.values():
            grip.finish()
            grip.setEnabled(not enabled)
        set_overlay_input_transparent(self, enabled)
        self.update()

    # ── live data ────────────────────────────────────────────────────────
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
            try:
                state = self.controls.controller.poll()
            except Exception:
                state = {}
        if not isinstance(state, dict):
            state = {}
        folder = getattr(self.controls.controller, 'folder', None)
        if getattr(self.controls.controller,'projecting',False):
            return
        if self.shields.scope is not None and (folder is None or state.get('state') != 'recording'):
            self.shields.clear()
        previous = self._meter_request
        meter_keys = ('state', 'latest_round_key', 'saved_round_keys', 'discarded_round_keys')
        meter_state = {key: state[key] for key in meter_keys if key in state}
        self._meter_request = folder, meter_state
        self._buff_folder = folder
        self._buff_state = state
        if self.debuff_enabled:
            self._poll_buffs(folder, state)
        if (not self._meter_read_pending
                and (folder is not None or (previous and previous[0] is not None))):
            self._start_meter_read()

    def _start_meter_read(self):
        self._meter_read_pending = True
        QThreadPool.globalInstance().start(OverlaySnapshotRead(
            self.live_dps.poll, self._meter_request, self._meter_result))

    @Slot(object, object)
    def _meter_snapshot_ready(self, request, value):
        self._meter_read_pending = False
        if self._meter_closed:
            return
        if request != self._meter_request:
            self._start_meter_read()
            return
        if isinstance(value, dict):
            self.update_value(value)

    def update_value(self, value):
        if not isinstance(value, dict):
            value = {}
        estimates=value.get('boss_estimates') or (False,False,False)
        self.boss_resources.hp_estimate=bool(estimates[0])
        self.boss_resources.qi_estimate=bool(estimates[2])
        self.boss_resources.set_ratios(value.get('boss_resources', (None, None, None)),
                                        value.get('boss_qi_recovery'),
                                        value.get('boss_hp_numbers'))
        self.shields.observe(value)
        self._sync_countdown()

    def _sync_countdown(self):
        need = (self.boss_resources.recovery_active
                or (self.debuff_enabled and self.boss_resources.has_timed_debuffs()))
        if need and self.isVisible() and not self._meter_closed:
            if not self.countdown_timer.isActive():
                self.countdown_timer.start()
        elif self.countdown_timer.isActive():
            self.countdown_timer.stop()

    def render_countdown(self):
        if self._meter_closed:
            return
        now = time.time() * 1000.0
        self.boss_resources.render_recovery()
        if self.debuff_enabled and self.boss_resources.advance_debuff_clock(now):
            self._sync_debuff_layout(now)
        self._sync_countdown()

    # ── boss debuff (same window, below qi bar) ──────────────────────────
    def adopt_buff_selection(self, selection, *, sync_pending=False):
        if not isinstance(selection, BuffSelection):
            return
        previous_ids = self.buff_selection.boss_watch_ids
        self.buff_selection = selection
        self.buff_selection_sync_pending = bool(sync_pending)
        self.buff_reader.selection = self._boss_only_selection(selection)
        if selection.boss_watch_ids != previous_ids:
            self._buff_scope = None
            self._name_job = (request_buff_names()
                              if self.debuff_enabled and selection.boss_watch_ids else None)
            self._buff_raw_rows = {}
            self.buff_rows = []
            self.boss_resources.set_debuffs([], time.time() * 1000.0)
            self._sync_debuff_layout()
            if self.debuff_enabled and self.isVisible():
                self.refresh()
        self.update()

    def set_debuff_enabled(self, enabled):
        enabled = bool(enabled)
        if enabled == self.debuff_enabled:
            return
        self.debuff_enabled = enabled
        if not enabled:
            self._buff_raw_rows = {}
            self.buff_rows = []
            self.boss_resources.set_debuffs([], time.time() * 1000.0)
            self._sync_debuff_layout()
            self.debuff_visibility_changed.emit(False)
            return
        if self._name_job is None and self.buff_selection.boss_watch_ids:
            self._name_job = request_buff_names()
        self._buff_scope = None
        if self.isVisible():
            self.refresh()
        self.debuff_visibility_changed.emit(self.isVisible())

    def update_debuffs(self, debuffs, *, now=None):
        now = time.time() * 1000.0 if now is None else float(now)
        self.buff_rows = list(debuffs or ())
        self.boss_resources.set_debuffs(self.buff_rows if self.debuff_enabled else [], now)
        self._sync_debuff_layout(now)

    def _apply_buff_rows(self, rows, now):
        active = []
        for slot, row in (rows or {}).items():
            if not (isinstance(slot, str) and slot.startswith('boss:')) or not isinstance(row, dict):
                continue
            expires = row.get('expires')
            if expires is not None and now >= expires:
                continue
            bid = row.get('id')
            name = (buff_title(bid, self.buff_names, boss=True) if type(bid) is int
                    else f'Debuff #{bid}')
            active.append({'id': bid, 'name': name,
                           'expires': expires, 'duration': row.get('duration')})
        self.update_debuffs(active, now=now)

    def _refresh_buff_names(self):
        if self._name_job is not None and self._name_job.done():
            try:
                names, _debuffs = self._name_job.result()
            except Exception:
                names = {}
            self.buff_names = names if isinstance(names, dict) else {}
            self._name_job = None
            if self._buff_raw_rows:
                self._apply_buff_rows(self._buff_raw_rows, time.time() * 1000.0)

    def _poll_buffs(self, folder, state):
        state_name = state.get('state') if isinstance(state, dict) else None
        if state_name in ('preparing', 'recording') and folder is not None:
            scope = (folder, 'recording')
        else:
            scope = (None, 'stopping' if state_name == 'stopping' else 'idle')
        self._refresh_buff_names()
        if scope[0] is None:
            if self._buff_scope != scope and not self._buff_snapshot_pending:
                self._present_buff_snapshot(scope, self.buff_reader.read_snapshot(*scope))
            return
        if self._buff_scope != scope and not self._buff_snapshot_pending:
            self._present_buff_snapshot(scope, (None, None, '等待 Buff 数据', 'missing'))
        if self._buff_snapshot_pending:
            source = self.buff_reader.display_source
            if source and time.time() * 1000 - source[2] > MAX_SNAPSHOT_AGE_MS:
                self._present_buff_snapshot(scope, (None, None, 'Buff 数据暂不可用', 'stale'))
            return
        self._buff_snapshot_pending = True
        QThreadPool.globalInstance().start(OverlaySnapshotRead(
            self.buff_reader.read_snapshot, scope, self._buff_result))

    @Slot(object, object)
    def _buff_snapshot_ready(self, scope, loaded):
        self._buff_snapshot_pending = False
        if self._meter_closed:
            return
        if not self.isVisible() or not self.debuff_enabled:
            return
        if scope != self._buff_scope:
            return
        if loaded is not None:
            self._present_buff_snapshot(scope, loaded)

    def _present_buff_snapshot(self, scope, loaded):
        now = time.time() * 1000.0
        self._buff_scope = scope
        self._refresh_buff_names()
        self.buff_status_text, rows = self.buff_reader.present_snapshot(loaded, now=now)
        self._buff_raw_rows = rows if isinstance(rows, dict) else {}
        self._apply_buff_rows(self._buff_raw_rows, now)

    def _sync_debuff_layout(self, now=None):
        if self.debuff_enabled or self._debuff_extra:
            area, (x, y, width, height) = self.pixel_geometry()
            self._apply_size(area, width, height, now)
            if self.isVisible():
                self.move(area.logical_rect(x, y, width, height + self._debuff_extra).topLeft())
        self._sync_countdown()

    def diagnostic_state(self, latest, session, start_ms):
        from yylogs.overlay_diagnostics import buff_state, window_state
        window = window_state(self)
        options = {'selection_pending': self.buff_selection_sync_pending}
        if window != 'visible' or not self.debuff_enabled:
            return buff_state('hidden' if window == 'visible' else window,
                              self.buff_status_text, self.buff_selection, **options)
        evidence = self.buff_reader.display_evidence
        source = self.buff_reader.display_source
        now = time.time() * 1000.0
        shown = [row['id'] for row in self.buff_rows
                 if type(row.get('id')) is int
                 and (row.get('expires') is None or now < row['expires'])]
        if source and source[:2] != (latest, session):
            evidence, source = {'snapshot': 'different_session'}, None
        return buff_state(window, self.buff_status_text, self.buff_selection,
                          evidence=evidence, shown_boss=shown,
                          before_pull=source[2] < start_ms if source else None, **options)

    # ── show / hide / teardown ───────────────────────────────────────────
    def hide_by_user(self):
        self.hide()
        if not self._meter_closed:
            self.user_hidden.emit()

    def closeEvent(self, event):
        event.ignore()
        self.hide_by_user()

    def showEvent(self, event):
        super().showEvent(event)
        if self.click_through:
            set_overlay_input_transparent(self, True)
        self._apply_metrics(self.content_percent)
        self._pin_grips()
        self.timer.start()
        self._sync_countdown()
        self.refresh()
        self.visibility_changed.emit(True)
        self.debuff_visibility_changed.emit(self.debuff_enabled)

    def hideEvent(self, event):
        self.shields.clear()
        for grip in self._grips.values():
            grip.finish()
        self.timer.stop()
        self.countdown_timer.stop()
        self.drag_offset = None
        self._moved_by_drag = False
        self._save_preferences()
        super().hideEvent(event)
        self.visibility_changed.emit(False)
        self.debuff_visibility_changed.emit(False)

    def save_state(self):
        """关闭程序时记住 Boss 血条 / Debuff 悬浮窗的大小与位置。"""
        if self._corner_changed:
            self.finish_corner_resize()
        if self.isVisible():
            self.saved_position = QPoint(self.pos())
        self._save_preferences()

    def shutdown(self):
        self._meter_closed = True
        self._display_changes.stop()
        self.shields.clear()
        self.timer.stop()
        self.countdown_timer.stop()
        for grip in self._grips.values():
            grip.finish()
        self.save_state()
        self.hide()

    def _detach_from_parent(self, *_args):
        self._meter_closed = True
        for timer in (getattr(self, 'timer', None), getattr(self, 'countdown_timer', None)):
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
