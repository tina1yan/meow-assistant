"""One local data session at a time. Folder ingestion is independent of overlays."""
from pathlib import Path
from time import monotonic,time
from concurrent.futures import ThreadPoolExecutor
from PySide6.QtCore import Qt,QTimer,Signal,QFileSystemWatcher,QUrl,QSignalBlocker
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QPushButton,QComboBox,QSlider,QHBoxLayout,QWidget,QVBoxLayout,QMessageBox,QSizePolicy,QFrame,QLabel)
from yylogs.studio_shell import label,row,link
from yylogs.ui_theme import Surface
from yylogs.inbox import Inbox,settings
from yylogs.replay import Replay,clock,meter
from yylogs.data import Repository
from yylogs.tracking_profile import PANELS
from yylogs import zhanjian_backend as zj_backend
from yylogs.release_ui import _compat_issue

class LocalSession:
    folder=None
    status={'state':'idle'}
    busy=False
    projecting=False
    finalized=True
    launch_pending=False
    round_action_running=False
    def poll(self):return self.status

class RecordingControls(Surface):
    state_changed=Signal(object)
    show_floating=Signal()
    show_buff_monitor=Signal()
    show_own_buff=Signal()
    adjust_own_buff=Signal()
    show_boss_debuff=Signal()
    show_boss_resource=Signal()
    choose_monitor_buffs=Signal()
    def __init__(self,workspace,parent=None,controller=None,*,backend='packet',game_folder_button=None):
        super().__init__(parent,padding=22,spacing=12)
        self.w=parent
        self.workspace=Path(workspace)
        self.controller=controller or LocalSession()
        self.backend=backend
        self.capture_state=self.controller.status
        self.round_choices=None
        self.timer=QTimer(self)
        self.timer.timeout.connect(self.update_frame)
        self.pool=ThreadPoolExecutor(max_workers=2,thread_name_prefix='Meow-local')
        self.loading=None;self.checking=None
        self.inbox=Inbox(self.workspace)
        self.replay=None
        self.combat=None;self.live_link=()
        self.reader=None;self.read_job=None;self.read_enabled=True
        self._generation=0;self._live_text='';self._last_report=None
        self.monitor=QTimer(self,interval=800)
        self.monitor.timeout.connect(self.poll_combat)
        self.paused=False;self.t=0;self.base=0.
        self._rid=None;self._busy=False
        self._closing=False
        self.watching=QFileSystemWatcher(self)
        self.watching.directoryChanged.connect(lambda *_:self.scan_later())
        self.scan_timer=QTimer(self,singleShot=True)
        self.scan_timer.timeout.connect(self.scan)
        self.probe=QTimer(self,interval=80)
        self.probe.timeout.connect(self.completed)
        self.mode=QComboBox();self.mode.addItem('战报','pve')
        self.float_button=QPushButton();self.float_button.setCheckable(True)
        self.floating_opacity=QSlider(Qt.Horizontal);self.floating_opacity.setRange(30,100)
        h=row(self.box,8)
        self.title=label('YYLOGS 实时数据','headline')
        h.addWidget(self.title);h.addStretch()
        self.manage=link('数据来源  ›',lambda:self.w.navigate('archive'))
        self.import_btn=QPushButton('导入战报')
        self.import_btn.clicked.connect(lambda:self.w.import_damage())
        self.capture_button=QPushButton('开始采集')
        self.capture_button.setObjectName('studioPrimary');self.capture_button.setMinimumSize(112,38)
        self.capture_button.setToolTip('由喵喵管理本机 YYLOGS，写入喵喵采集目录。启动采集时可能需要管理员授权。')
        self.capture_button.clicked.connect(self.toggle_capture_backend)
        self.toggle=QPushButton('连接 YYLOGS')
        self.toggle.setMinimumSize(112,38)
        self.toggle.clicked.connect(self.toggle_combat)
        for b in (self.manage,self.import_btn,self.capture_button,self.toggle):h.addWidget(b)
        self.status_label=label('正在读取本机战报…','caption',True)
        self.box.addWidget(self.status_label)
        self.capture_note=label('','caption',True)
        self.capture_note.hide()
        self.box.addWidget(self.capture_note)
        self._backend_pending_until=0.0
        self._backend_action=None
        self.backend_timer=QTimer(self,interval=700)
        self.backend_timer.timeout.connect(self.refresh_capture_backend)
        self.alert_card=QFrame();self.alert_card.setObjectName('mechanicAlert')
        alert_box=QVBoxLayout(self.alert_card);alert_box.setContentsMargins(20,16,20,16);alert_box.setSpacing(4)
        alert_box.addWidget(label('机制提醒','caption'))
        self.alert_label=QLabel('机制待命');self.alert_label.setObjectName('mechanicAlertText')
        self.alert_label.setWordWrap(True);self.alert_label.setTextFormat(Qt.PlainText)
        self.alert_label.setMinimumHeight(64)
        alert_box.addWidget(self.alert_label)
        self.box.addWidget(self.alert_card)
        metrics=QHBoxLayout();metrics.setSpacing(10)
        self.metric_values={}
        for key,title in (('duration','本场用时'),('team_dps','全队 DPS'),('team_damage','总伤害')):
            card=QFrame();card.setObjectName('combatMetric')
            card_box=QVBoxLayout(card);card_box.setContentsMargins(16,12,16,12);card_box.setSpacing(2)
            card_box.addWidget(label(title,'caption'))
            value=QLabel('—');value.setObjectName('combatMetricValue');value.setTextFormat(Qt.PlainText)
            card_box.addWidget(value);self.metric_values[key]=value
            metrics.addWidget(card,1)
        self.box.addLayout(metrics)
        self.channels=QWidget()
        panel=QHBoxLayout(self.channels);panel.setContentsMargins(0,2,0,1);panel.setSpacing(10)
        self.lights=[]
        for title in ('战斗统计','队员 Buff','妙算转镜'):
            field=label(title+'   ·   等待','small')
            field.setAlignment(Qt.AlignCenter)
            field.setMinimumHeight(42)
            panel.addWidget(field,1)
            self.lights.append(field)
        self.box.addWidget(self.channels)
        self.show_channels(None)
        secondary=QFrame();secondary.setObjectName('secondaryTools')
        secondary_box=QVBoxLayout(secondary);secondary_box.setContentsMargins(14,12,14,12);secondary_box.setSpacing(8)
        h=QHBoxLayout();h.setSpacing(8)
        h.addWidget(label('浮窗回放','value'))
        self.records=QComboBox()
        self.records.setMinimumWidth(170)
        self.records.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.records.setMinimumContentsLength(12)
        h.addWidget(self.records,1)
        self.speed=QComboBox()
        for v in (0.5,1,2,4,8,16):self.speed.addItem(f'{v}×',v)
        self.speed.setCurrentIndex(1);self.speed.setAccessibleName('回放速度')
        h.addWidget(self.speed)
        self.play=QPushButton('开始回放')
        self.play.clicked.connect(self.toggle_replay)
        h.addWidget(self.play)
        self.stopper=QPushButton('结束')
        self.stopper.clicked.connect(self.stop_session)
        h.addWidget(self.stopper)
        secondary_box.addLayout(h)
        self.seek_box=QWidget()
        seek=QHBoxLayout(self.seek_box);seek.setContentsMargins(0,0,0,0)
        self.track=QSlider(Qt.Horizontal)
        self.track.setAccessibleName('回放进度')
        self.track.setObjectName('studioSlider')
        self.track.valueChanged.connect(self.seek)
        self.times=label('00:00  /  00:00','small')
        self.marks=QComboBox();self.marks.setMaximumWidth(208)
        self.marks.activated.connect(self.jump)
        for obj in (self.track,self.times,self.marks):seek.addWidget(obj)
        secondary_box.addWidget(self.seek_box)
        self.seek_box.hide();self.stopper.hide()
        h=QHBoxLayout();h.setSpacing(6)
        self.receive=label('','small',True)
        h.addWidget(self.receive,1)
        h.addWidget(link('打开收件夹',self.open_folder))
        secondary_box.addLayout(h)
        self.box.addWidget(secondary)
        self.watch_config=None
        self.rescan=False
        self.reset()
        self.update_inbox()

    def finish_setup(self,w):
        self.update_records()
        self.update_inbox()
        self.configure_watch()
        if w.remember_overlays:
            from yylogs.combat_source import Publisher
            self.reader=Publisher(self.workspace)
            self.read_enabled=True
            self.reset()
            if self.read_enabled:
                self.monitor.start()
                QTimer.singleShot(130,self,self.poll_combat)
            self.refresh_capture_backend()
            self.backend_timer.start()
        QTimer.singleShot(240,self,self.scan)
    def _backend_status(self):
        st=zj_backend.read_status()
        return st if isinstance(st,dict) else {'alive':False}
    def _show_backend(self,text,tip,enabled,note):
        self.capture_button.setText(text)
        self.capture_button.setToolTip(tip)
        self.capture_button.setEnabled(enabled)
        self.capture_note.setText(note)
        self.capture_note.setVisible(bool(note))
    def refresh_capture_backend(self):
        try:
            st=self._backend_status()
            host_alive=bool(st.get('alive'))
            status=st.get('status') if isinstance(st.get('status'),dict) else {}
            state=st.get('state') or status.get('state') or 'idle'
            ext=zj_backend.external_capture(st.get('pid'))
            last_error=str(st.get('lastError') or '').strip() if host_alive else ''
            pending=time()<self._backend_pending_until and self._backend_action
            self.session_in_progress=bool(ext or pending or (host_alive and state in ('recording','preparing','stopping')))
            failure=str(status.get('error') or '') if state=='failed' else ''
            self.last_compatibility_issue=_compat_issue(failure) or _compat_issue(last_error)
            if self.last_compatibility_issue and not self.session_in_progress:
                if monotonic()-getattr(self,'last_live_at',0.0)<4.0 and self.read_enabled and not self.replay:
                    self._show_backend('开始采集','已收到本机 YYLOGS 输出。',False,'已收到实时数据，无需重复启动采集。')
                else:
                    self._show_backend('开始采集','在右上角检查 YYLOGS 更新后可重试。',True,
                        '上次采集 · '+self.last_compatibility_issue+' 未适配。可点右上角「检查更新」查看 YYLOGS 版本。')
                return
            if pending and self._backend_action=='start':
                if last_error or ext or state in ('preparing','recording','stopping'):
                    self._backend_pending_until=0.0;self._backend_action=None;pending=None
                else:
                    self._show_backend('等待管理员授权…','正在启动 YYLOGS 抓包后台，请在弹出的管理员授权窗口点「是」。',False,
                                       '正在启动采集后台，若弹出管理员授权请点「是」；取消授权不会开始采集。')
                    return
            elif pending and self._backend_action=='stop':
                if not host_alive or state in ('saved','failed','idle','cleanup_unverified','worker_lost'):
                    self._backend_pending_until=0.0;self._backend_action=None;pending=None
                else:
                    self._show_backend('停止中…','正在保存并清理采集进程，请稍候。',False,'正在停止并保存采集…')
                    return
            if ext:
                self._show_backend('YYLOGS 窗口采集中','当前由 YYLOGS 界面采集。可先在 YYLOGS 里停止并退出，再回来用喵喵的「开始采集」。',False,
                                   '当前由 YYLOGS 界面采集战斗；停止并退出 YYLOGS 后，可由喵喵独立启动采集后台。')
            elif not host_alive:
                self._show_backend('开始采集','启动喵喵内置入口，由 YYLOGS 采集组件提供数据（需要管理员授权）。',True,
                                   '采集后台未启动 · 点「开始采集」启动（需要管理员授权）')
            elif state=='preparing':
                self._show_backend('停止并保存','点击后停止抓包并保存本次采集。',True,'采集后台启动中…请稍候，就绪前先不要开打。')
            elif state=='recording':
                waiting=bool(status.get('waiting_for_battle') or status.get('encounter_phase')=='packet_ready')
                self._show_backend('停止并保存','点击后停止抓包并保存本次采集。',True,
                                   '采集后台已就绪 · 等待开战' if waiting else '采集后台正在采集战斗数据')
            elif state=='stopping':
                self._show_backend('停止中…','正在保存并清理采集进程，请稍候。',False,'正在停止并保存采集…')
            elif state in ('cleanup_unverified','worker_lost'):
                self._show_backend('采集未清理',last_error or '采集进程未完成清理，请查看 YYLOGS 采集诊断后重试。',False,
                                   '采集未完成清理：'+(last_error or '请查看 YYLOGS 采集诊断后重试'))
            elif state=='failed':
                self._show_backend('开始采集',last_error or '上次采集失败，可重试。',True,
                                   '上次采集失败：'+(last_error or str(status.get('error') or '未知原因')))
            elif state=='saved':
                self._show_backend('开始采集','再次启动 YYLOGS 抓包后台（需要管理员授权）。',True,'采集后台已就绪 · 上一场已停止并保存')
            else:
                self._show_backend('开始采集','启动 YYLOGS 抓包后台（需要管理员授权）。',True,'采集后台已启动 · 等待开始采集')
            if host_alive and last_error and not pending and state not in ('preparing','recording','stopping'):
                self._show_backend('开始采集',last_error,True,'采集启动失败：'+last_error[:160])
        except Exception as exc:
            self._show_backend('开始采集','采集后台不可用：'+str(exc)[:140],True,'采集后台不可用：'+str(exc)[:140])
    def toggle_capture_backend(self):
        try:
            st=self._backend_status()
            status=st.get('status') if isinstance(st.get('status'),dict) else {}
            state=st.get('state') or status.get('state') or 'idle'
            if zj_backend.external_capture(st.get('pid')):
                self.capture_note.setText('当前由 YYLOGS 界面采集；请先在 YYLOGS 里停止采集并退出 YYLOGS。')
                self.capture_note.show()
                return
            if st.get('alive') and state in ('preparing','recording'):
                self._backend_action='stop';self._backend_pending_until=time()+8.0
                zj_backend.send('stop')
            elif state=='stopping':
                return
            else:
                self._backend_action='start';self._backend_pending_until=time()+45.0
                zj_backend.send('start')
            self.refresh_capture_backend()
        except Exception as exc:
            self._backend_pending_until=0.0;self._backend_action=None
            self.capture_note.setText('无法启动采集后台：'+str(exc)[:160])
            self.capture_note.show()
            self.refresh_capture_backend()
    def bind_floating(self,win):
        win.external_input_recovery=True;win.passthrough.setEnabled(True)
        self.floating_opacity.setValue(win.opacity_slider.value())
        self.floating_opacity.valueChanged.connect(win.set_opacity)
        win.opacity_changed.connect(self.floating_opacity.setValue)
    def update_records(self):
        current=self.records.currentData()
        with QSignalBlocker(self.records):
            self.records.clear()
            from yylogs.app import local_record_datetime
            for r in sorted(self.w.reports,key=lambda it:it.get('timestamp',''),reverse=True):
                if not r['id'].startswith('battle_'):continue
                try:when=local_record_datetime(r.get('timestamp')).strftime('%m-%d  %H:%M')
                except (AttributeError,TypeError,ValueError):when=''
                name=r.get('display_name') if r.get('display_name_is_custom') else r.get('encounter_label')
                self.records.addItem(f"{when}    {name or '记录'}    ·    {clock(r.get('duration') or 0)}",r['id'])
            if self.records.count():self.records.setCurrentIndex(max(0,self.records.findData(current)))
            self.records.setPlaceholderText('导入一场完整战报即可回放')
        if not self.controller.busy and not self.loading:self.reset()

    def reset(self):
        self.seek_box.hide();self.stopper.hide()
        self.toggle.setEnabled(True)
        self.title.setText('YYLOGS 实时数据')
        self.channels.show()
        self.play.setText('开始回放')
        self.play.setEnabled(bool(self.records.count()))
        self.records.setEnabled(True);self.speed.setEnabled(bool(self.records.count()))
        self.toggle.setText('暂停连接' if self.read_enabled else '连接 YYLOGS')
        self.toggle.setToolTip('打开喵喵自动连接 YYLOGS 的本地输出。暂停仅对本次运行生效，不会操作 YYLOGS 和游戏。')
        self.status_label.setText((self._live_text or '等待 YYLOGS 输出  ·  还没有实时数据') if self.read_enabled else '已暂停连接  ·  可以查看以前的战报')
        self.show_channels(None)
        self.show_alert('')
        self.show_metrics(None)
    def show_alert(self,message):
        live=bool(message)
        self.alert_label.setText(message or '机制待命')
        self.alert_card.setProperty('alertLive', live)
        style=self.alert_card.style();style.unpolish(self.alert_card);style.polish(self.alert_card)
    def show_metrics(self,board):
        board=board or {}
        duration=board.get('duration')
        self.metric_values['duration'].setText(clock(duration) if isinstance(duration,(int,float)) else '—')
        for key in ('team_dps','team_damage'):
            value=board.get(key)
            self.metric_values[key].setText(f'{value:,.0f}' if isinstance(value,(int,float)) else '—')
    def show_channels(self,frame):
        if frame and frame.active:
            labels=[('战斗统计',str(len(frame.board.get('members',[])))+' 人' if frame.board.get('members') else '等待计数',bool(frame.board.get('members'))),
                ('队员 Buff',frame.buff_status,frame.buff_ok),
                ('妙算转镜',frame.mirror_status if frame.boss=='妙算' else '非妙算',frame.mirror_ok)]
        else:
            labels=[(k,'等待' if self.read_enabled else '已暂停',False) for k in ('战斗统计','队员 Buff','妙算转镜')]
        for field,(title,sub,ok) in zip(self.lights,labels):
            content=('●  ' if ok else '○  ')+title+'   '+sub
            if field.text()==content:continue
            field.setText(content)
            palette=getattr(self.w,'p',{}) or {}
            if ok:
                field.setStyleSheet(f"border-radius:12px; padding:8px 10px; background:{palette.get('good_bg','#e4f6ef')}; color:{palette.get('jade', palette.get('good','#2c8a70'))};")
            else:
                field.setStyleSheet(f"border-radius:12px; padding:8px 10px; background:{palette.get('raised','#f4e8db')}; color:{palette.get('muted','#6b4656')};")
    def toggle_combat(self):
        if self.replay:self.stop_session();return
        if self.loading or self._closing:return
        self.last_live_at=0.0
        self.read_enabled=not self.read_enabled
        self._generation+=1
        self._live_text=''
        if self.read_enabled:
            self.reset();self.monitor.start(500);self.poll_combat()
        else:
            self.monitor.stop()
            if self.combat:self.end_combat()
            else:self.reset()
    def poll_combat(self):
        if self._closing or not self.reader or not self.read_enabled:return
        if self.loading or self.replay or getattr(self.w,'migration_busy',False) or getattr(self.w,'_startup_worker',None):
            self.monitor.setInterval(600);return
        if self.read_job:
            if not self.read_job.done():return
            job,self.read_job=self.read_job,None
            try:
                packet=job.result()
                if packet.changed:self.w.reload()
                if self._read_generation==self._generation and monotonic()-self._read_started<1.8:
                    self.show_combat(packet)
                    if not packet.active:
                        self.monitor.setInterval(270 if packet.connected else 860)
                        return
            except Exception as exc:
                import logging,traceback
                where=traceback.extract_tb(exc.__traceback__)[-1]
                logging.warning('本地 YYLOGS 连接 %s %s@%d',type(exc).__name__,Path(where.filename).name,where.lineno)
                self.end_combat()
                self._live_text='YYLOGS 输出暂不可用，正在重试'
                self.status_label.setText(self._live_text);self.monitor.setInterval(1200)
                return
        if self._closing:return
        from copy import deepcopy
        hub=self.w.meow.tracking
        self._read_generation=self._generation
        self._read_started=monotonic()
        self.read_job=self.pool.submit(self.reader.poll,deepcopy(hub.profile),tuple(hub.enabled()),
            mechanics=self.w.meow.value('calls',True))
        self.monitor.setInterval(max(50,min(185,self.w.meow._interval)) if self.combat else 65)
    def show_combat(self,frame):
        # Only log channel transitions. Never record player names, IDs or paths.
        report=(frame.connected,frame.active,len(frame.board.get('members',())),frame.buff_ok,frame.mirror_ok)
        if self._last_report!=report:
            import logging
            logging.getLogger('meow.connection').setLevel(logging.INFO)
            logging.getLogger('meow.connection').info('YYLOGS 连接=%d 战斗=%d 人数=%d Buff=%d 镜位=%d',*report)
            self._last_report=report
        self.last_live_at=monotonic() if frame.connected else 0.0
        self._live_text=frame.text
        if not frame.active:
            if self.combat:self.end_combat()
            self.title.setText('YYLOGS 已连接' if frame.connected else 'YYLOGS 实时数据')
            self.status_label.setText(frame.text)
            self.show_channels(None);return
        m=self.w.meow
        if not self.combat or self.combat.key!=frame.key:
            from yylogs.encounters import start_profile,stop_profile
            if self.combat:stop_profile(self.w)
            self.combat=frame;self.live_link=frame.link
            start_profile(self.w,frame.label or frame.boss)
            self.play.setEnabled(False);self.records.setEnabled(False);self.speed.setEnabled(False)
            self.transition(True,frame.text,'YYLOGS')
            m.sync_windows()
        self.combat=frame;self.live_link=frame.link
        self.title.setText(frame.boss or 'YYLOGS 实时数据')
        self.status_label.setText(frame.text)
        self.capture_state['message']=frame.text
        self.show_channels(frame)
        hint=''
        lead,death,cast,predict=m._filters
        if cast:hint=frame.notes[0] if frame.notes and frame.notes[0] else frame.cue
        if not hint and predict and 0<frame.deadline<=lead and frame.boss=='妙算':
            from math import ceil
            hint=f'预计算珠  {ceil(frame.deadline)} 秒  ·  被点离群'
        if death and len(frame.notes)>1 and frame.notes[1]:hint=('   '.join((hint,frame.notes[1]))).strip()
        self.present(frame.board,frame.board,frame.groups,hint)
    def end_combat(self):
        if self.combat:
            from yylogs.encounters import stop_profile
            self.combat=None;self.live_link=()
            self.present(meter([],None,'','等待 YYLOGS'),{'boss_shield':None},{},'')
            stop_profile(self.w)
            self.transition(False)
        self.reset()
    def refresh(self):
        self.update_records()
        self.scan_later()
        self.poll_combat()
    def transition(self,active,message='',short=''):
        c=self.controller
        c.busy=c.projecting=active
        c.finalized=not active
        c.status={'state':'recording' if active else 'idle','message':message or '未读取','short':short}
        self.capture_state=c.status
        self.state_changed.emit(c.status)
        self.w.capture_floating.subtitle_label.setText('· '+(short or '团队排行'))
        self.w.capture_floating.refresh()
    def configure_watch(self):
        path,auto=settings(self.workspace)
        self.scan_timer.stop();self.rescan=False
        if self.watching.directories():self.watching.removePaths(self.watching.directories())
        if auto and path.is_dir():self.watching.addPath(str(path))
        self.watch_config=(path,auto)
        self.update_inbox()
        if auto:self.scan_later()
    def update_inbox(self,text=None):
        path,auto=settings(self.workspace)
        message=text or ('自动收取已开启  ·  等待新战报和榜单文件' if auto else '自动收取已关闭  ·  可手动导入')
        self.receive.setToolTip(str(path));self.receive.setText(message)
        page=getattr(self.w,'aux_pages',{}).get('archive')
        if page:page.feedback.setText(message)
    def open_folder(self):
        path=settings(self.workspace)[0]
        if path.is_dir():QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        else:self.update_inbox('目录不可用，请在「数据来源」重新选择')
    def scan_later(self):
        if self._closing:return
        if self.checking:self.rescan=True
        elif settings(self.workspace)[1]:self.scan_timer.start(650)
    def scan(self,manual=False):
        if self._closing:return
        if self.checking:
            self.rescan=True
            return
        if getattr(self.w,'_startup_worker',None) is not None:
            self.scan_later();return
        if getattr(self.w,'migration_busy',False):
            self.scan_later();return
        self.scan_timer.stop();self.rescan=False
        self.checking=self.pool.submit(self.inbox.scan,bool(manual))
        self.manual_check=manual;self.probe.start()
    def completed(self):
        if self.checking and self.checking.done():
            job=self.checking;self.checking=None
            try:
                result=job.result()
                ids=result.get('ids') or []
                if ids and not self._closing:
                    self.w.reload()
                if result.get('ranks') or ids:
                    page=self.w.aux_pages.get('ranking')
                    if page and self.w.active_section=='ranking':page.activate()
                if self.manual_check or ids or result.get('ranks') or result.get('errors'):
                    tip=f"已处理 {len(ids)} 份战报 · {result.get('ranks',0)} 条榜单成绩"
                    if result.get('errors'):tip+=f" · 跳过 {result['errors']} 份，{result.get('last_error','')}"
                    if not ids and not result.get('ranks') and not result.get('errors'):tip='收件夹中没有新记录'
                    self.update_inbox(tip)
                if result.get('hold') or self.rescan:self.scan_later()
                elif settings(self.workspace)[1] and not self.scan_timer.isActive():self.scan_timer.start(30000)
            except Exception as exc:
                self.update_inbox('收件夹未就绪 · '+str(exc)[:90])
                if settings(self.workspace)[1]:self.scan_timer.start(30000)
        if self.loading and self.loading.done():
            job=self.loading;self.loading=None
            if not self._closing:
                try:self.start_replay(job.result())
                except Exception as ex:
                    import logging
                    logging.exception('replay')
                    self.stop_session()
                    self.status_label.setText('无法回放 · '+str(ex)[:120])
        if not self.checking and not self.loading:self.probe.stop()
    def toggle_replay(self):
        if self.replay:
            self.paused=not self.paused
            self.base=monotonic()
            self.play.setText('继续' if self.paused else '暂停')
            if self.t>=self.replay.length and not self.paused:self.t=0
            self.tick()
            return
        rid=self.records.currentData()
        if not rid or self.loading or self.controller.busy:return
        self._rid=rid
        self.toggle.setEnabled(False);self.play.setEnabled(False);self.records.setEnabled(False)
        self.status_label.setText('正在整理当前战报的事件时间轴…')
        self.loading=self.pool.submit(lambda:Replay(Repository(self.workspace).load_record_detail(rid)))
        self.probe.start()
    def start_replay(self,replay):
        self._generation+=1
        self.channels.hide()
        self.replay=replay
        self.marks.clear();self.marks.addItem('跳到机制或倒地…',None)
        for t,text in replay.markers:self.marks.addItem(clock(t)+'  '+text[:24],t)
        self.marks.setEnabled(bool(replay.markers))
        self.stopper.hide();self.seek_box.show()
        self.title.setText('战报回放')
        self.status_label.setText('用战报中的事件预览浮窗。中途伤害按已记录事件累计，结束时显示结算总量。')
        self.play.setEnabled(True);self.play.setText('暂停')
        self.toggle.setEnabled(True);self.toggle.setText('结束回放')
        self.t=0.;self.base=monotonic();self.paused=False
        with QSignalBlocker(self.track):
            self.track.setRange(0,round(replay.length*10))
            self.track.setValue(0)
        from yylogs.encounters import start_profile
        active=start_profile(self.w,replay.encounter)
        if active:self.status_label.setText('已套用副本方案  ·  '+active+'。结束回放后恢复日常布局。')
        self.transition(True,'本地战报回放','回放中')
        self.timer.start(max(60,self.w.meow._interval));self.tick()
    def jump(self,index):
        v=self.marks.itemData(index)
        if v is not None:
            self.track.setValue(int(v*10)+1)
            self.marks.setCurrentIndex(0)
    def seek(self,value):
        if not self.replay:return
        self.t=value/10 if value<self.track.maximum() else self.replay.length
        self.base=monotonic()
        self.tick()
    def update_frame(self):
        try:self.tick()
        except Exception as error:
            import logging
            import traceback
            trace=traceback.extract_tb(error.__traceback__)
            line=trace[-1]
            logging.error('显示已暂停 %s %s@%d',type(error).__name__,Path(line.filename).name,line.lineno)
            self.timer.stop()
            self.status_label.setText('显示遇到错误，已暂停刷新。请结束本次读取并重新打开。')
            self.play.setEnabled(False)
            self.w.meow.display('')
            self.w.meow.set_lens(False)
            for widget in (*self.w.buff_monitors.values(),self.w.boss_resource,self.w.capture_floating):
                if widget:widget.hide()

    def tick(self):
        if self.replay:
            now=monotonic()
            if not self.paused and not self.track.isSliderDown():
                self.t=min(self.replay.length,self.t+(now-self.base)*self.speed.currentData())
            self.base=now
            if self.t>=self.replay.length:self.paused=True;self.play.setText('重新播放')
            self.times.setText(clock(self.t)+'  /  '+clock(self.replay.length))
            with QSignalBlocker(self.track):self.track.setValue(round(self.t*10))
            projection=self.replay.current(self.t,self.w.meow.tracking.profile,self.w.meow._filters)
            self.present(*projection)
    def present(self,board,resources,groups,hint):
        w=self.w
        w.meow.send_lens(hint)
        if w.capture_floating.isVisible():w.capture_floating.update_meter(board)
        if w.boss_resource and w.boss_resource.isVisible():w.boss_resource.update_value(resources)
        allowed=w.meow.tracking.enabled()
        for k,window in w.buff_monitors.items():
            if window.isVisible():window.present(groups.get(k,[]) if k in allowed else [])
        message=hint if w.meow.value('calls',True) and (self.replay or self.combat or w.meow.value('cast',True)) else ''
        if message and self.replay:message='回放  ·  '+message
        self.show_alert(message)
        self.show_metrics(board)
        w.meow.display(message)
    def stop_session(self):
        if self.combat:self.toggle_combat();return
        self._generation+=1
        self.timer.stop()
        self.replay=None
        self.present(meter([],None,'','等待 YYLOGS 或战报回放'),{}, {},'')
        from yylogs.encounters import stop_profile
        stop_profile(self.w)
        self.transition(False)
        self.reset()
    def ready_to_close(self):
        return not getattr(self.w,'migration_busy',False) and not any(f and not f.done() for f in (self.loading,self.checking))
    def shutdown(self):
        self._closing=True
        self.backend_timer.stop()
        try:zj_backend.quit_if_running()
        except Exception:pass
        self.monitor.stop()
        self.timer.stop();self.probe.stop();self.scan_timer.stop()
        self.pool.shutdown(wait=True,cancel_futures=True)
