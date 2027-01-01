"""Runtime companion integration. UI pages are created on demand by studio_shell."""

from pathlib import Path
from yylogs.companion import Companion
from PySide6.QtCore import (
    QObject,
    Qt,
    QTimer,
    QSettings,
    QProcess,
    QSaveFile,
    QIODevice,
)
from PySide6.QtWidgets import QApplication, QLabel
from PySide6.QtGui import QFont, QPainter

from yylogs.runtime_paths import default_workspace
APP = Path(__file__).resolve().parents[1]
HOME = default_workspace()
(HOME/'lens').mkdir(parents=True, exist_ok=True)


class CueLabel(QLabel):
    """Text only. Never paint a rectangular background or take focus."""
    def paintEvent(self, event):
        from yylogs.studio_render import draw_cue_text
        with QPainter(self) as painter:
            painter.setCompositionMode(QPainter.CompositionMode_Source)
            painter.fillRect(self.rect(), Qt.transparent)
            painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
            draw_cue_text(painter, self.rect(), self.text(), self.font(), self.quiet)


class Meow(QObject):
    def __init__(self, w):
        super().__init__(w)
        self.w = w
        self.pref = QSettings(str(HOME / "meow.ini"), QSettings.IniFormat)
        self.lens = Companion(self, APP/"lens/MeowLens.exe", HOME)
        self.lens_state=None
        self.lens_stamp=None
        self.lens.started.connect(self.reset_lens_stream)
        self.lens.finished.connect(self.finished)
        self.lens.errorOccurred.connect(self.failed)
        self.closing = False
        self.stopping_lens = False
        self.raise_timer = QTimer(self)
        self.raise_timer.timeout.connect(self.restore)
        if w.remember_overlays:
            self.raise_timer.start(750)
        self.tip = CueLabel(
            "",
            None,  # Stay independent of the main window when it minimizes.
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowTransparentForInput
            | Qt.WindowDoesNotAcceptFocus,
        )
        self.tip.setAttribute(Qt.WA_ShowWithoutActivating)
        self.tip.setAttribute(Qt.WA_QuitOnClose, False)
        self.tip.setAttribute(Qt.WA_TranslucentBackground)
        self.tip.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.tip.setFocusPolicy(Qt.NoFocus)
        self.tip.setWindowTitle("喵喵小助手 · 机制提示")
        self.tip.quiet = True
        self.tip.setTextFormat(Qt.PlainText)
        self.tip.setAlignment(Qt.AlignCenter)
        self.tip.setIndent(0)
        self.tip.setMargin(0)
        self.tip.setWordWrap(False)
        from yylogs.observation_preferences import preferences

        stored = preferences(w.ui_preferences_record)
        self.wanted = {
            "boss_resource_visible": stored.get("boss_resource_visible", True) is True,
            "own_buff_visible": stored.get(
                "own_buff_visible", stored.get("buff_monitor_visible", False)
            )
            is True,
            "boss_debuff_visible": stored.get("boss_debuff_visible", False) is True,
            "capture_floating_visible": stored.get("capture_floating_visible", False)
            is True,
        }
        from yylogs.tracking_runtime import TrackingHub
        self.tracking = TrackingHub(self, HOME)
        self.during = self.value("during", False)
        self.live = bool(w.recording_controls.controller.busy)
        if w.remember_overlays:
            w.recording_controls.state_changed.connect(self.state_change)
        self.revision = 0
        self._render_key = None
        self._last_windows = None
        QApplication.instance().aboutToQuit.connect(self.stop)
        if w.remember_overlays:
            QTimer.singleShot(0, self, self.start)

    def restore(self):
        if not self.live and not self.closing and self.w._overlay_visibility_restored:
            self.display("")
        p = HOME / "raise.request"
        if p.exists():
            p.unlink(missing_ok=True)
            self.w.open_main_window()
        tracking = HOME / "show-tracking.request"
        if tracking.exists() and self.w._overlay_visibility_restored:
            tracking.unlink(missing_ok=True)
            self.w.open_main_window()
            self.w.navigate("tracking")
        first = HOME / "show-layout.request"
        if first.exists() and self.w._overlay_visibility_restored:
            first.unlink(missing_ok=True)
            self.w.navigate("layout")

    def value(self, k, v):
        if k in ('calls','mirror') and k in getattr(self,'_session_values',{}):
            return self._session_values[k]
        try:
            return self.pref.value(k, v, type=type(v))
        except (TypeError, ValueError):
            return v

    @staticmethod
    def save_lens(path, data):
        f = QSaveFile(str(path))
        b = data.encode("ascii")
        if not f.open(QIODevice.WriteOnly) or f.write(b) != len(b) or not f.commit():
            raise OSError("无法保存转镜窗设置。")

    def should_show(self):
        return not self.during or self.live

    def wants_lens(self):
        combat=getattr(self.w.recording_controls,'combat',None)
        return self.should_show() and self.value('mirror',True) and (not self.during or not combat or bool(combat.link))

    def state_change(self, state):
        active = state.get("state") in ("preparing", "recording", "stopping")
        if active != self.live:
            self.live = active
            self.sync_windows()
        self.tracking.recheck()
        if not active:
            self.display("")

    def sync_windows(self):
        if self.closing:
            return
        w = self.w
        show = self.should_show()
        self.set_lens(self.wants_lens())
        present = {
            "capture_floating_visible": w.capture_floating,
            "boss_resource_visible": w.boss_resource,
        }
        for key, item in present.items():
            scoped='hp' if key=='boss_resource_visible' else 'meter'
            if show and getattr(self,'_session_values',{}).get(scoped,self.wanted[key]):
                if not item:
                    if key == "boss_resource_visible":
                        item = w.ensure_boss_resource()
                if not item.isVisible():
                    if key == "capture_floating_visible":
                        item.show_at_primary_top_left()
                    elif key == "boss_resource_visible":
                        item.show_on_desktop(
                            beside=w.capture_floating
                            if w.capture_floating.isVisible()
                            else None
                        )
            elif item and item.isVisible():
                item.hide()
        self.tracking.sync()
        if not self.live or not self.value('calls', True):
            self.display("")
        self.notify_layout()
        QTimer.singleShot(450, self, self.report_windows)

    def report_windows(self):
        if self.closing:
            return
        def visible(widget):
            handle = widget.windowHandle() if widget else None
            return bool(handle and handle.isExposed() and widget.isVisible()
                        and not widget.isMinimized() and widget.windowOpacity() > .01
                        and any(screen.availableGeometry().intersects(widget.frameGeometry())
                                for screen in QApplication.screens()))
        widgets = (self.w.capture_floating, self.w.boss_resource, self.tip,
                   *(self.w.buff_monitors.get(key) for key in ('team', 'boss', 'own', 'cd')))
        status = (self.w.isMinimized(), self.during, self.live, *(visible(w) for w in widgets),
                  self.lens.state() == QProcess.Running)
        if status != self._last_windows:
            self._last_windows = status
            import logging
            log = logging.getLogger('meow.windows')
            log.setLevel(logging.INFO)
            log.info('浮窗 主窗最小化=%d 仅实战=%d 战斗=%d 排行=%d 血气=%d 提示=%d 团队=%d 减益=%d 个人=%d 冷却=%d 转镜进程=%d', *status)

    def reset_lens_stream(self):
        self.lens_state=None
        self.lens_stamp=None
        self.send_lens()

    def send_lens(self,hint=''):
        if self.lens.state()!=QProcess.Running or self.stopping_lens or self.lens.bytesToWrite()>102400:return
        import json
        c=self.w.recording_controls
        replay=c.replay
        if replay and replay.mirrors:
            now=int(replay.origin+c.t*1000)
            state=('replay',id(replay))
            packet=dict(type='time',now=now)
            if state!=self.lens_state:packet.update(type='load',start=int(replay.origin),rows=replay.mirrors)
        elif getattr(c,'live_link',None):
            capture,session=c.live_link
            state=('combat',capture,session)
            now=None;packet=dict(type='combat',capture=capture,session=session)
        else:
            state=('clear',);now=None;packet=dict(type='clear')
        if (state,now)==(self.lens_state,self.lens_stamp):return
        raw=json.dumps(packet,separators=(',',':')).encode('utf8')+b'\n'
        if self.lens.write(raw)==len(raw):
            self.lens_stamp=now
            self.lens_state=state

    def set_lens(self, on):
        if on and not self.closing:
            if self.lens.state() == QProcess.NotRunning:
                self.stopping_lens = False
                self.lens.start()
        elif self.lens.state() != QProcess.NotRunning:
            self.stopping_lens = True
            self.lens.write(b'{"type":"quit"}\n')
            self.lens.closeWriteChannel()
            QTimer.singleShot(900, self, self.check_stopped)

    def check_stopped(self):
        if self.stopping_lens and self.lens.state() != QProcess.NotRunning:
            self.lens.kill()

    def start(self):
        if self.closing:
            return
        if self.wants_lens():
            self.set_lens(True)
        self.update_feed()

    @property
    def _filters(self):
        # The presenter reads this after binding the current combat frame.
        # Keep the existing four options for older reports and 妙算.
        current = getattr(self.w.recording_controls, 'combat', None)
        if current and getattr(current, 'boss', '') == '虚妄身':
            lead, death, _, _ = self._base_filters
            return lead, death, self._xu_cast, False
        return self._base_filters

    def update_feed(self):
        self.revision += 1
        self._render_key = None
        self._base_filters = (
            self.value("lead", 5),
            self.value("death", True),
            self.value("cast", True),
            self.value("predict", True),
        )
        self._xu_cast = self.value("xuCast", self._base_filters[2])
        self._interval = max(40, min(500, self.value("interval", 80)))
        controls=self.w.recording_controls
        if controls.timer.isActive():controls.timer.setInterval(max(60,self._interval))
        if self.tip.isVisible() or not self.live:
            self.display("")

    def stop(self):
        if self.closing:
            return
        self.closing = True
        self.tracking.stop()
        self.raise_timer.stop()
        self.tip.hide()
        if self.lens.state() != QProcess.NotRunning:
            self.lens.write(b'{"type":"quit"}\n')
            self.lens.closeWriteChannel()
            if not self.lens.waitForFinished(800):
                self.lens.kill()
                self.lens.waitForFinished(500)
        self.pref.sync()

    def finished(self, *_):
        expected = self.stopping_lens
        self.stopping_lens = False
        if self.closing:
            return
        if expected and self.wants_lens():
            self.set_lens(True)
        elif not expected:
            self.pref.setValue("mirror", False)
        self.notify_layout()

    def failed(self, code):
        if not self.closing and code == QProcess.FailedToStart:
            self.w.footer.setText("转镜指引启动失败，请检查 lens 目录。")
            self.pref.setValue("mirror", False)
            self.notify_layout()

    def notify_layout(self, *_):
        if self.closing:
            return
        page = self.w.editor_pages.get("layout")
        if page and page.isVisible():
            QTimer.singleShot(0, page, page.sync_live)

    def standby(self):
        controls = self.w.recording_controls
        frame = getattr(controls, 'combat', None)
        if self.live:
            if frame and frame.board.get('untimed'):
                return (frame.boss or '团队战斗') + '  ·  中途接入'
            if frame and frame.settled:
                return '战斗结束  ·  等待下一场'
            return ((frame.boss + '  ·  ') if frame and frame.boss else '') + '机制待命'
        if not getattr(controls, 'read_enabled', True):
            return '喵喵  ·  连接已暂停'
        status = getattr(controls, '_live_text', '') or ''
        if '已连接' in status:
            return status.split('已连接', 1)[-1].strip(' ·') or '已连接  ·  等待入本'
        return '喵喵  ·  等待 YYLOGS'

    def display(self, s):
        if s and any(label in s for label in ("送货成功", "已送达", "+24金币", "+48金币", "疑似钱团")):
            s = ""
        quiet = not s
        if self.closing or not self.value('calls', True) or (quiet and self.during):
            self._render_key = None
            if self.tip.isVisible():
                self.tip.hide()
            return
        if quiet:
            s = self.standby()
        key = (self.revision, s, quiet)
        if self._render_key == key and self.tip.isVisible():
            return
        self._render_key = key
        self.tip.quiet = quiet
        size = self.value("font", 13)
        self.tip.setFont(QFont("Microsoft YaHei UI", min(11, size) if quiet else size,
                              QFont.Medium if quiet else QFont.Bold))
        from yylogs.studio_model import area_for
        r = area_for(self.value("calls/screen", self.w.screen().name()))
        from PySide6.QtGui import QFontMetrics
        self.tip.ensurePolished()
        metrics = QFontMetrics(self.tip.font())
        # Never derive the next geometry from a previously fixed widget size.
        # Each tick uses the same font and line width, even across DPI changes.
        from yylogs.studio_render import tip_size
        normal_width, _ = tip_size(size)
        width=min(max(120,int(r.width()*.78)),normal_width)
        usable=max(70,width-18)
        lines=[]
        for block in s.replace('     ','\n').splitlines():
            block=block.strip()
            while block:
                n=len(block)
                while n>1 and metrics.horizontalAdvance(block[:n])>usable:n-=1
                if n<len(block):
                    boundary=max(block.rfind(sep,0,n) for sep in (' ','·','，','。'))
                    if boundary>n*.55:n=boundary+1
                lines.append(block[:n].strip())
                block=block[n:].lstrip()
        if not lines:lines=['']
        self.tip.setText('\n'.join(lines))
        height=len(lines)*(metrics.lineSpacing()+2)+10
        self.tip.setFixedSize(width,height)
        self.tip.setWindowOpacity(self.value("calls/opacity", 100) / 100 * (.76 if quiet else 1))
        x = r.left() + round(
            r.width() * self.value("calls/cx", 0.5) - self.tip.width() / 2
        )
        y = r.top() + round(
            r.height() * self.value("calls/cy", self.value("y", 73) / 100)
            - self.tip.height() / 2
        )
        self.tip.move(
            max(r.left(), min(x, r.right() + 1 - self.tip.width())),
            max(r.top(), min(y, r.bottom() + 1 - self.tip.height())),
        )
        self.tip.show()
        self.tip.update()

