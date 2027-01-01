"""Shared round-action buttons for the capture center and the DPS window."""
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QWidget


class RoundChoiceControls(QWidget):
    def __init__(self, panel, parent=None, *, minimum_height=28):
        super().__init__(parent)
        self.panel = panel
        self.choice = None
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.auto_save = QPushButton('自动保存：开', self)
        self.auto_save.setAccessibleName('自动保存战斗记录')
        self.auto_save.setToolTip('关闭后仍会检测战斗结束，可手动保存或清除本场。')
        self.auto_save.setCheckable(True)
        self.auto_save.clicked.connect(lambda checked: panel.set_round_auto_save(checked, self.window()))
        self.save = QPushButton('保存本场', self)
        self.save.setToolTip('保存已结束的本场战斗，不需要保持在队伍或副本内')
        self.discard = QPushButton('清除本场', self)
        self.discard.setProperty('variant','danger')
        self.discard.setToolTip('放弃本场；不删除历史战斗或诊断日志')
        self.save.clicked.connect(lambda: panel.choose_round('save', self.choice, self.window()))
        self.discard.clicked.connect(lambda: panel.choose_round('discard', self.choice, self.window()))
        for button in (self.auto_save, self.save, self.discard):
            button.setMinimumHeight(minimum_height)
            row.addWidget(button)
        row.addStretch(1)

    def refresh(self, state):
        enabled = self.panel.controller.auto_save_rounds
        self.auto_save.setChecked(enabled)
        self.auto_save.setText('自动保存：开' if enabled else '自动保存：关')
        self.auto_save.setEnabled(not self.panel.archive_delete_busy and state.get('state') != 'stopping')
        self.choice = state.get('round_choice')
        ready = ((state.get('state') in ('preparing', 'recording') or state.get('round_choice_offline') is True)
                 and state.get('state') not in ('stopping','worker_lost','cleanup_unverified')
                 and isinstance(self.choice, dict) and not state.get('deferred_round_saving')
                 and not self.panel.archive_delete_busy and not self.panel.round_command_pending(state))
        self.save.setEnabled(ready)
        self.discard.setEnabled(ready)
