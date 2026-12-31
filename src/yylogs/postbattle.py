"""Read only the selected battle. Use server totals, not mixed hit/healing events."""
from bisect import bisect_right
from collections import defaultdict
from math import ceil,isfinite

from yylogs.packet_records import timestamp

WINDOW=10
MAX_LAG=2.5
NON_DPS={'霖':'治疗','翊':'辅助','威':'承伤'}


def number(v):
    return type(v) in (int,float) and isfinite(v) and v>=0


def seconds(t):
    t=max(0,int(t))
    return f'{t//60:02d}:{t%60:02d}'


def member_row(m):
    style=m.get('style') or '待判定'
    spec=style.split('·')[0]
    role=NON_DPS.get(spec,'输出')
    if role=='输出' and (spec in ('混搭','未知','待判定','未识别','未判定') or '推' in style
                          or len(spec)!=1 or (m.get('healing') or 0)>(m.get('damage') or 0)):
        role='待核对'
    return dict(id=m.get('id'),name=m.get('name') or '未命名',style=style,role=role,
                local=m.get('local') is True,named=m.get('name_source')=='nickname',
                dps=m['dps'] if number(m.get('dps')) else None,
                damage=m['damage'] if number(m.get('damage')) else None,
                hps=m['hps'] if number(m.get('hps')) else None,
                bins=[],down=set(),hp_seen=False,peak=None,ratio=None,eligible=0,idle=0,streak=0)


def split_totals(row,series,bounds):
    """Use the last sample at each boundary. Do not spread unseen damage over gaps."""
    times=[t for t,_ in series]
    damage=row['damage']
    n=len(bounds)-1
    if not series or damage is None:
        return [None]*n
    values=[0.0]
    for t in bounds[1:-1]:
        k=bisect_right(times,t)-1
        values.append(series[k][1] if k>=0 and t-times[k]<=MAX_LAG else None)
    values.append(damage)
    # A reset, an unobserved interval or an unexpectedly low settlement
    # makes that period unsuitable for a comparison.
    missing=set()
    last_t,last_val=0,0
    for t,val in series+[(bounds[-1],damage)]:
        if t-last_t>MAX_LAG or val<last_val-0.01:
            left=max(0,int(last_t//WINDOW))
            right=min(n,1+int(t//WINDOW))
            missing.update(range(left,right))
        last_t,last_val=t,val
    out=[]
    for i,(a,b) in enumerate(zip(values,values[1:])):
        out.append(None if i in missing or a is None or b is None or b<a-0.01 else max(0,b-a))
    return out


def mark_down(snap,roster,origin,duration):
    start={}
    for v in snap.get('member_hp') or ():
        uid=v.get('actor');row=roster.get(uid)
        if not row:continue
        if v.get('gap') or not number(v.get('hp')):
            row['hp_gap']=True;continue
        t=max(0,min(duration,(timestamp(v['timestamp'])-origin)/1000))
        row['hp_seen']=True
        if v['hp']==0:start.setdefault(uid,t)
        elif uid in start:row['down'].update(range(int(start.pop(uid)//WINDOW),int(t//WINDOW)+1))
    for uid,t in start.items():
        roster[uid]['down'].update(range(int(t//WINDOW),ceil(duration/WINDOW)))


def prepare_postbattle(record,cancelled=lambda:False):
    duration=record.get('duration')
    snap=(record.get('buff_timeline') or {}).get('packet_snapshot') or {}
    rows=[member_row(m) for m in record.get('members') or ()]
    rows.sort(key=lambda r:(r['dps'] is None,-(r['dps'] or 0)))
    result=dict(rows=rows,bounds=[],active=set(),winner=None,burst=None,
                reason='缺少逐秒统计',note='本场只能查看整场结算，缺少可分段的 YYLOGS 统计。')
    if not rows or not number(duration) or not 0<duration<=21600 or not snap.get('rd_statistics'):
        return result
    members={r['id']:r for r in rows if r['id']}
    if len(members)!=len(rows):return result
    series=defaultdict(list)
    try:
        origin=timestamp(snap['start'])
        for n,tick in enumerate(snap['rd_statistics']):
            if not n%50 and cancelled():raise InterruptedError()
            dt=(timestamp(tick['observedAt'])-origin)/1000
            if dt<0 or dt>duration+1:continue
            for v in tick['actors']:
                uid=v['id'];value=v.get('damage')
                if uid in members and number(value):series[uid].append((min(duration,dt),value))
        mark_down(snap,members,origin,duration)
    except (ValueError,KeyError,AttributeError,TypeError,OverflowError):return result
    if not series:return result
    bounds=[i*WINDOW for i in range(ceil(duration/WINDOW))]+[duration]
    result['bounds']=bounds
    for row in rows:
        if cancelled():raise InterruptedError()
        samples=sorted(series[row['id']],key=lambda t:t[0])
        row['bins']=split_totals(row,samples,bounds)
        peaks=[(v/WINDOW,i) for i,v in enumerate(row['bins'])
               if v is not None and v>0 and bounds[i+1]-bounds[i]>=WINDOW]
        if peaks:
            row['peak'],row['peak_index']=max(peaks,key=lambda p:p[0])
    # Count only complete 10-second intervals with enough players dealing
    # damage to indicate a target was available. Never count an unknown as 0.
    output=[r for r in rows if r['role']=='输出']
    active=result['active']
    for i,t in enumerate(bounds[:-1]):
        if bounds[i+1]-t<WINDOW:continue
        if sum((r['bins'][i] or 0)>0 for r in output)>=max(2,ceil(len(output)/2)):
            active.add(i)
    for r in rows:
        span=0
        for i,v in enumerate(r['bins']):
            if i not in active or i in r['down'] or v is None:
                span=0;continue
            r['eligible']+=1
            if not v:
                r['idle']+=1;span+=1
                r['streak']=max(r['streak'],span)
            else:span=0
        if r['eligible']:r['ratio']=1-r['idle']/r['eligible']
    result['burst']=max((r for r in rows if r['peak'] is not None),default=None,key=lambda r:r['peak'])
    candidates=[r for r in output if r['named'] and r['hp_seen'] and not r.get('hp_gap')
                and r['eligible']>=max(6,ceil(.8*len(active))) and r['dps'] is not None
                and all(r['bins'][j] is not None for j in active)]
    candidates.sort(key=lambda r:(r['ratio'],-r['idle']))
    if snap.get('partial') or record.get('capture_active'):reason='战报不完整'
    elif len(active)<6:reason='可比时段不足'
    elif not all(r['named'] for r in rows):reason='名单不完整'
    elif len(candidates)<3:reason='可比队员不足'
    elif candidates[0]['idle']<2:reason='未出伤不足 2 段'
    elif candidates[0]['ratio']==candidates[1]['ratio']:reason='多人并列，空缺'
    else:
        result['winner']=candidates[0]
        reason=f"{candidates[0]['idle']} / {candidates[0]['eligible']} 段未出伤"
    result['reason']=reason
    result['note']='娱乐称号仅比较输出位。每 10 秒至少半数输出位出伤才计入，排除已知倒地与缺失段。走机制也可能停手。'
    return result


from PySide6.QtCore import Qt,QRectF
from PySide6.QtGui import QColor,QPainter
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QTableWidgetItem,QHeaderView,
                               QAbstractItemView,QSizePolicy)
from yylogs.ui_theme import DataTable
from yylogs.studio_shell import card,label,link,row


def fmt(n):
    return f'{n:,.0f}' if n is not None else '—'


class Trend(QWidget):
    """Explore a real time period without displaying another game overlay."""
    def __init__(self,data,palette):
        super().__init__();self.data=data;self.p=palette
        self.setMouseTracking(True);self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumHeight(88);self.setMaximumHeight(124)
        self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Expanding)
        self.bounds=data['bounds'];self.index=None
        self.setAccessibleName('每 10 秒伤害，左右键切换时段，按 Esc 返回整场')

    def choose(self,r,caption):
        self.actor=r;self.caption=caption
        if r is None:
            self.values=[sum(nums) if None not in nums else None
                         for nums in zip(*(a['bins'] for a in self.data['rows']))]
        else:self.values=r['bins']
        self.peak=max((v for v in self.values if v is not None),default=0) or 1
        self.index=None;self.describe()

    def describe(self):
        if self.index is None:
            missing=sum(v is None for v in self.values)
            msg='每 10 秒伤害   ·   灰色段不参评' + (f'   ·   {missing} 段缺失' if missing else '   ·   指向柱形看数值')
        else:
            i=self.index;v=self.values[i];end=self.bounds[i+1]
            detail=('计数缺失' if v is None else f'伤害 {fmt(v)}')
            if self.actor and i in self.actor['down']:detail+='   ·   有倒地'
            elif end-self.bounds[i]<WINDOW:detail+=f'   ·   尾段 {end-self.bounds[i]:.1f} 秒'
            elif i not in self.data['active']:detail+='   ·   全队低活跃'
            msg=f'{seconds(self.bounds[i])} – {seconds(end)}   ·   '+detail
        self.caption.setText(msg);self.setAccessibleDescription(msg);self.update()

    def mouseMoveEvent(self,event):
        if self.values:
            index=int((event.position().x()-1)*len(self.values)/max(1,self.width()-2))
            index=max(0,min(len(self.values)-1,index))
            if self.index!=index:self.index=index;self.describe()

    def leaveEvent(self,event):
        self.index=None;self.describe()

    def keyPressEvent(self,event):
        if not self.values:return
        if event.key() in (Qt.Key_Left,Qt.Key_Right):
            k=1 if event.key()==Qt.Key_Right else -1
            self.index=(self.index+k)%len(self.values) if self.index is not None else (0 if k==1 else len(self.values)-1)
        elif event.key()==Qt.Key_Escape:self.index=None
        else:return super().keyPressEvent(event)
        self.describe()

    def paintEvent(self,event):
        p=self.p;n=len(self.values)
        if not n:return
        with QPainter(self) as q:
            q.setRenderHint(QPainter.Antialiasing)
            f=q.font();f.setPixelSize(12);q.setFont(f)
            width=self.width()-2;h=self.height()-24;step=width/n
            q.setPen(QColor(p['line']))
            for i in (0,1,2):q.drawLine(1,int(h*i/2+1),width,int(h*i/2+1))
            q.setPen(Qt.NoPen)
            for i,v in enumerate(self.values):
                bar=max(.4,step-min(3,step*.16));x=i*step+1+(step-bar)/2
                color='accent' if i in self.data['active'] else 'faint'
                if v is None:color='warn'
                if i==self.index:color='qi'
                q.setBrush(QColor(p[color]))
                height=6 if v is None else max(2,h*v/self.peak)
                q.drawRoundedRect(QRectF(x,1+h-height,bar,height),min(3,bar/2),min(3,height/2))
            q.setPen(QColor(p['muted']))
            labels=min(6,n,max(1,int(width/112)))
            for k in range(labels+1):
                i=round(k*n/labels)
                x=max(0,min(width-70,i*step-35))
                align=Qt.AlignLeft if k==0 else Qt.AlignRight if k==labels else Qt.AlignHCenter
                q.drawText(QRectF(x,h+4,70,20),Qt.AlignVCenter|align,seconds(self.bounds[i]))


class PostBattle(QWidget):
    def __init__(self,data,palette):
        super().__init__();self.p=palette;self.data=data
        self.setObjectName('postBattle')
        root=QVBoxLayout(self);root.setContentsMargins(0,9,0,0);root.setSpacing(8)
        self.players=data['rows']
        if not self.players:
            root.addWidget(label('本场没有可用的队员统计。','muted',True));root.addStretch();return
        self.players.sort(key=lambda a:('输出','辅助','承伤','治疗','待核对').index(a['role']))
        leader=max((r for r in self.players if r['dps']),default=None,key=lambda r:r['dps'])
        burst=data['burst']
        highlights=row(root,9)
        def tile(title,player,hint):
            widget,box=card(pad=12,gap=2);highlights.addWidget(widget,1)
            box.addWidget(label(title,'caption'))
            name=label(player['name'] if player else '本场空缺','headline')
            name.setMinimumWidth(0);name.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
            name.setToolTip(name.text());box.addWidget(name)
            note=label(hint,'small');note.setToolTip(hint)
            note.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred);box.addWidget(note)
        tile('整场输出最高',leader,('DPS  '+fmt(leader['dps'])) if leader else '缺少整场伤害')
        tile('10 秒爆发王',burst,(seconds(burst['peak_index']*WINDOW)+' 起  ·  DPS '+fmt(burst['peak'])) if burst else '缺少完整分段')
        tile('摸鱼王  ·  趣味',data['winner'],data['reason'])
        if data['bounds']:
            section,box=card(pad=11,gap=3);root.addWidget(section)
            h=row(box,8)
            self.title=label('全队','value');h.addWidget(self.title)
            self.caption=label('','small');h.addWidget(self.caption,1)
            self.all=link('看全队',self.team);h.addWidget(self.all)
            self.trend=Trend(data,palette);box.addWidget(self.trend)
        listing,box=card(pad=9,gap=6);root.addWidget(listing,1)
        t=self.table=DataTable(len(self.players),8)
        t.setObjectName('postBattleTable')
        t.setHorizontalHeaderLabels(['队员','流派','定位','整场 DPS','10 秒峰值','出伤段占比','最长空档','总伤害'])
        t.setAccessibleName('选择队员查看每 10 秒的伤害趋势')
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.SingleSelection)
        t.verticalHeader().setDefaultSectionSize(31)
        t.horizontalHeader().setMinimumSectionSize(45)
        for i in range(8):t.horizontalHeader().setSectionResizeMode(i,QHeaderView.ResizeToContents if i else QHeaderView.Stretch)
        t.horizontalHeader().moveSection(7,3)
        t.horizontalHeader().setSectionsMovable(False)
        t.horizontalHeaderItem(4).setToolTip('从开战起按固定 10 秒分段，取完整分段中最高的平均 DPS。')
        t.horizontalHeaderItem(5).setToolTip('可比较的完整段中，伤害有增加的段数占比。至少半数输出位且不少于两人出伤，才计入该段。')
        t.horizontalHeaderItem(6).setToolTip('连续没有出伤的可比较段长。已知倒地、缺失和团队低活跃会中断连续计数。')
        for j,r in enumerate(self.players):
            ratio=r['ratio']
            values=[('我 · ' if r['local'] else '')+r['name'],r['style'],r['role'],fmt(r['dps']),fmt(r['peak']),
                    f'{ratio:.0%}' if ratio is not None else '—',
                    f"{r['streak']*WINDOW} 秒" if ratio is not None else '—',fmt(r['damage'])]
            for i,text in enumerate(values):
                item=QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignVCenter|(Qt.AlignLeft if not i else Qt.AlignCenter))
                if not i and r['local'] or i==4 and r is burst or i==3 and r is leader:
                    item.setForeground(QColor(palette['accent_text']))
                tooltip=text
                if i==0:tooltip+=f"\n结算总伤害  {fmt(r['damage'])}"
                if i==2:tooltip='按流派分组，霖、翊、威和未确认定位不参评摸鱼王。'
                if i==4 and r['peak']:tooltip+=f" DPS   ·   {seconds(r['peak_index']*WINDOW)} 起"
                if i==5 and r['eligible']:tooltip=f"{r['eligible']-r['idle']} / {r['eligible']} 段有伤害"
                item.setToolTip(tooltip);t.setItem(j,i,item)
        t.setMinimumHeight(98);box.addWidget(t,1)
        if data['bounds']:
            self.team()
            t.currentCellChanged.connect(self.pick)
            t.cellClicked.connect(self.pick)
        box.addWidget(label(data['note'],'small',True))

    def team(self):
        self.table.clearSelection();self.table.setCurrentCell(-1,-1)
        self.title.setText('全队');self.title.setToolTip('');self.all.setVisible(False)
        self.trend.choose(None,self.caption)

    def pick(self,i,*_):
        if not 0<=i<len(self.players):return
        r=self.players[i];self.all.setVisible(True)
        self.title.setText(self.fontMetrics().elidedText(r['name'],Qt.ElideRight,175))
        self.title.setToolTip(r['name']);self.trend.choose(r,self.caption)
