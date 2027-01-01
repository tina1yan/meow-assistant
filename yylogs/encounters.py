"""Ephemeral per-dungeon visibility presets. Base layout preferences remain independent."""
from pathlib import Path
import json
from PySide6.QtCore import Qt,QSignalBlocker
from PySide6.QtWidgets import QWidget,QVBoxLayout,QComboBox,QGridLayout,QPushButton,QCheckBox,QInputDialog
from yylogs.runtime_paths import default_workspace
from yylogs.studio_shell import card,row,link,label,Switch
from yylogs.studio_model import NAMES,VISIBLE
from yylogs.manual_recording import atomic_json
from yylogs.ui_theme import section_rule

def profile_path():return default_workspace()/'encounters.json'
def profiles():
    try:
        value=json.loads(profile_path().read_text('utf8'))
        if type(value)!=dict or type(value.get('sets'))!=dict:raise ValueError()
        value['sets']={name:spec for name,spec in value['sets'].items() if isinstance(name,str) and
            isinstance(spec,dict) and set(spec)==set(NAMES) and all(type(v)==bool for v in spec.values())}
        return value
    except (OSError,TypeError,ValueError):return {'sets':{}}

def current_set(w):
    m=w.meow
    return {key:(m.wanted.get(VISIBLE[key],False) if key in VISIBLE else m.value(key,True)) for key in NAMES}

def start_profile(w,name=None):
    choices=profiles()
    if not name:return ''
    spec=choices['sets'].get(name)
    if not spec:return ''
    m=w.meow
    m._session_values=spec.copy()
    m.update_feed()
    return name

def stop_profile(w):
    if hasattr(w.meow,'_session_values'):
        del w.meow._session_values
        w.meow.update_feed()

class ProfileEditor(QWidget):
    def __init__(self,w):
        super().__init__();self.w=w
        base=QVBoxLayout(self);base.setContentsMargins(0,0,0,0)
        panel,box=card(gap=16,pad=20);base.addWidget(panel)
        h=row(box);h.addWidget(label('按副本切换浮窗','headline'));h.addStretch()
        self.encounter=QComboBox();self.encounter.setMinimumWidth(240)
        h.addWidget(self.encounter)
        h.addWidget(link('新建方案',self.new))
        self.encounter.currentIndexChanged.connect(self.load)
        box.addWidget(label('YYLOGS 实战和战报回放按匹配的副本名称套用浮窗开关，结束后恢复日常布局。位置、比例和 Buff 清单保持不变。','caption',True))
        box.addWidget(section_rule())
        grid=QGridLayout();grid.setHorizontalSpacing(14);grid.setVerticalSpacing(12)
        self.checks={}
        for i,(key,title) in enumerate(NAMES.items()):
            bar=Switch(w,title);self.checks[key]=bar;bar.toggled.connect(self.changed)
            grid.addWidget(label(title,'value'),i//2,3*(i%2));grid.addWidget(bar,i//2,3*(i%2)+1)
        grid.setColumnStretch(0,1);grid.setColumnStretch(2,1);grid.setColumnStretch(3,1)
        box.addLayout(grid)
        h=row(box)
        self.note=label('','small',True);h.addWidget(self.note,1)
        h.addWidget(link('从日常布局复制',self.copy_preset))
        self.delete=link('移除方案',self.remove);h.addWidget(self.delete)
        self.save=QPushButton('保存方案');self.save.setObjectName('studioPrimary')
        self.save.clicked.connect(self.commit);h.addWidget(self.save)
        self.dirty=False
    def activate(self,select=''):
        if self.dirty and not select:return
        d=profiles()
        cur=select or self.encounter.currentText()
        opts={r.get('encounter_label','') for r in self.w.reports}|set(d['sets'])
        if not opts or opts=={''}:opts.add('多人妙算-10人 · 妙算')
        if select:opts.add(select)
        with QSignalBlocker(self.encounter):
            self.encounter.clear();self.encounter.addItems(sorted(n for n in opts if n))
            self.encounter.setCurrentIndex(max(0,self.encounter.findText(cur)))
        self.load()
    def changed(self):
        self.note.setText('有更改尚未保存');self.dirty=True
    def fill(self,values):
        for k,bar in self.checks.items():
            with QSignalBlocker(bar):bar.setChecked(values[k])
    def load(self):
        spec=profiles()['sets'].get(self.encounter.currentText())
        self.fill(spec or current_set(self.w))
        self.note.setText('已保存' if spec else '尚未建方案，当前沿用日常布局')
        self.delete.setEnabled(bool(spec));self.dirty=False
    def copy_preset(self):
        self.fill(current_set(self.w));self.changed()
    def new(self):
        text,ok=QInputDialog.getText(self,'新建方案','输入副本名或用途')
        if ok and text.strip():self.activate(text.strip()[:50])
    def commit(self):
        d=profiles();k=self.encounter.currentText()
        if not k:return
        d['sets'][k]={k:bar.isChecked() for k,bar in self.checks.items()}
        atomic_json(profile_path(),d);self.dirty=False;self.activate(k)
        self.note.setText('已保存，下次进入战斗或开始回放时生效')
    def remove(self):
        key=self.encounter.currentText()
        d=profiles();d['sets'].pop(key,None)
        atomic_json(profile_path(),d);self.dirty=False;self.activate()
