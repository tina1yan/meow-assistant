"""Quiet Packet update management. All I/O runs off the Qt event loop."""
from __future__ import annotations

from datetime import datetime
import os
import queue
from pathlib import Path
import re
import threading
import time

from PySide6.QtCore import QObject, QTimer, Qt, QUrl, QSignalBlocker
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QPushButton, QVBoxLayout,
)

from yylogs.icons import AppMark, decorate
from yylogs.ui_safe import open_url_later
from yylogs.ui_theme import section_rule
from yylogs import yylogs_release as releases
from yylogs import release_install as packet
from yylogs.runtime_paths import capture_directory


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


def _fetch(out, event, plan):
    # Workers communicate through plain values; only the GUI thread touches Qt.
    def report(text, pct):
        out.put(("progress", text if pct is None else f"{text}  {pct}%"))

    try:
        if plan:
            status = packet.install(plan, event, report)
            out.put(("done", status))
        else:
            answer = releases.check()
            status = packet.inspect_release(answer, event)
            slot = (packet.selected_folder(answer.local.folder).name if status.selected else None)
            out.put(("checked", (answer, status, slot)))
    except packet.Cancelled as exc:
        out.put(("cancelled", str(exc)))
    except packet.UpdateError as exc:
        out.put(("failed", str(exc)))
    except Exception:
        out.put(("failed", "本次更新未完成，保留原组件。请稍后重试。"))


def _summary(result):
    if result.error:
        return "检查失败", "warn", result.error
    local, remote = result.local, result.release
    if remote is None:
        return "尚未检查", "neutral", "检查 YYLOGS 正式版，不会中断战斗。"
    if not local.version:
        if result.changed:
            return "发布包有变化", "info", "官方已替换同版本的安装包，请查看发布说明。"
        return "未识别本机版本", "neutral", "请确认喵喵的本机采集组件是否完整。"
    here = releases.version_key(local.version)
    there = releases.version_key(remote.version)
    if local.other and releases.version_key(local.other) >= there:
        return "发现另一份安装", "info", "本机另有 YYLOGS " + local.other + "。喵喵会自动识别兼容的实时输出。"
    if here < there:
        return "有新版本", "info", "更新后，下次启动时喵喵会使用准备好的采集组件。"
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
        self.setWindowTitle("YYLOGS 采集更新")
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setModal(False)
        self.setMinimumWidth(490)
        self.resize(552, 448)
        box = QVBoxLayout(self)
        box.setContentsMargins(22, 19, 22, 18)
        box.setSpacing(12)
        row = QHBoxLayout()
        row.setSpacing(9)
        row.addWidget(AppMark(30))
        row.addWidget(_label("YYLOGS 采集更新", "heading"), 1)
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
        self.engine = _label("", "value")
        self.live = _label("", "value")
        for i, (title, value) in enumerate((("本机 YYLOGS", self.here), ("官方 YYLOGS", self.latest),
                                             ("采集组件", self.engine),
                                             ("实时数据", self.live))):
            grid.addWidget(_label(title, "muted"), i, 0)
            grid.addWidget(value, i, 1)
        grid.setColumnMinimumWidth(0, 82)
        grid.setColumnStretch(1, 1)
        box.addWidget(sheet)
        self.explain = _label()
        self.explain.setMinimumHeight(38)
        box.addWidget(self.explain)
        self.rollback = _button("恢复原采集", owner.restore)
        self.rollback.setToolTip("恢复原组件并切到手动更新，重新启动后生效")
        folders = QHBoxLayout()
        self.folder = _button("采集目录", owner.open_folder)
        self.folder.setToolTip(str(capture_directory()))
        folders.addWidget(self.folder)
        self.engine_dir = _button("引擎目录", owner.open_engine_folder)
        self.engine_dir.setToolTip("查看喵喵管理的 YYLOGS Packet 程序文件")
        folders.addWidget(self.engine_dir)
        folders.addWidget(self.rollback)
        folders.addStretch()
        box.addLayout(folders)
        self.timestamp = _label()
        box.addWidget(self.timestamp)
        box.addStretch()
        box.addWidget(section_rule())
        actions = QHBoxLayout()
        self.page = _button("喵喵发布页 ↗", lambda: open_url_later(self, QUrl(releases.MEOW_RELEASES)))
        self.page.setToolTip("查看喵喵小助手在 GitHub 的发布说明。采集更新由上方的 YYLOGS 检查独立处理。")
        self.page.setProperty("quiet", True)
        actions.addWidget(self.page)
        actions.addStretch()
        self.again = _button("重新检查", owner.start)
        actions.addWidget(self.again)
        self.apply = _button("立即更新采集", owner.install_now)
        self.apply.setObjectName("softPrimary")
        actions.addWidget(self.apply)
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
        component = manager.component
        self.engine.setText(manager.engine_status())
        self.engine_dir.setVisible(bool(local.folder))
        self.rollback.setVisible(component.selected)
        self.rollback.setEnabled(not manager.busy and not manager.in_session())
        self.apply.setVisible(bool(component.plan) and not manager.busy)
        self.apply.setEnabled(not manager.in_session())
        detail = manager.note or component.note or detail
        if manager.busy:
            headline = "更新中" if manager.installing else "检查中"
            tone, detail = "neutral", manager.progress
        elif manager.error or component.failure or result.error:
            headline, tone = "暂不可用", "warn"
            detail = manager.note or result.error or component.note
        elif component.plan:
            headline, tone = "有新版发布", "info"
            if manager.in_session():
                detail = "战斗、采集或回放结束后再更新。"
            elif not manager.automatic:
                size = component.plan.manifest["size"] / 1048576
                detail = f"点「立即更新采集」将下载官方包（{size:.0f} MB），仅提取采集文件。"
        elif component.selected:
            headline, tone = "采集包就绪", "info"
            detail = manager.selection_note()
        elif component.engine:
            headline, tone = "保留当前采集", "neutral"
        if issue and not manager.busy:
            detail += "  上次采集提示未适配，兼容性以实际输出为准。"
        if self.badge.property("tone") != tone:
            self.badge.setProperty("tone", tone)
            self.badge.style().unpolish(self.badge)
            self.badge.style().polish(self.badge)
        self.badge.setText(headline)
        self.explain.setText(detail)
        mode = "自动更新" if manager.automatic else "手动更新"
        if remote:
            prefix = "上次成功" if result.error or manager.busy else "检查于"
            self.timestamp.setText(f"{prefix} {_when(remote.checked)}  ·  {remote.source}  ·  {mode}")
        else:
            self.timestamp.setText(mode + "  ·  不上传战报、角色或本机路径。")
        self.again.setEnabled(not manager.busy)


class ReleaseCheck(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.w = window
        self.dialog = None
        self.result = releases.Result(releases.Installed(), None)
        self.component = packet.Status()
        self.auto = QComboBox()
        self.auto.addItems(("自动更新", "手动更新"))
        self.auto.setAccessibleName("YYLOGS 采集更新方式")
        self.auto.setToolTip("自动模式每 4 小时检查并下载，单独更新采集包。手动模式只在点击后更新。")
        self.caption = _label()
        self.active_slot = None
        self.toolbar = decorate(_button("检查更新", self.open), "refresh-cw", label="检查 YYLOGS 更新")
        self.toolbar.setProperty("quiet", True)
        self.toolbar.setToolTip("检查 YYLOGS 更新，不刷新战报或重启采集")
        self.toolbar.hide()
        self.settings_button = _button("检查更新", self.open)
        self.ready = False
        self.busy = False
        self.installing = self.error = False
        self.progress = self.note = ""
        self.cancel = threading.Event()
        self.out = queue.SimpleQueue()
        self.probe = QTimer(self, interval=160)
        self.probe.timeout.connect(self.finish)
        self.schedule = QTimer(self, singleShot=True)
        self.schedule.timeout.connect(self.maybe_check)
        self.auto.currentIndexChanged.connect(self.set_auto)
        QApplication.instance().aboutToQuit.connect(self.cancel.set)
        QTimer.singleShot(0, self, self.initialize)

    @property
    def automatic(self):
        return self.auto.currentIndex() == 0

    def initialize(self):
        if not hasattr(self.w, "meow") or not hasattr(self.w, "recording_controls"):
            return
        enabled = self.w.meow.value("yylogs_auto_check", True)
        with QSignalBlocker(self.auto):
            self.auto.setCurrentIndex(0 if enabled else 1)
        self.ready = True
        self.update_buttons()
        if enabled:
            self.schedule.start(5000)

    def set_auto(self, _index):
        if not self.ready:
            return
        self.w.meow.pref.setValue("yylogs_auto_check", self.automatic)
        self.w.meow.pref.sync()
        self.schedule.stop()
        if self.automatic and not self.busy:
            self.schedule.start(300)
        elif not self.automatic and self.busy:
            self.cancel.set()
        self.update_buttons()

    def in_session(self):
        c = self.w.recording_controls
        return bool((c.combat and getattr(c.combat, "active", True)) or c.replay
                    or getattr(c, "session_in_progress", False)
                    or getattr(c, "_closing", False) or getattr(self.w, "_startup_worker", None))

    def engine_status(self):
        if self.component.selected:
            return "Packet " + self.component.engine + "  ·  独立目录"
        if self.component.engine:
            return "Packet " + self.component.engine
        return "正在核对" if self.busy else "未确认"

    def selection_note(self):
        base = self.result.local.folder
        active = os.environ.get("MEOW_ZHANJIAN_INSTALL")
        if base and active and Path(active).parent == packet._storage(base):
            if Path(active).name == getattr(self, "active_slot", None):
                return "本次启动已选用新版采集目录。"
        if os.environ.get("MEOW_PACKET_BASE"):
            return "已保留原组件，完全退出喵喵后重新打开即可切换。"
        return "独立采集包已备好。外部 YYLOGS 仍使用原目录，喵喵继续读取其实际输出。"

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

    def maybe_check(self):
        if not self.ready or not self.automatic or self.busy or self.w._quit_requested:
            return
        if not self.w.remember_overlays:
            return
        if self.in_session():
            self.schedule.start(60 * 1000)
            return
        if self.component.plan and not self.error:
            self.install_now()
        else:
            self.start()

    def open(self):
        if self.dialog is None:
            self.dialog = ReleaseWindow(self)
        self.start()
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()

    def start(self):
        self._begin(None)

    def install_now(self):
        if self.busy or not self.component.plan:
            return
        if self.in_session():
            self.note = "战斗、采集或回放结束后再更新。"
            if self.automatic:
                self.schedule.start(60 * 1000)
            self.update_buttons()
            return
        if not self.result.release or time.time() - self.result.release.checked > releases.CHECK_INTERVAL:
            self.start()
            return
        self._begin(self.component.plan)

    def open_folder(self):
        folder = capture_directory()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            self.note = "无法打开喵喵采集目录，请检查文件夹权限。"
            self.update_buttons()
            return
        open_url_later(self.w, QUrl.fromLocalFile(str(folder)))

    def open_engine_folder(self):
        base = self.result.local.folder
        if base:
            folder = packet.selected_folder(base) if self.component.selected else base
            if folder.is_dir():
                open_url_later(self.w, QUrl.fromLocalFile(str(folder / "runtime" / "packet"
                               if (folder / "runtime" / "packet").is_dir() else folder)))

    def restore(self):
        if self.busy or self.in_session() or not self.result.local.folder or not self.component.selected:
            return
        self.auto.setCurrentIndex(1)
        try:
            packet.restore(self.result.local.folder)
        except (OSError, packet.UpdateError):
            self.error = True
            self.note = "未能恢复原采集，请稍后重试。"
        else:
            self.error = False
            self.note = "已切回原目录并设为手动更新，下次启动生效。"
            self.component = packet.Status()
        self.update_buttons()

    def _begin(self, plan):
        if self.busy or self.w._quit_requested:
            return
        self.cancel.clear()
        self.schedule.stop()
        self.installing = bool(plan)
        self.busy, self.error = True, False
        self.note = ""
        self.progress = "正在下载官方包…" if plan else "正在检查 YYLOGS 采集更新…"
        self.update_buttons()
        job = threading.Thread(target=_fetch, args=(self.out, self.cancel, plan), daemon=True,
                               name="Meow-Release")
        try:
            job.start()
        except RuntimeError:
            self.out.put(("failed", "更新暂不可用，请稍后重试。"))
        self.probe.start()

    def finish(self):
        if self.w._quit_requested or (self.installing and self.in_session()):
            self.cancel.set()
        progress = None
        while True:
            try:
                kind, data = self.out.get_nowait()
            except queue.Empty:
                if progress and self.progress != progress:
                    self.progress = progress
                    self.update_buttons()
                return
            if kind != "progress":
                break
            progress = data
        self.probe.stop()
        self.busy = self.installing = False
        if self.w._quit_requested:
            return
        if kind == "checked":
            self.result, self.component, self.active_slot = data
            self.error = bool(self.result.error or self.component.failure)
        elif kind == "done":
            self.component = data
            self.active_slot = None
        else:
            self.error = kind == "failed"
            self.note = data
        self.update_buttons()
        if self.automatic:
            if kind == "checked" and self.component.plan and not self.cancel.is_set():
                self.install_now()
                return
            delay = 900 if self.error else 60 if kind == "cancelled" else releases.CHECK_INTERVAL
            self.schedule.start(delay * 1000)

    def update_buttons(self):
        alert = self.component.plan and not self.busy
        self.toolbar.setText("更新中…" if self.installing else "检查中…" if self.busy
                             else "检查更新  •" if alert else "检查更新")
        self.settings_button.setText("查看进度" if self.busy else "检查更新")
        detail = self.progress if self.busy else self.note or self.result.error or self.component.note
        if self.component.selected and not self.busy and not self.error and not self.component.plan:
            detail = self.selection_note()
        if self.component.engine:
            detail = "Packet " + self.component.engine + "  ·  " + detail
        if not detail:
            detail = ("每 4 小时检查并下载采集更新，战斗和回放时推迟。保留原目录。"
                      if self.automatic else "只在点击「检查更新」后查询。再点「立即更新采集」才会下载。")
        self.caption.setText(detail)
        self.toolbar.setToolTip(detail)
        if self.dialog and self.dialog.isVisible():
            self.dialog.refresh_view()
