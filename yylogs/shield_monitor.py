"""Present only shield values and event estimates from the local combat feed."""
from PySide6.QtCore import QObject, QTimer


class ShieldMonitor(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.bar = window.boss_resources
        self.scope = None
        self.expire = QTimer(self)
        self.expire.setSingleShot(True)
        self.expire.timeout.connect(self.clear)

    def clear(self):
        self.expire.stop()
        self.scope = None
        self.bar.set_shield(None)

    def observe(self, view):
        scope = view.get('boss_scope')
        if not scope or not self.window.isVisible() or self.window._meter_closed:
            self.clear()
            return
        if scope != self.scope:
            self.clear()
        ratio = view.get('boss_shield')
        if type(ratio) not in (int, float) or not 0 < ratio <= 1:
            if ratio == 0 or view.get('shield_active') is not True:
                self.clear()
                return
            ratio = None
        self.scope = scope
        self.bar.set_shield(ratio, active=True,
                            estimated=ratio is not None and view.get('shield_estimate') is True)
        self.expire.start(650)
