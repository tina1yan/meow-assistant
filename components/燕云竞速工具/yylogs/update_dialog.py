"""Update controls shared by the release announcement and the settings page."""
from dataclasses import replace
from time import monotonic

from PySide6.QtCore import QThread, Qt, QTimer, Signal
from PySide6.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout

from yylogs.incremental_update import installed_build
from yylogs.online_update import DeltaRelease, UpdateCancelled, download_update, fetch_update, remove_installer


class UpdateWorker(QThread):
    progress = Signal(int, int, bool)

    def __init__(self, root, app_root, release=None, parent=None):
        super().__init__(parent)
        self.root = root
        self.app_root = app_root
        self.release = release
        self.result = None
        self.error = None
        self.cancelled = False
        self._last_progress = 0

    def _progress(self, asset, route, received):
        now = monotonic()
        if not received or received == asset.size or now - self._last_progress >= 0.1:
            self._last_progress = now
            self.progress.emit(route, int(received * 100 / asset.size), isinstance(asset, DeltaRelease))

    def run(self):
        try:
            if self.release is None:
                self.result = fetch_update(cancelled=self.isInterruptionRequested,
                                           current=installed_build(self.app_root))
            else:
                self.result = download_update(self.release, self.app_root, self.root,
                                              cancelled=self.isInterruptionRequested, progress=self._progress)
        except UpdateCancelled:
            self.cancelled = True
        except Exception as exc:
            self.error = str(exc)


class UpdateDialog(QDialog):
    def __init__(self, parent, root, app_root, *, release=None, announcement=False):
        super().__init__(parent)
        self.setWindowTitle('战鉴 软件更新')
        self.setMinimumWidth(360)
        self.root = root
        self.app_root = app_root
        self.announcement = announcement
        self._check_on_show = release is None and not announcement
        self._waiting_for_check = release is None and announcement
        self.worker = None
        self.release = None
        self.installer = None
        self.message = QLabel('是否获取更新包？' if self._waiting_for_check else '正在检查软件更新…')
        self.message.setTextFormat(Qt.PlainText)
        self.message.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.hide()
        self.action = QPushButton('获取更新包' if self._waiting_for_check else '下载更新', self)
        self.action.setObjectName('primary')
        self.action.setAutoDefault(False)
        self.action.setVisible(self._waiting_for_check)
        self.action.clicked.connect(self._primary_action)
        self.full = QPushButton('下载完整安装包')
        self.full.setAutoDefault(False)
        self.full.hide()
        self.full.clicked.connect(lambda: self._start(replace(self.release, delta=None, manifest=None)))
        self.cancel = QPushButton('取消', self)
        self.cancel.setDefault(True)
        self.cancel.clicked.connect(self.reject)
        self.update_panel = QFrame(self)
        panel_layout = QVBoxLayout(self.update_panel)
        panel_layout.addWidget(self.message)
        panel_layout.addWidget(self.bar)
        if announcement:
            self.update_panel.setObjectName('settingsWorkspace')
            self.skip = QPushButton('暂不获取', self)
            self.skip.setAutoDefault(False)
            self.skip.setVisible(self._waiting_for_check)
            self.skip.clicked.connect(self._skip_check)
            row = QHBoxLayout()
            row.addWidget(self.action)
            row.addWidget(self.full)
            row.addWidget(self.skip)
            row.addStretch()
            panel_layout.addLayout(row)
        else:
            panel_layout.setContentsMargins(0, 0, 0, 0)
            panel_layout.addWidget(self.action)
            panel_layout.addWidget(self.full)
            layout = QVBoxLayout(self)
            layout.addWidget(self.update_panel)
            layout.addWidget(self.cancel)
            self.cancel.setFocus()
        if release is not None:
            self._offer_release(release)

    def showEvent(self, event):
        super().showEvent(event)
        if self._check_on_show:
            self._check_on_show = False
            QTimer.singleShot(0, self, self._check_if_open)

    def _check_if_open(self):
        if self.isVisible() and self.worker is None:
            self._start()

    def _offer_release(self, release):
        self.release = release
        delta = release.delta
        size = (delta or release).size / 1_000_000
        kind = '增量包' if delta else '完整安装包'
        self.message.setText(f'发现 战鉴 {release.version}（修订 {release.revision}）：'
                             f'{kind} {size:.1f} MB。是否下载？')
        self.full.setVisible(delta is not None)
        self.action.setText('下载更新')
        self.action.show()

    def _skip_check(self):
        if self._waiting_for_check:
            self._waiting_for_check = False
            self.update_panel.hide()

    def _primary_action(self):
        if self.installer is not None:
            self.accept()
        elif self.release is not None:
            self._start(self.release)
        elif self._waiting_for_check:
            self._waiting_for_check = False
            self._start()

    def _start(self, release=None):
        if self.worker is not None:
            return
        self.action.hide()
        self.full.hide()
        if self.announcement:
            self.skip.hide()
        if release is not None:
            self.message.setText(f'正在准备下载 战鉴 {release.version}（修订 {release.revision}）…')
            self.bar.show()
            self.bar.setRange(0, 0)
        else:
            self.message.setText('正在检查软件更新…')
            if not self.announcement:
                self.bar.show()
                self.bar.setRange(0, 0)
        self.worker = UpdateWorker(self.root, self.app_root, release, self)
        self.worker.progress.connect(self._set_progress)
        self.worker.finished.connect(self._finished)
        self.worker.start()

    def _set_progress(self, _route, percent, incremental):
        if not self.cancel.isEnabled():
            return
        self.message.setText('正在通过官网线路' +
                             (' 下载增量包…' if incremental else ' 下载完整安装包…'))
        self.bar.setRange(0, 100)
        self.bar.setValue(percent)

    def _finished(self):
        worker, self.worker = self.worker, None
        worker.deleteLater()
        self.bar.hide()
        if worker.cancelled or worker.isInterruptionRequested() or not self.cancel.isEnabled():
            if worker.release is not None and worker.result is not None:
                remove_installer(worker.result)
            super().reject()
            return
        if worker.error:
            if self.announcement and worker.release is None:
                self.message.setText('暂时无法检查更新包，可稍后在设置中手动检查。')
            else:
                self.message.setText('未能完成更新，请稍后重试或到官网手动下载。\n' + worker.error)
            if not self.announcement:
                self.cancel.setText('关闭')
        elif worker.release is not None:
            self.installer = worker.result
            kind = '增量包' if self.installer.suffix == '.zip' else '完整安装包'
            self.message.setText(kind + '校验通过。更新时 战鉴 将退出，完成后会重新打开。')
            self.action.setText('退出并覆盖安装')
            self.action.show()
        elif worker.result is None:
            self.message.setText('目前没有可下载的更新。')
            if not self.announcement:
                self.cancel.setText('关闭')
        else:
            self._offer_release(worker.result)

    def reject(self):
        if self.worker is not None:
            self.worker.requestInterruption()
            self.message.setText('正在取消…')
            self.cancel.setEnabled(False)
            return
        if self.installer is not None:
            remove_installer(self.installer)
            self.installer = None
        super().reject()
