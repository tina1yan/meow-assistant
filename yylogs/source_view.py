"""Import local records and configure per-encounter layouts."""
import json, time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from PySide6.QtCore import Qt, QTimer, QSignalBlocker
from PySide6.QtWidgets import QWidget, QVBoxLayout, QPushButton, QFileDialog, QMessageBox
from yylogs.studio_shell import label, row, link, card, Segment, Switch
from yylogs.ui_shell import scroll_page
from yylogs.ui_theme import section_rule
from yylogs.runtime_paths import default_workspace
from yylogs.inbox import settings, set_folder
from yylogs.move_in import transfer

def press(text,fn,primary=False):
    b=QPushButton(text);b.setCursor(Qt.PointingHandCursor)
    if primary:b.setObjectName('studioPrimary')
    b.setMinimumHeight(34);b.clicked.connect(fn)
    return b
def read_obj(path):
    try:
        data=json.loads(path.read_text('utf-8-sig'))
        return data if isinstance(data,dict) else {}
    except (OSError,ValueError):return {}
class SourcePage(QWidget):
    def __init__(self,w):
        super().__init__()
        self.w=w;self.c=w.recording_controls;self.job=None;self.pool=None
        root=QVBoxLayout(self);root.setSpacing(10);root.setContentsMargins(0,0,0,0)
        top=row(root)
        self.tabs=Segment(['战报与榜单','副本方案'])
        top.addWidget(self.tabs);top.addStretch()
        top.addWidget(link('返回战斗助手   ›',lambda:w.navigate('capture')))
        self.feedback=label('','small',True)
        self.pages=[];self.bodies=[]
        for i in range(2):
            scroll,body=scroll_page();root.addWidget(scroll,1);self.bodies.append(body);self.pages.append(scroll)
        self.tabs.changed.connect(self.switch)
        self.local_page();self.profile_page()
        root.addWidget(self.feedback)
        self.worker_timer=QTimer(self,interval=120);self.worker_timer.timeout.connect(self.finish_migration)
        self.switch(0)
    def local_page(self):
        body=self.bodies[0]
        pane,box=card(pad=20,gap=12);body.addWidget(pane)
        h=row(box);h.addWidget(label('本机战报','headline'));h.addStretch()
        h.addWidget(link('打开采集目录',lambda:self.w.yylogs_updates.open_folder()))
        h.addWidget(press('导入战报',lambda:self.w.import_damage(),True))
        box.addWidget(label('实战数据由喵喵本机的 YYLOGS 组件写入采集目录，战报保存后自动刷新。收件夹用于手动导入。','caption',True))
        box.addWidget(section_rule())
        h=row(box);h.addWidget(label('自动收取新文件','headline'));h.addStretch()
        self.watcher=Switch(self.w,'自动收取新文件');self.watcher.toggled.connect(self.flip)
        h.addWidget(self.watcher)
        box.addWidget(label('仅检查收件夹顶层。战报包和榜单在校验、去重后写入本机资料库，源文件原样保留。','caption',True))
        self.path=label('','value',True);self.path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        box.addWidget(self.path)
        h=row(box,8)
        h.addWidget(press('打开收件夹',self.c.open_folder))
        h.addWidget(press('选择文件夹',self.pick_folder))
        h.addWidget(link('恢复默认',lambda:self.choose(self.w.repo.workspace/'收件夹')))
        h.addStretch()
        h.addWidget(press('立即检查',lambda:self.c.scan(True),True))
        box.addWidget(section_rule())
        box.addWidget(label('收件夹与 YYLOGS 独立工作。榜单支持快照 JSON 和「竞速榜单」导出的 CSV 模板。','small',True))
        pane,box=card(pad=20,gap=12);body.addWidget(pane)
        h=row(box);h.addWidget(label('已有记录','headline'));h.addStretch()
        self.migrated=label('','caption');h.addWidget(self.migrated)
        self.counts=label('','value',True);box.addWidget(self.counts)
        box.addWidget(label('选择含 logs_research 的旧数据目录，或直接扫描本机原有记录。只复制新的战报和缺少的设置，跳过已有记录和账号信息。浮窗偏好在重启后生效。','caption',True))
        h=row(box,8);self.read_old=press('扫描本机历史',lambda:self.migrate(None))
        self.choose_old=press('选旧数据目录',self.find_old)
        for btn in (self.read_old,self.choose_old):h.addWidget(btn)
        h.addStretch();h.addWidget(link('查看战斗记录  ›',lambda:self.w.navigate('records')))
        body.addStretch()
    def profile_page(self):
        from yylogs.encounters import ProfileEditor
        self.profiles=ProfileEditor(self.w);self.bodies[1].addWidget(self.profiles);self.bodies[1].addStretch()
    def switch(self,index):
        self.tabs.setIndex(index)
        for i,p in enumerate(self.pages):p.setVisible(i==index)
        if index==1:self.profiles.activate()
    def activate(self):
        path,enabled=settings(self.w.repo.workspace)
        with QSignalBlocker(self.watcher):self.watcher.setChecked(enabled)
        self.path.setText(str(path))
        if not self.job:self.feedback.setText(self.c.receive.text())
        self.refresh_counts();self.switch(self.tabs.index())
    def refresh_counts(self):
        from yylogs.rank_store import boards
        pages=boards()
        a,b=(sum(len(i['rows']) for i in pages if i['kind']==k) for k in ('ranks','dps'))
        self.counts.setText(f'{len(self.w.reports)} 场战报     /     {a} 条竞速成绩     /     {b} 条跨队秒伤')
        last=read_obj(default_workspace()/'migration.json')
        self.migrated.setText('上次导入  '+time.strftime('%Y-%m-%d  %H:%M',time.localtime(last['at'])) if last.get('at') else '')
    def choose(self,path):
        try:
            set_folder(self.w.repo.workspace,path,self.watcher.isChecked())
            self.c.configure_watch()
        except (OSError,ValueError) as e:QMessageBox.warning(self,'文件夹不可用',str(e))
        self.activate()
    def flip(self):self.choose(settings(self.w.repo.workspace)[0])
    def pick_folder(self):
        folder=QFileDialog.getExistingDirectory(self,'选择收件夹',self.path.text())
        if folder:self.choose(folder)
    def find_old(self):
        folder=QFileDialog.getExistingDirectory(self,'选择原有战报目录')
        if folder:self.migrate(Path(folder))
    def migrate(self,root):
        if self.c.controller.busy or self.c.loading or self.c.checking:
            self.feedback.setText('请等当前读取结束，再开始导入。');return
        if self.job:return
        self.c.scan_timer.stop()
        self.feedback.setText('正在校验历史战报…')
        self.w.migration_busy=True
        for btn in (self.read_old,self.choose_old):btn.setEnabled(False)
        if self.pool is None:self.pool=ThreadPoolExecutor(1,thread_name_prefix='Meow-import')
        self.job=self.pool.submit(transfer,root,None,root is None)
        self.worker_timer.start()
    def finish_migration(self):
        if not self.job or not self.job.done():return
        job=self.job;self.job=None;self.worker_timer.stop()
        self.w.migration_busy=False
        for btn in (self.read_old,self.choose_old):btn.setEnabled(True)
        try:
            result=job.result()
            self.w.reload();self.refresh_counts()
            self.feedback.setText(f"新增 {result['copied']} 场，跳过已有 {result['existed']} 场，未通过校验 {result['failed']} 项。源文件未修改。")
        except Exception as e:self.feedback.setText('导入未完成  ·  '+str(e)[:90])
        self.c.scan_later()
    def shutdown(self):
        if self.pool:self.pool.shutdown(wait=True,cancel_futures=True)
