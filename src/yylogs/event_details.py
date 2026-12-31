"""Unreconciled event amounts must remain separate from settled damage and healing."""
from math import fsum
from collections import defaultdict
import csv
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog,QVBoxLayout,QTableWidgetItem,QAbstractItemView,QHeaderView,QFileDialog,QPushButton,QMessageBox
from yylogs.ui_theme import DataTable
from yylogs.studio_shell import label,row
from yylogs.damage_kinds import event_kind
from yylogs.damage_effects import damage_label,display_identity

def event_lines(report,member_id,metric):
    snapshot=report.get('buff_timeline',{}).get('packet_snapshot',{})
    entries=defaultdict(list)
    for r in snapshot.get('hits',()):
        if r.get('source')!=member_id:continue
        cp=r.get('calcpoint')
        if event_kind({'calcpoint_id':cp})[0]!=metric:continue
        entries[(r.get('skill'),cp)].append(r['amount'])
    buckets={}
    for (skill,cp),amounts in entries.items():
        detail=damage_label(skill,cp)
        key,name=display_identity({'skill_id':skill,'calcpoint_id':cp,'skill_name':detail.get('name')})
        bucket=buckets.setdefault(key,[name or (f'技能 {skill}' if skill else '名称待确认'),set(),[]])
        if type(skill)==int:bucket[1].add(skill)
        bucket[2].extend(amounts)
    rows=[]
    for name,ids,amounts in buckets.values():
        total=fsum(amounts)
        if total>0:rows.append((name,' / '.join(map(str,sorted(ids))) or '—',total,len(amounts),max(amounts)))
    return sorted(rows,key=lambda r:-r[2])

class EventDialog(QDialog):
    """Do not put raw event values in the verified report, rankings or DPS calculation."""
    def __init__(self,report,who,metric,lines,parent):
        super().__init__(parent)
        self.event_only=True
        self.rows=lines
        self.metric='治疗' if metric=='healing' else '伤害'
        self.total=who[metric]
        self.raw=fsum(r[2] for r in lines)
        self.setWindowTitle(who['name']+' · '+self.metric+'事件明细')
        self.resize(min(930,self.screen().availableGeometry().width()),min(575,self.screen().availableGeometry().height()))
        box=QVBoxLayout(self);box.setContentsMargins(24,20,24,18);box.setSpacing(12)
        h=row(box);h.addWidget(label(who['name']+'  ·  '+self.metric+'事件','headline'));h.addStretch()
        btn=QPushButton('导出事件汇总');btn.clicked.connect(self.export);h.addWidget(btn)
        box.addWidget(label(f'战报总{self.metric}  {self.total:,.1f}      事件合计  {self.raw:,.1f}      差额  {self.raw-self.total:+,.1f}','value',True))
        note=('原始治疗事件无法区分有效治疗与过量治疗。' if metric=='healing' else '逐次伤害事件合计与结算不符，差异原因尚未确认。')
        box.addWidget(label(note+'下表只显示事件记录，比例以事件合计为分母。战报总量、DPS 和排名保持原值。','caption',True))
        self.table=t=DataTable(len(lines),6)
        t.setAccessibleName(self.metric+'未核对事件统计')
        t.setHorizontalHeaderLabels(['技能或效果','原始编号','事件量','事件占比','次数','单次最高'])
        t.setEditTriggers(QAbstractItemView.NoEditTriggers);t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.verticalHeader().setDefaultSectionSize(35)
        h=t.horizontalHeader()
        h.setSectionResizeMode(0,QHeaderView.Stretch)
        h.setSectionResizeMode(1,QHeaderView.Interactive)
        t.setColumnWidth(1,154)
        for k in (2,3,4,5):h.setSectionResizeMode(k,QHeaderView.ResizeToContents)
        for i,(name,ids,amount,n,mx) in enumerate(lines):
            for j,val in enumerate([name,ids,f'{amount:,.1f}',f'{amount/self.raw:.2%}',str(n),f'{mx:,.1f}']):
                item=QTableWidgetItem(val);item.setToolTip(val)
                item.setTextAlignment((Qt.AlignLeft if j<2 else Qt.AlignRight)|Qt.AlignVCenter)
                t.setItem(i,j,item)
        box.addWidget(t,1)
        if not lines:box.addWidget(label('这份战报只保存了总量，没有可归因的技能事件。','caption'))
        btn.setEnabled(bool(lines))
        close=QPushButton('关闭');close.clicked.connect(self.accept);box.addWidget(close,0,Qt.AlignRight)
    def export(self):
        path,_=QFileDialog.getSaveFileName(self,'导出事件明细',self.metric+'事件汇总.csv','CSV 文件 (*.csv)')
        if not path:return
        try:
            with open(path,'w',encoding='utf-8-sig',newline='') as f:
                writer=csv.writer(f)
                writer.writerow(['技能','编号',self.metric+'事件量','次数','单次最高','口径'])
                for name,ids,v,n,mx in self.rows:
                    if name.lstrip().startswith(('=','+','-','@')):name="'"+name
                    writer.writerow([name,ids,v,n,mx,'未经结算核对的事件量'])
        except OSError as e:QMessageBox.warning(self,'导出失败',str(e))

def needs_event_view(report,person,metric):
    key='skill_details' if metric=='damage' else 'healing_skill_details'
    return bool(person.get(metric) and report.get('buff_timeline',{}).get('packet_snapshot')
        and not report.get(key,{}).get(person['id'],{}).get('rows'))
