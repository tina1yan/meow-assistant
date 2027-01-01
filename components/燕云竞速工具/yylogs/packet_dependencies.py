"""Packet-edition setup row, without downloading or launching installers."""
from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget
from yylogs.icons import decorate
from yylogs.npcap_dependency import NPCAP_DOWNLOAD_URL, npcap_status


class PacketDependencies(QWidget):
    changed = Signal(object)
    INSTALL_HINT = '安装 Npcap 时一路确认，保持默认设置，不要额外勾选其他选项。'

    def __init__(self, parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        messages = QVBoxLayout()
        messages.setSpacing(4)
        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        self.status_label.setTextFormat(Qt.PlainText)
        messages.addWidget(self.status_label)
        self.install_hint = QLabel(self.INSTALL_HINT)
        self.install_hint.setTextFormat(Qt.PlainText)
        self.install_hint.setWordWrap(True)
        self.install_hint.setProperty('kind', 'small')
        messages.addWidget(self.install_hint)
        row.addLayout(messages, 1)
        self.install = decorate(QPushButton('下载 Npcap 安装程序'), 'file-output')
        self.install.setMinimumHeight(40)
        self.install.setToolTip('直接下载官方安装程序，完成安装后返回 战鉴。\n'+self.INSTALL_HINT)
        self.install.clicked.connect(self.open_download)
        row.addWidget(self.install)
        self.recheck = decorate(QPushButton('重新检测'), 'refresh-cw')
        self.recheck.setMinimumHeight(40)
        self.recheck.clicked.connect(self.refresh)
        row.addWidget(self.recheck)
        self.current = None
        QApplication.instance().applicationStateChanged.connect(self.application_state_changed)
        self.refresh()

    def application_state_changed(self, state):
        if state == Qt.ApplicationActive:
            self.refresh()

    def refresh(self):
        self.current = npcap_status()
        status = self.current
        self.status_label.setText(status.message if status.ready else status.message+' · '+status.detail.split('。')[0])
        self.status_label.setToolTip(status.detail)
        self.install.setVisible(not status.ready)
        self.install_hint.setVisible(not status.ready)
        self.changed.emit(status)
        return status

    def open_download(self):
        if not QDesktopServices.openUrl(QUrl(NPCAP_DOWNLOAD_URL)):
            self.status_label.setText('无法打开浏览器，请检查默认浏览器后重试。')
            self.status_label.setToolTip(NPCAP_DOWNLOAD_URL)
