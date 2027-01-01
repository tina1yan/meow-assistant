"""Qt 输入回调里调用系统弹窗 / Shell 的延后执行工具。

Windows 上在 mouseReleaseEvent / clicked 输入同步调用中直接打开原生文件对话框，
偶尔会触发 COM 重入异常 0x8001010d（RPC_E_CANTCALLOUT_ININPUTSYNCCALL）。
把这类调用排到当前事件返回后的下一拍，并绑定 owner 生命周期，避免窗口销毁后回调。
"""
from __future__ import annotations

import functools

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from shiboken6 import isValid


def defer_ui_call(owner, callback) -> None:
    """在下一拍事件循环执行 callback；owner(QObject) 销毁时自动取消。"""
    def run() -> None:
        try:
            if owner is not None and not isValid(owner):
                return
            callback()
        except RuntimeError:
            pass

    if owner is not None:
        QTimer.singleShot(0, owner, run)
    else:
        QTimer.singleShot(0, run)


def deferred_slot(fn):
    """装饰器：把点击槽推迟到输入事件结束后的下一拍执行。"""
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        defer_ui_call(self, lambda: fn(self, *args, **kwargs))

    return wrapper


def open_url_later(owner, url) -> None:
    """延后打开外部链接 / 本地目录，避免在鼠标释放回调里直接走 Shell。"""
    defer_ui_call(owner, lambda: QDesktopServices.openUrl(url if isinstance(url, QUrl) else QUrl(url)))