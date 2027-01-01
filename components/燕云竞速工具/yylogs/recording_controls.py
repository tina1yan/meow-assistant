"""Simple explicit capture switch; neither import nor construction attaches."""
from pathlib import Path
from time import monotonic
from PySide6.QtCore import QSignalBlocker,QTimer,Signal,QUrl,Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout,QLabel,QPushButton,QComboBox,QSpinBox,QSlider,QMessageBox
from yylogs.manual_recording import ManualRecordingController,read_json
from yylogs.capture_status_text import capture_status_text,failure_reason,packet_failure_reason
from yylogs.icons import decorate
from yylogs.overlay_resize import MAX_SCALE, MIN_SCALE
from yylogs.ui_theme import Surface,capture_tone,section_rule,set_visual_property

MESSAGES={"idle":"未采集 · Hook 未启动","preparing":"准备中 · 等待身份、场景和 Hook 就绪确认，请先不要开打","recording":"正在采集 · 已收到 Hook 就绪确认，可以自行测试","stopping":"停止中 · 正在保存并卸载 Hook，请勿关闭或重复启动","saved":"已保存 · Hook 已卸载，进程会话已分离","failed":"采集未成功 · 未自动重试","cleanup_unverified":"清理未核验 · 禁止再次采集，请查看会话诊断","worker_lost":"采集进程异常退出 · 清理未核验，禁止再次采集"}

class RecordingControls(Surface):
    state_changed=Signal(object)
    open_capture=Signal(object)
    show_floating=Signal()
    show_buff_monitor=Signal()
    show_own_buff=Signal()
    adjust_own_buff=Signal()
    show_boss_debuff=Signal()
    show_boss_resource=Signal()
    choose_monitor_buffs=Signal()
    def __init__(self,workspace,parent=None,controller=None,*,backend='hook',game_folder_button=None):
        super().__init__(parent,padding=14,spacing=8)
        if backend=='packet':
            from yylogs.packet_recording import PacketRecordingController
            self.controller=controller or PacketRecordingController(workspace)
        elif backend=='hook':self.controller=controller or ManualRecordingController(workspace)
        else:raise ValueError('Unknown capture backend')
        self.backend=backend
        if controller is None:
            try:self.controller.recover_completed_session()
            except (OSError,ValueError,KeyError,TypeError):pass  # Keep unknown sessions locked.
        self.last_state=None;self.open_after_save=False;self.archive_delete_busy=False
        self.round_command=None
        self.round_choices=None
        self.capture_state=None
        box=self.box
        self.status_label=QLabel();self.status_label.setWordWrap(True);self.status_label.setTextFormat(Qt.PlainText)
        self.status_label.setProperty("kind","status");box.addWidget(self.status_label)
        row=QHBoxLayout();row.setSpacing(8)
        self.mode=QComboBox();self.mode.addItem("副本 PVE","pve");self.mode.addItem("木桩训练","training");self.mode.setAccessibleName("采集场景，木桩需本人确认所在位置");row.addWidget(self.mode)
        row.addStretch()
        self.toggle=QPushButton("开始采集");self.toggle.setObjectName("softPrimary");self.toggle.setMinimumHeight(32);self.toggle.setAccessibleName("手动开始或停止采集");self.toggle.clicked.connect(self.on_toggle);row.addWidget(self.toggle)
        self.view=decorate(QPushButton("查看本次记录"),"file-check-2");self.view.setEnabled(False);self.view.clicked.connect(self.open_current);row.addWidget(self.view)
        self.folder_button=decorate(QPushButton(),"folder-open",icon_only=True,label="打开会话目录")
        self.folder_button.setFixedSize(32,32)
        self.folder_button.setEnabled(False);self.folder_button.clicked.connect(self.open_folder);row.addWidget(self.folder_button)
        box.addLayout(row)
        floating_heading=QHBoxLayout()
        floating_heading.setSpacing(8)
        floating_title=QLabel('悬浮窗');floating_title.setProperty("kind","heading")
        floating_heading.addWidget(floating_title,1)
        if backend=='packet':
            self.choose_buffs_button=decorate(QPushButton('自选 Buff'),'list-checks')
            self.choose_buffs_button.setToolTip('设置 Buff 监控列表；鼠标穿透时也可以在这里修改')
            self.choose_buffs_button.clicked.connect(self.choose_monitor_buffs.emit)
            floating_heading.addWidget(self.choose_buffs_button)
            self.boss_debuff_button=decorate(QPushButton('显示 Boss Debuff'),'circle-dot')
            self.boss_debuff_button.setCheckable(True)
            self.boss_debuff_button.setProperty("overlayToggle", True)
            self.boss_debuff_button.setToolTip('单独悬浮显示当前 Boss 的 Debuff；首次默认显示在血条下方，可拖动、拖四角缩放、双击角落恢复默认，无 Debuff 时自动隐藏')
            self.boss_debuff_button.clicked.connect(self.show_boss_debuff.emit)
            floating_heading.addWidget(self.boss_debuff_button)
            self.own_buff_button=decorate(QPushButton('显示自身 Buff'),'circle-dot')
            self.own_buff_button.setCheckable(True)
            self.own_buff_button.setProperty("overlayToggle", True)
            self.own_buff_button.setToolTip('单独悬浮显示本人 Buff；无 Buff 时自动隐藏，点“调整布局”可摆放位置和大小')
            self.own_buff_button.clicked.connect(self.show_own_buff.emit)
            floating_heading.addWidget(self.own_buff_button)
            self.adjust_own_buff_button=decorate(QPushButton('调整布局'),'square')
            self.adjust_own_buff_button.setToolTip('临时显示自身 Buff 与 Boss Debuff 悬浮窗的边框和四角手柄：按住拖动移动、拖四角缩放、双击角落恢复默认；改完自动隐藏')
            self.adjust_own_buff_button.clicked.connect(self.adjust_own_buff.emit)
            floating_heading.addWidget(self.adjust_own_buff_button)
            self.buff_monitor_button=self.own_buff_button
            self.boss_resource_button=decorate(QPushButton('显示血量窗'),'chart-no-axes-combined')
            self.boss_resource_button.setCheckable(True)
            self.boss_resource_button.setProperty("overlayToggle", True)
            self.boss_resource_button.setToolTip('单独悬浮显示当前 Boss 的血量与真气；可拖动、拖四角调整大小、双击角落恢复默认；开关此窗不影响采集或队员 DPS 悬浮窗')
            self.boss_resource_button.clicked.connect(self.show_boss_resource.emit)
            floating_heading.addWidget(self.boss_resource_button)
        self.float_button=decorate(QPushButton("显示悬浮控件"),"panel-top")
        self.float_button.setCheckable(True)
        self.float_button.setProperty("overlayToggle", True)
        self.float_button.setToolTip("在桌面左上角显示独立采集状态与开关；不会控制或覆盖独占全屏游戏");self.float_button.clicked.connect(self.show_floating.emit)
        floating_heading.addWidget(self.float_button);box.addWidget(section_rule());box.addLayout(floating_heading)
        floating_row=QHBoxLayout()
        scale_label=QLabel('悬浮窗等比缩放')
        floating_row.addWidget(scale_label)
        self.floating_scale=QSlider(Qt.Horizontal)
        self.floating_scale.setRange(MIN_SCALE,MAX_SCALE);self.floating_scale.setValue(100)
        self.floating_scale.setSingleStep(1);self.floating_scale.setPageStep(10)
        self.floating_scale.setAccessibleName('悬浮窗等比缩放')
        self.floating_scale.setToolTip('拖动时实时显示两窗在该比例下的标准尺寸，松手保存；右下角可单独调整')
        scale_label.setBuddy(self.floating_scale)
        self.floating_scale_value=QLabel('100%');self.floating_scale_value.setAlignment(Qt.AlignRight|Qt.AlignVCenter)
        self.floating_scale_value.setMinimumWidth(self.fontMetrics().horizontalAdvance('130%')+2)
        floating_row.addWidget(self.floating_scale,1);floating_row.addWidget(self.floating_scale_value)
        self.passthrough_button=QPushButton('鼠标穿透：关闭')
        self.passthrough_button.setCheckable(True)
        self.passthrough_button.setProperty('overlayToggle', True)
        self.passthrough_button.setAccessibleName('悬浮窗鼠标穿透开关')
        self.passthrough_button.setToolTip('开启后鼠标操作会穿过悬浮窗；可在这里或按 Alt+F8 关闭')
        self.passthrough_button.setEnabled(False)
        floating_row.addWidget(self.passthrough_button)
        box.addLayout(floating_row)
        opacity_row=QHBoxLayout()
        opacity_label=QLabel('悬浮窗不透明度')
        self.floating_opacity=QSlider(Qt.Horizontal)
        self.floating_opacity.setRange(30,100);self.floating_opacity.setValue(100)
        self.floating_opacity.setAccessibleName('悬浮窗不透明度')
        opacity_label.setBuddy(self.floating_opacity)
        self.floating_opacity_value=QLabel('100%')
        self.floating_opacity_value.setMinimumWidth(self.fontMetrics().horizontalAdvance('100%')+2)
        self.floating_opacity_value.setAlignment(Qt.AlignRight|Qt.AlignVCenter)
        opacity_row.addWidget(opacity_label);opacity_row.addWidget(self.floating_opacity,1)
        opacity_row.addWidget(self.floating_opacity_value);box.addLayout(opacity_row)
        self.scope_label=QLabel("副本：本人及同场其他实体的伤害候选记录 + 自身 Buff + Boss Debuff/施加者。点击开始后先准备，等待开怪最多 2 分钟；战斗最多 10 分钟，观测 Boss 死亡或手动停止后保存并卸载。手动副本伤害取消条数和累计解码次数上限，原始数据持续写盘；仍保留等待/战斗时间、自身/Boss Buff、安全读取和身份校验预算，其他保护耗尽仍可能停止，不承诺无遗漏、不计算 RD。自动识别当前角色；按本机配置识别 256 条副本配置，不再绑定账号或 SID24/25。仍需同场唯一 Boss 和血量校验；自动死亡结束仅 SID25 已实测，其他副本请手动停止保存；多 Boss 尚未适配。木桩仍仅采自身 Buff。")
        self.scope_label.setWordWrap(True);self.scope_label.setProperty("kind","small");self.scope_summary=QLabel("不绑定账号 · 配置表副本识别。新副本需校验 Boss；未验证结束请手动保存，多 Boss 尚未适配。存在账号风险。")
        self.scope_label.setText(self.scope_label.text().replace("手动副本伤害取消条数和累计解码次数上限，原始数据持续写盘；仍保留等待/战斗时间、自身/Boss Buff、安全读取和身份校验预算，其他保护耗尽仍可能停止", "手动副本伤害/Buff事件持续写盘，不设累计事件条数；Boss血量/Debuff按轮限制读取，不沿用整场探针额度。仍保留2分钟等开怪、10分钟战斗、每轮读取/回调窗口/样本数和身份校验保护，异常仍可能停止"))
        self.scope_label.setText(self.scope_label.text().replace('其他副本请手动停止保存','其他副本可由有效最终结算触发自动保存，亦可手动保存'))
        self.scope_summary.setText('不绑定账号 · 配置表副本识别。有效最终结算可触发自动保存；未验证边界不冒充完整战斗，多 Boss 尚未适配。存在账号风险。')
        self.scope_summary.setWordWrap(True);self.scope_summary.setProperty("kind","small");self.scope_summary.hide()
        self.details_toggle=QPushButton("查看采集范围与限制");self.details_toggle.setCheckable(True);self.details_toggle.setMinimumHeight(40);self.details_toggle.toggled.connect(self.scope_label.setVisible);self.details_toggle.toggled.connect(lambda checked:self.details_toggle.setText("收起范围与限制" if checked else "查看采集范围与限制"));box.addWidget(self.details_toggle,0,Qt.AlignLeft);box.addWidget(self.scope_label);self.scope_label.hide()
        self.details_toggle.hide()
        self.toggle.setToolTip('开始采集')
        if backend=='packet':
            self.mode.removeItem(self.mode.findData('training'))
            self.scope_label.setText('Npcap 抓取协议数据；仅在手动开始后以管理员权限只读获取连接状态。不挂 Hook。关闭自动保存后，战斗结束可手动保存或清除。')
            if hasattr(self.controller, 'request_round_action'):
                from yylogs.round_choice_controls import RoundChoiceControls
                self.round_choices=RoundChoiceControls(self,self,minimum_height=32)
            if self.round_choices is not None or game_folder_button is not None:
                round_row=QHBoxLayout();round_row.setSpacing(8)
                if self.round_choices is not None:
                    round_row.addWidget(self.round_choices,1)
                else:
                    round_row.addStretch(1)
                if game_folder_button is not None:
                    round_row.addWidget(game_folder_button)
                box.insertLayout(box.indexOf(self.status_label)+2,round_row)
                previous=self.round_choices.discard if self.round_choices is not None else self.folder_button
                if game_folder_button is not None:
                    self.setTabOrder(previous,game_folder_button)
                    previous=game_folder_button
                self.setTabOrder(previous,self.choose_buffs_button)
            self.game_pid=QSpinBox();self.game_pid.setRange(0,2147483647);self.game_pid.setSpecialValueText('自动选择游戏');self.game_pid.setPrefix('PID ');self.game_pid.setAccessibleName('游戏进程 PID，零表示自动选择');self.game_pid.setToolTip('单开保持自动选择；多开时填写所选游戏 PID')
            row.insertWidget(1,self.game_pid)
            self.game_pid.valueChanged.connect(lambda value:setattr(self.controller,'game_pid',value))
            from yylogs.packet_dependencies import PacketDependencies
            self.dependencies=PacketDependencies(self)
            box.insertWidget(1,self.dependencies)
            self.dependencies.changed.connect(lambda status:self.refresh())
        self.timer=QTimer(self);self.timer.setInterval(1000);self.timer.timeout.connect(self.refresh);self.timer.start();self.refresh()
    def showEvent(self,event):
        super().showEvent(event)
        if hasattr(self,'timer'):
            self.timer.setInterval(200);self.refresh()
    def hideEvent(self,event):
        if hasattr(self,'timer'):self.timer.setInterval(1000)
        super().hideEvent(event)
    def bind_floating(self, window):
        window.external_input_recovery=True
        window.passthrough.setEnabled(True)
        def show_scale(value):
            self.floating_scale_value.setText(f'{value}%')
        slider = self.floating_scale
        preview = QTimer(slider, singleShot=True, interval=16, timerType=Qt.PreciseTimer)
        applied = None

        def sync_scale(value, _fixed=False):
            if not slider.isSliderDown():
                with QSignalBlocker(slider):
                    slider.setValue(value)
                show_scale(value)

        def preview_scale():
            nonlocal applied
            value = slider.sliderPosition()
            if value != applied:
                window.preview_fixed_scale(value)
                applied = value

        def queue_scale(value):
            show_scale(value)
            if not preview.isActive():
                preview.start()

        def begin_scale():
            nonlocal applied
            applied = None
            queue_scale(slider.sliderPosition())

        def finish_scale():
            preview.stop()
            preview_scale()
            window.commit_fixed_scale()

        def change_scale(value):
            if slider.isSliderDown():
                queue_scale(value)
            else:
                window.apply_fixed_scale(value)
        def sync_passthrough(enabled):
            self.passthrough_button.setChecked(enabled)
            self.passthrough_button.setText('鼠标穿透：开启' if enabled else '鼠标穿透：关闭')
        def sync_opacity(value):
            previous=self.floating_opacity.blockSignals(True)
            self.floating_opacity.setValue(value)
            self.floating_opacity.blockSignals(previous)
            self.floating_opacity_value.setText(f'{value}%')
        sync_scale(window.scale_percent)
        sync_passthrough(window.click_through)
        sync_opacity(window.opacity_slider.value())
        preview.timeout.connect(preview_scale)
        slider.sliderPressed.connect(begin_scale)
        slider.sliderReleased.connect(finish_scale)
        slider.valueChanged.connect(change_scale)
        window.scale_changed.connect(sync_scale)
        self.floating_opacity.valueChanged.connect(window.set_opacity)
        window.opacity_changed.connect(sync_opacity)
        self.passthrough_button.clicked.connect(window.set_click_through)
        window.click_through_changed.connect(sync_passthrough)
        self.passthrough_button.setEnabled(True)

    def on_toggle(self):
        if self.archive_delete_busy:
            return
        if self.controller.busy:
            self.controller.stop();self.refresh();return
        if self.backend=='packet' and not self.dependencies.refresh().ready:
            return
        try:self.controller.start(self.mode.currentData())
        except Exception as exc:
            reason=packet_failure_reason(exc) if self.backend=='packet' else failure_reason(exc)
            set_visual_property(self.status_label,'tone','danger')
            self.status_label.setText('采集失败：'+reason);self.status_label.setToolTip(reason if self.backend=='packet' else str(exc));return
        self.refresh()
    def set_round_auto_save(self, checked, parent):
        try:
            self.controller.set_round_auto_save(checked)
        except (OSError,ValueError) as exc:
            QMessageBox.warning(parent,'无法更改自动保存',str(exc))
        self.refresh()
    def round_command_pending(self, state):
        if self.round_command is None:return False
        folder,token,until = self.round_command
        if (self.controller.folder != folder or token in (state.get('round_choice_ack'),state.get('deferred_round_ack'))
                or monotonic() >= until):
            self.round_command = None
            return False
        return True
    def choose_round(self, action, choice, parent):
        if self.archive_delete_busy or not choice or self.round_command_pending(self.controller.poll()):
            return
        if action == 'discard' and QMessageBox.question(
                parent,'清除本场战斗？','本场不会进入战斗记录。已有战斗记录不受影响。',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Yes:
            return
        try:
            token=self.controller.request_round_action(choice,action)
            self.round_command=(self.controller.folder,token,monotonic()+20)
        except (OSError,ValueError) as exc:
            QMessageBox.warning(parent,'无法处理本场战斗',str(exc))
        self.refresh()
    def refresh(self):
        state=self.controller.poll();kind=state["state"]
        self.capture_state=state
        self.toggle.setText("停止并保存" if kind in ("preparing","recording") else "停止中…" if kind=="stopping" else "开始采集")
        self.toggle.setEnabled(not self.archive_delete_busy and kind not in ("stopping","cleanup_unverified","worker_lost")
                               and not (not self.controller.busy and state.get('deferred_round_saving')))
        self.mode.setEnabled(not self.controller.busy and kind not in ("cleanup_unverified","worker_lost"))
        if self.backend=='packet':self.game_pid.setEnabled(self.mode.isEnabled())
        if self.backend=='packet' and not self.controller.busy and not self.dependencies.current.ready:
            self.toggle.setEnabled(False)
        message=MESSAGES.get(kind,kind)
        if state.get('settlement_wait'):
            message='战斗观测已停止 · 正在收取结算并自动保存；未收到结算时最多等待90秒。无需手动打开详情，也可提前停止并保存。'
        phase=state.get("encounter_phase")
        if phase=="waiting_for_pull":message="采集就绪 · 等待 Boss 掉血开战，等待最多 2 分钟，不占战斗上限"
        if phase=="in_combat":message="战斗记录中 · 伤害 / 自身 Buff / Boss Debuff 同场采集，可手动停止并保存"
        if phase=="target_unavailable":message="Boss 实体已无法读取 · 尚未验证死亡。采集继续；有效副本最终结算可触发自动保存，也可手动停止。"
        if phase=="boss_death_observed":message="已观测 Boss 死亡 · 正在停止、保存并卸载 Hook"
        if state.get("own_entity_id"):
            message+=f"\n\u5f53\u524d\u89d2\u8272\u5b9e\u4f53\uff1a{state['own_entity_id']} \u00b7 \u526f\u672c SID\uff1a{state.get('dungeon_sid')}"
        if state.get("automatic_death_validated") is False and not state.get('settlement_wait') and kind=='recording':
            message+="\n本副本的 Boss 死亡自动判定尚未实测；仍可手动停止，或由已启用的最终结算通道触发自动保存。"
        if state.get("boundary_warning"):message+="\n目标观测中断："+str(state["boundary_warning"])
        if state.get("boundary_error"):message+="\n战斗边界中断："+str(state["boundary_error"])
        failure=state.get("boundary_preflight_failure")
        if isinstance(failure,dict) and failure:
            message+="\nBoss 预检："+str(failure.get("failed_operation") or failure.get("status"))
            if failure.get("read_calls_attempted") is not None:
                message+=f" · 本轮只读安全预算 {failure['read_calls_attempted']}/{failure.get('maximum_read_calls','?')} 次"
            if failure.get("requested_bytes") is not None:
                message+=f" · {failure['requested_bytes']}/{failure.get('maximum_read_bytes','?')} 字节"
            if failure.get("preflight_stage"):message+=" · 阶段："+str(failure["preflight_stage"])
            message+="\n此预算限制单轮 Boss 校验读取，不是伤害条数或整场采集进度；失败原因以预检诊断为准。"
            if failure.get("handle_closed") is True and state.get("hook_mounted") is False:
                message+="\nBoss 只读句柄已关闭；本次准备失败，未挂载 Hook。"

        damage_failure=state.get("damage_preflight_failure")
        if isinstance(damage_failure,dict) and damage_failure:
            message+="\n伤害预检："+str(damage_failure.get("failed_operation") or damage_failure.get("status"))
            if damage_failure.get("damage_preflight_method"):message+=" · 函数："+str(damage_failure["damage_preflight_method"])
            if damage_failure.get("damage_preflight_stage"):message+=" · 阶段："+str(damage_failure["damage_preflight_stage"])
            if damage_failure.get("handle_closed") is True and state.get("hook_mounted") is False:
                message+="\n伤害只读句柄已关闭；本次未挂载 Hook。"
        if state.get("error"):
            error=str(state["error"])
            if "bounded_buff_count" in error or "self_state_item_bound" in error:
                message+="\n\u81ea\u8eab Buff \u6570\u91cf\u8d85\u8fc7\u5b89\u5168\u4e0a\u9650\uff0c\u5df2\u505c\u6b62\uff1b\u4e0d\u622a\u65ad\u4e3a\u5b8c\u6574\u8bb0\u5f55\u3002"
            if "bounded_buff_map_limit" in error or "bounded_buff_dict_limit" in error or "self_state_node_bound" in error:
                message+="\n\u81ea\u8eab Buff \u8868\u5bb9\u91cf\u8d85\u51fa\u5f53\u524d\u6709\u754c\u8bfb\u53d6\u8303\u56f4\uff0c\u4e0d\u4f1a\u65e0\u9650\u6269\u5927\u626b\u63cf\u3002"
            if "buff_not_in_verified_pve" in error:message+="\n\u5f53\u524d\u573a\u666f\u672a\u901a\u8fc7 PVE \u914d\u7f6e\u6821\u9a8c\uff1b\u4e0d\u662f\u8d26\u53f7\u7ed1\u5b9a\u95ee\u9898\u3002"
            if "scene_boss_not_unique" in error:message+="\n\u9700\u8981\u540c\u573a\u552f\u4e00 Boss\uff1b\u591a Boss \u6216 Boss \u672a\u52a0\u8f7d\u65f6\u4e0d\u5f00\u59cb\u91c7\u96c6\u3002"
            message+="\n"+error
        if state.get("error") and "preflight_failed_no_attach:prototype_metadata_unmaterialized" in str(state["error"]):
            message+="\n预检所需函数的元数据尚未展开；本次未挂载 Hook，不会强制调用游戏函数。"
        try:channel_state=read_json(self.controller.folder/"channel_status.json") if self.controller.folder else None
        except (OSError,ValueError):channel_state={"read_error":True}
        if channel_state and channel_state.get("read_error"):
            message+="\n通道状态文件暂时无法核验，请查看会话诊断。"
        if channel_state and channel_state.get("display_channel_available") is False:
            message+="\n显示专用 Buff 通道未启用（函数元数据未展开）；只保留已校验通道，显示类 Buff 可能缺失。"
        try:settlement=read_json(self.controller.folder/'settlement_status.json') if self.controller.folder else None
        except (OSError,ValueError):settlement=None
        if settlement:
            if settlement.get('snapshots',0):
                message+=f"\n已读取 {settlement['snapshots']} 份结算快照（重复不累加）；保存后可确认同场合并。"
            elif settlement.get('enabled'):
                message+='\n结算入口已就绪，等待副本自动结算；人物详情自然刷新仅作补充。'
            elif settlement.get('reason') or settlement.get('error'):
                message+='\n结算入口未启用或已停止，结算伤害可能缺失：'+str(settlement.get('reason') or settlement.get('error'))
            elif kind=='saved':message+='\n未取得结算快照，本记录不含面板结算金额。'
        if channel_state and channel_state.get("damage_pending_methods"):
            try:damage_state=read_json(self.controller.folder/"damage_receiver_status.json") or {}
            except (OSError,ValueError):damage_state={}
            verified=damage_state.get("verified_methods",[])
            pending=[m for m in channel_state["damage_pending_methods"] if m not in verified]
            if pending:message+="\n伤害入口待游戏自然调用校验："+"、".join(pending)+"；未通过校验不接收该入口数据，不主动调用游戏函数。"
            elif verified:message+="\n伤害入口已通过自然调用校验："+"、".join(verified)+"；不代表完整伤害结算。"
        if state.get("timeline_error"):message+="\n时间轴生成失败："+str(state["timeline_error"])
        if kind=="saved" and state.get("combat_window_verified") is False and not state.get("partial_observation"):message+="\n未获得完整开战 / 结束边界；只保留原始诊断，不把采集用时当战斗用时。"
        if kind=="saved" and state.get("partial_observation"):message+="\n\u5df2\u4fdd\u5b58\u5f00\u6218\u540e\u7684\u89c2\u6d4b\u7247\u6bb5\uff1b\u672a\u9a8c\u8bc1 Boss \u6b7b\u4ea1\uff0c\u4e0d\u4ee3\u8868\u5b8c\u6574\u6218\u6597\u3002"
        if kind=="saved" and state.get("host_stop_reason")=="boss_death_observed":message+="\nBoss 死亡观测已触发自动停止；战斗区间以同场边界证据为准。"
        if kind=="saved" and state.get("host_stop_reason")=="settlement_final_observed":message+="\n已收到副本最终结算并自动保存；不等于独立验证 Boss 死亡或全队数据完整。"
        if kind=="saved" and state.get("host_stop_reason")=="safety_cap":message+="\n已达到 10 分钟安全上限；不代表战斗结束。"
        if kind=="saved" and str(state.get("host_stop_reason","")).startswith("ui_heartbeat_"):message+="\n界面心跳中断，采集已安全停止；本次不是完整战斗。"
        if kind=="saved" and state.get("joint_manual_capture"):
            count=(state.get("damage_channel") or {}).get("damage_candidates",0)
            message+=f"\n已保存 {count} 条原始伤害候选；CSV 在会话目录，不等于全队完整伤害认证。"
        damage_stop=(state.get("damage_channel") or {}).get("agent_stop") or {}
        if damage_stop.get("reason")=="record_budget":
            count=(state.get("damage_channel") or {}).get("damage_candidates",0)
            message+=f"\n伤害候选达到 {count} 条安全上限后停止；这些候选不完整，不能当作伤害统计。新版会让 Buff 观测继续，不再因此提前结束整场采集。"
        if kind=="saved" and state.get("host_stop_reason")=="wait_for_pull_timeout":message+="\n等待开怪已达 2 分钟，已停止；没有把等待时间计入战斗。"
        if kind=="saved" and state.get("host_stop_reason") in ("combat_safety_cap","joint_hard_safety_cap"):message+="\n已达到战斗 / 会话安全上限；不是击杀证明。"
        if state.get("damage_export_error"):message+="\n伤害 CSV 导出失败，原始记录仍保留："+str(state["damage_export_error"])
        if state.get("boss_debuff_observation_failed") or state.get("boss_debuff_gap_count") or state.get("boss_debuff_outside_capture_rows"):
            message+="\nBoss Debuff 存在读取缺口或边界外观测，不能视为完整覆盖。"
        if kind=="failed" and state.get("joint_manual_capture"):message+="\n联合采集已中断；保留原始数据，不自动重新挂载。"
        if state.get("worker_handoff_pending"):message+="\n正在核验实际工作进程，不以启动器退出判断采集失败。"
        if self.controller.folder:message+="\n会话："+self.controller.folder.name
        self.diagnostic_text=message
        status_text=capture_status_text(state)
        if self.round_choices is not None:
            self.round_choices.refresh(state)
        self.status_label.setToolTip('详细诊断：'+str(self.controller.folder) if self.controller.folder else '')
        self.status_label.setText(status_text)
        set_visual_property(self.status_label,'tone',capture_tone(state))
        self.toggle.setToolTip('停止并保存' if self.controller.busy else '开始采集')
        if self.backend=='packet' and not self.controller.busy and not self.dependencies.current.ready:
            self.toggle.setToolTip(self.dependencies.current.message+'；请安装后重新检测')
        self.folder_button.setEnabled(True)
        marker='packet_records.json' if self.backend=='packet' else 'self_buff_timeline.json'
        self.view.setEnabled(bool(self.controller.folder and (self.controller.folder/marker).is_file()) and (
            kind=="saved" or self.backend=='packet' and state.get('rounds_saved_verified') is True)
            and not (state.get('manual_round_selection') and not state.get('record_ids')))
        signature=(kind,state.get("encounter_phase"),bool(state.get("settlement_wait")),bool(state.get('auto_save_pending')),
                   state.get("host_stop_reason"),state.get("observation_window_available"),
                   state.get("partial_observation"),state.get("combat_window_verified"),
                   state.get("boundary_warning"),state.get("boundary_error"),state.get("error"),
                   state.get("cleanup_verified"),
                   state.get('message') if self.backend=='packet' else None,
                   state.get('detail') if self.backend=='packet' else None,
                   state.get('waiting_for_battle'),state.get('round_save_error'),
                   state.get('round_save_diagnostic'),
                   state.get('round_choice'),state.get('round_choice_notice'),
                   state.get('round_choice_offline'),state.get('deferred_round_notice'),
                   state.get('deferred_round_saving'),state.get('deferred_record_ids'),
                   tuple(state.get('record_ids') or ()) if self.backend=='packet' else None)
        if signature!=self.last_state:
            self.last_state=signature;self.state_changed.emit(state)
    def open_current(self):
        if self.controller.folder:self.open_capture.emit(self.controller.folder)
    def open_folder(self):
        # Session folders live under the user data root, never under the
        # installation directory. Fall back there before the first session.
        target=self.controller.folder
        if target is None:
            from yylogs.runtime_paths import user_workspace
            target=user_workspace()/"logs_research"/"manual_captures"
            target.mkdir(parents=True,exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))
