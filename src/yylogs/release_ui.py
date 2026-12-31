"""A non-modal, low-priority YYLOGS release check for the desktop toolbar."""
from __future__ import annotations

from datetime import datetime
import queue
import re
import threading
import time

from PySide6.QtCore import QObject, QTimer, Qt, QUrl, QSignalBlocker
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QPushButton, QVBoxLayout,
)

from yylogs.icons import AppMark, decorate
from yylogs.ui_safe import open_url_later
from yylogs.ui_theme import section_rule
from yylogs import yylogs_release as releases


def _label(value="", kind="small"):
    item = QLabel(value)
    item.setTextFormat(Qt.PlainText)
    item.setWordWrap(True)
    item.setProperty("kind", kind)
    return item


def _button(value, slot):
    item = QPushButton(value)
    item.setAutoDefault(False)
    item.setMinimumHeight(32)
    item.setCursor(Qt.PointingHandCursor)
    item.clicked.connect(slot)
    return item


def _fetch(out):
    # No Qt objects, game data or application settings cross into this thread.
    try:
        answer = releases.check()
    except Exception:
        answer = releases.Result(releases.Installed(), None, error="未能检查更新，请稍后重试。")
    out.put(answer)


def _summary(result):
    if result.error:
        return "检查失败", "warn", result.error
    local, remote = result.local, result.release
    if remote is None:
        return "尚未检查", "neutral", "检查 YYLOGS 正式版，不会中断战斗。"
    if not local.version:
        if result.changed:
            return "发布包有变化", "info", "官方已替换同版本的安装包，请查看发布说明。"
        return "未识别本机版本", "neutral", "仍可使用兼容的本机输出，喵喵会自动查找。"
    here = releases.version_key(local.version)
    there = releases.version_key(remote.version)
    if local.other and releases.version_key(local.other) >= there:
        return "发现另一份安装", "info", "本机另有 YYLOGS " + local.other + "。喵喵会自动识别兼容的实时输出。"
    if here < there:
        return "有新版本", "info", "可查看官方更新说明。更新后，喵喵会自动查找兼容数据。"
    if here > there:
        return "本机版本较新", "neutral", "当前正式版较旧，无需回退。"
    if local.day and remote.day and remote.day > local.day:
        return "有新构建", "info", "版本号相同，官方安装包日期较新。"
    if result.changed:
        return "发布包有变化", "info", "同版本的官方安装包已替换，请核对更新说明。"
    if not local.day:
        return "版本号相同", "neutral", "本机未标注构建日期。能否采集以实际收到的数据为准。"
    return "版本号相同", "neutral", "实时状态取决于本机数据源是否正在输出。"


def _when(stamp):
    return datetime.fromtimestamp(stamp).strftime("%m-%d %H:%M")


def _compat_issue(value):
    text = str(value or "")[:300]
    if not re.search(r"未适配|尚未支持|版本不支持|不支持当前.*版本", text):
        return ""
    variant = re.search(r"(?:win)?(64rh|64r)\b", text, re.I | re.ASCII)
    return "Win" + variant[1].lower() if variant else "当前游戏版本"


class ReleaseWindow(QDialog):
    def __init__(self, owner):
        super().__init__(owner.w)
        self.owner = owner
        self.setWindowTitle("YYLOGS 更新")
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setModal(False)
        self.setMinimumWidth(448)
        self.resize(488, 335)
        box = QVBoxLayout(self)
        box.setContentsMargins(22, 19, 22, 18)
        box.setSpacing(12)
        row = QHBoxLayout()
        row.setSpacing(9)
        row.addWidget(AppMark(30))
        row.addWidget(_label("YYLOGS 更新", "heading"), 1)
        self.badge = _label("", "status")
        self.badge.setWordWrap(False)
        row.addWidget(self.badge)
        box.addLayout(row)
        sheet = QFrame()
        sheet.setObjectName("settingsWorkspace")
        grid = QGridLayout(sheet)
        grid.setContentsMargins(16, 13, 16, 13)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(10)
        self.here = _label("", "value")
        self.latest = _label("", "value")
        self.live = _label("", "value")
        for i, (title, value) in enumerate((("本机版本", self.here), ("官方正式版", self.latest),
                                             ("实时数据", self.live))):
            grid.addWidget(_label(title, "muted"), i, 0)
            grid.addWidget(value, i, 1)
        grid.setColumnMinimumWidth(0, 82)
        grid.setColumnStretch(1, 1)
        box.addWidget(sheet)
        self.explain = _label()
        self.explain.setMinimumHeight(38)
        box.addWidget(self.explain)
        self.timestamp = _label()
        box.addWidget(self.timestamp)
        box.addStretch()
        box.addWidget(section_rule())
        actions = QHBoxLayout()
        self.page = _button("官方发布页 ↗", lambda: open_url_later(self, QUrl(releases.RELEASES)))
        self.page.setToolTip("在浏览器中查看 YYLOGS 官方更新说明和安装包")
        self.page.setProperty("quiet", True)
        actions.addWidget(self.page)
        actions.addStretch()
        self.again = _button("重新检查", owner.start)
        self.again.setObjectName("softPrimary")
        actions.addWidget(self.again)
        actions.addWidget(_button("关闭", self.close))
        box.addLayout(actions)
        self.clock = QTimer(self, interval=1000)
        self.clock.timeout.connect(self.refresh_view)

    def showEvent(self, event):
        super().showEvent(event)
        self.clock.start()
        self.refresh_view()

    def hideEvent(self, event):
        self.clock.stop()
        super().hideEvent(event)

    def refresh_view(self):
        manager = self.owner
        result = manager.result
        local, remote = result.local, result.release
        headline, tone, detail = _summary(result)
        self.here.setText("  ·  ".join(x for x in (local.version, local.origin, local.day) if x)
                          or ("读取中…" if manager.busy else "未识别"))
        self.latest.setText(("  ·  ".join(x for x in (remote.version, remote.day) if x))
                            if remote else ("查询中…" if manager.busy else "未取得版本信息"))
        status, issue = manager.live_status()
        self.live.setText(status)
        if manager.busy:
            headline, tone, detail = "检查中…", "neutral", "正在读取 YYLOGS 官方发布信息，不影响实时连接。"
        elif issue and not result.error and tone != "info":
            detail = "上次采集提示版本未适配。请等 YYLOGS 兼容更新，已有战报仍可复盘。"
        if self.badge.property("tone") != tone:
            self.badge.setProperty("tone", tone)
            self.badge.style().unpolish(self.badge)
            self.badge.style().polish(self.badge)
        self.badge.setText(headline)
        self.explain.setText(detail)
        if remote:
            prefix = "上次成功" if result.error or manager.busy else "检查于"
            self.timestamp.setText(f"{prefix} {_when(remote.checked)}  ·  {remote.source}  ·  仅检查，不自动安装")
        else:
            self.timestamp.setText("仅查询公开版本信息，不上传战报或角色信息。")
        self.again.setEnabled(not manager.busy)


class ReleaseCheck(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.w = window
        self.dialog = None
        self.result = releases.Result(releases.Installed(), None)
        self.auto = QCheckBox("自动检查 YYLOGS 更新")
        self.auto.setToolTip("正常每 4 小时检查一次，战斗和回放时推迟。")
        self.caption = _label("仅查询 GitHub 公开发布信息，不上传战报，不自动安装。")
        self.toolbar = decorate(_button("检查更新", self.open), "refresh-cw", label="检查 YYLOGS 更新")
        self.toolbar.setProperty("quiet", True)
        self.toolbar.setToolTip("检查 YYLOGS 更新，不刷新战报或重启采集")
        self.toolbar.hide()
        self.settings_button = _button("检查更新", self.open)
        self.ready = False
        self.busy = False
        self.last_attempt = 0.0
        self.out = queue.SimpleQueue()
        self.probe = QTimer(self, interval=160)
        self.probe.timeout.connect(self.finish)
        self.schedule = QTimer(self, singleShot=True)
        self.schedule.timeout.connect(self.maybe_check)
        self.auto.toggled.connect(self.set_auto)
        QTimer.singleShot(0, self, self.initialize)

    def initialize(self):
        if not hasattr(self.w, "meow") or not hasattr(self.w, "recording_controls"):
            return
        # The local desktop edition opts in by default, the offline reader only
        # makes requests on direct user action until the switch is enabled.
        default = hasattr(self.w.recording_controls, "capture_button")
        with QSignalBlocker(self.auto):
            self.auto.setChecked(self.w.meow.value("yylogs_auto_check", default))
        self.ready = True
        self.schedule.start(5000)

    def set_auto(self, enabled):
        if not self.ready:
            return
        self.w.meow.pref.setValue("yylogs_auto_check", enabled)
        if enabled:
            self.schedule.start(300)
        else:
            self.schedule.stop()

    def live_status(self):
        c = self.w.recording_controls
        reading = bool(c.read_enabled and not c.replay)
        current = reading and bool(getattr(c, "last_live_at", 0)) and time.monotonic() - c.last_live_at < 4.0
        if current and c.combat and c.combat.active:
            return "已收到实时战斗数据", False
        if current and c._last_report and c._last_report[0] and not c._last_report[1]:
            return "已连接，等待开战", False
        if c.replay:
            return "正在回放，未判断实时状态", False
        if not reading:
            return "已暂停连接", False
        issue = getattr(c, "last_compatibility_issue", "")
        if issue:
            return "上次采集 · " + issue + " 未适配", True
        return "等待 YYLOGS 输出", False

    def on_page(self, key):
        self.toolbar.setVisible(key in ("capture", "archive"))
        if self.ready and key in ("capture", "archive", "settings") and not self.schedule.isActive():
            self.schedule.start(1200)

    def maybe_check(self):
        if not self.ready or not self.auto.isChecked() or self.busy or self.w._quit_requested:
            return
        if not self.w.remember_overlays or getattr(self.w.recording_controls, "_closing", False):
            return
        controls = self.w.recording_controls
        if (controls.combat or controls.replay or getattr(controls, "session_in_progress", False)
                or getattr(self.w, "_startup_worker", None)):
            self.schedule.start(5 * 60 * 1000)
            return
        if not self.result.release and not self.last_attempt:
            previous = releases.cached_result()
            if previous:
                self.result = previous
                self.update_buttons()
        last = self.result.release
        now = time.time()
        delay = max(0, (last.checked if last else 0) + releases.CHECK_INTERVAL - now,
                    self.last_attempt + 15 * 60 - now)
        if delay > 0:
            self.schedule.start(int(min(delay + 1, releases.CHECK_INTERVAL) * 1000))
            return
        self.start()

    def open(self):
        if self.dialog is None:
            self.dialog = ReleaseWindow(self)
        self.start()
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()

    def start(self):
        if self.busy or self.w._quit_requested:
            return
        self.busy = True
        self.last_attempt = time.time()
        self.toolbar.setText("检查中…")
        self.settings_button.setText("检查中…")
        if self.dialog:
            self.dialog.refresh_view()
        job = threading.Thread(target=_fetch, args=(self.out,), daemon=True, name="YYLOGS-release")
        try:
            job.start()
        except RuntimeError:
            self.out.put(releases.Result(self.result.local, self.result.release, error="检查暂不可用，请稍后重试。"))
        self.probe.start()

    def finish(self):
        try:
            self.result = self.out.get_nowait()
        except queue.Empty:
            return
        self.probe.stop()
        self.busy = False
        self.update_buttons()
        if self.dialog and self.dialog.isVisible():
            self.dialog.refresh_view()
        if self.auto.isChecked():
            self.schedule.start((15 * 60 if self.result.error else releases.CHECK_INTERVAL) * 1000)

    def update_buttons(self):
        headline, tone, _ = _summary(self.result)
        alert = tone == "info"
        self.toolbar.setText("检查更新  •" if alert else "检查更新")
        self.toolbar.setToolTip("YYLOGS · " + headline + "。点击重新检查。")
        self.settings_button.setText("查看更新" if alert else "检查更新")
        if self.result.error:
            self.caption.setText("更新检查失败，实时连接和本机战报不受影响。")
        elif self.result.release:
            remote = self.result.release
            self.caption.setText(f"正式版 {remote.version}  ·  {headline}  ·  {_when(remote.checked)} 检查")
