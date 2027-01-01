"""yylogs desktop: offline reports plus explicit user-operated capture worker."""
import argparse,csv,json,os,sys
from html import escape
from math import inf
from pathlib import Path
from datetime import datetime
from PySide6.QtCore import QEvent,Qt,QRect,QRectF,QSize,QTimer,QUrl,QThread,Signal
from PySide6.QtGui import QColor,QPainter,QPen,QDesktopServices,QShortcut,QKeySequence
from PySide6.QtWidgets import (QApplication,QMainWindow,QWidget,QFrame,QLabel,QPushButton,QVBoxLayout,QHBoxLayout,QGridLayout,QScrollArea,QTableWidgetItem,QHeaderView,QAbstractItemView,QFileDialog,QMessageBox,QSizePolicy,QMenu,QButtonGroup,QDialog,QInputDialog,QCheckBox,QSystemTrayIcon,QStyle,QStyleOptionButton,QColorDialog,QLineEdit)
from PySide6.QtWidgets import QDialogButtonBox, QListWidget, QListWidgetItem, QStyledItemDelegate
from yylogs import APP_DISPLAY_NAME, __version__
from yylogs.data import Repository,ACCOUNT_ID
from yylogs.detail_views import BuffPage,SkillDialog,qi_page
from yylogs.live_views import LivePage
from yylogs.recording_controls import RecordingControls
from yylogs.damage_journal import import_journal,load_journal,save_journal,write_event_csv
from yylogs.journal_views import JournalSkillDialog
from yylogs.battle_records import import_file, import_capture, export_record
from yylogs.dungeon_identity import safe_encounter_filename
from yylogs.battle_export import battle_export_filename
from yylogs.observation_views import observation_page, empty_page, TAB_NAMES, TAB_ICONS, TAB_RECIPIENTS
from yylogs.icons import app_icon, icon, refresh_icons
from yylogs.archive_actions import selected_rows, delete_selected
from yylogs.ui_theme import (
    CUSTOM_THEME_COLOR_PREFERENCE, DARK, LIGHT, MIN_UI_FONT_POINT_SIZE, DataTable,
    RowDelegate, apply_readable_default_font, native_palette, normalize_theme_color,
    palette_with_custom_color, section_rule, widget_theme, workbench_styles,
)
from yylogs.window_chrome import layout_resize_handles, make_resize_handles, update_maximize_button
from yylogs.ui_safe import defer_ui_call, deferred_slot, open_url_later

def number(value,decimals=0):return "—" if value is None else f"{value:,.{decimals}f}"
def clock(value):return datetime.fromisoformat(value).strftime("%H:%M:%S")

RECORD_SORT_STATES = (
    ("按时长排序", "当前为默认顺序（收藏优先）。点击按战斗时长从短到长排序。"),
    ("时长：从短到长", "未知时长排在最后。点击切换为从长到短。"),
    ("时长：从长到短", "未知时长排在最后。点击恢复默认顺序。"),
)


def record_duration(report):
    duration = report.get('duration')
    return duration if type(duration) in (int, float) and 0 < duration < inf else None


def format_record_duration(duration, decimals, *, compact=False):
    if duration is None:
        return "—"
    whole, point, fraction = f"{duration:.{decimals}f}".partition('.')
    minutes, seconds = divmod(int(whole), 60)
    seconds_text = f"{seconds}{point}{fraction}"
    if compact:
        return (f"{minutes}分" if minutes else "") + f"{seconds_text}秒"
    return (f"{minutes} 分 " if minutes else "") + f"{seconds_text} 秒"


def local_record_datetime(value):
    """Convert absolute record times for display; keep legacy wall times as-is."""
    dt = datetime.fromisoformat(value)
    return dt.astimezone() if dt.tzinfo is not None else dt

def label(text,kind=None):
    w=QLabel(text);w.setTextFormat(Qt.PlainText)
    if kind:w.setProperty("kind",kind)
    return w


class _RecordNameDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        # Let QListWidget stretch the row to the viewport rather than to the full name.
        size.setWidth(1)
        return size


class RecordDeleteDialog(QDialog):
    def __init__(self, parent, names, *, favorite_count=0):
        super().__init__(parent)
        self.setWindowTitle("删除战斗记录")
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        area = parent.screen().availableGeometry()
        self.setFixedSize(min(560, area.width() - 48), min(400, area.height() - 80))
        self.move(area.center() - self.rect().center())

        box = QVBoxLayout(self)
        box.setContentsMargins(16, 16, 16, 16)
        box.setSpacing(8)
        heading = label(f"确定永久删除 {len(names)} 条战斗记录？", "heading")
        heading.setWordWrap(True)
        box.addWidget(heading)
        if favorite_count:
            warning = label(f"本轮选中 {favorite_count} 条收藏记录，是否继续删除？")
            warning.setWordWrap(True)
            warning.setStyleSheet(f"color: {parent.p['danger']}; font-weight: 600;")
            box.addWidget(warning)
        detail = label("对应的独立战斗日志将一并删除；旧版共享采集档案保留。")
        detail.setWordWrap(True)
        box.addWidget(detail)

        records = QListWidget()
        records.setItemDelegate(_RecordNameDelegate(records))
        records.setAccessibleName("待删除的战斗记录")
        records.setSelectionMode(QAbstractItemView.NoSelection)
        records.setUniformItemSizes(True)
        records.setTextElideMode(Qt.ElideMiddle)
        records.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        records.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        for name in names:
            item = QListWidgetItem(name, records)
            item.setToolTip(f"<p>{escape(name)}</p>")
        box.addWidget(records, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        cancel = buttons.button(QDialogButtonBox.Cancel)
        cancel.setText("取消")
        delete = buttons.addButton("继续删除" if favorite_count else "删除", QDialogButtonBox.DestructiveRole)
        delete.setProperty("variant", "danger")
        delete.setAutoDefault(False)
        delete.clicked.connect(self.accept)
        buttons.rejected.connect(self.reject)
        box.addWidget(buttons)
        cancel.setDefault(True)
        cancel.setFocus()


class NumericItem(QTableWidgetItem):
    def __init__(self,value,decimals=0):
        super().__init__(number(value,decimals));self.setData(Qt.UserRole,float(value) if value is not None else None);self.setTextAlignment(Qt.AlignRight|Qt.AlignVCenter)
    def __lt__(self,other):
        a=self.data(Qt.UserRole);b=other.data(Qt.UserRole)
        return a<b if a is not None and b is not None else super().__lt__(other)


class MemberTable(DataTable):
    """Reserve room for every numeric column before filling the name column."""
    def __init__(self, count, parent):
        super().__init__(count, 8, parent)
        self._column_widths = ()
        self.horizontalHeader().setSectionResizeMode(QHeaderView.Fixed)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setWordWrap(False)
        self.horizontalScrollBar().rangeChanged.connect(lambda *_: self._fit_height())

    def fit_contents(self):
        self.ensurePolished()
        fm = self.fontMetrics()
        self.verticalHeader().setDefaultSectionSize(max(30, fm.height() + 12))
        header_fm = self.horizontalHeader().fontMetrics()
        widths = []
        for col in range(self.columnCount()):
            heading = header_fm.horizontalAdvance(self.horizontalHeaderItem(col).text()) + 12
            if col == 0:
                content = fm.horizontalAdvance('队员名称示例') + 16
            else:
                content = self.sizeHintForColumn(col)
            widths.append(max(heading, content))
        self._column_widths = tuple(widths)
        self._fit_columns(self.viewport().width())
        self._fit_height()

    def _fit_columns(self, width):
        if not self._column_widths:
            return
        remaining = max(0, width - sum(self._column_widths))
        # More room for role names and the three primary damage statistics.
        stops = (5, 7, 9, 11, 12, 13, 15, 16)
        previous = 0
        for col, stop in enumerate(stops):
            extra = remaining * stop // stops[-1]
            self.setColumnWidth(col, self._column_widths[col] + extra - previous)
            previous = extra

    def _fit_height(self):
        if not self._column_widths:
            return
        height = self.horizontalHeader().sizeHint().height() + 2 * self.frameWidth() + 2
        height += sum(self.rowHeight(row) for row in range(min(10, self.rowCount())))
        if self.horizontalScrollBar().maximum() > 0:
            height += self.horizontalScrollBar().sizeHint().height()
        if height != self.maximumHeight():
            self.setFixedHeight(height)

    def viewportEvent(self, event):
        if event.type() == QEvent.Resize and getattr(self, '_column_widths', ()):
            self._fit_columns(event.size().width())
        return super().viewportEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.FontChange and getattr(self, '_column_widths', ()):
            self.fit_contents()


def record_mode(report):
    """这场是普通本还是竞速本。

    游戏副本目录里，同一副本的竞速版本另有一个 SID，名字带后缀：
    「多人-迷踪守宫--5人-普通竞速」「…-挑战竞速」，普通本没有后缀。
    所以只按副本名认，认不出的一律当普通。
    """
    encounter = report.get('encounter') or {}
    name = str(encounter.get('catalog_name') or encounter.get('dungeon_name')
               or report.get('dungeon_name') or '')
    if '挑战竞速' in name:
        return '挑战竞速'
    if '竞速' in name:
        return '普通竞速'
    return '普通'


class RecordButton(QPushButton):
    CHECK_WIDTH = 22
    doubleClicked = Signal()

    def __init__(self, report):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setProperty("history", True)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.manage_mode = False
        self.set_record(report)

    def sizeHint(self):
        return QSize(176, 2 * self.fontMetrics().height() + 18)

    def set_record(self, report):
        dt = local_record_datetime(report['timestamp'])
        encounter = report.get('encounter_label') or '副本名称未解析'
        title = report.get('display_name') if report.get('display_name_is_custom') else None
        if not title:
            title = {"saved_damage_journal": "木桩事件",
                     "saved_postcombat_skill_snapshot": "战后技能"}.get(report.get("record_kind"))
        title = title or report.get('encounter_label') or report.get('display_name') or '副本记录'
        self.favorite = bool(report.get('favorite'))
        self.title = title
        result = report.get('record_outcome')
        if report.get('kill_verified') is True or report.get('dungeon_complete_verified') is True:
            result = 'boss_kill'
        result_style = {
            'boss_kill': ('击杀', 'good', '检测到明确的副本完成信号。'),
            'instance_reset': ('副本重开', 'warn',
                               '已观测到副本场景重置；本记录未验证全队阵亡，不能断言团灭。'),
            'scene_exit': ('中途离场', 'subtle', '记录在离开场景后截断；未确认击杀或团灭。'),
            'unknown': ('未确认', 'muted', '没有明确的副本完成或场景重置信号；结果未确认。'),
        }
        if report.get('completion_signal_basis') == 'boss_zero_at_end_with_settlement':
            result_style['boss_kill'] = (
                '击杀', 'good', 'Boss 血量在结束边界前归零，且随后收到全队结算明细。')
        elif report.get('completion_signal_basis') == 'boss_near_zero_damage_with_settlement':
            result_style['boss_kill'] = (
                '击杀', 'good', 'Boss 血量采样未记录到归零；但末段血量低于 0.5%，对 Boss 的有效命中伤害达到其最大血量，并收到全队结算明细。')
        self.outcome_label, self.outcome_token, self.outcome_detail = result_style.get(
            result, ('未确认', 'muted', '结果未确认。'))
        if report.get('record_kind') in ('saved_damage_journal', 'saved_postcombat_skill_snapshot'):
            self.outcome_label = ''
        title = f"{title}（{record_mode(report)}）"
        self.title = title          # 按钮是自绘的，画的正是这个字段
        display_title = ("★ " if self.favorite else "") + title
        self.date_text = f"{dt:%m-%d %H:%M}"
        count = report.get('member_count', len(report['members']))
        self.date_and_party = f"{self.date_text} · {count}人" if count else self.date_text
        duration = record_duration(report)
        if report.get('record_kind') == 'saved_damage_journal':
            self.trailing_metadata = f"{report['event_count']}条"
        else:
            self.trailing_metadata = format_record_duration(duration, 1, compact=True) if duration is not None else "时长未知"
        self.subtitle = f"{self.date_and_party} · {self.trailing_metadata}"
        self.setText(display_title+"\n"+self.subtitle)
        self.setAccessibleName(("已收藏 · " if self.favorite else "") + title + " " + self.subtitle
                               + (f" · {self.outcome_label}" if self.outcome_label else ''))
        self.setToolTip(display_title+"\n"+("已收藏 · " if self.favorite else "")+self.subtitle+f"\n{encounter} / SID {report['dungeon_sid']}"
                        + ("；Boss 名称来自截图，时间为保存快照时间" if report.get('boss_display_name') else "")
                        + (f"\n结果：{self.outcome_label}。{self.outcome_detail}" if self.outcome_label else ''))
        self.update()

    def metadata_columns(self, fm, width):
        """Reserve the elapsed time before fitting the date and optional party size."""
        right = min(width, fm.horizontalAdvance(self.trailing_metadata) + 2)
        left = max(0, width - right - 6)
        value = self.date_and_party if fm.horizontalAdvance(self.date_and_party) <= left else self.date_text
        return fm.elidedText(value, Qt.ElideLeft, left), left, right

    def set_manage_mode(self, enabled):
        if self.manage_mode != enabled:
            self.manage_mode = enabled
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = ""
        self.style().drawControl(QStyle.CE_PushButton, option, painter, self)
        p = widget_theme(self)
        painter.setFont(self.font())
        fm = painter.fontMetrics()
        line = fm.height()
        top = (self.height() - 2 * line - 2) // 2
        if self.isChecked():
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(p['accent']))
            painter.drawRoundedRect(QRectF(3, top, 3, 2 * line + 2), 1.5, 1.5)
        inset = 9
        title_left = inset + (self.CHECK_WIDTH + 4 if self.manage_mode else 0)
        if self.favorite:
            size = 14
            icon("star-filled", p["favorite"], size, self.devicePixelRatioF()).paint(
                painter, QRect(title_left, top + (line - size) // 2, size, size))
            title_left += size + 4
        badge_width = min(max(0, self.width() - title_left - inset),
                          fm.horizontalAdvance(self.outcome_label) + 16) if self.outcome_label else 0
        title_rect = QRect(title_left, top,
                           max(0, self.width() - title_left - inset - badge_width - (5 if badge_width else 0)), line)
        painter.setPen(QColor(p['accent_text'] if self.isChecked() else p['text']))
        painter.drawText(title_rect, Qt.AlignLeft | Qt.AlignVCenter,
                         fm.elidedText(self.title, Qt.ElideRight, title_rect.width()))
        if badge_width:
            # 结果标签：低饱淡色底 + 细描边的小胶囊，比整排亮金描边框安静得多
            color = QColor(p.get(self.outcome_token, p['muted']))
            badge = QRectF(self.width() - inset - badge_width, top + 1, badge_width, max(2, line - 2))
            fill = QColor(color)
            fill.setAlpha(28)
            edge = QColor(color)
            edge.setAlpha(120)
            radius = (badge.height() - 1) / 2
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setPen(QPen(edge, 1))
            painter.setBrush(fill)
            painter.drawRoundedRect(badge.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
            painter.setPen(color)
            painter.drawText(badge.toRect().adjusted(6, 0, -6, 0), Qt.AlignCenter, self.outcome_label)
        meta_top = top + line + 2
        left_text, left_width, right_width = self.metadata_columns(fm, max(0, self.width() - 2 * inset))
        painter.setPen(QColor(p['accent_label'] if self.isChecked() else p['subtle']))
        painter.drawText(QRect(inset, meta_top, left_width, line), Qt.AlignLeft | Qt.AlignVCenter, left_text)
        painter.drawText(QRect(self.width() - inset - right_width, meta_top, right_width, line),
                         Qt.AlignRight | Qt.AlignVCenter, self.trailing_metadata)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.doubleClicked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class RepositoryLoadWorker(QThread):
    loaded=Signal(object,object)
    def __init__(self,repository,parent=None):
        super().__init__(parent);self.repository=repository
    def run(self):
        try:
            reports,warnings=self.repository.load(lazy_battles=True)
            self.loaded.emit(reports,warnings)
        except Exception as exc:
            self.loaded.emit(None,exc)


class SavedRecordDetailWorker(QThread):
    loaded=Signal(str,object,object)
    def __init__(self,repository,record_id,parent=None):
        super().__init__(parent);self.repository=repository;self.record_id=record_id
    def run(self):
        import gc
        was_enabled=gc.isenabled()
        if was_enabled:gc.disable()
        try:
            value=self.repository.load_record_detail(self.record_id);error=None
        except Exception as exc:
            value=None;error=exc
        finally:
            if was_enabled:
                try:gc.collect(0)
                except Exception:pass
                gc.enable()
        self.loaded.emit(self.record_id,value,error)


class SavedPacketRecordsWorker(QThread):
    loaded=Signal(object,object)
    def __init__(self,repository,record_ids,existing,parent=None):
        super().__init__(parent);self.repository=repository
        self.record_ids=tuple(record_ids);self.existing=set(existing)
    def run(self):
        from yylogs.battle_records import load_record_index
        reports=[];warnings=[]
        for record_id in self.record_ids:
            if record_id in self.existing:continue
            try:
                reports.append(load_record_index(self.repository.battle_store/record_id))
            except (OSError,ValueError,KeyError,TypeError,AttributeError) as exc:
                warnings.append(f'{record_id}: {exc}')
        self.loaded.emit(reports,warnings)


class AnnouncementWorker(QThread):
    loaded=Signal(object,str,object,str)
    def __init__(self,backend,parent=None):
        super().__init__(parent);self.backend=backend
    def run(self):
        from concurrent.futures import ThreadPoolExecutor
        from yylogs.announcements import fetch_announcement
        def fetch(feed):
            try:return fetch_announcement(feed=feed,backend=self.backend)
            except Exception:return None,'unavailable'
        with ThreadPoolExecutor(max_workers=2) as pool:
            general=pool.submit(fetch,'announcement')
            releases=pool.submit(fetch,'release')
            announcement,source=general.result()
            release,release_source=releases.result()
        self.loaded.emit(announcement,source,release,release_source)

class Window(QMainWindow):
    def __init__(self,workspace,*,close_to_tray=False,capture_backend='hook',defer_initial_load=False,
                 remember_overlays=True,fetch_announcements=False):
        from yylogs.capture_backends import BACKENDS
        if capture_backend not in BACKENDS:raise ValueError('Unknown capture backend')
        self.capture_backend=capture_backend
        from yylogs.online_update import installed_packet_executable
        self.update_executable=installed_packet_executable(capture_backend)
        self.pending_installer=None
        self._active_update_dialog=None
        self._update_shutdown_complete=False
        self.remember_overlays=remember_overlays and capture_backend=='packet'
        self._overlay_visibility_restored=False
        super().__init__(None, Qt.Window | Qt.FramelessWindowHint | Qt.WindowSystemMenuHint
                         | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint)
        self.repo=Repository(workspace);self.reports=[];self.current=None;self.dark=False;self.report_buttons=[];self.skill_dialogs=[];self.record_manage_mode=False;self.record_checked=set()
        self._record_manage_cache={};self._rows_manage_applied=None;self._records_all_visible=None;self._tab_icon_cache={};self._blank_pool=[];self._loading_pool=[]
        self.ui_preferences_record={'_ui_preferences_path':str(self.repo.workspace/'logs_research'/'ui_preferences.json') if self.repo.workspace else None,'_observation_preferences':{}}
        from yylogs.observation_preferences import preferences
        self.custom_theme_color=normalize_theme_color(preferences(self.ui_preferences_record).get(CUSTOM_THEME_COLOR_PREFERENCE))
        self.p=palette_with_custom_color(LIGHT,self.custom_theme_color)
        self.record_sort_mode=0
        self.lazy_records=bool(defer_initial_load)
        self.close_to_tray=close_to_tray;self._quit_requested=False;self.tray=None
        self._analysis_generation=0;self._analysis_worker=None;self._analysis_pending={}
        self._analysis_cache={};self._analysis_record=None;self._analysis_closing=False
        self._startup_worker=None
        self._record_detail_worker=None;self._record_detail_workers=set();self._record_detail_generation=0
        self._record_open_id=None
        self.analysis_timings=[]
        self._packet_saved_refreshes=set()
        self._saved_record_workers=set()
        self._announcement=None;self._announcement_source='unavailable'
        self._release_announcement=None;self._release_source='unavailable';self._announcement_worker=None
        self._release_reminded_this_run=set()
        self.archive_delete_mode_enabled=False
        self.archive_checked=set()
        self.archive_rows=[]
        self.archive_delete_worker=None
        self.archive_retention_worker=None
        self.setAccessibleName(APP_DISPLAY_NAME)
        self.setWindowTitle(APP_DISPLAY_NAME)
        self.setWindowIcon(app_icon());self.resize(1360,880);self.setMinimumSize(1040,720)
        from yylogs.ui_shell import build_shell
        build_shell(self,ACCOUNT_ID)
        from yylogs.announcements import load_cached_announcement
        self._announcement=load_cached_announcement(backend=capture_backend)
        self._release_announcement=load_cached_announcement(backend=capture_backend,feed='release')
        if fetch_announcements and self._announcement is None:self.announcements_button.setEnabled(False)
        self.resize_handles=make_resize_handles(self)
        layout_resize_handles(self)
        # RecordingControls refreshes once before the shell can connect its
        # signal. Seed the main status from the same local controller state.
        self.update_recording_status(self.recording_controls.controller.poll())
        self.record_bulk_host.setVisible(False)
        for index, name in enumerate(TAB_ICONS):
            self.tabs.setTabIcon(index, icon(name))
        from yylogs.capture_floating import CaptureFloatingWindow
        self.capture_floating=CaptureFloatingWindow(self.recording_controls,self)
        self.recording_controls.bind_floating(self.capture_floating)
        self.floating_opacity=self.recording_controls.floating_opacity
        self.recording_controls.show_floating.connect(self.toggle_capture_floating)
        self.capture_floating.visibility_changed.connect(self.update_capture_floating_label)
        self.capture_floating.user_hidden.connect(lambda:self.save_overlay_visibility('capture_floating_visible',False))
        self.capture_floating.open_main_requested.connect(self.open_main_window)
        self.buff_monitors = {}
        self.buff_monitor = None
        self._legacy_buff_monitor = None
        self.boss_resource = None
        self.boss_debuff = None
        self._unopened_buff_selection = None
        if capture_backend == 'packet':
            self.capture_floating.buff_diagnostic = self.buff_overlay_diagnostic
            self.recording_controls.show_own_buff.connect(self.toggle_own_buff)
            self.recording_controls.adjust_own_buff.connect(self.adjust_own_buff_layout)
            self.recording_controls.show_boss_debuff.connect(self.toggle_boss_debuff)
            self.recording_controls.show_boss_resource.connect(self.toggle_boss_resource)
            self.recording_controls.choose_monitor_buffs.connect(self.choose_monitor_buffs)
        self.setup_tray()
        QShortcut(QKeySequence("Ctrl+R"),self,activated=self.refresh_active)
        QShortcut(QKeySequence("Ctrl+E"),self,activated=lambda:self.export('json') if self.active_section=='observation' else None)
        self.tabs.currentChanged.connect(self.update_tab_layout)
        self.apply_theme();refresh_icons(self,self.p);self.update_tab_layout()
        if defer_initial_load:
            self._startup_worker=RepositoryLoadWorker(self.repo,self)
            self._startup_worker.loaded.connect(self._initial_load_finished)
            self.reload(from_disk=False)
            self.footer.setText('正在读取战斗记录…')
            self._startup_worker.start()
        else:
            self.reload()
        self.navigate('observation')
        if fetch_announcements:
            self._announcement_worker=AnnouncementWorker(capture_backend,self)
            self._announcement_worker.loaded.connect(self._announcement_loaded)
            self._announcement_worker.start()
    def _announcement_loaded(self,announcement,source,release,release_source):
        self._announcement_worker=None
        if self._analysis_closing:return
        self._announcement=announcement
        self._announcement_source=source
        self._release_announcement=release
        self._release_source=release_source
        self.announcements_button.setEnabled(True)
        from yylogs.announcements import is_newer_release, latest_release, release_is_snoozed
        if not is_newer_release(release,__version__):
            return
        release_version=latest_release(release)['release_version']
        if (release_version in self._release_reminded_this_run
                or release_is_snoozed(release_version,backend=self.capture_backend)):
            return
        self._release_reminded_this_run.add(release_version)
        QTimer.singleShot(0,self,lambda:self._show_announcement(release,release_source,'版本更新',snoozable=True))
    def show_announcement(self):
        self._show_announcement(self._announcement,self._announcement_source,'普通公告')
    def show_release_announcement(self):
        self._show_announcement(self._release_announcement,self._release_source,'版本更新')
    def _show_announcement(self,announcement,source,category,*,snoozable=False):
        if self._analysis_closing:return
        if category == '版本更新':
            from yylogs.announcements import latest_release
            selected=latest_release(announcement)
        else:
            selected=announcement
        if not selected:
            message=f'暂时无法获取{category}，请检查网络后重启 战鉴。' if source=='unavailable' else f'目前没有{category}。'
            QMessageBox.information(self,f'{APP_DISPLAY_NAME} {category}',message)
            return
        has_update_panel=(category=='版本更新' and self.update_executable is not None
                          and self.pending_installer is None and self._active_update_dialog is None)
        dialog=self._new_update_dialog(announcement=True) if has_update_panel else QDialog(self)
        dialog.setWindowTitle(f'{APP_DISPLAY_NAME} {category}')
        work_area=self.screen().availableGeometry()
        dialog.setFixedSize(min(600,work_area.width()-32),min(440,work_area.height()-64))
        layout=QVBoxLayout(dialog);layout.setContentsMargins(20,18,20,16);layout.setSpacing(12)
        if category=='版本更新':
            version=QLabel(f"版本 {selected['release_version']}");version.setProperty('kind','muted');layout.addWidget(version)
        title=QLabel();title.setTextFormat(Qt.PlainText);title.setText(selected['title'])
        title.setWordWrap(True);title.setProperty('kind','heading');layout.addWidget(title)
        scroll=QScrollArea(dialog);scroll.setWidgetResizable(True);scroll.setFrameShape(QFrame.NoFrame)
        scroll.setAccessibleName('公告内容');scroll.setFocusPolicy(Qt.StrongFocus)
        content=QWidget();content_layout=QVBoxLayout(content);content_layout.setContentsMargins(0,0,8,0)
        body=QLabel();body.setTextFormat(Qt.PlainText);body.setText(selected['body']);body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextSelectableByMouse);content_layout.addWidget(body)
        for link in selected['links']:
            action=QPushButton(link['label'],content);action.setMinimumHeight(34)
            action.clicked.connect(lambda checked=False,url=link['url'],owner=action:open_url_later(owner,QUrl(url)))
            content_layout.addWidget(action)
        content_layout.addStretch();scroll.setWidget(content);layout.addWidget(scroll,1)
        if has_update_panel:
            layout.addWidget(dialog.update_panel)
            close=dialog.cancel
            dismiss=dialog.reject
        else:
            close=QPushButton(dialog)
            dismiss=dialog.accept
            close.clicked.connect(dismiss)
        close.setText('本次不再提示' if snoozable else '关闭')
        if snoozable:
            def dismiss_for_week():
                from yylogs.announcements import snooze_release
                try:
                    snooze_release(selected['release_version'],backend=self.capture_backend)
                except OSError:
                    QMessageBox.warning(dialog,'无法保存提醒设置','未能保存 7 天的设置，本次仍不会重复提示。')
                dismiss()

            snooze=QPushButton('7 天内不再提示',dialog)
            snooze.clicked.connect(dismiss_for_week)
            snooze.setAutoDefault(False)
            close.setDefault(True)
            actions=QHBoxLayout();actions.addStretch();actions.addWidget(snooze);actions.addWidget(close)
            layout.addLayout(actions)
        else:
            layout.addWidget(close,0,Qt.AlignRight)
        scroll.setFocus()
        if has_update_panel:
            self._run_update_dialog(dialog)
        else:
            try:dialog.exec()
            finally:dialog.deleteLater()
    def _initial_load_finished(self,reports,error):
        self._startup_worker=None
        if self._analysis_closing:return
        if reports is None:
            self.empty.setText('战斗记录读取失败')
            if self.current is None:self.show_record_placeholder()
            QMessageBox.warning(self,'读取失败',f'未能读取已验证报告，原始文件没有改动。\n{error}')
            self.footer.setText('读取战斗记录失败，可点击刷新重试。')
            return
        # Preserve rows published by packet capture while this older startup
        # scan was still running.
        merged={row['id']:row for row in reports}
        for row in self.reports:
            current=merged.get(row['id'])
            if current is None or current.get('_lazy_record') and not row.get('_lazy_record'):
                merged[row['id']]=row
        from yylogs.data import apply_record_preferences
        self.reports=list(merged.values())
        apply_record_preferences(self.reports,self.repo._preferences())
        self.report_warnings=list(error or [])+list(getattr(self,'report_warnings',[]))
        self.reload(from_disk=False)
    def navigate(self,key):
        if self.archive_delete_worker is not None:
            self.section_buttons[self.active_section].setChecked(True)
            return
        from yylogs.ui_shell import navigate
        navigate(self,key)
    def choose_storage_folder(self, *, deferred=True):
        if deferred:
            defer_ui_call(self, lambda: self.choose_storage_folder(deferred=False))
            return
        if not self.storage_change_allowed():return
        target=QFileDialog.getExistingDirectory(self,'选择数据保存文件夹',str(self.repo.workspace or Path.home()))
        if target:self.change_storage_folder(Path(target))
    def reset_storage_folder(self):
        self.change_storage_folder(None)
    def _can_install_update(self):
        controller=self.recording_controls.controller
        return (controller.poll().get('state') not in
                ('preparing','recording','stopping','worker_lost','cleanup_unverified')
                and not controller.launch_pending and not getattr(controller,'round_action_running',False)
                and self.archive_delete_worker is None and getattr(self,'archive_retention_worker',None) is None
                and not getattr(self,'close_after_capture',False))
    def _new_update_dialog(self,*,announcement=False):
        from yylogs.runtime_paths import default_workspace
        from yylogs.update_dialog import UpdateDialog
        return UpdateDialog(self,default_workspace(self.capture_backend)/'updates',
                            self.update_executable.parent,announcement=announcement)
    def check_install_update(self):
        if (self.update_executable is None or self.pending_installer is not None
                or self._active_update_dialog is not None):return
        if not self._can_install_update():
            QMessageBox.information(self,'暂时无法更新','请先停止采集，等待保存和清理完成。')
            return
        self._run_update_dialog(self._new_update_dialog())
    def _run_update_dialog(self,dialog):
        self._active_update_dialog=dialog
        try:
            try:result=dialog.exec()
            finally:self._active_update_dialog=None
            if result==QDialog.Accepted:
                self._finish_install_update(dialog)
        finally:
            dialog.deleteLater()
    def _finish_install_update(self,dialog):
        from yylogs.online_update import remove_installer
        if dialog.installer is None:return
        if not self._can_install_update():
            remove_installer(dialog.installer)
            QMessageBox.information(self,'暂时无法更新','请先停止采集，等待保存和清理完成。')
            return
        self.pending_installer=(dialog.installer,self.update_executable,dialog.release)
        self.setEnabled(False)
        self.request_quit()
    def storage_change_allowed(self):
        controller=self.recording_controls.controller
        if controller.status.get('state') in ('preparing','recording','stopping','worker_lost','cleanup_unverified') or controller.launch_pending:
            QMessageBox.warning(self,'暂时无法更改','请先停止采集，并等待保存和后台清理完成。')
            return False
        return True
    def change_storage_folder(self,target):
        if not self.storage_change_allowed():return
        from yylogs.runtime_paths import save_workspace
        try:
            destination=save_workspace(target,backend=self.capture_backend)
        except (OSError,ValueError,TypeError) as exc:
            QMessageBox.warning(self,'保存目录失败',str(exc));return
        self.storage_pending_label.setText('重启后保存到：'+str(destination))
        self.storage_pending_label.show()
        QMessageBox.information(self,'保存目录已更新',
            f'重启 {APP_DISPLAY_NAME} 后生效。采集档案和战斗记录将保存到所选文件夹。\n'
            '旧数据保留在原位置，不自动搬移；切回原目录可查看，也可通过导出、导入转移战斗记录。')
    def toggle_capture_floating(self):
        if self.capture_floating.isVisible():
            self.capture_floating.hide_by_user()
        else:
            self.capture_floating.show_at_primary_top_left()
            self.save_overlay_visibility('capture_floating_visible',True)
            # 血量/真气已拆成独立悬浮窗：没单独关掉它时，跟着 DPS 悬浮窗一起出来。
            if self.capture_backend=='packet' and self._boss_resource_allowed():
                boss=self.ensure_boss_resource()
                boss.show_on_desktop(beside=self.capture_floating)
    def _boss_resource_allowed(self):
        path=self.capture_floating.preferences_path
        if not self.remember_overlays or path is None:return True
        from yylogs.observation_preferences import preferences
        return preferences({'_ui_preferences_path':path}).get('boss_resource_visible') is not False
    def update_capture_floating_label(self,visible):
        button=self.recording_controls.float_button
        label="隐藏悬浮控件" if visible else "显示悬浮控件"
        button.setChecked(visible)
        button.setText(label)
        button.setAccessibleName(label)
        if self.tray:
            self.tray_floating_action.setText("隐藏采集控件" if visible else "显示采集控件")
    def buff_overlay_diagnostic(self,latest,session,start_ms):
        monitors=[m for m in getattr(self,'buff_monitors',{}).values() if m is not None]
        boss=getattr(self,'boss_resource',None)
        if boss is not None and getattr(boss,'debuff_enabled',False):
            monitors.append(boss)
        if monitors:
            states=[m.diagnostic_state(latest,session,start_ms) for m in monitors]
            visible=[s for s in states if s['window']=='visible']
            minimized=[s for s in states if s['window']=='minimized']
            base=dict(visible[0] if visible else minimized[0] if minimized else states[0])
            base['window']='visible' if visible else 'minimized' if minimized else 'hidden'
            base['label']=next((s['label'] for s in visible if s.get('label')),None)
            base['selection_pending']=any(s.get('selection_pending') for s in states)
            for field in ('shown_self','shown_boss'):
                base[field]=sorted(set().union(*(s.get(field) or [] for s in states)))
            return base
        from yylogs.overlay_diagnostics import buff_state
        if self._unopened_buff_selection is None:
            from yylogs.live_buff_monitor import BuffSelection
            self._unopened_buff_selection=BuffSelection.load(
                self.capture_floating.preferences_path if self.remember_overlays else None)
        return buff_state(selection=self._unopened_buff_selection)
    def _ensure_boss_debuff_monitor(self):
        monitors=getattr(self,'buff_monitors',None)
        if monitors is None:
            monitors=self.buff_monitors={}
        monitor=monitors.get('boss')
        if monitor is None:
            from yylogs.own_buff_floating import OwnBuffFloatingWindow
            meter=self.capture_floating
            path=meter.preferences_path if self.remember_overlays else None
            monitor=OwnBuffFloatingWindow(self.recording_controls.controller,self,
                                          preferences_path=path,theme_palette=self.p,panel='boss')
            monitors['boss']=monitor
            own=monitors.get('own')
            if own is not None:
                monitor.adopt_selection(own.selection,sync_pending=bool(
                    getattr(own,'selection_sync_pending',False)))
            monitor.set_scale(meter.scale_percent)
            monitor.set_opacity(meter.opacity_slider.value())
            monitor.set_click_through(meter.click_through)
            monitor.visibility_changed.connect(
                lambda visible:self.update_buff_monitor_label('boss',visible))
            monitor.user_hidden.connect(lambda:self.save_overlay_visibility('boss_debuff_visible',False))
            meter.scale_changed.connect(monitor.set_scale)
            meter.opacity_changed.connect(monitor.set_opacity)
            meter.click_through_changed.connect(monitor.set_click_through)
            boss=getattr(self,'boss_resource',None)
            if boss is not None:
                monitor.bind_reference(boss)
        self.boss_debuff=monitor
        return monitor
    def ensure_buff_monitors(self):
        monitors=getattr(self,'buff_monitors',None)
        if monitors is None:
            monitors=self.buff_monitors={}
        if 'own' not in monitors:
            meter=self.capture_floating
            from yylogs.own_buff_floating import OwnBuffFloatingWindow
            path=meter.preferences_path if self.remember_overlays else None
            monitor=OwnBuffFloatingWindow(self.recording_controls.controller,self,
                                          preferences_path=path,theme_palette=self.p,panel='own')
            monitors['own']=monitor
            monitor.bind_meter(meter)
            monitor.set_scale(meter.scale_percent)
            monitor.set_opacity(meter.opacity_slider.value())
            monitor.set_click_through(meter.click_through)
            monitor.visibility_changed.connect(
                lambda visible:self.update_buff_monitor_label('own',visible))
            monitor.user_hidden.connect(lambda:self.save_overlay_visibility('own_buff_visible',False))
            monitor.selection_changed.connect(self._sync_buff_selection)
            meter.scale_changed.connect(monitor.set_scale)
            meter.opacity_changed.connect(monitor.set_opacity)
            meter.click_through_changed.connect(monitor.set_click_through)
            self.buff_monitor=monitor
        self._ensure_boss_debuff_monitor()
        return monitors
    def ensure_buff_monitor(self):
        """旧接口：返回兼容旧单窗合并模式的 Buff 监控窗；新界面用 ensure_buff_monitors。"""
        meter=self.capture_floating
        if self._legacy_buff_monitor is None:
            from yylogs.buff_monitor_floating import BuffMonitorFloatingWindow
            monitor=BuffMonitorFloatingWindow(self.recording_controls.controller,self,
                                              preferences_path=meter.preferences_path if self.remember_overlays else None,
                                              theme_palette=self.p)
            self._legacy_buff_monitor=monitor
            monitor.bind_meter(meter)
            monitor.set_scale(meter.scale_percent)
            monitor.set_opacity(meter.opacity_slider.value())
            monitor.set_click_through(meter.click_through)
            monitor.visibility_changed.connect(
                lambda visible:self.update_buff_monitor_label('own',visible))
            monitor.user_hidden.connect(lambda:self.save_overlay_visibility('buff_monitor_visible',False))
            meter.scale_changed.connect(monitor.set_scale)
            meter.opacity_changed.connect(monitor.set_opacity)
            meter.click_through_changed.connect(monitor.set_click_through)
        return self._legacy_buff_monitor
    def _sync_buff_selection(self,selection):
        sender=self.sender()
        pending=bool(getattr(sender,'selection_sync_pending',False)) if sender is not None else False
        for monitor in getattr(self,'buff_monitors',{}).values():
            if monitor is sender or monitor.selection==selection:
                continue
            monitor.adopt_selection(selection,sync_pending=pending)
    def choose_monitor_buffs(self):
        if self.capture_backend=='packet':
            self.ensure_buff_monitors()['own'].open_picker(
                owner=self,anchor=self.recording_controls.choose_buffs_button)
    def toggle_buff_window(self,panel):
        if self.capture_backend!='packet':return
        monitors=self.ensure_buff_monitors()
        if panel=='boss':
            self.toggle_boss_debuff()
            return
        monitor=monitors['own']
        if getattr(monitor,'adjust_mode',False):
            monitor.hide_by_user()
        elif monitor.isVisible():
            if getattr(monitor,'_empty_hidden',False) and not getattr(monitor,'_active',()):
                monitor.begin_adjust_mode()
            else:
                monitor.hide_by_user()
        else:
            monitor.show_on_desktop()
            self.save_overlay_visibility('own_buff_visible',True)
            if getattr(monitor,'_empty_hidden',False) and not getattr(monitor,'_active',()):
                monitor.begin_adjust_mode()
    def adjust_own_buff_layout(self):
        if self.capture_backend!='packet':return
        monitors=self.ensure_buff_monitors()
        monitor=monitors['own']
        if not monitor.isVisible():
            monitor.show_on_desktop()
            self.save_overlay_visibility('own_buff_visible',True)
        monitor.begin_adjust_mode(seconds=12)
        boss=monitors.get('boss')
        if boss is not None and boss.isVisible():
            boss.begin_adjust_mode(seconds=12)
    def toggle_boss_debuff(self):
        if self.capture_backend!='packet':return
        monitor=self._ensure_boss_debuff_monitor()
        if getattr(monitor,'adjust_mode',False):
            monitor.end_adjust_mode()
            if getattr(monitor,'_empty_hidden',False) and not getattr(monitor,'_active',()):
                monitor.hide_by_user()
        elif monitor.isVisible():
            if getattr(monitor,'_empty_hidden',False) and not getattr(monitor,'_active',()):
                monitor.begin_adjust_mode()
            else:
                monitor.hide_by_user()
        else:
            monitor.show_on_desktop()
            self.save_overlay_visibility('boss_debuff_visible',True)
            if getattr(monitor,'_empty_hidden',False) and not getattr(monitor,'_active',()):
                monitor.begin_adjust_mode()
    def toggle_own_buff(self):
        self.toggle_buff_window('own')
    def toggle_buff_monitor(self):
        self.toggle_own_buff()
    def update_buff_monitor_label(self,panel,visible=None):
        if visible is None:
            panel,visible='own',panel
        name='boss_debuff_button' if panel=='boss' else 'own_buff_button'
        button=getattr(self.recording_controls,name,None)
        if button is None:return
        direction = '隐藏' if visible else '显示'
        label = (f'{direction} Boss Debuff' if panel == 'boss' else f'{direction}自身 Buff')
        button.setChecked(visible)
        button.setText(label)
        button.setAccessibleName(label)
    def ensure_boss_resource(self):
        meter=self.capture_floating
        if self.boss_resource is None:
            from yylogs.boss_resource_floating import BossResourceFloatingWindow
            path=meter.preferences_path if self.remember_overlays else None
            boss=BossResourceFloatingWindow(self.recording_controls,self,
                                            preferences_path=path,theme_palette=self.p)
            self.boss_resource=boss
            boss.set_opacity(meter.opacity_slider.value())
            boss.set_click_through(meter.click_through)
            boss.visibility_changed.connect(self.update_boss_resource_label)
            boss.user_hidden.connect(lambda:self.save_overlay_visibility('boss_resource_visible',False))
            meter.opacity_changed.connect(boss.set_opacity)
            meter.click_through_changed.connect(boss.set_click_through)
            # Boss Debuff 已拆成独立悬浮窗，默认贴合在血条正下方作为位置参照。
            self._ensure_boss_debuff_monitor().bind_reference(boss)
        return self.boss_resource
    def toggle_boss_resource(self):
        if self.capture_backend!='packet':return
        boss=self.ensure_boss_resource()
        if boss.isVisible():
            boss.hide_by_user()
        else:
            boss.show_on_desktop(beside=self.capture_floating if self.capture_floating.isVisible() else None)
            self.save_overlay_visibility('boss_resource_visible',True)
    def update_boss_resource_label(self,visible):
        button=getattr(self.recording_controls,'boss_resource_button',None)
        if button is None:return
        label='隐藏血量窗' if visible else '显示血量窗'
        button.setChecked(visible)
        button.setText(label)
        button.setAccessibleName(label)
    def save_overlay_visibility(self,key,visible):
        path=self.capture_floating.preferences_path
        if not self.remember_overlays or path is None:return
        from yylogs.observation_preferences import save_preference
        try:
            save_preference({'_ui_preferences_path':path},key,visible)
        except (OSError,ValueError,TypeError):
            self.footer.setText('悬浮窗设置未保存，下次可能无法恢复')
    def restore_overlay_visibility(self, force=False):
        if (self._overlay_visibility_restored or not self.remember_overlays
                or self._analysis_closing or (not force and not self.isVisible())):
            return
        self._overlay_visibility_restored=True
        path=self.capture_floating.preferences_path
        if path is None:return
        from yylogs.observation_preferences import preferences
        saved=preferences({'_ui_preferences_path':path})
        meter=self.capture_floating
        if saved.get('capture_floating_visible') is True and not meter.isVisible():
            meter.show_at_primary_top_left()
        legacy = saved.get('buff_monitor_visible') is True
        own_pref = saved.get('own_buff_visible', legacy)
        if own_pref is True:
            monitors = self.ensure_buff_monitors()
            if not monitors['own'].isVisible():
                monitors['own'].show_on_desktop()
        if self.capture_backend=='packet':
            boss_pref=saved.get('boss_resource_visible')
            debuff_pref=saved.get('boss_debuff_visible')
            show_boss = (boss_pref is True
                         or (boss_pref is None and (debuff_pref is True or meter.isVisible())))
            if show_boss:
                boss=self.ensure_boss_resource()
                if not boss.isVisible():
                    boss.show_on_desktop(beside=meter if meter.isVisible() else None)
            if debuff_pref is True:
                debuff=self._ensure_boss_debuff_monitor()
                if not debuff.isVisible():
                    debuff.show_on_desktop()
    def open_default_overlays_on_startup(self):
        """软件启动时默认打开 Boss Debuff、自身 Buff、血量与悬浮控件四个悬浮窗。

        与 restore_overlay_visibility 不同：这里不看用户上次关掉的记录，每次启动
        都按默认布局把四个窗打开并记回偏好；启动后用户仍可手动关闭，下次再开软件
        会重新默认打开。
        """
        if (not self.remember_overlays or self._analysis_closing
                or self.capture_backend!='packet'):
            return
        meter=self.capture_floating
        if not meter.isVisible():
            meter.show_at_primary_top_left()
        own=self.ensure_buff_monitors().get('own')
        if own is not None and not own.isVisible():
            own.show_on_desktop()
        boss=self.ensure_boss_resource()
        if not boss.isVisible():
            boss.show_on_desktop(beside=meter if meter.isVisible() else None)
        debuff=self._ensure_boss_debuff_monitor()
        if not debuff.isVisible():
            debuff.show_on_desktop()
        for key in ('capture_floating_visible','own_buff_visible',
                    'boss_resource_visible','boss_debuff_visible'):
            self.save_overlay_visibility(key,True)
    def showEvent(self,event):
        super().showEvent(event)
        if self.remember_overlays and not self._overlay_visibility_restored:
            # Restore desktop visibility only, after the workbench is shown.
            QTimer.singleShot(0,self,self.restore_overlay_visibility)
    def setup_tray(self):
        if not self.close_to_tray or not QSystemTrayIcon.isSystemTrayAvailable():return
        self.tray=QSystemTrayIcon(self.windowIcon(),self)
        self.tray.setToolTip(f"{APP_DISPLAY_NAME} · PVE 战斗分析")
        menu=QMenu()
        self.tray_open_action=menu.addAction("打开主界面");self.tray_open_action.triggered.connect(self.open_main_window)
        self.tray_floating_action=menu.addAction("显示采集控件");self.tray_floating_action.triggered.connect(self.toggle_capture_floating)
        menu.addSeparator()
        self.tray_quit_action=menu.addAction(f"退出 {APP_DISPLAY_NAME}");self.tray_quit_action.triggered.connect(self.request_quit)
        self.tray_menu=menu;self.tray.setContextMenu(menu)
        self.tray.activated.connect(self.tray_activated)
        self.tray.show()
    def tray_activated(self,reason):
        if reason in (QSystemTrayIcon.Trigger,QSystemTrayIcon.DoubleClick):self.open_main_window()
    def hide_to_tray(self):
        if not self.tray or not self.tray.isVisible():return False
        self.hide();return True
    def request_quit(self):
        self._quit_requested=True
        self.close()
    def finish_quit(self):
        app=QApplication.instance()
        if app is not None:app.quit()
    def open_main_window(self):
        if self.isMinimized():self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.show()
        self.raise_();self.activateWindow()
    def refresh_active(self):
        if self.archive_delete_worker is not None:
            return
        if self._startup_worker is not None and self._startup_worker.isRunning():
            return
        if self.active_section=='archive':self.refresh_archives()
        elif self.active_section=='capture':self.recording_controls.refresh()
        else:self.reload()
    def refresh_archives(self):
        if self.archive_delete_worker is not None or getattr(self, 'archive_retention_worker', None) is not None:
            return
        from yylogs.ui_shell import refresh_archives
        refresh_archives(self)
    def filter_archives(self,query):
        from yylogs.fuzzy_search import FuzzyQuery
        pattern=FuzzyQuery(query);visible=0
        for index,row in enumerate(getattr(self,'archive_rows',[])):
            match=pattern.match(row['values'])
            self.archive_table.setRowHidden(index,not match);visible+=bool(match)
        self.archive_count.setText(f'{visible} 条记录')
        self.archive_empty.setText('没有匹配的采集档案' if not pattern.empty else '暂无采集档案')
        self.archive_results.setCurrentWidget(self.archive_table if visible else self.archive_empty)
        self.update_archive_selection()
    def set_archive_delete_mode(self,enabled):
        if self.archive_delete_worker is not None:
            return
        from yylogs.archive_actions import set_mode
        set_mode(self,enabled)
        self.archive_select_mode.setText('退出多选' if enabled else '多选删除')
        if enabled:
            self.archive_select_mode.clicked.disconnect()
            self.archive_select_mode.clicked.connect(lambda:self.set_archive_delete_mode(False))
        else:
            self.archive_select_mode.clicked.disconnect()
            self.archive_select_mode.clicked.connect(lambda:self.set_archive_delete_mode(True))
    def archive_item_changed(self,item):
        from yylogs.archive_actions import check_changed
        check_changed(self,item)
    def select_all_archives(self,clear=False):
        from yylogs.archive_actions import select_all
        select_all(self,clear)
    def selected_archive(self):
        row=self.archive_table.currentRow()
        entries=getattr(self,'archive_rows',[])
        return entries[row] if 0<=row<len(entries) and not self.archive_table.isRowHidden(row) else None
    def update_archive_selection(self):
        row=self.selected_archive()
        rows=selected_rows(self)
        single=self.archive_delete_worker is None and not self.archive_delete_mode_enabled
        self.archive_folder_button.setEnabled(row is not None and single)
        self.archive_open_button.setEnabled(bool(row and row['ready']) and single)
        self.archive_import_button.setEnabled(bool(row) and single)
        controller=self.recording_controls.controller
        self.archive_delete_button.setEnabled(self.archive_delete_worker is None
            and getattr(self,'archive_retention_worker',None) is None
            and not getattr(controller,'round_action_running',False)
            and bool(rows) and all(row['deletable'] for row in rows))
        self.archive_selection_count.setText(f'已选 {len(rows)} 次' if self.archive_delete_mode_enabled else '')
    def delete_selected_archive(self):
        delete_selected(self)
    def start_archive_delete(self,worker):
        if self.archive_delete_worker is not None or getattr(self, 'archive_retention_worker', None) is not None:
            return
        self.archive_delete_worker=worker
        self.sections.setEnabled(False)
        for button in self.section_buttons.values():button.setEnabled(False)
        self.refresh_button.setEnabled(False)
        self.recording_controls.archive_delete_busy=True
        self.recording_controls.refresh()
        self.update_archive_selection()
        self.archive_delete_progress("正在核验采集档案…")
        worker.progress.connect(self.archive_delete_progress)
        worker.finished.connect(self.finish_archive_delete)
        worker.start()
    def archive_delete_progress(self,message):
        if self.archive_delete_worker is not None:
            self.footer.setText(message)
    def finish_archive_delete(self):
        worker=self.archive_delete_worker
        controller=self.recording_controls.controller
        if controller.finalized and controller.folder in worker.deleted:
            controller.folder=None
            controller.status={"state":"idle"}
        self.archive_checked.difference_update(worker.deleted)
        self.recording_controls.archive_delete_busy=False
        self.recording_controls.refresh()
        self.archive_delete_worker=None
        self.sections.setEnabled(True)
        for button in self.section_buttons.values():button.setEnabled(True)
        self.refresh_button.setEnabled(True)
        count=len(worker.deleted)
        record_count=len(getattr(worker,'deleted_records',()))
        error=worker.error
        worker.deleteLater()
        self.refresh_archives()
        if record_count:
            self.reload()
            self.archive_note.setText(f"已删除 {count} 次采集、{record_count} 条关联战斗记录")
            self.footer.setText(f"已删除 {count} 条采集记录，{record_count} 条关联战斗记录")
        else:
            self.archive_note.setText(f"已删除 {count} 次采集")
            self.footer.setText(f"已删除 {count} 条采集记录")
        if error is not None:
            QMessageBox.warning(self,"删除未全部完成",f"已删除 {count} 次采集。\n{error}")
    def open_selected_archive(self):
        if self.archive_delete_mode_enabled or self.archive_delete_worker is not None:
            return
        row=self.selected_archive()
        if row and row['ready']:self.show_manual_capture(row['folder'])
    def import_selected_archive(self):
        row=self.selected_archive()
        if not row:
            return
        try:
            report=import_capture(row["folder"],self.repo.battle_store)
            self.reload()
            self.select(next(r for r in self.reports if r["id"]==report["id"]))
            self.navigate("observation")
            self.footer.setText("已导入战斗记录：原始采集保留在采集档案。")
        except (OSError,ValueError,KeyError,TypeError) as exc:
            QMessageBox.warning(self,"导入失败","本次采集没有改动。\n"+str(exc))
    def open_archive_folder(self):
        row=self.selected_archive()
        if row:
            folder=QUrl.fromLocalFile(str(row['folder']))
            defer_ui_call(self, lambda: QDesktopServices.openUrl(folder))
    def show_legacy_status(self,health=False):
        dialog=QDialog(self);dialog.setWindowTitle(f'{APP_DISPLAY_NAME} · 历史采集诊断');dialog.resize(980,720);dialog.setMinimumSize(740,560)
        box=QVBoxLayout(dialog);box.setContentsMargins(24,20,24,20)
        heading=label('历史 Boss 血量' if health else '采集诊断','heading');box.addWidget(heading)
        note=label('独立诊断窗口 · 不代表当前采集状态，不与所选伤害报告合并。','muted');note.setWordWrap(True);box.addWidget(note)
        scroll=self.live_page();box.addWidget(scroll,1)
        close=QPushButton('关闭诊断');close.clicked.connect(dialog.accept);box.addWidget(close,0,Qt.AlignRight)
        self.legacy_dialog=dialog;self.legacy_page=scroll.widget()
        if health:self.legacy_page.show_imported()
        else:self.legacy_page.mode.setCurrentIndex(self.legacy_page.mode.findData('live'))
        dialog.setAttribute(Qt.WA_DeleteOnClose);dialog.show()
        return self.legacy_page
    def update_recording_status(self,state):
        from yylogs.capture_status_text import capture_status_text
        message=capture_status_text(state)
        self.side_status.setText(message)
        self.side_status.setVisible(state['state'] not in ('idle','saved') or message.startswith('采集失败'))
        archive_key = (state.get('folder'), state.get('state'), state.get('cleanup_verified'))
        if (self.archive_delete_worker is None and getattr(self, 'active_section', None) == 'archive'
                and archive_key != getattr(self, '_archive_status_key', None)):
            self._archive_status_key = archive_key
            QTimer.singleShot(0, self, self.refresh_archives)
        if (self.capture_backend=='packet' and state.get('backend')=='packet'
                and (state.get('deferred_record_ids')
                     or state.get('state') in ('saved','failed') and state.get('cleanup_verified') is True
                     or state.get('state') in ('preparing','recording','stopping')
                     and state.get('rounds_saved_verified') is True)):
            ids=list(dict.fromkeys([*(state.get('record_ids') or ()),*(state.get('deferred_record_ids') or ())]))
            if (isinstance(ids,list) and 0<len(ids)<=500
                    and all(isinstance(value,str) and value.startswith('battle_')
                            and len(value)==31 and all(c in '0123456789abcdef' for c in value[7:]) for value in ids)):
                key=(str(state.get('folder') or ''),tuple(sorted(set(ids))))
                if key not in self._packet_saved_refreshes:
                    if len(self._packet_saved_refreshes)>=64:self._packet_saved_refreshes.clear()
                    self._packet_saved_refreshes.add(key)
                    QTimer.singleShot(0,self,lambda record_ids=key[1]:self.refresh_saved_packet_records(record_ids))
        if getattr(self,"close_after_capture",False) and self.recording_controls.controller.finalized:
            self.close_after_capture=False
            if state["state"] in ("saved","failed"):QTimer.singleShot(0,self,self.close)
    def refresh_saved_packet_records(self,record_ids):
        if self._analysis_closing:return
        existing={row['id'] for row in self.reports}
        valid_ids=[]
        for record_id in dict.fromkeys(record_ids):
            if record_id in existing:continue
            if (not isinstance(record_id,str) or len(record_id)!=31 or not record_id.startswith('battle_')
                    or any(c not in '0123456789abcdef' for c in record_id[7:])):continue
            valid_ids.append(record_id)
        if not valid_ids:
            return
        worker=SavedPacketRecordsWorker(self.repo,valid_ids,existing,self)
        self._saved_record_workers.add(worker)
        worker.loaded.connect(lambda reports,warnings,w=worker,ids=tuple(valid_ids):
                              self._saved_packet_records_loaded(w,ids,reports,warnings))
        worker.finished.connect(lambda w=worker:self._saved_record_workers.discard(w))
        worker.start()
    def _saved_packet_records_loaded(self,worker,record_ids,reports,warnings):
        if self._analysis_closing:return
        from yylogs.data import apply_record_preferences
        existing={row['id'] for row in self.reports}
        self.reports.extend(report for report in reports if report['id'] not in existing)
        self.report_warnings=list(getattr(self,'report_warnings',[]))+warnings
        apply_record_preferences(self.reports,self.repo._preferences())
        self.reload(from_disk=False)
        loaded={row['id'] for row in self.reports}
        missing=[record_id for record_id in record_ids if record_id not in loaded]
        if missing:
            errors='; '.join(message for message in getattr(self,'report_warnings',[])
                             if any(record_id in message for record_id in missing))
            from yylogs.capture_status_text import failure_reason
            reason=failure_reason(errors) if errors else '记录未出现在列表，请检查文件是否仍存在'
            self.footer.setText('采集日志已保存，但战斗记录读取失败：'+reason)
        else:
            self.footer.setText(f'采集成功 · {len(record_ids)} 条战斗记录已更新')
    def show_manual_capture(self,folder):
        if self.archive_delete_worker is not None:
            return
        try:
            folder=Path(folder).resolve();base=(Path(self.repo.workspace)/"logs_research/manual_captures").resolve()
            if folder.parent!=base:raise ValueError("采集目录不属于当前工作区")
            if self.capture_backend=='packet' and (folder/'packet_records.json').is_file():
                from yylogs.manual_recording import read_json
                from yylogs.battle_records import load_record
                ids=(read_json(folder/'packet_records.json') or {}).get('record_ids') or []
                if not ids:raise ValueError('尚无已保存的战斗记录')
                last=ids[-1]
                if not isinstance(last,str) or len(last)!=31 or not last.startswith('battle_') or any(c not in '0123456789abcdef' for c in last[7:]):
                    raise ValueError('战斗记录标识无效')
                report=load_record(self.repo.battle_store/last)
                self.refresh_saved_packet_records(ids)
                self.select(next(r for r in self.reports if r['id']==report['id']))
                self.navigate('observation')
                return
            if (folder/'packet_capture_result.json').is_file():
                report=import_capture(folder,self.repo.battle_store)
                self.reload();self.select(next(r for r in self.reports if r['id']==report['id']))
                self.navigate('observation')
                return
            from yylogs.self_buff_timeline import build_timeline
            from yylogs.self_buff_views import SelfBuffTimelineDialog
            folder=Path(folder).resolve();base=(Path(self.repo.workspace)/"logs_research/manual_captures").resolve()
            if folder.parent!=base:raise ValueError("采集目录不属于当前工作区")
            report=build_timeline(folder);dialog=SelfBuffTimelineDialog(report,self.p,self,capture_folder=folder,
                                                                      record_store=self.repo.battle_store)
            dialog.linked_record.connect(self.settlement_record_added)
            # A saved manual session opens the verified battle view, never
            # silently promotes preparation/tail diagnostics into combat time.
            dialog.setAttribute(Qt.WA_DeleteOnClose);dialog.show();self.self_buff_dialog=dialog
        except (OSError,ValueError,KeyError,TypeError) as exc:QMessageBox.warning(self,"本次记录暂不可用",str(exc))
    def persist_overlay_state(self):
        """把悬浮窗当前大小、位置、缩放与透明度统一落盘（退出/隐藏到托盘时调用）。"""
        targets = list(getattr(self, 'buff_monitors', {}).values())
        legacy = getattr(self, '_legacy_buff_monitor', None)
        if legacy is not None:
            targets.append(legacy)
        for name in ('capture_floating', 'boss_resource'):
            window = getattr(self, name, None)
            if window is not None:
                targets.append(window)
        for window in targets:
            save = getattr(window, 'save_state', None)
            if callable(save):
                try:
                    save()
                except Exception:
                    pass
    def closeEvent(self,event):
        if self.archive_delete_worker is not None:
            self._quit_requested=False
            event.ignore()
            return
        if self.close_to_tray and self.tray and not self._quit_requested and self.hide_to_tray():
            event.ignore();return
        update_dialog=self._active_update_dialog
        if update_dialog is not None and update_dialog.isVisible():
            update_dialog.reject()
            if update_dialog.worker is not None:
                event.ignore();QTimer.singleShot(100,self,self.close);return
        controls=getattr(self,"recording_controls",None)
        if controls and getattr(controls.controller, 'round_action_running', False):
            event.ignore();QTimer.singleShot(150,self,self.close);return
        if controls and controls.controller.busy:
            self.close_after_capture=True;controls.controller.stop();controls.refresh();event.ignore();return
        if controls and controls.controller.status["state"] in ("cleanup_unverified","worker_lost"):
            self.close_after_capture=False;self._quit_requested=False;event.ignore()
            QMessageBox.warning(self,"清理尚未核验","保留此窗口和诊断目录。不要再次采集；若无法确认 Hook 已卸载，请退出并重启游戏，再处理残留会话。")
            return
        self._analysis_closing=True
        announcement_worker=self._announcement_worker
        if announcement_worker and announcement_worker.isRunning():
            if not announcement_worker.wait(6000):
                event.ignore();QTimer.singleShot(100,self,self.close);return
            self._announcement_worker=None
        startup_worker=self._startup_worker
        if startup_worker and startup_worker.isRunning():
            if not startup_worker.wait(2000):
                event.ignore();QTimer.singleShot(100,self,self.close);return
            self._startup_worker=None
        saved_workers=list(self._saved_record_workers)
        for saved_worker in saved_workers:
            if saved_worker.isRunning() and not saved_worker.wait(2000):
                event.ignore();QTimer.singleShot(100,self,self.close);return
        self._saved_record_workers.clear()
        worker=self._analysis_worker
        if worker and worker.isRunning():
            worker.requestInterruption()
            if not worker.wait(2000):
                event.ignore();QTimer.singleShot(100,self,self.close);return
        # Closing the parent destroys child dialogs without delivering their
        # closeEvent. Stop local readers before their QThreads can be destroyed.
        from yylogs.damage_candidate_views import DamageCandidateDialog
        readers=self.findChildren(DamageCandidateDialog)
        from yylogs.member_status_views import MemberStatusPage
        for page in self.findChildren(MemberStatusPage):
            if not page.stop_worker():
                event.ignore();QTimer.singleShot(100,self,self.close);return
        detail_workers=[worker for dialog in readers for worker in
                        (dialog.worker,dialog.settlement_worker,dialog.link_worker) if worker is not None]
        for worker in detail_workers:
            if worker.isRunning():worker.requestInterruption()
        for worker in detail_workers:
            if worker.isRunning() and not worker.wait(2000):
                event.ignore();QTimer.singleShot(100,self,self.close);return
        for monitor in getattr(self,'buff_monitors',{}).values():
            monitor.close_picker()
            monitor.hide()
        if getattr(self,'_legacy_buff_monitor',None) is not None:
            self._legacy_buff_monitor.close_picker()
            self._legacy_buff_monitor.hide()
        if getattr(self,'boss_resource',None) is not None:
            self.boss_resource.shutdown()
        self.capture_floating.shutdown()
        if self.tray:self.tray.hide()
        event.accept()
        self._update_shutdown_complete=self.pending_installer is not None
        if self._quit_requested:QTimer.singleShot(0,self,self.finish_quit)
    def show_self_buff_timeline(self):
        if self.repo.workspace:
            try:
                base=(Path(self.repo.workspace)/"logs_research/manual_captures").resolve()
                pointer=base/"latest_saved.json"
                if pointer.is_file():
                    item=json.loads(pointer.read_text(encoding="utf-8-sig"));folder=Path(item["folder"]).resolve()
                    if folder.parent!=base or not (folder/"self_buff_timeline.json").is_file():raise ValueError("最近采集指针无效")
                    self.show_manual_capture(folder);return
            except (OSError,ValueError,KeyError,TypeError) as exc:
                QMessageBox.warning(self,"最近手动采集暂不可用",str(exc));return
        from yylogs.self_buff_views import SelfBuffTimelineDialog
        from yylogs.self_buff_timeline import build_timeline,SelfBuffTimelineError
        import sys
        try:
            report=None
            if self.repo.workspace:
                base=Path(self.repo.workspace)/"logs_research/rdps_buff_hook_route_20261026"
                pointer=base/"CURRENT_LIVE_TEST.txt"
                if pointer.exists():
                    folder=Path(pointer.read_text("utf-8-sig").strip()).resolve()
                    if folder.parent!=base.resolve():raise SelfBuffTimelineError("采集记录路径不属于当前工作区")
                    report=build_timeline(folder)
            if report is None:
                bundle=Path(getattr(sys,"_MEIPASS",Path(__file__).resolve().parent.parent))/"yylogs/resources/self_buff_timeline.json"
                if bundle.exists():report=json.loads(bundle.read_text("utf-8-sig"))
            if report is None:raise SelfBuffTimelineError("没有已结束的自身 Buff 采集记录；此按钮不会启动采集。")
            dialog=SelfBuffTimelineDialog(report,self.p,self);dialog.setAttribute(Qt.WA_DeleteOnClose);dialog.show();self.self_buff_dialog=dialog
        except (OSError,ValueError,KeyError,TypeError) as exc:QMessageBox.warning(self,"自身 Buff 时间轴暂不可用",str(exc))
    def update_tab_layout(self,*args):
        records=getattr(self,'active_section','observation')=='observation'
        self._refresh_tab_icons()
        opened=bool(self.current and self._record_open_id==self.current['id'])
        loading_record=bool(opened and self.current.get('_lazy_record'))
        if records and loading_record:
            index=self.tabs.currentIndex()
            if not getattr(self.tabs.widget(index),'_record_loading_page',False):
                page=self._loading_page('本场战斗记录',self.current['id'])
                blocked=self.tabs.blockSignals(True)
                try:self.replace_page(index,page)
                finally:self.tabs.blockSignals(False)
        if records and opened and not loading_record:self.ensure_analysis_tab(self.tabs.currentIndex())
        if records and self.tabs.currentIndex() in getattr(self,'loaded_analysis_tabs',set()):
            page=self.tabs.currentWidget()
            if getattr(self,'_last_analysis_visible',None) is not page:
                from yylogs.analysis_loading import reveal_page
                reveal_page(page);self._last_analysis_visible=page
        else:self._last_analysis_visible=None
        if opened and not loading_record:self.caption.setText(getattr(self,'history_caption',''))
        self.export_button.setEnabled(records and opened)
        self.export_button.setToolTip('导出当前选中的记录；不导出其他会话或历史诊断')
    def _refresh_tab_icons(self):
        icon_size = self.tabs.iconSize().width()
        dpr = self.devicePixelRatioF()
        cache = self._tab_icon_cache
        for index,name in enumerate(TAB_ICONS):
            color=self.p["accent_text"] if self.tabs.currentIndex()==index else self.p["muted"]
            key=(index,name,color,icon_size,round(dpr,2))
            symbol=cache.get(key)
            if symbol is None:
                symbol=icon(name,color,icon_size,dpr)
                cache[key]=symbol
            if self.tabs.tabIcon(index).cacheKey()!=symbol.cacheKey():self.tabs.setTabIcon(index,symbol)
    def apply_theme(self):
        self.setStyleSheet(workbench_styles(self.p))
        self.setPalette(native_palette(self.palette(), self.p))
        # 搜索框左侧放大镜：跟本程序 SearchBox 一个观感，颜色取当前主题的次弱色
        for name in ("search", "archive_search"):
            field = getattr(self, name, None)
            if field is None:
                continue
            actions = getattr(self, "_search_icon_actions", None)
            if actions is None:
                actions = self._search_icon_actions = {}
            symbol = icon("search", self.p["faint"], 16, self.devicePixelRatioF())
            action = actions.get(name)
            if action is None:
                actions[name] = field.addAction(symbol, QLineEdit.ActionPosition.LeadingPosition)
            else:
                action.setIcon(symbol)
        if hasattr(self, "capture_floating"):self.capture_floating.apply_theme(self.p)
        if getattr(self, "buff_monitors", None):
            for monitor in self.buff_monitors.values():
                monitor.apply_theme(self.p)
        if getattr(self, "_legacy_buff_monitor", None) is not None:
            self._legacy_buff_monitor.apply_theme(self.p)
        elif getattr(self, "buff_monitor", None) is not None:
            self.buff_monitor.apply_theme(self.p)
        if getattr(self, "boss_resource", None) is not None:self.boss_resource.apply_theme(self.p)
        if hasattr(self, "theme"):
            self.theme.setText("切换浅色" if self.dark else "切换深色")
            self.theme.setProperty("uiIcon", "sun" if self.dark else "moon")
            self.theme.setAccessibleName(self.theme.text())
            self.theme.setToolTip(self.theme.text())
        if hasattr(self, 'theme_color_button'):
            self.theme_color_button.setText(self.p['accent'].upper())
            self.theme_color_button.setAccessibleDescription('当前颜色 '+self.p['accent'].upper()+'；应用于界面强调色和自身 Buff 条')
            self.theme_color_button.setToolTip('选择颜色并应用到主界面、悬浮窗与自身 Buff 条')
            self.theme_color_button.setStyleSheet(
                f"QPushButton#themeColorButton{{background:{self.p['primary']};color:{self.p['primary_text']};"
                f"border:1px solid {self.p['line']};padding:5px 12px;border-radius:6px}}"
                f"QPushButton#themeColorButton:hover{{background:{self.p['primary_hover']}}}"
                f"QPushButton#themeColorButton:focus{{border:2px solid {self.p['accent']}}}")
            self.theme_color_reset_button.setEnabled(self.custom_theme_color is not None)
    def arrange_metrics(self):
        if not hasattr(self,'metric_cards'):return
        compact = self.width() < 1200
        side_margins = self.sidebar.layout().contentsMargins()
        sidebar_width = max(132 if compact else 148,
                            max(button.sizeHint().width() for button in self.section_buttons.values())
                            + side_margins.left() + side_margins.right())
        self.sidebar.setFixedWidth(sidebar_width)
        self.record_list_panel.setMinimumWidth(0)
        inset = 8 if compact else 12
        self.main.box.setContentsMargins(inset, 12, inset, 6)
        if not self.metric_cards:return
        margins = self.metrics.contentsMargins()
        metric_width = max(card.sizeHint().width() for card in self.metric_cards)
        # Leave room for the history rail, the outer gutters and a content scrollbar.
        available = self.width() - sidebar_width - 82 - margins.left() - margins.right()
        columns = 4 if 4 * metric_width + 3 * self.metrics.horizontalSpacing() <= available else 2
        first = self.metrics.itemAtPosition(0, 0)
        if first and first.widget() is self.metric_cards[0] and getattr(self, '_metric_columns', None) == columns:
            return
        self._metric_columns = columns
        for card in self.metric_cards:self.metrics.removeWidget(card)
        for i,card in enumerate(self.metric_cards):self.metrics.addWidget(card,i//columns,i%columns)
        for i in range(4):self.metrics.setColumnStretch(i,1 if i<columns else 0)
    def resizeEvent(self,event):
        super().resizeEvent(event)
        if hasattr(self,'metrics'):self.arrange_metrics()
        if hasattr(self,'resize_handles'):layout_resize_handles(self)
    def changeEvent(self,event):
        super().changeEvent(event)
        if event.type()==QEvent.WindowStateChange and hasattr(self,'resize_handles'):
            layout_resize_handles(self)
            update_maximize_button(self)
    def toggle_theme(self):
        self.dark=not self.dark;self.p=palette_with_custom_color(DARK if self.dark else LIGHT,self.custom_theme_color);self.apply_theme();refresh_icons(self,self.p);self.update_tab_layout()
        self.refresh_theme_dependent_content()
    def choose_theme_color(self):
        initial=QColor(self.custom_theme_color or (DARK if self.dark else LIGHT)['accent'])
        color=QColorDialog.getColor(initial,self,'选择界面主题颜色')
        if not color.isValid():return
        self.custom_theme_color=color.name(QColor.HexRgb).upper()
        self._save_theme_color()
        self.p=palette_with_custom_color(DARK if self.dark else LIGHT,self.custom_theme_color)
        self.apply_theme();refresh_icons(self,self.p);self.update_tab_layout()
        self.refresh_theme_dependent_content()
    def reset_theme_color(self):
        self.custom_theme_color=None
        self._save_theme_color()
        self.p=DARK if self.dark else LIGHT
        self.apply_theme();refresh_icons(self,self.p);self.update_tab_layout()
        self.refresh_theme_dependent_content()
    def _save_theme_color(self):
        from yylogs.observation_preferences import save_preference
        try:
            save_preference(self.ui_preferences_record,CUSTOM_THEME_COLOR_PREFERENCE,self.custom_theme_color)
        except (OSError,ValueError,TypeError) as exc:
            QMessageBox.warning(self,'主题颜色无法保存',str(exc))
    def refresh_theme_dependent_content(self):
        self.sync_favorite_button()
        if self.current and self._record_open_id==self.current['id']:
            if self.current.get("_lazy_record"):
                worker=self._record_detail_worker
                if worker and worker.isRunning() and worker.record_id==self.current['id']:
                    self.show_record_loading()
                else:
                    self.show_record_placeholder()
            else:self.render()
        else:
            self.show_record_placeholder()
    def clear_layout(self,layout):
        while layout.count():
            item=layout.takeAt(0)
            if item.widget():item.widget().hide();item.widget().deleteLater()
    def ordered_history(self):
        if not self.record_sort_mode:
            return self.reports
        direction = 1 if self.record_sort_mode == 1 else -1

        def by_duration(report):
            value = record_duration(report)
            return (value is None, direction * value if value is not None else 0)

        return sorted(self.reports, key=by_duration)
    def sync_record_sort_button(self):
        text, hint = RECORD_SORT_STATES[self.record_sort_mode]
        self.record_sort_button.setText(text)
        self.record_sort_button.setChecked(bool(self.record_sort_mode))
        self.record_sort_button.setAccessibleName("战斗记录排序："+text)
        self.record_sort_button.setToolTip(hint)
    def cycle_record_sort(self):
        self.record_sort_mode = (self.record_sort_mode + 1) % len(RECORD_SORT_STATES)
        self.sync_record_sort_button()
        self.reorder_record_rows()
        self.history_scroll.verticalScrollBar().setValue(0)
    def link_history_tab_order(self):
        previous = self.record_bulk_delete_button
        for report, button in self.report_buttons:
            _, check = self.record_rows[report["id"]]
            QWidget.setTabOrder(previous, check)
            QWidget.setTabOrder(check, button)
            previous = button
    def reorder_record_rows(self):
        ordered = self.ordered_history()
        ids = [report["id"] for report in ordered]
        if ids == [report["id"] for report, _ in self.report_buttons]:
            return
        buttons = {report["id"]: button for report, button in self.report_buttons}
        # Reuse rows so filters, checked boxes and current detail stay intact.
        for index in reversed(range(len(self.report_buttons))):
            self.history.takeAt(index)
        self.report_buttons = [(report, buttons[report["id"]]) for report in ordered]
        for index, record_id in enumerate(ids):
            self.history.insertWidget(index, self.record_rows[record_id][0])
        self.link_history_tab_order()
    def reload(self,*,from_disk=True):
        old=self.current['id'] if self.current else None
        try:
            if from_disk:self.reports,self.report_warnings=self.repo.load(lazy_battles=self.lazy_records)
            warnings=getattr(self,'report_warnings',[])
        except (OSError,ValueError,KeyError,TypeError) as e:
            QMessageBox.warning(self,"读取失败",f"未能读取已验证报告，原始文件没有改动。\n{e}");return
        self.clear_layout(self.history);self.report_buttons=[];self.record_rows={}
        self._record_manage_cache={};self._rows_manage_applied=None;self._records_all_visible=None
        if hasattr(self,'group'):self.group.deleteLater()
        self.group=QButtonGroup(self);self.group.setExclusive(True)
        self.record_checked.intersection_update(r["id"] for r in self.reports)
        for r in self.ordered_history():
            button=RecordButton(r)
            row = QWidget()
            row.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            row_layout = QGridLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.addWidget(button, 0, 0)
            check=QCheckBox();check.setAccessibleName("选择战斗记录 "+button.title)
            check.setFixedSize(RecordButton.CHECK_WIDTH, 22)
            # Share just the title line with the checkbox, not the metadata width.
            check_slot = QVBoxLayout()
            check_slot.setContentsMargins(9, 6, 0, 0)
            check_slot.addWidget(check, 0, Qt.AlignLeft | Qt.AlignTop)
            check_slot.addStretch(1)
            row_layout.addLayout(check_slot, 0, 0)
            check.blockSignals(True);check.setChecked(r["id"] in self.record_checked);check.blockSignals(False)
            check.stateChanged.connect(lambda state,record_id=r["id"]:self.record_checked_changed(record_id,state))
            # 单击就直接看这条：选中与打开一起做，不用再补一次双击
            button.clicked.connect(lambda checked=False,record_id=r["id"]:self.open_record_id(record_id))
            button.doubleClicked.connect(lambda record_id=r["id"]:self.open_record_id(record_id))
            self.group.addButton(button);self.history.addWidget(row)
            self.report_buttons.append((r,button));self.record_rows[r["id"]]=(row,check)
        self.empty=label("正在读取记录列表…" if self._startup_worker is not None else "暂无匹配的已验证记录","muted")
        self.empty.setWordWrap(True);self.history.addWidget(self.empty)
        self.link_history_tab_order()
        self.filter_reports(self.search.text())
        selected=next((r for r in self.reports if r['id']==old),None)
        if selected is not None:
            if self._record_open_id==old:self.select(selected)
            else:self.select_record_id(old)
        else:
            fallback=next((r for r in self.reports if not r.get('_lazy_record')),None)
            if fallback is not None:self.select(fallback)
            else:
                self.current=None
                self.show_record_placeholder()
        self.footer.setText(f'{len(warnings)} 条记录读取失败，请查看诊断' if warnings else '')
        self.update_record_actions()
    def show_record_placeholder(self):
        self._record_open_id=None
        self._analysis_generation+=1;self._analysis_pending.clear();self._analysis_cache.clear()
        self._analysis_record=None
        if self._analysis_worker:self._analysis_worker.requestInterruption()
        self.metric_container.setParent(self.main);self.metric_container.hide()
        self.record_title.setText('战斗概览');self.caption.setText('')
        self.loaded_analysis_tabs=set()
        self.clear_layout(self.metrics);self.metric_cards=[]
        previous=self.tabs.blockSignals(True)
        try:
            message="未选择战斗记录" if self.reports else "暂无战斗记录"
            for i in range(len(TAB_NAMES)):
                if self._startup_worker is not None:
                    from yylogs.analysis_loading import AnalysisLoadingPage
                    page=AnalysisLoadingPage(self.p,'战斗记录列表')
                else:
                    page=empty_page(message,self.p,"swords")
                self.replace_page(i,page)
        finally:
            self.tabs.blockSignals(previous)
        self.update_tab_layout()
    def filter_reports(self,text):
        from yylogs.fuzzy_search import FuzzyQuery
        pattern=FuzzyQuery(text);has_query=not pattern.empty;count=0
        filter_value=(self.record_filter.currentData() if hasattr(self,'record_filter') else 'all')
        favorites=self.record_view_tabs.currentIndex()==1
        if not has_query and filter_value=='all' and not favorites:
            total=count=len(self.report_buttons)
            if self._records_all_visible is not True:
                for r,b in self.report_buttons:
                    row,_=self.record_rows[r["id"]]
                    if row.isHidden():row.setVisible(True)
                    if b.isHidden():b.setVisible(True)
                self._records_all_visible=True
            if hasattr(self,'empty'):
                message='正在读取记录列表…' if self._startup_worker is not None else '暂无匹配的战斗记录'
                self.empty.setText(message);self.empty.setVisible(count==0)
            self.record_count.setText(f"{count} 条")
            self.update_record_actions()
            return
        self._records_all_visible=False
        total=0
        for r,b in self.report_buttons:
            row,_=self.record_rows[r["id"]]
            in_view=not favorites or bool(r.get('favorite'))
            total+=in_view
            if in_view and filter_value!='all':
                outcome=r.get('record_outcome','unknown')
                if r.get('kill_verified') is True or r.get('dungeon_complete_verified') is True:outcome='boss_kill'
                visible=outcome==filter_value
            else:visible=in_view
            if visible and has_query:
                fields=[r.get("display_name",""),r.get("encounter_label",""),r.get("dungeon_name",""),
                        b.text(),r.get('account',''),str(r.get('dungeon_sid',''))]
                fields.extend(m.get('name','') for m in r.get('members',[]) if isinstance(m,dict))
                visible=pattern.match(fields)
            if visible:count+=1
            if row.isHidden()==visible:row.setVisible(visible)
            if b.isHidden()==visible:b.setVisible(visible)
        if hasattr(self,'empty'):
            message=('正在读取记录列表…' if self._startup_worker is not None else
                     '暂无收藏的战斗记录' if favorites and total==0 else '暂无匹配的战斗记录')
            self.empty.setText(message);self.empty.setVisible(count==0)
        filtered=(has_query or filter_value!='all')
        self.record_count.setText(f"{count}/{total} 条" if filtered else f"{count} 条")
        self.update_record_actions()
    def switch_record_view(self,_index):
        self.set_record_manage_mode(False)
        self.filter_reports(self.search.text())
        self.history_scroll.verticalScrollBar().setValue(0)
    def _compact_record(self,report):
        members=[{'name':m.get('name','')} for m in report.get('members',[]) if isinstance(m,dict)]
        keep=('id','record_kind','account','display_name','display_name_is_custom','timestamp',
              'dungeon_sid','boss_group_id','encounter','encounter_label','dungeon_name','duration',
              'duration_kind','duration_label','team_damage','team_dps','team_healing','team_taken',
              'event_count','record_folder','source_path','record_outcome','kill_verified',
              'dungeon_complete_verified','completion_signal_basis','boss_display_name',
              'capture_backend','capture_active','verified')
        summary={k:report[k] for k in keep if k in report}
        summary['favorite']=bool(report.get('favorite'))
        summary['member_count']=report.get('member_count',len(members))
        summary['members']=members
        summary['_lazy_record']=True
        return summary
    def _release_loaded_records(self,keep_id=None):
        for index,row in enumerate(self.reports):
            if row['id']==keep_id or row.get('_lazy_record'):continue
            summary=self._compact_record(row)
            self.reports[index]=summary
            for position,(button_row,button) in enumerate(self.report_buttons):
                if button_row['id']==row['id']:
                    self.report_buttons[position]=(summary,button)
                    break
    def select(self,report):
        report=next((row for row in self.reports if row["id"]==report["id"]),report)
        changed=self._record_open_id!=report['id'] or self.current is not report
        if changed:
            self._release_loaded_records(keep_id=report['id'])
        self.current=report
        self._record_open_id=report['id']
        for r,b in self.report_buttons:b.setChecked(r['id']==report['id'])
        if report.get("_lazy_record"):
            self.load_record_detail(report['id']);self.update_record_actions();return
        if changed:
            if self.footer.text()=='正在读取本场战斗记录…':self.footer.setText('')
            self.render()
        self.update_record_actions()
    def select_record_id(self,record_id):
        report=next((row for row in self.reports if row['id']==record_id),None)
        if report is None:return
        self.current=report
        for row,button in self.report_buttons:
            button.setChecked(row['id']==record_id)
        if self._record_open_id is not None and self._record_open_id!=record_id:
            self.show_record_placeholder()
        self.update_record_actions()
    def open_record_id(self,record_id):
        report=next((row for row in self.reports if row['id']==record_id),None)
        if report is None:return
        blocked=self.tabs.blockSignals(True)
        self.tabs.setCurrentIndex(0)
        self.tabs.blockSignals(blocked)
        self.select(report)
        self.navigate('observation')
    def load_record_detail(self,record_id):
        report=next((row for row in self.reports if row['id']==record_id),None)
        if report is None or not report.get('_lazy_record'):return
        worker=next((item for item in self._record_detail_workers
                     if item.isRunning() and item.record_id==record_id),None)
        if worker is not None:
            self._record_detail_worker=worker
            self.show_record_loading()
            return
        self.current=report
        self.show_record_loading()
        self._record_detail_generation+=1;generation=self._record_detail_generation
        worker=SavedRecordDetailWorker(self.repo,record_id,self)
        self._record_detail_worker=worker;self._record_detail_workers.add(worker);self._saved_record_workers.add(worker)
        worker.loaded.connect(lambda rid,value,error,w=worker,g=generation:self._record_detail_loaded(w,g,rid,value,error))
        worker.start();self.footer.setText('正在读取本场战斗记录…');self.update_record_actions()
    def show_record_loading(self,error=None):
        self._analysis_generation+=1;self._analysis_pending.clear();self._analysis_cache.clear();self._analysis_record=None
        if self._analysis_worker:self._analysis_worker.requestInterruption()
        self.metric_container.setParent(self.main);self.metric_container.hide();self.clear_layout(self.metrics);self.metric_cards=[]
        encounter=self.current.get('encounter_label') or '战斗记录'
        self.record_title.setText(self.current.get('display_name') or encounter)
        self.caption.setText("读取失败" if error else "正在读取本场记录")
        active=self.tabs.currentIndex();record_id=self.current['id']
        self.loaded_analysis_tabs=set();blocked=self.tabs.blockSignals(True)
        try:
            for i in range(len(TAB_NAMES)):
                current_page=self.tabs.widget(i)
                if i==active:
                    if not error and getattr(current_page,'_record_loading_page',False):
                        current_page.reset(self.p,'本场战斗记录',
                            lambda checked=False,rid=record_id:self.open_record_id(rid))
                    else:
                        self.replace_page(i,self._loading_page('本场战斗记录',record_id,error))
                elif not getattr(current_page,'_record_blank_page',False):
                    self.replace_page(i,self._blank_page())
        finally:self.tabs.blockSignals(False)
        self.update_tab_layout()
        if error:self.footer.setText(f"战斗记录读取失败：{error}")
    def _record_detail_loaded(self,worker,generation,record_id,report,error):
        self._saved_record_workers.discard(worker)
        self._record_detail_workers.discard(worker)
        if self._record_detail_worker is worker:self._record_detail_worker=None
        if self._analysis_closing:return
        if report is None:
            if self._record_open_id==record_id:self.show_record_loading(error)
            elif not self._record_detail_workers and self.footer.text()=='正在读取本场战斗记录…':self.footer.setText('')
            return
        try:
            self.repo.cache_confirmed_outcome(report)
        except (OSError, ValueError, TypeError):
            # The full result remains available in memory; a later launch can
            # safely recompute it if the sidecar could not be saved.
            pass
        index=next((i for i,row in enumerate(self.reports) if row['id']==record_id),None)
        if index is None:return
        prior=self.reports[index]
        if 'favorite' in prior:report['favorite']=prior['favorite']
        if prior.get('display_name_is_custom'):
            report['display_name']=prior['display_name']
            report['display_name_is_custom']=True
        selected=self._record_open_id==record_id
        if selected:
            self._release_loaded_records(keep_id=record_id)
            stored=report
        else:
            stored=self._compact_record(report)
        self.reports[index]=stored
        for position,(row,button) in enumerate(self.report_buttons):
            if row['id']==record_id:
                button.set_record(stored)
                self.record_rows[record_id][1].setAccessibleName("选择战斗记录 "+button.title)
                self.report_buttons[position]=(stored,button)
                break
        if self.record_sort_mode:
            self.reorder_record_rows()
        self.filter_reports(self.search.text())
        if not selected:
            if self.current and self.current['id']==record_id:self.current=stored
            if not self._record_detail_workers and self.footer.text()=='正在读取本场战斗记录…':self.footer.setText('')
            return
        self.current=report;self.footer.setText('');self.render();self.update_record_actions()
    def can_manage_record(self,report):
        folder=report.get("record_folder")
        if not folder:
            return False
        cache=self._record_manage_cache
        key=report.get("id") or folder
        hit=cache.get(key)
        if hit is not None and hit[0]==folder:
            return hit[1]
        try:
            path=Path(folder).resolve()
            store=Path(self.repo.battle_store).resolve()
            ok=path.parent==store and path.name.startswith("battle_") and path.is_dir()
        except (OSError,ValueError):
            ok=False
        cache[key]=(folder,ok)
        return ok
    def record_checked_changed(self,report,state):
        if not self.record_manage_mode:
            return
        record_id=report.get("id") if isinstance(report,dict) else report
        if state:
            self.record_checked.add(record_id)
        else:
            self.record_checked.discard(record_id)
        self.update_record_actions()
    def set_record_manage_mode(self,enabled):
        self.record_manage_mode=bool(enabled)
        self.record_bulk_host.setVisible(self.record_manage_mode)
        self.record_manage_button.setChecked(self.record_manage_mode)
        action = "退出多选" if self.record_manage_mode else "多选战斗记录"
        self.record_manage_button.setToolTip(action)
        self.record_manage_button.setAccessibleName(action)
        if not self.record_manage_mode:
            self.record_checked.clear()
            for _,check in self.record_rows.values():
                check.blockSignals(True);check.setChecked(False);check.blockSignals(False)
        self.update_record_actions()
    def select_all_records(self,clear=False):
        if not self.record_manage_mode:
            self.set_record_manage_mode(True)
        visible_ids=set()
        for report,_ in self.report_buttons:
            row,check=self.record_rows[report["id"]]
            if not row.isHidden() and self.can_manage_record(report):
                visible_ids.add(report["id"])
                check.blockSignals(True);check.setChecked(not clear);check.blockSignals(False)
        if clear:
            self.record_checked.difference_update(visible_ids)
        else:
            self.record_checked.update(visible_ids)
        self.update_record_actions()
    def update_record_actions(self):
        if not hasattr(self,"record_bulk_host"):
            return
        mode=bool(self.record_manage_mode)
        selected=([r for r in self.reports if r["id"] in self.record_checked and self.can_manage_record(r)]
                  if mode else [])
        current=self.visible_selected_record()
        current_manage=current is not None and self.can_manage_record(current)
        if self._rows_manage_applied!=mode:
            for report,button in getattr(self,"report_buttons",[]):
                _,check=self.record_rows[report["id"]]
                button.set_manage_mode(mode)
                check.setVisible(mode)
                if mode:
                    check.setEnabled(self.can_manage_record(report))
            self._rows_manage_applied=mode
        self.record_selection_count.setText(
            f"已选 {len(selected)} 条" if mode else "")
        self.record_rename_button.setEnabled(current_manage)
        bulk_delete=mode and bool(selected)
        delete_label='删除选中记录' if mode else '删除当前记录'
        self.record_delete_button.setAccessibleName(delete_label)
        self.record_delete_button.setToolTip(delete_label)
        self.record_delete_button.setEnabled(bulk_delete if mode else current_manage)
        self.record_sort_button.setEnabled(bool(self.reports))
        self.sync_favorite_button()
        self.record_bulk_delete_button.setEnabled(bulk_delete)
        self.record_select_all_button.setEnabled(bool(mode and any(
            not self.record_rows[report["id"]][0].isHidden() and self.can_manage_record(report)
            for report,_ in getattr(self,"report_buttons",[]))))
        self.record_clear_button.setEnabled(bool(self.record_checked))
    def visible_selected_record(self):
        if self.current:
            row=self.record_rows.get(self.current['id'])
            if row is not None and not row[0].isHidden():return self.current
        return None
    def toggle_record_favorite(self):
        report=self.visible_selected_record()
        if report is None:
            return
        try:
            favorite=self.repo.set_favorite(report,not report.get("favorite"))
        except (OSError,ValueError,KeyError,TypeError) as exc:
            QMessageBox.warning(self,"收藏未保存",str(exc))
            return
        report["favorite"]=favorite
        self.reload(from_disk=False)
        self.footer.setText("已加入收藏夹。" if favorite else "已取消收藏。")
    def sync_favorite_button(self):
        button=getattr(self,"record_favorite_button",None)
        if button is None:
            return
        report=self.visible_selected_record()
        favorite=bool(report and report.get("favorite"))
        button.setEnabled(report is not None)
        button.setText("")
        label="取消收藏当前记录" if favorite else "收藏当前记录"
        button.setAccessibleName(label)
        button.setToolTip(label)
        button.setIcon(icon("star-filled" if favorite else "star",
                            self.p["favorite" if favorite else "text"],18,button.devicePixelRatioF()))

    def rename_selected_record(self):
        report=self.visible_selected_record()
        if report is None or not self.can_manage_record(report):
            return
        value,accepted=QInputDialog.getText(self,"重命名战斗记录","记录名称：",text=report.get("display_name",""))
        if not accepted:
            return
        try:
            report["display_name"]=self.repo.rename_record(report,value)
            self.reload(from_disk=False)
            self.footer.setText("战斗记录名称已更新。")
        except (OSError,ValueError,KeyError,TypeError) as exc:
            QMessageBox.warning(self,"重命名失败",str(exc))
    def delete_selected_records(self,*,single=False):
        if self.record_manage_mode and not single:
            targets=[r for r in self.reports if r["id"] in self.record_checked and self.can_manage_record(r)]
        else:
            current=self.visible_selected_record()
            targets=[current] if current is not None and self.can_manage_record(current) else []
        if not targets:
            return
        favorite_count = sum(bool(report.get('favorite')) for report in targets)
        dialog = RecordDeleteDialog(self, [r.get("display_name") or r["id"] for r in targets],
                                    favorite_count=favorite_count)
        answer = dialog.exec()
        dialog.deleteLater()
        if answer != QDialog.Accepted:
            return
        deleted=0
        try:
            for report in targets:
                self.repo.delete_record(report)
                self.reports=[r for r in self.reports if r["id"]!=report["id"]]
                deleted+=1
        except (OSError,ValueError,KeyError,TypeError) as exc:
            QMessageBox.warning(self,"删除未全部完成",f"已删除 {deleted} 条。\n{exc}")
        self.record_checked.clear()
        self.reload(from_disk=False)
        self.record_checked.clear()
        self.update_record_actions()
        self.footer.setText(f"已删除 {deleted} 条战斗记录及对应独立日志；旧版共享采集档案已保留。")
    def card(self,title,value,note):
        card = QWidget()
        box = QVBoxLayout(card);box.setContentsMargins(0,0,0,0);box.setSpacing(4)
        amount = label(value,"metric")
        font = amount.font()
        if font.pixelSize() > 0:
            font.setPixelSize(round(font.pixelSize() * 1.6))
        elif font.pointSizeF() > 0:
            font.setPointSizeF(font.pointSizeF() * 1.6)
        amount.setFont(font)
        amount.setAccessibleName(title + "：" + value)
        box.addWidget(amount)
        box.addWidget(label(title,"metricLabel"))
        card.setToolTip(note)
        return card
    def page(self):
        scroll=QScrollArea(self.tabs);scroll.setWidgetResizable(True);scroll.setFrameShape(QFrame.NoFrame);content=QWidget();box=QVBoxLayout(content);box.setContentsMargins(0,10,0,12);box.setSpacing(10);scroll.setWidget(content);return scroll,box
    def _blank_page(self):
        page=self._blank_pool.pop() if self._blank_pool else QWidget()
        page._record_blank_page=True
        return page

    def _loading_page(self,title='本场战斗记录',record_id=None,error=None):
        from yylogs.analysis_loading import AnalysisLoadingPage
        page=self._loading_pool.pop() if self._loading_pool else AnalysisLoadingPage(self.p,title)
        page._record_loading_page=True
        page.reset(self.p,title,lambda checked=False,rid=record_id:self.open_record_id(rid))
        if error:page.failed(str(error),'本场战斗记录读取失败')
        return page

    def replace_page(self,index,page):
        old=self.tabs.widget(index)
        selected_index=self.tabs.currentIndex()
        from yylogs.member_status_views import MemberStatusPage
        members=([old] if isinstance(old,MemberStatusPage) else old.findChildren(MemberStatusPage))
        for member_page in members:
            if not member_page.stop_worker():
                # Retain the object until its bounded local reader has finished.
                old.hide();self.tabs.removeTab(index);self.tabs.insertTab(index,page,TAB_NAMES[index])
                self.tabs.setCurrentIndex(selected_index)
                member_page.worker.finished.connect(old.deleteLater)
                self._refresh_tab_icons()
                return
        self.tabs.removeTab(index);self.tabs.insertTab(index,page,TAB_NAMES[index]);self.tabs.setCurrentIndex(selected_index);old.hide()
        if getattr(old,'_record_blank_page',False):
            self._blank_pool.append(old)
        elif getattr(old,'_record_loading_page',False):
            self._loading_pool.append(old)
        else:
            old.deleteLater()
        # Page replacement is also used by the lazy analysis loader. Refreshing
        # layout here re-entered ensure_analysis_tab before its pending state
        # was registered, recursively creating loading pages until the UI broke.
        self._refresh_tab_icons()
    def ensure_analysis_tab(self,index):
        if index not in TAB_RECIPIENTS:return
        if index in getattr(self,'loaded_analysis_tabs',set()):
            page = self.tabs.widget(index)
            if hasattr(page, 'sync_own_selection'):page.sync_own_selection()
            return
        if self.current is None:return
        if index in self._analysis_pending:return
        recipient=TAB_RECIPIENTS[index]
        if recipient in self._analysis_cache:
            self._install_analysis_page(index,self._analysis_cache[recipient]);return
        from yylogs.analysis_loading import AnalysisLoadingPage
        page=AnalysisLoadingPage(self.p,TAB_NAMES[index],lambda:self._retry_analysis(index))
        # Publish the pending page before replacing the widget: any tab signal
        # delivered during the swap must observe the in-flight load.
        self._analysis_pending[index]=page
        blocked=self.tabs.blockSignals(True)
        try:
            self.replace_page(index,page)
            self.tabs.setCurrentIndex(index)
        finally:self.tabs.blockSignals(blocked)
        QTimer.singleShot(0,self,self._pump_analysis)
    def _retry_analysis(self,index):
        self._analysis_pending.pop(index,None)
        self.ensure_analysis_tab(index)
    def _pump_analysis(self):
        if self._analysis_closing or self._analysis_worker is not None or not self._analysis_pending:return
        index=self.tabs.currentIndex()
        if index not in self._analysis_pending:index=next(iter(self._analysis_pending))
        from yylogs.analysis_loading import AnalysisPreparation
        worker=AnalysisPreparation(self.current,TAB_RECIPIENTS[index],
            self._analysis_generation,self)
        worker.tab_index=index;self._analysis_worker=worker
        worker.finished.connect(self._analysis_finished);worker.start()
    def _analysis_finished(self):
        worker=self.sender()
        if worker is not self._analysis_worker:return
        self._analysis_worker=None
        try:
            if (self._analysis_closing or worker.generation!=self._analysis_generation
                    or worker.record is not self.current):return
            index=worker.tab_index
            loading=self._analysis_pending.get(index)
            if loading is None:return
            if worker.error:
                loading.failed(worker.error);self._analysis_pending.pop(index,None);return
            updated = (worker.result or {}).get('_record_update') if isinstance(worker.result, dict) else None
            if updated is not None:
                self.current.update(updated)
                self.current.pop('_rebuild_boss_target', None)
                self.replace_page(0, self.overview())
            self._analysis_cache[worker.recipient]=worker.result
            self._analysis_pending.pop(index,None)
            self.analysis_timings.append({'tab':index,'prepare_ms':worker.elapsed_ms})
            try:self._install_analysis_page(index,worker.result)
            except (OSError,ValueError,KeyError,TypeError) as exc:
                self._analysis_cache.pop(worker.recipient,None)
                loading.failed(str(exc))
        finally:
            worker.deleteLater()
            QTimer.singleShot(0,self,self._pump_analysis)
    def _install_analysis_page(self,index,prepared):
        import time
        started=time.perf_counter()
        page=observation_page(self.current,self.p,TAB_RECIPIENTS[index],prepared=prepared)
        if hasattr(page, 'targetRequested'):
            page.targetRequested.connect(self.change_boss_target)
        selected=self.tabs.currentIndex();blocked=self.tabs.blockSignals(True)
        try:
            self.replace_page(index,page);self.tabs.setCurrentIndex(selected)
            self.loaded_analysis_tabs.add(index)
        finally:self.tabs.blockSignals(blocked)
        self.analysis_timings.append({'tab':index,'gui_build_ms':(time.perf_counter()-started)*1000})
        if selected==index:
            from yylogs.analysis_loading import reveal_page
            reveal_page(page);self._last_analysis_visible=page
    def change_boss_target(self, actor):
        from yylogs.packet_entities import remember_entity
        try:
            remember_entity(self.current, actor)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, '实体选择未保存', str(exc))
            return
        self.current['_rebuild_boss_target'] = True
        self._analysis_cache.clear()
        self.render()
        self.ensure_analysis_tab(self.tabs.currentIndex())
    def render(self):
        # Keep overview-only metrics below the stable shared tab bar.
        self.metric_container.setParent(self.main);self.metric_container.hide()
        self._analysis_generation+=1;self._analysis_pending.clear()
        if self._analysis_worker:self._analysis_worker.requestInterruption()
        if self._analysis_record is not self.current:
            self._analysis_cache.clear();self._analysis_record=self.current
        r=self.current;selected=self.tabs.currentIndex();dt=local_record_datetime(r['timestamp']);encounter_label=r.get('encounter_label') or '副本名称未解析'
        self.record_title.setText((r.get('display_name') if r.get('display_name_is_custom') else None) or encounter_label)
        time_label = "开战时间：" if r.get('record_kind') == 'saved_packet_capture' else ""
        self.caption.setText(f"{time_label}{dt:%Y-%m-%d %H:%M:%S}  ·  已保存战斗记录")
        postcombat=r.get('record_kind')=='saved_postcombat_skill_snapshot'
        if postcombat:self.caption.setText(f"{dt:%Y-%m-%d %H:%M:%S}  ·  战后快照，非全程记录")
        self.history_caption=self.caption.text()
        self.clear_layout(self.metrics);self.metric_cards=[]
        duration_title=r.get('duration_label','战斗时长')
        duration_note=f"结算界面另示 {r['settlement_duration']:.0f} 秒" if postcombat else "使用缓存原始时长"
        duration_text = format_record_duration(record_duration(r), 2)
        for title,value,note in [("队伍总伤害",number(r['team_damage']),"战后截图与技能总量核对" if postcombat else "已与游戏结算核对"),(duration_title,duration_text,duration_note),("详情口径 DPS" if postcombat else "队伍平均 DPS",number(r['team_dps'],1),"总伤害 ÷ 个人详情用时" if postcombat else "总伤害 ÷ 战斗时长"),("队伍成员",str(len(r['members'])),"当前选定账号的副本样本")]:self.metric_cards.append(self.card(title,value,note))
        if r.get('record_kind')=='saved_damage_journal':
            self.caption.setText(f"{dt:%Y年%m月%d日 %H:%M:%S} / 木桩训练 · 双人受限样本 / 已停止采集的原始事件")
            self.history_caption=self.caption.text();self.clear_layout(self.metrics);self.metric_cards=[]
            for title,value,note in [("观测伤害总量",number(r['team_damage'],3),"精确原值见明细与导出"),("伤害记录",str(r['event_count']),f"{r['positive_event_count']}条正伤害 + {r['zero_event_count']}条零伤害"),("战斗时长 / DPS","未验证 / —","不把首末伤害间隔当战斗时长"),("大号界面对照","163,084 / 秒","截图01:00；仅对照，不作为采集计时")]:self.metric_cards.append(self.card(title,value,note))
        if r.get('capture_backend')=='packet':
            self.clear_layout(self.metrics);self.metric_cards=[]
            for title,value,note in [('队伍总伤害',number(r['team_damage']),'服务器累计统计，不叠加命中通知'),
                    (duration_title,duration_text,'同场服务器计时' if r.get('duration_kind')=='server_battle_timer' else '接收观测区间，非精确开战计时'),
                    ('队伍平均 DPS',number(r['team_dps'],1),'总伤害 ÷ 当前计时口径'),
                    ('队伍成员',str(len(r['members'])),'本场服务器队员统计')]:
                self.metric_cards.append(self.card(title,value,note))
        self.arrange_metrics()
        self.tabs.blockSignals(True)
        self.loaded_analysis_tabs=set()
        self.replace_page(0,self.overview())
        for index in TAB_RECIPIENTS:
            if not getattr(self.tabs.widget(index),'_record_blank_page',False):
                self.replace_page(index,self._blank_page())
        self.tabs.setCurrentIndex(min(max(selected,0),len(TAB_NAMES)-1));self.tabs.blockSignals(False);self.update_tab_layout()
    def overview(self):
        r=self.current;page,box=self.page();box.addWidget(self.metric_container);self.metric_container.show()
        for card in self.metric_cards:card.show()
        journal=r.get("record_kind")=="saved_damage_journal";row=QHBoxLayout();row.addWidget(label("观测角色" if journal else "队伍表现","heading"));row.addStretch()
        if r.get('capture_backend')!='packet':
            row.addWidget(label("样本总量 / 可见行已对照" if journal else "战后截图已核对" if r.get("validation_scope")=="screenshot_correlated_postcombat_only" else "结算已核对","verified"))
        box.addLayout(row)
        if r.get('record_kind')=='saved_manual_capture':
            settlement_button=QPushButton('结算伤害');settlement_button.setObjectName('openSettlementButton')
            settlement_button.setIcon(icon('swords',self.p['text']));settlement_button.setMinimumHeight(30)
            settlement_button.setToolTip('查看本人结算累计候选；本场未核验，不加入逐次伤害')
            settlement_button.clicked.connect(lambda checked=False,report=r:self.open_member(report['buff_timeline']['own_entity_id'],report,metric='settlement'))
            row.insertWidget(1,settlement_button)
        table=MemberTable(len(r['members']),page.widget());table.setObjectName('membersTable')
        table.setHorizontalHeaderLabels(["角色","总伤害","详情口径 DPS" if r.get("duration_kind")=="personal_detail_cache" else "平均 DPS","RDPS 估算","承伤","治疗","伤害占比","流派"])
        table.align_columns(numbers=range(1,7),centered=(7,));table.setEditTriggers(QAbstractItemView.NoEditTriggers);table.setSelectionBehavior(QAbstractItemView.SelectRows);table.setSelectionMode(QAbstractItemView.SingleSelection);table.setAccessibleName("队伍伤害与承伤统计表")
        for i,m in enumerate(r['members']):
            name_text = m['name']
            if m['level'] is not None:
                name_text += f"  ·  Lv.{m['level']}"
            caption = name_text + ("  ·  当前角色" if m['local'] else "")
            name = QTableWidgetItem(name_text);name.setToolTip(caption);name.setData(Qt.UserRole,m['id'])
            if m['local']:
                name.setText(caption)
                name.setForeground(QColor(self.p['accent_text']))
            table.setItem(i,0,name)
            details=r.get('skill_details',{}).get(m['id'],{}).get('rows',[])
            from yylogs.skill_styles import infer_style, style_tooltip
            style=m.get('style_observation') or infer_style(details)
            style_item=QTableWidgetItem(style['name']);style_item.setData(Qt.UserRole,style['name'])
            style_item.setTextAlignment(Qt.AlignCenter)
            style_item.setToolTip(style_tooltip(style))
            table.setItem(i,1,NumericItem(m['damage'],1));table.setItem(i,2,NumericItem(m['dps'],1))
            rd_item=NumericItem(m.get('rdps_estimate'),1)
            estimate=r.get('rd_estimate') or {}
            from yylogs.rdps_estimate import estimate_tooltip
            rd_item.setToolTip(estimate_tooltip(m, estimate))
            table.setItem(i,3,rd_item);table.setItem(i,7,style_item)
            taken = NumericItem(m['taken'])
            if r.get('capture_backend') == 'packet':
                taken.setToolTip('游戏服务端承伤统计。' if m['taken'] is not None else '本场未保存服务端承伤统计。')
            table.setItem(i,4,taken)
            table.setItem(i,5,NumericItem(m['healing']))


            share=NumericItem(m['damage_share']*100,2);share.setText(f"{m['damage_share']:.2%}")
            share.setToolTip('长度相对于本场最高伤害；百分比为占队伍总伤害的比例。')
            table.setItem(i,6,share)
        table.setSortingEnabled(True);table.sortItems(1,Qt.DescendingOrder)
        table.setCursor(Qt.PointingHandCursor);table.setToolTip('点击角色所在行查看个人技能伤害；也可选中后按 Enter')
        def open_row(row, column, table=table, report=r):
            member_id = table.item(row, 0).data(Qt.UserRole)
            person = next((m for m in report['members'] if m['id'] == member_id), {})
            metric = 'healing' if column == 5 or (not person.get('damage') and person.get('healing')) else 'damage'
            self.open_member(member_id, report, metric=metric)
        table.cellClicked.connect(open_row)
        table.activated.connect(lambda index,open_row=open_row:open_row(index.row(),index.column()))
        if r.get('record_kind')=='saved_manual_capture':
            table.horizontalHeaderItem(5).setText('已采治疗')
            table.horizontalHeaderItem(5).setToolTip('治疗候选合计，非已验证有效治疗；点击查看治疗技能和 HPS。')
        max_share = max((m['damage_share'] * 100 for m in r['members']), default=0)
        table.setItemDelegateForColumn(6, RowDelegate(table, share=True, share_max=max_share or 100))
        if table.rowCount():
            box.addWidget(table)
            table.fit_contents()
        else:
            table.hide()
            box.addWidget(label("本场暂无队伍统计","muted"))

        box.addWidget(section_rule())
        v=box;v.addWidget(label("本场 Buff","heading"));known=[b for b in r['buffs'] if b['name']]
        mechanisms=(r.get('rd_estimate') or {}).get('mechanic_contributions',{})
        if mechanisms:
            effects=DataTable(len(mechanisms),3,page.widget())
            effects.setObjectName('mechanicBuffTable');effects.setAccessibleName('本场机制 Buff 估算贡献')
            effects.setHorizontalHeaderLabels(['机制效果','增益伤害（估算）','每秒贡献（估算）'])
            effects.align_columns(numbers=(1,2))
            effects.verticalHeader().hide();effects.setShowGrid(False)
            effects.setEditTriggers(QAbstractItemView.NoEditTriggers);effects.setSelectionMode(QAbstractItemView.NoSelection)
            effects.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch)
            for column in (1,2):effects.horizontalHeader().setSectionResizeMode(column,QHeaderView.ResizeToContents)
            statuses={'unobserved':'未观测','trigger_unconfirmed':'未确认触发','damage_unobserved':'缺少命中数据'}
            for index,entry in enumerate(mechanisms.values()):
                title=QTableWidgetItem(entry['name']);effects.setItem(index,0,title)
                for column,key in ((1,'damage'),(2,'dps')):
                    item=NumericItem(entry.get(key),1)
                    if entry.get('status')!='estimated':item.setText(statuses.get(entry.get('status'),'未观测'))
                    item.setToolTip('机制贡献单独统计，不计入队员提供 RDPS；估算值不改变实际总伤害。')
                    effects.setItem(index,column,item)
            v.addWidget(effects)
            effects.ensurePolished()
            effects.setFixedHeight(effects.horizontalHeader().sizeHint().height()+
                                   effects.verticalHeader().defaultSectionSize()*len(mechanisms)+
                                   2*effects.frameWidth()+2)
        if known:
            b=known[0];h=QHBoxLayout();h.addWidget(label(b['name']));h.addWidget(label(f"ID {b['id']}","pill"));h.addStretch();h.addWidget(label("名称 / 来源已核实","verified"));v.addLayout(h);v.addWidget(label("当前角色 → Boss  ·  "+str(b['count'])+" 次存在观测","muted"));t=label(b['description'],"muted");t.setWordWrap(True);v.addWidget(t);button=QPushButton("查看 Debuff 观测");button.clicked.connect(lambda:self.tabs.setCurrentIndex(2));v.addWidget(button,0,Qt.AlignLeft)
        elif not mechanisms:
            unavailable=label("本场未采集 Boss Buff，不能据此判断没有增伤效果。","muted")
            unavailable.setWordWrap(True);v.addWidget(unavailable)
        box.addStretch();return page
    def show_health_import(self):
        return self.show_legacy_status(True)
    def live_page(self):
        scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setFrameShape(QFrame.NoFrame)
        page=LivePage(self.repo.workspace,self.open_member);page.setObjectName('legacyDiagnostics')
        scroll.setWidget(page);return scroll
    def debuffs(self):
        scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setFrameShape(QFrame.NoFrame);page=BuffPage(self.current,self.p);page.setMinimumHeight(610);scroll.setWidget(page);return scroll
    def open_member(self,member_id,report=None,*,metric='damage'):
        report=report or self.current
        if report.get('record_kind')=='saved_packet_capture':
            from yylogs.packet_observations import packet_skill_dialog
            dialog=packet_skill_dialog(report,member_id,metric,self)
        elif report.get("record_kind")=="saved_manual_capture":
            from yylogs.damage_candidate_views import DamageCandidateDialog
            dialog=DamageCandidateDialog(report["capture_folder"],report["buff_timeline"],self.p,self,
                                         initial_summary=report["capture_summary"],member_id=member_id,initial_metric=metric,
                                         settlement_folder=report.get("record_folder",report["capture_folder"]),
                                         record_store=self.repo.battle_store if report.get('record_folder') else None)
            dialog.linked_record.connect(self.settlement_record_added)
        else:
            dialog=(JournalSkillDialog if report.get("record_kind")=="saved_damage_journal" else SkillDialog)(report,member_id,self)
        dialog.setAttribute(Qt.WA_DeleteOnClose);self.skill_dialogs.append(dialog)
        dialog.finished.connect(lambda result,d=dialog:self.skill_dialogs.remove(d) if d in self.skill_dialogs else None)
        dialog.show();return dialog
    def settlement_record_added(self,report):
        from yylogs.data import enrich_report
        report=enrich_report(report,self.repo.workspace)
        self.reports=[r for r in self.reports if r['id']!=report['id']]
        self.reports.insert(0,report)
        self.reload(from_disk=False);self.select(report)
        self.footer.setText('已保存含结算记录；原记录保留，重复快照不累加。')
    @deferred_slot
    def import_damage(self):
        target,_=QFileDialog.getOpenFileName(self,"导入战斗日志包",str(self.repo.workspace or Path.home()),f"{APP_DISPLAY_NAME} 战斗记录 (*.yylogs *.zip *.json);;采集目录 (目录)")
        if not target:return
        try:
            report=import_file(target,self.repo.battle_store);self.reload()
            if self.lazy_records:
                self.reports=[report if row['id']==report['id'] else row for row in self.reports]
                self.reload(from_disk=False);self.select(report)
            else:self.select(next(r for r in self.reports if r['id']==report['id']))
            self.tabs.setCurrentIndex(0);self.navigate('observation');self.footer.setText("战斗记录导入完成：已生成本地记录，未启动游戏采集。")
        except (OSError,ValueError,KeyError,TypeError) as e:QMessageBox.warning(self,"导入失败",f"请使用 {APP_DISPLAY_NAME} 导出的战斗日志包或战斗日志 JSON；CSV 和诊断压缩包不能导入。\n"+str(e))
    @deferred_slot
    def export(self,kind):
        if self.current and self.current.get("_lazy_record"):
            self.footer.setText("请等待本场战斗记录加载完成后再导出。")
            return
        if kind=="battle":
            folder=(self.current or {}).get('record_folder') or (self.current or {}).get('capture_folder')
            if not folder:
                self.footer.setText("当前记录没有可导出的采集原始包。");return
            filename=battle_export_filename(self.current)
            target,_=QFileDialog.getSaveFileName(self,"导出战斗记录包",str(Path.home()/"Desktop"/filename),f"{APP_DISPLAY_NAME} 战斗记录 (*.yylogs)")
            if target:
                try:export_record(folder,target);self.footer.setText("已导出："+target)
                except (OSError,ValueError,KeyError,TypeError) as e:QMessageBox.warning(self,"导出失败",str(e))
            return
        if self.tabs.currentIndex()==4:
            self.footer.setText("本场采集页不导出历史伤害报告；本场仅有血量采样，详情可展开查看。")
            return
        if not self.current:return
        if kind=="events" and self.current.get("record_kind")!="saved_damage_journal":
            self.footer.setText("此历史快照没有逐事件伤害，不导出虚构事件。");return
        r=self.current;dt=datetime.fromisoformat(r['timestamp']);tag=safe_encounter_filename(r.get('encounter_label') or f"副本SID{r.get('dungeon_sid','unknown')}");name=f"yylogs_{tag}_{dt:%Y%m%d_%H%M%S}."+("csv" if kind=="events" else kind)
        target,_=QFileDialog.getSaveFileName(self,"导出当前报告",str(Path.home()/"Desktop"/name),"JSON (*.json)" if kind=='json' else "CSV (*.csv)")
        if not target:return
        try:
            if r.get('record_kind') in ('saved_manual_capture','saved_packet_capture') and kind=='json':
                export_record(r.get('record_folder') or r['capture_folder'],target)
            elif r.get('record_kind')=='saved_damage_journal' and kind=='json':
                _,raw=load_journal(r['source_path']);save_journal(raw,target,encounter=r.get('encounter'))
            elif kind=='events':write_event_csv(r,target)
            elif kind=='json':Path(target).write_text(json.dumps(r,ensure_ascii=False,indent=2),encoding='utf-8')
            else:
                with Path(target).open('w',encoding='utf-8-sig',newline='') as f:
                    w=csv.writer(f);w.writerow(['副本名称','Boss序号','Boss名称','遭遇标签','副本SID','角色','等级','当前角色','总伤害','平均DPS_报告计时口径','承伤','治疗','伤害占比','报告用时秒','观测HPS','治疗观测用时秒','有效治疗','过量治疗','治疗统计口径'])
                    encounter=r.get('encounter') or {};dungeon_name=encounter.get('dungeon_name') or encounter.get('catalog_name') or '';boss_order=encounter.get('boss_order') or '';boss_name=encounter.get('boss_name') or '';encounter_label=encounter.get('label') or r.get('encounter_label','')
                    for m in r['members']:w.writerow([dungeon_name,boss_order,boss_name,encounter_label,r.get('dungeon_sid',''),m['name'],m['level'],m['local'],m.get('damage_exact',m['damage']),m['dps'],m['taken'],m.get('healing_exact',m['healing']),m['damage_share'],r['duration'],m.get('hps'),r.get('healing_summary',{}).get('duration_seconds'),'','','已采治疗候选；有效/过量未知；覆盖与去重未核验' if r.get('healing_summary') else '历史报告原值'])
            self.footer.setText("已导出："+target)
        except OSError as e:QMessageBox.warning(self,"导出失败",str(e))

def workspace_path(explicit=None,*,backend=None):
    if explicit:return Path(explicit)
    from yylogs.runtime_paths import install_root,user_workspace,configured_workspace
    if install_root() is not None or configured_workspace(backend) is not None:return user_workspace(backend)
    home=Path(sys.executable).parent if getattr(sys,'frozen',False) else Path(__file__).resolve().parents[1]
    for p in [home,home.parent,Path.cwd()]:
        if (p/'logs_research').is_dir():return p
    return None

def main():
    from yylogs.capture_backends import BACKENDS,default_backend
    edition_parser=argparse.ArgumentParser(add_help=False)
    edition_parser.add_argument('--capture-backend',choices=BACKENDS,default=default_backend())
    edition,remaining=edition_parser.parse_known_args(sys.argv[1:])
    from yylogs.runtime_paths import install_root
    installed=install_root()
    install_busy=False
    install_interrupted=False
    if installed:
        pinned=json.loads((installed/'yylogs-install.json').read_text('utf8')).get('backend')
        if pinned and edition.capture_backend!=pinned:raise ValueError('此安装包只支持其独立采集版本')
    if edition.capture_backend=='packet' and installed and getattr(sys,'frozen',False):
        from yylogs.online_update import hold_packet_install_mutex, installed_packet_executable
        from yylogs.incremental_update import JOURNAL
        if installed_packet_executable(edition.capture_backend):
            install_busy=not hold_packet_install_mutex()
            install_interrupted=(installed/JOURNAL).exists()
    sys.argv[1:]=remaining
    capture_view_only='--capture-view-smoke' in sys.argv
    if capture_view_only:sys.argv[sys.argv.index('--capture-view-smoke')]='--capture-details-smoke'
    parser=argparse.ArgumentParser();parser.add_argument('--workspace');parser.add_argument('--smoke',action='store_true');parser.add_argument('--screenshot');parser.add_argument('--live-status',action='store_true');parser.add_argument('--health-import',action='store_true');parser.add_argument('--health-smoke',action='store_true');parser.add_argument('--health-smoke-result');parser.add_argument('--journal-smoke',action='store_true');parser.add_argument('--journal-smoke-result');parser.add_argument('--self-buff',action='store_true');parser.add_argument('--self-buff-smoke',action='store_true');parser.add_argument('--self-buff-smoke-result');parser.add_argument('--recording-smoke',action='store_true');parser.add_argument('--recording-smoke-result');parser.add_argument('--capture-details-smoke',action='store_true');parser.add_argument('--capture-details-folder');parser.add_argument('--capture-details-smoke-result');args=parser.parse_args()
    app=QApplication(sys.argv[:1]);app.setApplicationName('战鉴');app.setApplicationDisplayName(APP_DISPLAY_NAME);app.setApplicationVersion(__version__);app.setOrganizationName('战鉴');app.setStyle('Fusion');apply_readable_default_font(app)
    app.setWindowIcon(app_icon())
    if install_busy or install_interrupted:
        text=('另一个 战鉴 窗口或更新程序正在运行。' if install_busy else
              '上次增量更新未完成。请运行完整安装包覆盖修复，战斗记录无需迁移。')
        QMessageBox.information(None,APP_DISPLAY_NAME,text)
        return 1
    smoke_mode=any(getattr(args,name) for name in vars(args) if name=='smoke' or name.endswith('_smoke'))
    window=Window(workspace_path(args.workspace,backend=edition.capture_backend),close_to_tray=not smoke_mode,capture_backend=edition.capture_backend,defer_initial_load=not smoke_mode,remember_overlays=not smoke_mode,fetch_announcements=not smoke_mode);window.show()
    if args.capture_details_smoke:
        import time
        details_deadline=time.monotonic()+30
        def details_finish():
            try:
                if not args.capture_details_folder:raise ValueError("saved capture folder required")
                if not hasattr(window,'self_buff_dialog'):
                    window.show_manual_capture(args.capture_details_folder)
                    window.self_buff_dialog.damage_button.click()
                timeline=window.self_buff_dialog
                details=timeline.damage_dialog
                if details.worker.isRunning() or details.data is None:
                    if time.monotonic()>details_deadline:raise RuntimeError(details.summary.text())
                    QTimer.singleShot(40,details_finish);return
                assert not hasattr(details,'events') and not hasattr(details,'rows')
                assert details.table.rowCount()>0 and ("非完整结算" in details.notice.text()
                    or details.data.get('settlement_accounting',{}).get('included_in_damage'))
                assert details.table.horizontalHeaderItem(0).text()=="人物名称"
                data=details.data
                assert sum(m['damage'] for m in data['members'])==data['total_damage']
                if capture_view_only:
                    # Focused saved-record smoke avoids assumptions about party
                    # order, Boss buff coverage or unrelated historical fixtures.
                    from tempfile import TemporaryDirectory
                    from yylogs.damage_summary import write_summary_csv
                    member=next(m for m in data['members'] if m['skills'])
                    details.open_member(next(i for i,m in enumerate(data['members']) if m['id']==member['id']))
                    assert details.table.rowCount()>0 and details.export_button.isEnabled()
                    assert timeline.view_report['partial_observation']
                    assert not timeline.view_report['encounter_end_verified']
                    included=data.get('settlement_accounting',{}).get('included_in_damage',False)
                    assert details.settlement_link.isEnabled() is not included
                    with TemporaryDirectory() as temporary:
                        path=Path(temporary)/'skills.csv'
                        write_summary_csv(path,details.data,member['id'])
                        with path.open(encoding='utf-8-sig') as stream:rows=list(csv.DictReader(stream))
                        from decimal import Decimal
                        observed=[r for r in rows if r['数据类型']!='结算累计快照']
                        assert observed and sum(Decimal(r['已采伤害合计']) for r in observed)==member['damage']
                    if args.screenshot:assert details.grab().save(args.screenshot)
                    from yylogs.member_status_views import MemberStatusPage
                    from yylogs.boss_status_views import load_boss_curves
                    healing=data['healing_summary']['timeline']
                    healer=max(healing['members'],key=lambda actor:sum(healing['members'][actor]['healing']))
                    record={'members':data['members'],'capture_summary':data,
                        'healing_summary':data['healing_summary'],'buff_timeline':timeline.view_report,
                        'capture_folder':str(args.capture_details_folder)}
                    curves=load_boss_curves(record,origin_ms=healing['origin_unix_ms'],
                        duration_ms=healing['duration_ms'])
                    page=MemberStatusPage(record,window.p,prepared={'samples':[],'boss_curves':curves})
                    page.member.setCurrentIndex(page.member.findData(healer))
                    page.boss_mode.setCurrentIndex(4);page.resize(1100,780);page.show();app.processEvents()
                    assert page.dps_chart.kind=='hps' and page.dps_chart.overlays==('qi','hp')
                    assert all('dps' not in r for r in page.dps_chart.rows)
                    assert sum(r['healing'] for r in page.dps_chart.rows)==sum(healing['members'][healer]['healing'])
                    present=all(any(not r.get('gap') for r in curves[k]) for k in ('hp','qi'))
                    assert present
                    if args.screenshot:
                        assert page.grab().save(str(Path(args.screenshot).with_name('native_hps_boss.png')))
                    page.close()
                    page.deleteLater()
                    from PySide6.QtCore import QCoreApplication,QEvent
                    QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)
                    del page
                    Path(args.capture_details_smoke_result).write_text(json.dumps({
                        'status':'passed','version':__version__,'candidate_records':data['record_count'],
                        'members':len(data['members']),'selected_member':member['id'],
                        'damage_exact':str(data['total_damage']),'csv_verified':True,
                        'partial_observation':True,'end_verified':False,
                        'record_opened':True,'damage_details_opened':True,
                        'settlement_action_enabled':not included,'settlement_included':included,
                        'hps_boss_mode_checked':True,'hps_actor':healer,'hps_boss_curves_present':present,
                        'selected_skill_counts':{s['name']:s['record_count'] if s.get('observed_record_count_available') else None for s in member['skills']},
                        'all_member_skill_counts':{m['id']:{s['name']:s['record_count']
                            if s.get('observed_record_count_available') else None for s in m['skills']}
                            for m in data['members']},
                        'settlement_applied':[{**a,**{k:str(a[k]) if a[k] is not None else None for k in
                            ('observed_damage','cumulative_damage','added_damage')}}
                            for a in data.get('settlement_accounting',{}).get('applied',[])],
                        'game_process_access':False,
                        'new_capture_started':False},ensure_ascii=False,indent=2),'utf-8')
                    details.close();timeline.close();window.close();app.quit();return
                merged_groups=sum(len(g['skill_ids'])>1 for m in data['members'] for g in m['skills'])
                member_count=details.table.rowCount();details.open_member(0)
                assert details.table.horizontalHeaderItem(0).text()=="技能"
                assert details.table.rowCount()>0
                timeline.recipient.setCurrentIndex(timeline.recipient.findData('boss'));app.processEvents()
                timeline.channel.setCurrentIndex(timeline.channel.findData('boss_sampled'));app.processEvents()
                boss_axes=timeline.chart.tracks
                assert len({track['buff_no'] for track in boss_axes})==len(boss_axes)
                assert all(track.get('presence_aggregated') is True for track in boss_axes)
                assert sum(len(track['segments']) for track in timeline.visible_tracks)==timeline.table.rowCount()
                boss_terminal=timeline.view_report.get('boss_debuff',{}).get('terminal_reason')
                assert not boss_terminal or boss_terminal in timeline.summary.text(), "Boss sample terminal reason missing"
                selected_member=next(m for m in data['members'] if m['id']==details.selected_entity)
                from PySide6.QtCore import QPoint
                window.tabs.setCurrentIndex(0);app.processEvents()
                shared_bar=window.tabs.tabBar();shared_anchor=shared_bar.mapTo(window,QPoint(0,0))
                shared_geometry=(shared_anchor.x(),shared_anchor.y(),shared_bar.height())
                assert window.tabs.widget(0).isAncestorOf(window.metric_container)
                async_started=time.perf_counter()
                window.tabs.setCurrentIndex(2)
                async_click_ms=(time.perf_counter()-async_started)*1000
                from yylogs.analysis_loading import AnalysisLoadingPage
                assert isinstance(window.tabs.widget(2),AnalysisLoadingPage)
                async_deadline=time.monotonic()+12
                while 2 not in window.loaded_analysis_tabs:
                    app.processEvents();time.sleep(.01)
                    if time.monotonic()>async_deadline:raise RuntimeError('Async Boss page timed out')
                assert window.tabs.widget(2).curves['hp'] and window.tabs.widget(2).fixed_tracks
                ready_page=window.tabs.widget(2)
                window.tabs.setCurrentIndex(0);window.tabs.setCurrentIndex(2)
                assert window.tabs.widget(2) is ready_page
                app.processEvents()
                current_anchor=shared_bar.mapTo(window,QPoint(0,0))
                assert (current_anchor.x(),current_anchor.y(),shared_bar.height())==shared_geometry
                from yylogs.member_status_views import MemberStatusPage
                member_page=MemberStatusPage({'members':data['members'],'capture_summary':data,
                    'capture_folder':args.capture_details_folder},window.p)
                try:
                    assert member_page.dps_rows
                    assert sum(data['member_status']['members'][selected_member['id']]['damage'])==selected_member['damage']
                    member_page.select_range(1000,2000)
                    assert member_page.dps_chart.selection==member_page.hp_chart.selection
                    overlay_deadline=time.monotonic()+5
                    while member_page.worker and member_page.worker.isRunning():
                        app.processEvents();time.sleep(.01)
                        if time.monotonic()>overlay_deadline:raise RuntimeError("Boss overlay load timed out")
                    app.processEvents()
                    assert member_page.boss_curves['hp'] and member_page.boss_curves['qi']
                    overlay_rows=list(member_page.dps_rows)
                    for mode,keys in ((1,('hp',)),(2,('qi',)),(3,('hp','qi')),(0,())):
                        member_page.boss_mode.setCurrentIndex(mode)
                        assert member_page.dps_chart.overlays==keys
                        assert member_page.dps_rows==overlay_rows
                        assert member_page.dps_chart.selection==(1000,2000)
                    member_page.boss_mode.setCurrentIndex(3)
                    assert '峰值段中点对照' in member_page.dps_stats.text()
                    overlay_samples={key:len(member_page.boss_curves[key]) for key in ('hp','qi')}
                    hp_entity=member_page.member.currentData()
                    hp_origin=member_page.timeline['origin_unix_ms']
                    member_page.health_loaded({'samples':[{'entity_id':hp_entity,'unix_ms':hp_origin+offset,
                        'hp':hp,'hp_max':100,'ratio':hp/100,'gap':False}
                        for offset,hp in ((1000,40),(2000,80))]})
                    assert len(member_page.hp_rows)==2
                    assert '40.0%' in member_page.hp_stats.text() and '有效采样 2' in member_page.hp_stats.text()
                    assert '未观测血量' in member_page.hp_chart.health_text_at(2001)
                finally:
                    member_page.stop_worker();member_page.close();member_page.deleteLater()
                timing_info={"target_mode":data['target_mode'],
                    "observation_seconds":str(data['duration_seconds']),
                    "selected_member_damage":str(selected_member['damage']),
                    "selected_member_skills":[{key:(str(g[key]) if key=='damage' else g[key])
                        for key in ('name','skill_ids','calcpoint_ids','buff_ids','record_count','damage')}
                        for g in selected_member['skills']],
                    "selected_member_dps":str(selected_member['dps']),
                    "selected_member_estimated_dps":str(selected_member['estimated_dps']),
                    "member_status_page_verified":True,
                    "async_analysis_native_verified":True,
                    "stable_shared_tab_bar_verified":True,
                    "async_boss_click_ms":async_click_ms,
                    "member_health_synthetic_ui_verified":True,
                    "member_boss_overlay_verified":True,
                    "member_boss_overlay_samples":overlay_samples,
                    "member_status_bins":len(data.get('member_status',{}).get('bin_widths_ms',[])),
                    "event_timing":{key:(str(value) if key=='duration_seconds' else value)
                        for key,value in data['event_timing'].items()} if data.get('event_timing') else None,
                    "dps_timing_basis":data['dps_timing_basis'],
                    "excluded_zero_hp_tail_seconds":str(data['excluded_zero_hp_tail_seconds']),
                    "duration_interval_seconds":[str(x) for x in (data['duration_interval_seconds'] or [])]}
                if args.screenshot:details.grab().save(args.screenshot)
                if args.capture_details_smoke_result:
                    Path(args.capture_details_smoke_result).write_text(json.dumps({"status":"passed","version":__version__,"candidate_records":data['record_count'],"members":member_count,"selected_member_skill_groups":details.table.rowCount(),"raw_hit_widgets":False,"grouping":"same_name_per_person","multi_id_groups":merged_groups,"grouped_record_count":sum(m['record_count'] for m in data['members']),"boss_chart_rows":len(boss_axes),"boss_raw_source_tracks":len(timeline.visible_tracks),"boss_single_axis_per_buff":True,"boss_terminal_reason":boss_terminal,**timing_info,"game_process_access":False,"new_capture_started":False},ensure_ascii=False,indent=2),encoding="utf-8")
                details.close();timeline.close();window.close();app.quit()
            except Exception as exc:
                if args.capture_details_smoke_result:Path(args.capture_details_smoke_result).write_text(json.dumps({"status":"failed","error":str(exc)},ensure_ascii=False),encoding="utf-8")
                app.exit(1)
        QTimer.singleShot(350,details_finish)
    if args.recording_smoke:
        def recording_finish():
            try:
                controls=window.recording_controls
                assert controls.controller.status["state"]=="idle" and controls.controller.folder is None
                assert window.active_section=="observation" and not controls.toggle.isVisible()
                assert not 0 < app.font().pointSizeF() < MIN_UI_FONT_POINT_SIZE
                assert window.sections.count()==5 and window.tabs.count()==len(TAB_NAMES)
                assert window.tabs.currentIndex()==0
                assert window.tabs.iconSize().width()==18
                assert all(button.minimumHeight()>=40 for button in window.section_buttons.values())
                assert window.windowTitle()==APP_DISPLAY_NAME and window.windowFlags() & Qt.FramelessWindowHint
                assert app.applicationDisplayName()==APP_DISPLAY_NAME
                assert all(button.isVisible() and not button.icon().isNull()
                           for button in (window.minimize_button,window.maximize_button,window.close_button))
                icon_sizes=window.windowIcon().availableSizes()
                assert QSize(16,16) in icon_sizes and QSize(256,256) in icon_sizes
                assert window.capture_floating.windowIcon().cacheKey()==window.windowIcon().cacheKey()
                assert set(window.section_buttons)=={"observation","records","capture","archive","settings"}
                window.navigate("capture");app.processEvents()
                assert controls.toggle.isVisible() and controls.mode.count()==(1 if window.capture_backend=='packet' else 2)
                if window.capture_backend=='hook':
                    assert controls.toggle.isEnabled()
                    assert "伤害候选" in controls.scope_label.text()
                    assert "不承诺无遗漏" in controls.scope_label.text()
                else:
                    assert controls.toggle.isEnabled()==controls.dependencies.current.ready
                    assert controls.dependencies.isVisible()
                    assert controls.backend=='packet' and controls.mode.findData('training')==-1
                    assert '不挂 Hook' in controls.scope_label.text()
                from yylogs.game_names import metadata,catalog
                assert metadata("skill",20201101)["name"]=="出畏之"
                assert metadata("buff",10210429)["name"]=="多道剑气"
                record_details=None
                settlement_details=None
                healing_details=None
                saved=next((r for r in window.reports if r.get("record_kind")=="saved_manual_capture"
                            and r.get("members")),None)
                if saved:
                    from decimal import Decimal
                    from tempfile import TemporaryDirectory
                    from yylogs.damage_summary import write_summary_csv
                    member=saved["members"][0]
                    details=window.open_member(member["id"],saved)
                    assert details.selected_entity==member["id"] and details.worker is None
                    assert details.table.rowCount()==len(member["skills"])>0
                    assert details.export_button.isEnabled()
                    with TemporaryDirectory() as temp:
                        exported=Path(temp)/"skills.csv"
                        write_summary_csv(exported,details.data,details.selected_entity)
                        with exported.open(encoding="utf-8-sig") as stream:rows=list(csv.DictReader(stream))
                        assert {row["来源实体ID"] for row in rows}=={member["id"]}
                        assert sum(Decimal(row["已采伤害合计"]) for row in rows)==Decimal(member["damage_exact"])
                    record_details={"record_id":saved["id"],"skill_groups":details.table.rowCount(),
                                    "export_damage_exact":member["damage_exact"],"csv_verified":True,
                                    "settlement_included":details.data.get('settlement_accounting',{}).get('included_in_damage',False),
                                    "settlement_applied_skills":len(details.data.get('settlement_accounting',{}).get('applied',[]))}
                    details.close()
                    details=window.open_member(saved['buff_timeline']['own_entity_id'],saved,metric='settlement')
                    assert details.worker is None and details.metric_selector.currentData()=='settlement'
                    assert details.table.rowCount()==4
                    assert not details.scope.isEnabled() and not details.target_scope.isEnabled()
                    assert not details.settlement_open.icon().isNull()
                    settlement=details.settlement_data()
                    assert settlement['included_in_damage'] is False and settlement['fight_link_verified'] is False
                    if not settlement['snapshots']:
                        assert all(details.table.item(i,2).text()=='—' for i in range(4))
                        assert not details.export_button.isEnabled()
                    settlement_details={'cached':True,'rows':4,'status':settlement['status'],
                        'included_in_damage':False,'fight_link_verified':False,'local_file_icon_present':True}
                    details.metric_selector.setCurrentIndex(details.metric_selector.findData('healing'))
                    assert details.worker is None and details.metric_selector.currentData()=='healing'
                    assert not details.target_scope.isEnabled()
                    healing_details={'cached':True,'record_count':details.data['healing_summary']['record_count']}
                    details.close()
                if args.screenshot:assert window.grab().save(args.screenshot)
                from yylogs.runtime_scope import dungeon_catalog, is_supported_pve_sid
                assert len(dungeon_catalog())>=256 and is_supported_pve_sid(26) and not is_supported_pve_sid(-1)
                assert "0356083817" not in window.recording_controls.scope_label.text()
                floating=window.capture_floating
                assert floating.parentWidget() is None and not floating.open_main.icon().isNull()
                for theme in (DARK,LIGHT):
                    window.p=theme;window.apply_theme()
                    assert theme['panel'] in floating.styleSheet() and theme['text'] in floating.styleSheet()
                window.showMinimized();floating.show_at_primary_top_left();app.processEvents()
                assert window.isMinimized()
                floating.open_main.click();app.processEvents()
                assert not window.isMinimized() and window.isVisible()
                floating.hide()
                buff_monitor_smoke=buff_picker_smoke=buff_dock_smoke=False
                if window.capture_backend=='packet':
                    button=controls.buff_monitor_button
                    assert button.isVisible() and window.buff_monitor is None
                    button.click();app.processEvents()
                    monitor=window.buff_monitor
                    assert monitor.isVisible() and monitor.poll_timer.isActive()
                    assert monitor.status.text()=='未采集' and button.isChecked()
                    assert not floating.isVisible()
                    for theme in (DARK,LIGHT):
                        window.p=theme;window.apply_theme()
                        assert monitor.theme_palette == theme and theme['panel'] in monitor.styleSheet()
                    monitor.select_button.click();app.processEvents()
                    picker=monitor.picker
                    picker.scope.setCurrentIndex(0)
                    assert picker.isVisible() and picker.checks['pohe-team'].isChecked()
                    picker.query.setText('2468101214')
                    picker.add_button.click()
                    assert picker.custom==[2468101214]
                    picker.apply_button.click()
                    assert monitor.picker is None and monitor.selection.custom_ids==(2468101214,)
                    buff_picker_smoke=True
                    floating.show_at_primary_top_left();app.processEvents()
                    bounds=floating.screen().availableGeometry()
                    assert bounds.contains(monitor.frameGeometry())
                    assert not floating.frameGeometry().intersects(monitor.frameGeometry())
                    gap=max(6,round(12*monitor.scale/100))
                    meter_frame=floating.frameGeometry()
                    monitor_frame=monitor.frameGeometry()
                    if bounds.bottom()-meter_frame.bottom()>=monitor_frame.height()+gap:
                        assert monitor_frame.top()==meter_frame.bottom()+1+gap
                        assert monitor_frame.left()==meter_frame.left()
                    floating.hide()
                    buff_dock_smoke=True
                    monitor.close_button.click()
                    assert not monitor.isVisible() and not monitor.poll_timer.isActive() and not button.isChecked()
                    buff_monitor_smoke=True
                assert controls.controller.status['state']=='idle' and controls.controller.folder is None
                if args.recording_smoke_result:Path(args.recording_smoke_result).write_text(json.dumps({"status":"passed","version":app.applicationVersion(),"fixed_account_binding":False,"self_buff_max_items":256,"self_buff_max_slots":512,"pve_catalog_entries":len(dungeon_catalog()),"multi_boss_validated":False,"navigation_sections":window.sections.count(),"analysis_tabs":window.tabs.count(),"manual_controls_visible":True,"startup_capture_active":False,"game_process_access":False,"real_collector_started":False,"saved_record_details":record_details,"name_catalog_loaded":True,"named_buffs":sum(k[0]=="buff" for k in catalog()),"named_skills":sum(k[0]=="skill" for k in catalog())},ensure_ascii=False,indent=2),encoding="utf-8")
                if args.recording_smoke_result:
                    result_path=Path(args.recording_smoke_result)
                    result=json.loads(result_path.read_text('utf8'))
                    result.update(floating_independent_window=True,floating_main_button_verified=True,
                        capture_backend=window.capture_backend,
                        buff_monitor_open_close_verified=buff_monitor_smoke,
                        buff_monitor_selection_verified=buff_picker_smoke,
                        buff_monitor_dock_verified=buff_dock_smoke,
                        floating_theme_follow_verified=True,manual_capture_battle_limit_seconds=600,
                        settlement_details=settlement_details,healing_details=healing_details)
                    result_path.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
                window.close();app.exit(0)
            except Exception as exc:
                if args.recording_smoke_result:Path(args.recording_smoke_result).write_text(json.dumps({"status":"failed","error":str(exc)},ensure_ascii=False),encoding="utf-8")
                app.exit(2)
        QTimer.singleShot(800,recording_finish)
    if args.self_buff or args.self_buff_smoke:window.show_self_buff_timeline()
    if args.self_buff_smoke:
        def self_buff_finish():
            try:
                dialog=window.self_buff_dialog
                assert dialog.report["schema"]=="yylogs.self-buff-timeline/1"
                assert dialog.view_mode.currentData()=="capture" and dialog.scope.currentData() is False
                assert dialog.table.rowCount()>0 and dialog.json_button.isEnabled() and not dialog.report.get("encounter_windows")
                dialog.scope.setCurrentIndex(dialog.scope.findData("named"));app.processEvents()
                assert all(t.get("name") for t in dialog.visible_tracks)
                dialog.scope.setCurrentIndex(dialog.scope.findData(True));app.processEvents()
                expected=[t for t in dialog.report["tracks"] if t["channel"]!="boss_sampled" and (t.get("name") or not all(s["left_censored"] and s["right_censored"] for s in t["segments"]))]
                assert dialog.visible_tracks==expected
                assert dialog.table.rowCount()==sum(len(t["segments"]) for t in expected)
                assert dialog.report["cleanup_verified"] and not dialog.report["rdps_supported"]
                dialog.query.setText("10210429");app.processEvents()
                matched=[t for t in expected if t["buff_no"]==10210429]
                assert matched and dialog.visible_tracks==matched
                segment_count=sum(len(t["segments"]) for t in matched)
                assert dialog.table.rowCount()==segment_count
                if args.screenshot:assert dialog.grab().save(args.screenshot)
                if args.self_buff_smoke_result:Path(args.self_buff_smoke_result).write_text(json.dumps({"status":"passed","version":app.applicationVersion(),"display_10210429_segments":segment_count,"default_tracks":len(expected),"raw_diagnostic_tracks":len(expected),"unverified_encounter_hidden":True,"game_process_access":False,"new_capture_started":False},ensure_ascii=False,indent=2),encoding="utf-8")
                dialog.close();app.exit(0)
            except Exception as exc:
                if args.self_buff_smoke_result:Path(args.self_buff_smoke_result).write_text(json.dumps({"status":"failed","error":str(exc)},ensure_ascii=False),encoding="utf-8")
                app.exit(2)
        QTimer.singleShot(800,self_buff_finish)
    if args.live_status:window.show_legacy_status(False)
    if args.health_import or args.health_smoke:window.show_health_import()
    if args.health_smoke:
        def health_finish():
            try:
                page=window.legacy_page;record=page.health_view.record
                assert record and record['original_samples']==180 and record['dead_samples']==11
                assert record['state']['boss_health_window_complete'] and not record['state']['complete']
                assert page.table.rowCount()==0 and page.report is None
                if args.screenshot:assert window.grab().save(args.screenshot)
                if args.health_smoke_result:Path(args.health_smoke_result).write_text(json.dumps({'status':'passed','version':app.applicationVersion(),'original_samples':180,'health_window_complete':True,'full_combat_log_ready':False,'game_process_access':False},ensure_ascii=False,indent=2),encoding='utf-8')
                app.exit(0)
            except Exception as error:
                if args.health_smoke_result:Path(args.health_smoke_result).write_text(json.dumps({'status':'failed','error':str(error)},ensure_ascii=False),encoding='utf-8')
                app.exit(2)
        QTimer.singleShot(1200,health_finish)
    if args.journal_smoke:
        def journal_finish():
            try:
                from yylogs.damage_journal import REPORT_ID,PEER,OWN
                from tempfile import TemporaryDirectory
                from decimal import Decimal
                report=next(r for r in window.reports if r['id']==REPORT_ID);window.select(report);app.processEvents()
                assert report['team_damage_exact']=='9785072.1110096321763' and report['event_count']==353
                assert report['duration'] is None and report['team_dps'] is None
                d=window.open_member(PEER);app.processEvents();assert d.table.rowCount()==37 and d.event_table.rowCount()==353
                d.search.setText('230020007');app.processEvents();assert d.event_table.rowCount()==5
                d.reset_filter();assert d.event_table.rowCount()==353;d.close()
                with TemporaryDirectory() as tmp:
                    _,raw=load_journal(report['source_path']);p=save_journal(raw,Path(tmp)/'report.json')
                    reopened,_=load_journal(p);assert reopened['team_damage_exact']==report['team_damage_exact']
                    p=Path(tmp)/'events.csv';assert write_event_csv(report,p)==353
                    with p.open(encoding='utf-8-sig') as f:rows=list(csv.DictReader(f))
                    assert sum(Decimal(x['damage_exact']) for x in rows)==Decimal(report['team_damage_exact'])
                if args.screenshot:assert window.grab().save(args.screenshot)
                if args.journal_smoke_result:Path(args.journal_smoke_result).write_text(json.dumps(dict(status='passed',version=app.applicationVersion(),records=353,positive=349,zero=4,damage_exact=report['team_damage_exact'],skill_calcpoint_groups=37,game_process_access=False,new_capture_started=False),ensure_ascii=False,indent=2),encoding='utf-8')
                app.exit(0)
            except Exception as e:
                if args.journal_smoke_result:Path(args.journal_smoke_result).write_text(json.dumps(dict(status='failed',error=str(e))),encoding='utf-8')
                app.exit(2)
        QTimer.singleShot(1000,journal_finish)
    if args.smoke:
        def finish():
            try:
                from yylogs.data import CURRENT,PREVIOUS,POSTCOMBAT
                from yylogs.postcombat import ENTITY,TEAMMATE
                from yylogs.damage_journal import REPORT_ID,PEER
                assert len(window.reports)==4;assert window.current['id']==REPORT_ID
                journal=window.current;assert journal['team_damage_exact']=='9785072.1110096321763'
                d=window.open_member(PEER);app.processEvents();assert d.event_table.rowCount()==353 and d.table.rowCount()==37;d.close()
                window.select(next(r for r in window.reports if r['id']==POSTCOMBAT))
                assert window.current['team_damage']==427545.3538819062;assert window.current['settlement_duration']==131
                assert window.tabs.count()==len(TAB_NAMES);assert not window.current['full_encounter_recording']
                for entity,count in [(ENTITY,5),(TEAMMATE,6)]:
                    dialog=window.open_member(entity);app.processEvents();assert dialog.table.rowCount()==count
                    assert dialog.detail['complete'] and dialog.detail['unattributed']==0;dialog.close()
                historic=next(r for r in window.reports if r['id']==CURRENT);window.select(historic)
                assert len(historic['timeline']['samples'])==61;assert len(historic['buffs'])==6
                window.tabs.setCurrentIndex(1);app.processEvents()
                buff_page=window.tabs.widget(1).widget();assert len(buff_page.visible_buffs)==6
                assert all(b.get('coverage') is None and b.get('source_label') for b in historic['buffs'])
                dialog=window.open_member(historic['members'][0]['id']);app.processEvents();assert dialog.table.rowCount()==0;dialog.close()
                assert not next(r for r in window.reports if r['id']==PREVIOUS)['skill_details']
                window.select(next(r for r in window.reports if r['id']==POSTCOMBAT))
                window.tabs.setCurrentIndex(2);app.processEvents();window.tabs.setCurrentIndex(0)
                if args.screenshot:assert window.grab().save(args.screenshot)
                app.exit(0)
            except Exception as e:print(type(e).__name__,str(e));app.exit(2)
        QTimer.singleShot(900,finish)
    result=app.exec()
    if not smoke_mode and window._update_shutdown_complete:
        from yylogs.online_update import launch_installer_after_exit, remove_installer
        try:
            launch_installer_after_exit(*window.pending_installer)
        except OSError as exc:
            remove_installer(window.pending_installer[0])
            QMessageBox.warning(None,'无法启动安装包',f'请从仓库手动下载安装包。\n{exc}')
    if smoke_mode:
        # Smoke closes the event loop explicitly. Destroy native widget trees
        # while QApplication and Python slots still exist, rather than leaving
        # PySide wrappers and parentless dialogs to interpreter finalization.
        # This never bypasses closeEvent worker waits or a failing test result.
        import gc
        from shiboken6 import delete,isValid
        widgets=list(app.topLevelWidgets())
        for widget in widgets:
            if isValid(widget):widget.close()
        for widget in widgets:
            if isValid(widget):
                if any(worker.isRunning() for worker in widget.findChildren(QThread)):
                    raise RuntimeError('Smoke teardown found a running worker')
                delete(widget)
        widgets.clear();gc.collect()
    return result
if __name__=='__main__':raise SystemExit(main())
