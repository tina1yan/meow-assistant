"""Read-only capture-status panel. Never auto-starts or retries process access."""
from pathlib import Path
import json
from PySide6.QtCore import QTimer,Qt
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QTableWidgetItem,QHeaderView,QAbstractItemView,QComboBox
from yylogs.ui_theme import DataTable
from yylogs.live import ACCOUNT,ENTITY,presentation_report
from yylogs.health_import import POINTER,load_health_import
from yylogs.health_views import HealthRecordView

def text(value,kind=None):
 widget=QLabel(value);widget.setTextFormat(Qt.PlainText);widget.setWordWrap(True)
 if kind:widget.setProperty('kind',kind)
 return widget

class LivePage(QWidget):
 def __init__(self,workspace,on_member):
  super().__init__();self.workspace=Path(workspace) if workspace else None;self.on_member=on_member;self.report=None;self.signature=None;self.health_signature=None;self.setMinimumHeight(460)
  box=QVBoxLayout(self);box.setContentsMargins(0,18,0,12);box.setSpacing(14);box.addWidget(text('战斗采集记录','heading'))
  self.mode=QComboBox();self.mode.setAccessibleName('选择实时采集状态或已导入的本场血量记录');self.mode.addItem('实时采集状态','live')
  if self.workspace and (self.workspace/POINTER).exists():self.mode.addItem('已导入 · 本场 Boss 血量记录（10月25日）','health')
  box.addWidget(self.mode)
  self.state_label=text('未开始采集','heading');box.addWidget(self.state_label);self.reason=text('采集尚未接通；此页只读取本地采集状态，不会自动连接游戏。','muted');box.addWidget(self.reason)
  self.summary=text('等待开怪 → 记录中 → 独立击杀确认 → 保存。脱锁、脱战、离场、超时均不算击杀。','small');box.addWidget(self.summary)
  self.stats=text('已保存样本：—    开怪边界：—    击杀确认：—','muted');box.addWidget(self.stats)
  self.health_view=HealthRecordView();self.health_view.hide();box.addWidget(self.health_view)
  self.table=DataTable(0,3);self.table.setHorizontalHeaderLabels(['角色 / 来源实体','累计伤害','技能明细']);self.table.align_columns(numbers=(1,));self.table.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch);self.table.horizontalHeader().setSectionResizeMode(1,QHeaderView.ResizeToContents);self.table.horizontalHeader().setSectionResizeMode(2,QHeaderView.ResizeToContents);self.table.setEditTriggers(QAbstractItemView.NoEditTriggers);self.table.setSelectionBehavior(QAbstractItemView.SelectRows);self.table.cellClicked.connect(self.open_member);self.table.activated.connect(lambda index:self.open_member(index.row(),0));box.addWidget(self.table,1)
  self.skill_note=text('此页实时技能采集尚未接通。已核对的战后技能快照请在“总览”查看；不能将战后快照冒充全程实时记录。','muted');box.addWidget(self.skill_note)
  row=QHBoxLayout();row.addStretch();self.refresh=QPushButton('刷新采集状态');self.refresh.setToolTip('只读本地状态文件，不打开游戏进程、不重试访问');self.refresh.clicked.connect(self.poll);row.addWidget(self.refresh);box.addLayout(row)
  box.addWidget(text('仅账号 0356083817 / PVE SID 24、25；展示本地记录，不连接游戏、不提权、不修改游戏。','small'))
  self.mode.currentIndexChanged.connect(self.change_mode)
  if self.mode.count()>1:self.mode.setCurrentIndex(1)
  self.timer=QTimer(self);self.timer.setInterval(1000);self.timer.timeout.connect(self.poll);self.timer.start();self.poll()
 def change_mode(self):
  self.signature=None;self.health_signature=None;self.report=None;self.table.setRowCount(0);self.state_label.setText('未开始采集');self.reason.setText('此页只读本地状态，不连接游戏。');self.poll()
 def show_imported(self):
  index=self.mode.findData('health')
  if index>=0:self.mode.setCurrentIndex(index);self.poll()
 def poll_health(self):
  try:
   pointer_path=self.workspace/POINTER
   pointer=json.loads(pointer_path.read_text(encoding='utf-8-sig'))
   manifest_path=(self.workspace/pointer['manifest']).resolve()
   if not manifest_path.is_relative_to((self.workspace/'logs_research/yylogs_imported').resolve()):raise ValueError('import path outside import directory')
   paths=[pointer_path,manifest_path]+[manifest_path.parent/name for name in ('health_samples.jsonl','encounter_status.json','verification.json')]
   signature=tuple((str(p),p.stat().st_mtime_ns,p.stat().st_size) for p in paths)
   if signature==self.health_signature:return
   record=load_health_import(self.workspace);state=record['state']
   self.state_label.setText('本场血量记录已保存 · 不是完整伤害日志')
   self.reason.setText('实采数据已回放校验：满血 → 首次掉血 → 持续死亡状态。血量变化不冒充玩家伤害。')
   self.summary.setText('本场 Boss 血量观察窗口完整；技能伤害、Buff来源与rDPS未采集，副本通关未验证。')
   self.stats.setText(f"原始采样：{record['original_samples']} 帧    确认收尾：第 {state['samples']} 帧    来源：实采数据离线回放")
   self.health_view.set_record(record);self.health_signature=signature
   self.skill_note.setText('本场没有个人技能伤害事件，不显示伤害排行榜；不借用旧快照，不补造技能或rDPS。')
  except (OSError,ValueError,KeyError,TypeError) as error:
   self.reason.setText('实采数据已回放校验：满血 → 首次掉血 → 持续死亡状态。血量变化不冒充玩家伤害。')
   self.stats.setText('未加载；原始数据未改动。');self.skill_note.setText('无法读取的记录不显示旧伤害数据。')
 def poll(self):
  if not self.workspace:return
  health=self.mode.currentData()=='health';self.health_view.setVisible(health);self.table.setVisible(not health)
  if health:
   self.report=None;self.table.setRowCount(0);self.poll_health();return
  self.summary.setText('等待开怪 → 记录中 → 独立击杀确认 → 保存。脱战、离场、超时不算击杀。')
  self.skill_note.setText('实时技能采集尚未接通。旧战后技能快照请在总览查看，不冒充本场全程记录。')
  status=self.workspace/'logs_research/yylogs_live_0356083817/live_status.json';block=self.workspace/'logs_research/pve_live_paths_0356083817_20261024/probe_result.json'
  try:
   if not status.exists():
    if block.exists():
     raw=json.loads(block.read_text(encoding='utf-8-sig'));result=raw.get('game_probe') or raw
     if result.get('user_reported_account_id')!=ACCOUNT:raise ValueError('preflight account mismatch')
     if result.get('failed_operation')=='OpenProcess' and result.get('win32_error')==5:
      self.state_label.setText('采集受阻 · 尚未开始记录');self.reason.setText('最近一次只读预检：OpenProcess 拒绝访问（错误 5）。已停止，没有提权或自动重试。该次实时路径未接通，不能承诺开怪到击杀全程；已保存的战后技能快照与此状态独立。')
    return
   if status.stat().st_size>4*1024*1024:raise ValueError('status size limit')
   raw=status.read_bytes();signature=hash(raw)
   if signature==self.signature:return
   state=json.loads(raw.decode('utf-8'));report=presentation_report(state);names={'armed':'等待首笔 Boss 伤害或已验证的开战信号','recording':'正在记录','finished':'击杀记录已保存','interrupted':'记录已中断 · 不是完整击杀记录'}
   self.state_label.setText(names.get(state['state'],'状态未知'));self.reason.setText(str(state.get('reason','')));self.stats.setText(f"已保存样本：{state['samples']}    开怪边界：{'已观测' if state.get('start_observed') else '未验证'}    击杀确认：{'已验证' if state.get('kill_verified') else '未验证'}")
   self.report=report;members=report['members'] if report else [];self.table.setRowCount(len(members))
   for i,member in enumerate(members):
    item=QTableWidgetItem(member['name']);item.setData(Qt.UserRole,member['id']);item.setToolTip(member['id']);self.table.setItem(i,0,item);damage=QTableWidgetItem(f"{member['damage']:,.1f}");damage.setTextAlignment(Qt.AlignRight|Qt.AlignVCenter);self.table.setItem(i,1,damage);detail=report['skill_details'].get(member['id'],{});self.table.setItem(i,2,QTableWidgetItem('点击查看 Skill ID' if detail.get('status')=='verified' else '未采集，不补算'))
   self.signature=signature
  except (OSError,ValueError,KeyError,TypeError) as error:
   self.state_label.setText('状态文件未通过读取校验');self.reason.setText(str(error));self.report=None;self.table.setRowCount(0)
 def open_member(self,row,column):
  if self.report and self.table.item(row,0):self.on_member(self.table.item(row,0).data(Qt.UserRole),self.report)
