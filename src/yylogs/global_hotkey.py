"""App-owned Windows hotkey for restoring overlay input."""
import ctypes
import itertools
import sys
from PySide6.QtCore import QAbstractNativeEventFilter,QCoreApplication,QObject,Signal

_IDS=itertools.count(0x3950)


class HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self,owner):
        super().__init__();self.owner=owner

    def nativeEventFilter(self,event_type,message):
        if self.owner.registered and sys.platform=='win32':
            from ctypes import wintypes
            msg=ctypes.cast(int(message),ctypes.POINTER(wintypes.MSG)).contents
            if msg.message==0x0312 and msg.wParam==self.owner.id:
                self.owner.activated.emit();return True,0
        return False,0


class GlobalHotkey(QObject):
    activated=Signal()

    def __init__(self,parent=None):
        super().__init__(parent)
        self.id=next(_IDS);self.registered=False;self.filter=HotkeyFilter(self)
        self.error='当前系统不支持全局快捷键'
        if sys.platform=='win32':
            from ctypes import wintypes
            self.api=ctypes.WinDLL('user32',use_last_error=True)
            self.api.RegisterHotKey.argtypes=[wintypes.HWND,ctypes.c_int,wintypes.UINT,wintypes.UINT]
            self.api.RegisterHotKey.restype=wintypes.BOOL
            self.api.UnregisterHotKey.argtypes=[wintypes.HWND,ctypes.c_int]
            self.api.UnregisterHotKey.restype=wintypes.BOOL
            self.registered=bool(self.api.RegisterHotKey(None,self.id,0x4001,0x77))
            if self.registered:QCoreApplication.instance().installNativeEventFilter(self.filter)
            else:self.error='Alt+F8 已被占用，无法启用鼠标穿透'
        if parent is not None:parent.destroyed.connect(self.close)

    def close(self):
        if self.registered:
            self.api.UnregisterHotKey(None,self.id)
            app=QCoreApplication.instance()
            if app is not None:app.removeNativeEventFilter(self.filter)
            self.registered=False
