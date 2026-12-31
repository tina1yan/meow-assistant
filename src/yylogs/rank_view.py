"""Fastest-first results, selectable duration ranges and clearly scoped DPS."""
import csv, math
from statistics import median
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from PySide6.QtCore import Qt,QTimer,QSignalBlocker,QRectF
from PySide6.QtGui import QColor,QPainter
from PySide6.QtWidgets import (QWidget,QHBoxLayout,QVBoxLayout,QPushButton,QComboBox,QLineEdit,
    QTableWidgetItem,QHeaderView,QAbstractItemView,QAbstractButton,QFileDialog,QMessageBox,
    QSizePolicy,QCheckBox)
from yylogs.studio_shell import Segment,label,row,card,link
from yylogs.ui_theme import DataTable,section_rule
from yylogs.rank_store import import_board
from yylogs.rank_data import boards,stamp,stamp_ms,local_rows,group_bests,DUNGEONS,DAMAGE_MODES


class RangeButton(QAbstractButton):
    """Each row is a keyboard-accessible, non-overlapping duration filter."""
    def __init__(self,w):
        super().__init__()
        self.w=w
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(36)
        self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Expanding)
        self.setMaximumHeight(68)
        self.name=self.caption=''
        self.fraction=0

    def set_range(self,group,total):
        self.name,n,_,_=group
        self.caption=f'{n} 队   {100*n/total:.1f}%'
        self.fraction=n/total
        self.setEnabled(n>0)
        self.setAccessibleName(self.name+'  '+self.caption)
        self.setToolTip(self.name+'，含起点、不含终点\n'+self.caption)
        self.update()

    def paintEvent(self,event):
        p=self.w.p
        current=self.isChecked()
        with QPainter(self) as q:
            q.setRenderHint(QPainter.Antialiasing)
            width=self.width()-14
            if current or self.underMouse() or self.hasFocus():
                q.setPen(QColor(p['accent']) if self.hasFocus() else Qt.NoPen)
                q.setBrush(QColor(p['tint'] if current else p['hover']))
                q.drawRoundedRect(QRectF(1,1,self.width()-2,self.height()-2),8,8)
            f=q.font();f.setPixelSize(13);f.setBold(current);q.setFont(f)
            y=(self.height()-30)/2
            rect=QRectF(7,y,width,20)
            q.setPen(QColor(p['accent_text'] if current else p['text']))
            q.drawText(rect,Qt.AlignLeft|Qt.AlignVCenter,self.name)
            q.setPen(QColor(p['muted']))
            q.drawText(rect,Qt.AlignRight|Qt.AlignVCenter,self.caption)
            q.setPen(Qt.NoPen);q.setBrush(QColor(p['track']))
            q.drawRoundedRect(QRectF(7,y+24,width,5),2.5,2.5)
            if self.fraction:
                q.setBrush(QColor(p['accent']))
                q.drawRoundedRect(QRectF(7,y+24,max(3,width*self.fraction),5),2.5,2.5)


def picker(name,width,fn):
    box=QComboBox();box.setAccessibleName(name);box.setMinimumContentsLength(5)
    box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    box.setMinimumWidth(width);box.currentIndexChanged.connect(fn)
    return box


def choose(box,options,prior):
    with QSignalBlocker(box):
        box.clear()
        for text,key in options:box.addItem(text,key)
        if box.count():box.setCurrentIndex(max(0,box.findData(prior)))
    return box.currentData()


class RankPage(QWidget):
    def __init__(self,w):
        super().__init__();self.w=w
        self.data=[];self.entries=[];self.selected=None;self.local=[];self.errors=0
        self.job=self.request=self.indexed=self.pool=None
        self.stop=Event();self.page=0;self.limit=80
        self.choices=[{}, {}, {}];self.slice=None;self.distribution=None
        root=QVBoxLayout(self);root.setContentsMargins(0,0,0,0);root.setSpacing(10)
        h=row(root,8)
        self.tabs=Segment(['竞速榜','跨队伤害','本机对比'])
        self.tabs.changed.connect(self.switch);h.addWidget(self.tabs);h.addStretch()
        self.tag=label('','caption');h.addWidget(self.tag)
        self.example=link('表格模板',self.template);h.addWidget(self.example)
        self.load=QPushButton('导入榜单');self.load.clicked.connect(self.import_data);h.addWidget(self.load)
        top,box=card(pad=14,gap=10)
        root.addWidget(top)
        source=row(box,12)
        self.source=Segment(['榜单快照','本机多队'])
        self.source.changed.connect(self.switch)
        source.addWidget(self.source)
        self.sample=label('','caption',True);source.addWidget(self.sample,1)
        h=row(box,9)
        self.dungeon=picker('选择副本',156,self.change_dungeon);h.addWidget(self.dungeon)
        self.difficulty=Segment(['普通','挑战'])
        self.difficulty.changed.connect(self.change_mode);h.addWidget(self.difficulty)
        self.boss=picker('选择首领',120,self.change_mode);h.addWidget(self.boss)
        self.filter=picker('榜期',166,self.select)
        self.filter.setMaximumWidth(300);h.addWidget(self.filter,1)
        self.styles=picker('筛选流派',113,self.rebuild);h.addWidget(self.styles)
        self.wins=QCheckBox('仅击杀');self.wins.setChecked(True);self.wins.toggled.connect(self.rebuild)
        self.mine=QCheckBox('仅本人');self.mine.toggled.connect(self.rebuild)
        h.addWidget(self.wins);h.addWidget(self.mine);h.addStretch()
        self.show_plot=link('用时分布',self.toggle_plot);h.addWidget(self.show_plot)
        self.stats=QWidget()
        metrics=QHBoxLayout(self.stats);metrics.setContentsMargins(4,1,4,1);metrics.setSpacing(8)
        self.metrics=[]
        for field in ('参赛队伍','最快用时','前 10% 用时','用时中位数'):
            column=QVBoxLayout();column.setSpacing(2);metrics.addLayout(column,1)
            column.addWidget(label(field,'caption'))
            v=label('','headline');column.addWidget(v);self.metrics.append(v)
        box.addWidget(self.stats)
        self.explain=label('','caption',True);box.addWidget(self.explain)
        content=row(root,10);root.setStretch(root.count()-1,1)
        listing,box=card(pad=12,gap=8);content.addWidget(listing,1)
        self.listing=listing
        h=row(box,6)
        self.search=QLineEdit();self.search.setClearButtonEnabled(True);self.search.setProperty('searchBox',True)
        self.search.setMinimumHeight(32);self.search.setMaximumWidth(270);self.search.setMinimumWidth(96)
        self.search.textChanged.connect(self.rebuild);h.addWidget(self.search,1)
        self.clear_range=link('全部用时',lambda:self.pick_range(None));h.addWidget(self.clear_range)
        h.addStretch()
        self.count=label('','small');h.addWidget(self.count)
        self.prev=QPushButton('上一页');self.next=QPushButton('下一页')
        self.prev.clicked.connect(lambda:self.turn(-1));self.next.clicked.connect(lambda:self.turn(1))
        h.addWidget(self.prev);h.addWidget(self.next)
        self.table=DataTable(0,5)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setAlternatingRowColors(False)
        self.table.horizontalHeader().setMinimumSectionSize(48)
        self.table.verticalHeader().setDefaultSectionSize(36)
        self.table.cellDoubleClicked.connect(self.open_record);self.table.setMinimumHeight(120)
        box.addWidget(self.table,1)
        self.empty=label('','muted',True);self.empty.setAlignment(Qt.AlignCenter);box.addWidget(self.empty,1)
        self.plot,pane=card(pad=13,gap=5);content.addWidget(self.plot)
        h=row(pane);h.addWidget(label('用时分布','headline'));h.addStretch()
        self.reset_range=link('显示全部',lambda:self.pick_range(None));h.addWidget(self.reset_range)
        self.bars=[]
        for i in range(6):
            b=RangeButton(w);b.clicked.connect(lambda _,i=i:self.pick_range(i))
            pane.addWidget(b,1);self.bars.append(b)
        pane.addWidget(section_rule())
        pane.addWidget(label('选择用时区间可筛选排名','small',True))
        self.wait=QTimer(self,interval=100);self.wait.timeout.connect(self.receive)
        self.stats.hide();self.plot.hide();self.empty.hide()

    def template(self):
        race=self.tabs.index()==0
        path,_=QFileDialog.getSaveFileName(self,'保存空模板','竞速榜模板.csv' if race else '伤害榜模板.csv','CSV 文件 (*.csv)')
        if not path:return
        try:
            with open(path,'w',encoding='utf-8-sig',newline='') as f:
                csv.writer(f).writerow('副本 模式 榜期 名次 队伍 用时 人数'.split() if race else '副本 首领 模式 名次 队员 流派 DPS 用时'.split())
            self.notice('模板已保存。可填写多个首领或榜期。用时可写秒数或 分:秒.毫秒。')
        except OSError as e:QMessageBox.warning(self,'保存失败',str(e))

    def notice(self,text):
        self.explain.show();self.explain.setText(text)

    def import_data(self):
        paths,_=QFileDialog.getOpenFileNames(self,'导入竞速榜或跨队伤害榜','','榜单文件 (*.json *.csv)')
        if not paths:return
        count=0;failures=[]
        for path in paths:
            try:count+=import_board(path)
            except (ValueError,KeyError,OSError,TypeError,AttributeError,OverflowError,csv.Error) as e:
                failures.append(str(e)[:80])
        self.activate()
        self.notice(f'已写入 {count} 条成绩。同榜期或同首领同模式保留较新的快照。')
        if failures:QMessageBox.warning(self,'部分文件没有导入',f'{len(failures)} 份文件未通过检查。\n'+failures[0])

    def activate(self):
        self.data=boards()
        self.switch()

    def multiple(self):
        return self.tabs.index()==1 and self.source.index()==1

    def switch(self,*_):
        mode=self.tabs.index();race=mode==0;local=mode==2
        multi=self.multiple()
        self.source.setVisible(mode==1);self.sample.setVisible(mode==1)
        self.styles.setVisible(not race);self.boss.setVisible(mode==1 and not multi)
        self.wins.setVisible(local);self.mine.setVisible(local)
        self.dungeon.setVisible(not local and not multi);self.difficulty.setVisible(race)
        self.load.setVisible(not local);self.example.setVisible(not local)
        self.filter.setAccessibleName('本机击杀副本' if multi else ['赛季和榜期','伤害榜模式','本机首领'][mode])
        self.search.setPlaceholderText('搜索队伍或名次' if race else '搜索队员或流派')
        self.search.setAccessibleName(self.search.placeholderText())
        with QSignalBlocker(self.search):self.search.clear()
        self.install_filter()
        if local or multi:self.prepare()

    def install_filter(self):
        mode=self.tabs.index();choice=self.choices[mode]
        if self.multiple():
            self.groups=group_bests(self.local)
            options=[(f"{p['encounter']} · {p['teams']} 队",p['key']) for p in self.groups]
            choose(self.filter,options or [('暂无具名击杀记录',None)],choice.get('multi'))
            self.select();return
        if mode==2:
            encounters=sorted({r[6] for r in self.local})
            options=[(text,text) for text in encounters]
            if options:options.append(('全部战斗','*'))
            choose(self.filter,options,choice.get('key'))
            self.select();return
        self.pages=[p for p in self.data if p['kind']==('ranks','dps')[mode]]
        sizes={name:item[0] for name,item in DUNGEONS.items()}
        for p in self.data:
            if p['dungeon'] not in sizes:sizes[p['dungeon']]=p.get('size',0)
        default=next((name for name in sizes if any(p['dungeon']==name and p['rows'] for p in self.pages)),None)
        options=[(f'{n}人 · {d}' if n else d,d) for d,n in sizes.items()]
        choose(self.dungeon,options,choice.get('dungeon',default))
        self.change_dungeon()

    def change_dungeon(self,*_):
        mode=self.tabs.index();choice=self.choices[mode];d=self.dungeon.currentData()
        choice['dungeon']=d
        self.in_dungeon=[p for p in self.pages if p['dungeon']==d]
        if mode==0:
            self.difficulty.setIndex(choice.get(('difficulty',d),0))
        else:
            bosses=list(DUNGEONS.get(d,(0,()))[1])
            for p in self.in_dungeon:
                if p['boss'] not in bosses:bosses.append(p['boss'])
            default=next((p['boss'] for p in self.in_dungeon if p['rows']),None)
            choose(self.boss,[(b,b) for b in bosses],choice.get(('boss',d),default))
        self.change_mode()

    def change_mode(self,*_):
        mode=self.tabs.index();choice=self.choices[mode];d=self.dungeon.currentData()
        if mode==0:
            index=self.difficulty.index();choice['difficulty',d]=index
            difficulty=('普通','挑战')[index];self.key=(d,difficulty)
            self.available=[p for p in self.in_dungeon if p['mode']==difficulty]
            self.available.sort(key=lambda p:(-p['at'],p.get('period') or 0,p['title']))
            options=[]
            for p in self.available:
                period=(f"第 {p['period']} 期" if p.get('period') and p.get('season') else p['title'])
                text=' · '.join(s for s in [p.get('season'),period] if s)
                if not p['rows']:text+=(' · 缺明细' if p.get('expected') else ' · 暂无')
                options.append((text,p['key']))
            default=next((p['key'] for p in self.available if p['rows']),None)
            if not options:options=[('暂无榜期',None)]
        else:
            boss=self.boss.currentData();choice['boss',d]=boss;self.key=(d,boss)
            self.available=[p for p in self.in_dungeon if p['boss']==boss]
            modes=dict.fromkeys(DAMAGE_MODES,0)
            for p in self.available:modes[p['mode']]=len(p['rows'])
            options=[(m+(f' · {n} 条' if n else ' · 暂无'),m) for m,n in modes.items()]
            default=next((p['mode'] for p in self.available if p['rows']),None)
        choose(self.filter,options,choice.get(self.key,default))
        self.select()

    def select(self,*_):
        mode=self.tabs.index();choice=self.choices[mode];key=self.filter.currentData()
        prior=self.selected
        if self.multiple():
            if key:choice['multi']=key
            self.selected=None
            group=next((p for p in self.groups if p['key']==key),None)
            self.entries=(group or {}).get('rows',[])
        elif mode==2:
            if key:choice['key']=key
            self.selected=None
            self.entries=[r for r in self.local if r[6]==key or key=='*']
        else:
            if key:choice[self.key]=key
            match='key' if mode==0 else 'mode'
            self.selected=next((p for p in self.available if p[match]==key),None)
            self.entries=(self.selected or {}).get('rows',[])
        self.slice=None;self.empty_reason=''
        if mode!=0:
            options=[('全部流派','')]+[(s,s) for s in sorted({r[2] for r in self.entries})]
            choose(self.styles,options,self.styles.currentData())
        if prior is not self.selected:
            with QSignalBlocker(self.search):self.search.clear()
        self.explain.hide()
        self.tag.setText('本机战报' if mode==2 else '本机快照')
        if self.selected:
            stamp_text=datetime.fromtimestamp(self.selected['at']).strftime('%m-%d %H:%M')
            self.tag.setText('快照  '+stamp_text)
            self.tag.setToolTip(datetime.fromtimestamp(self.selected['at']).strftime('%Y-%m-%d %H:%M'))
        race=mode==0 and bool(self.entries)
        self.stats.setVisible(race)
        if race:
            durations=[r[2] for r in self.entries];n=len(durations)
            times=(f'{n:,} 队',stamp(durations[0]),stamp(durations[math.ceil(n*.1)-1]),stamp(median(durations)))
            for field,value in zip(self.metrics,times):field.setText(value)
            groups=self.selected['groups']
            for i,b in enumerate(self.bars):
                b.setVisible(i<len(groups))
                if i<len(groups):b.set_range(groups[i],n)
            self.metrics[0].setToolTip(f'平均 {stamp(sum(durations)/n)}    最慢 {stamp(durations[-1])}')
            self.metrics[2].setToolTip(f'第 {math.ceil(n*.1)} 名的通关用时')
        elif mode==0:
            known=(self.selected or {}).get('expected',0)
            self.empty_reason=(f'榜期目录记录了 {known} 支队伍，本机没有保存这些队伍的用时。' if known else '当前榜期还没有保存的成绩。')+'\n导入这期的竞速榜文件后即可查看排名和分布。'
        elif self.multiple():
            self.tag.setText('本机战报')
            self.sample.setText((f"{group['teams']} 套阵容 · {group['kills']} 次击杀 · 同昵称同流派取最高 DPS" if group
                                 else '仅收录名单完整的五人或十人击杀战报'))
            self.empty_reason='本机还没有完整具名的击杀战报。\n「本机对比」可查看其他记录。'
        elif mode==1:
            self.sample.setText('只显示已保存的跨队成绩，可批量导入多份快照。')
            if self.entries:
                self.sample.setText(f'当前快照共 {len(self.entries):,} 条，按 DPS 从高到低排列。可批量导入榜单。')
            else:
                self.empty_reason='这个首领和模式暂无跨队成绩。\n可批量导入榜单，或切换到「本机对比」查看已有战报。'
        else:
            self.notice(('正在整理本机战报…' if self.job else '按战报中的队员 DPS 排序，双击可查看该场战斗。')+(f' 另有 {self.errors} 场缺少完整记录。' if self.errors else ''))
            self.empty_reason='暂无符合条件的本机战报。可取消「仅击杀」查看其他场次。'
        self.arrange()
        self.rebuild()

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if hasattr(self,'plot'):self.arrange()

    def arrange(self):
        eligible=self.tabs.index()==0 and bool(self.entries)
        wide=self.width()>=902
        show=eligible and (wide if self.distribution is None else self.distribution)
        self.show_plot.setVisible(eligible)
        self.show_plot.setText(('收起分布' if wide else '返回排名') if show else '用时分布')
        self.plot.setMinimumWidth(284 if wide else 0)
        self.plot.setMaximumWidth(305 if wide else 16777215)
        self.plot.setVisible(show)
        self.listing.setVisible(wide or not show)

    def toggle_plot(self):
        self.distribution=self.plot.isHidden()
        self.arrange()

    def pick_range(self,i):
        self.slice=None if self.slice==i else i
        if self.width()<902:
            self.distribution=False;self.arrange()
        self.rebuild()

    def prepare(self):
        ids=tuple(r['id'] for r in self.w.reports if r['id'].startswith('battle_'))
        self.request=ids
        if ids==self.indexed or self.job:return
        self.sent=ids
        if self.pool is None:self.pool=ThreadPoolExecutor(1,thread_name_prefix='DPS-index')
        self.job=self.pool.submit(local_rows,self.w.repo.workspace,ids,self.stop)
        self.notice('正在整理本机战报，完成后会自动显示。')
        self.wait.start()
    def receive(self):
        if not self.job or not self.job.done():return
        f=self.job;self.job=None;self.wait.stop()
        try:self.local,self.errors=f.result();self.indexed=self.sent
        except Exception:self.local=[];self.errors=len(self.sent)
        if self.sent!=self.request:self.prepare();return
        if self.tabs.index()==2 or self.multiple():self.install_filter()
    def rebuild(self,*_):
        mode=self.tabs.index();term=self.search.text().strip().casefold()
        rows=self.entries
        self.clear_range.setVisible(self.slice is not None)
        self.reset_range.setVisible(self.slice is not None)
        for i,b in enumerate(self.bars):b.setChecked(i==self.slice)
        if mode==0 and self.slice is not None:
            name,_,lo,hi=self.selected['groups'][self.slice]
            self.clear_range.setText(name+' ×')
            rows=[r for r in rows if lo<=stamp_ms(r[2])<hi]
        if mode>0 and self.styles.currentData():rows=[r for r in rows if r[2]==self.styles.currentData()]
        if mode==2 or self.multiple():
            if mode==2 and self.wins.isChecked():rows=[r for r in rows if r[9]=='boss_kill']
            rows=[[i,*row[1:]] for i,row in enumerate(rows,1)]
            if mode==2 and self.mine.isChecked():rows=[r for r in rows if r[8]]
        if term:
            if term.isdecimal() and len(term)<8:rows=[r for r in rows if r[0]==int(term)]
            else:rows=[r for r in rows if term in (r[1]+(' '+r[2] if mode else '')).casefold()]
        self.filtered=rows;self.page=0
        self.render()
    def render(self):
        mode=self.tabs.index();local=mode==2 or self.multiple();n=len(self.filtered)
        start=self.page*self.limit
        rows=self.filtered[start:start+self.limit]
        self.count.setText((f'{start+1} – {start+len(rows)} / {n}' if n>self.limit else f'共 {n} 条') if n else '')
        self.prev.setVisible(n>self.limit);self.next.setVisible(n>self.limit)
        self.prev.setEnabled(self.page>0);self.next.setEnabled(start+len(rows)<n)
        self.empty.setVisible(not n);self.table.setVisible(bool(n))
        if not n:
            self.empty.setText(self.empty_reason if not self.entries else '没有匹配的成绩，试试清空搜索或更改筛选条件。')
        headers=['名次','队伍','人数','用时 ↑','距最快'] if mode==0 else ['名次','队员','流派','DPS ↓','用时']+(['时间 · 结果'] if local else [])
        t=self.table;t.setUpdatesEnabled(False);t.clearSelection()
        try:
            t.setColumnCount(len(headers));t.setHorizontalHeaderLabels(headers)
            t.setRowCount(len(rows))
            hh=t.horizontalHeader()
            for col in range(len(headers)):hh.setSectionResizeMode(col,QHeaderView.Stretch if col==1 else QHeaderView.ResizeToContents)
            fastest=min((r[2] for r in self.entries),default=0) if mode==0 else 0
            for idx,r in enumerate(rows):
                if mode==0:
                    difference=stamp_ms(r[2])-stamp_ms(fastest)
                    values=[str(r[0]),r[1],str(r[3] or '—'),stamp(r[2]),f'+{stamp(difference/1000)}' if difference else '最快']
                else:
                    values=[str(r[0]),('我 · ' if local and r[8] else '')+r[1],r[2],f'{r[3]:,.1f}',stamp(r[4])]
                    if local:
                        try:day=datetime.fromisoformat(r[7]).astimezone().strftime('%m-%d %H:%M')
                        except ValueError:day=''
                        values.append(day+'  '+{'boss_kill':'击杀','instance_reset':'重开','scene_exit':'离场','reset':'重开','restart':'重开','leave':'离场'}.get(r[9],'待确认'))
                for col,value in enumerate(values):
                    item=QTableWidgetItem(value)
                    item.setTextAlignment(Qt.AlignVCenter|(Qt.AlignLeft if col==1 else Qt.AlignCenter))
                    if col==0 and r[0]<=3 or col==1 and local and r[8]:item.setForeground(QColor(self.w.p['accent_text']))
                    if mode==0 and r[0]==1 and col in (1,3,4):
                        font=item.font();font.setBold(True);item.setFont(font)
                        item.setForeground(QColor(self.w.p['accent_text']))
                    item.setToolTip((f'按用时第 {r[0]} 名，来源文件第 {r[4]} 名' if mode==0 and col==0 else value))
                    t.setItem(idx,col,item)
            t.scrollToTop()
        finally:t.setUpdatesEnabled(True)
    def turn(self,d):
        self.page=max(0,min(self.page+d,(len(self.filtered)-1)//self.limit))
        self.render()
    def open_record(self,r,c):
        if self.tabs.index()==2 or self.multiple():
            self.w.open_record_id(self.filtered[self.page*self.limit+r][5])
    def shutdown(self):
        self.wait.stop();self.stop.set()
        if self.pool:self.pool.shutdown(wait=True,cancel_futures=True)
