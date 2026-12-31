"""One local data session at a time. Folder ingestion is independent of overlays."""
from pathlib import Path
from time import monotonic,time
from concurrent.futures import ThreadPoolExecutor
from PySide6.QtCore import Qt,QTimer,Signal,QFileSystemWatcher,QUrl,QSignalBlocker
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QPushButton,QComboBox,QSlider,QHBoxLayout,QWidget,QVBoxLayout,QMessageBox,QSizePolicy)
from yylogs.studio_shell import label,row,link
from yylogs.ui_theme import Surface,section_rule
from yylogs.inbox import Inbox,settings
from yylogs.replay import Replay,clock,meter
from yylogs.data import Repository
from yylogs.tracking_profile import PANELS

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
        self.toggle=QPushButton('连接 YYLOGS')
        self.toggle.setObjectName('studioPrimary');self.toggle.setMinimumSize(112,38)
        self.toggle.clicked.connect(self.toggle_combat)
        for b in (self.manage,self.import_btn,self.toggle):h.addWidget(b)
        self.status_label=label('正在读取本机战报…','caption',True)
        self.box.addWidget(self.status_label)
        self.channels=QWidget()
        panel=QHBoxLayout(self.channels);panel.setContentsMargins(0,2,0,1);panel.setSpacing(10)
        self.lights=[]
        for title in ('战斗统计','队员 Buff','妙算转镜'):
            field=label(title+'   ·   等待','small')
            field.setAlignment(Qt.AlignCenter)
            field.setMinimumHeight(33)
            panel.addWidget(field,1)
            self.lights.append(field)
        self.box.addWidget(self.channels)
        self.show_channels(None)
        self.box.addWidget(section_rule())
        h=row(self.box,8)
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
        self.box.addWidget(self.seek_box)
        self.seek_box.hide();self.stopper.hide()
        self.box.addWidget(section_rule())
        h=row(self.box,6)
        self.receive=label('','small',True)
        h.addWidget(self.receive,1)
        h.addWidget(link('打开收件夹',self.open_folder))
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
        QTimer.singleShot(240,self,self.scan)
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
        self.status_label.setText((self._live_text or '等待 YYLOGS 输出  ·  如提示未适配，请点右上角「检查更新」') if self.read_enabled else '已暂停连接  ·  可以查看以前的战报')
        self.show_channels(None)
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
            field.setStyleSheet('border-radius:8px; padding:3px 6px;'+('background:rgba(23,168,137,30);color:#198C74;' if ok else 'background:rgba(142,144,167,22);'))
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
        self.monitor.stop()
        self.timer.stop();self.probe.stop();self.scan_timer.stop()
        self.pool.shutdown(wait=True,cancel_futures=True)
