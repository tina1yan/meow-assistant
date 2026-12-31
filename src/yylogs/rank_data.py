"""Rank saved results by elapsed milliseconds or DPS. Original places are metadata."""
import re
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
from yylogs.manual_recording import atomic_json
from yylogs.runtime_paths import default_workspace

def clean(s,n=60):
    if not isinstance(s,str):return ''
    return ''.join(c for c in s.strip() if c.isprintable())[:n]
def positive(value,limit=99999999999):
    if value is None or isinstance(value,bool):raise ValueError('数值为空')
    n=float(value)
    if not math.isfinite(n) or not 0<n<=limit:raise ValueError('数值超出范围')
    return n
def stamp(v):
    n=round(float(v)*1000)
    return f'{n//60000:02d}:{n//1000%60:02d}.{n%1000:03d}'
def parse_duration(v):
    if isinstance(v,str) and ':' in v:
        left,right=v.strip().split(':')
        if not left.isdigit() or not 0<=float(right)<60:raise ValueError('用时格式无效')
        v=int(left)*60+float(right)
    return positive(v,86400)
DUNGEONS={'尔欲几时休':(10,('妙算','虚妄身')), '人间恶相':(5,('骰子兄弟','婴母'))}
DAMAGE_MODES=('常规','普通竞速','挑战竞速')

def stamp_ms(seconds):
    return round(float(seconds)*1000)

def sorted_rows(rows,race):
    """Use the displayed resolution for ties. Preserve the producer's place."""
    def key(r):return stamp_ms(r[2]) if race else -round(float(r[3]),1)
    ordered=sorted(rows,key=key)
    result=[];prev=None
    for i,r in enumerate(ordered,1):
        value=key(r)
        if prev!=value:place=i
        prev=value
        source=r[4] if race and len(r)>4 else r[6] if not race and len(r)>6 else r[0]
        result.append([place,*r[1:4],source] if race else [place,*r[1:6],source])
    return result

def new_bins(durations):
    """Full-period histogram. Use the same half-open millisecond intervals for filtering."""
    if not durations:return []
    ticks=[stamp_ms(t) for t in durations]
    start=min(ticks)//1000*1000
    width=max(1000,math.ceil((max(ticks)-start+1)/6000)*1000)
    groups=Counter((t-start)//width for t in ticks)
    return [[stamp((start+i*width)/1000).split('.')[0]+' – '+stamp((start+(i+1)*width)/1000).split('.')[0],
             groups[i],start+i*width,start+(i+1)*width] for i in range(max(groups)+1)]

def normalize_page(page):
    rows=page['rows']
    if not isinstance(rows,list) or len(rows)>50000:raise ValueError('成绩行数有误')
    race=page['kind']=='ranks'
    title=clean(page['title'],150)
    dungeon=clean(page.get('dungeon')) or next((d for d in DUNGEONS if d in title),'')
    for r in rows:
        if not isinstance(r,list) or len(r)<(4 if race else 6) or not isinstance(r[1],str):raise ValueError('成绩格式有误')
        positive(r[0],1000000)
        parse_duration(r[2 if race else 4])
        if not race:positive(r[3])
    page=dict(page,title=title,rows=sorted_rows(rows,race))
    if race:
        mode=clean(page.get('mode')) or ('挑战' if '挑战' in title or '__challenge__' in page['key'] else '普通')
        mode={'普通竞速':'普通','挑战竞速':'挑战'}.get(mode,mode)
        if mode not in ('普通','挑战'):raise ValueError('竞速榜模式请填普通或挑战')
        match=re.search(r'第\s*(\d{1,4})\s*期',title)
        order=page.get('period') or (int(match[1]) if match else 0)
        size=page.get('size') or (Counter(r[3] for r in rows if r[3] in (5,10)).most_common(1) or [(0,0)])[0][0]
        page.update(mode=mode,period=order,groups=new_bins([r[2] for r in rows]),source_bins=False,
                    size=size or DUNGEONS.get(dungeon,(0,))[0])
    else:
        parts=page['key'].split('|')
        if len(parts)!=3:raise ValueError('跨队榜标识无效')
        dungeon=parts[0]
        page.update(boss=parts[1],mode=parts[2],size=DUNGEONS.get(dungeon,(0,))[0])
    page['dungeon']=dungeon or '其他榜单'
    return page

def boards(directory=None):
    items=[]
    for f in (directory or (default_workspace()/'boards')).glob('*.json'):
        try:
            if f.is_symlink() or f.stat().st_size>24*1024*1024:continue
            d=json.loads(f.read_text('utf8'))
            if (d['kind'] in ('dps','ranks') and (d['rows'] or d['kind']=='ranks') and d['title']
                    and type(d['at']) in (float,int) and 0<=d['at']<4102444800):
                items.append(normalize_page(d))
        except (OSError,ValueError,KeyError,TypeError,AttributeError,IndexError,OverflowError):continue
    return sorted(items,key=lambda x:(not bool(x['rows']),-x['at'],x['title']))

def named_group(folder,rows):
    """Only use full named lineups from a saved kill, never generated placeholders."""
    if not rows or rows[0][9]!='boss_kill':return None
    source=folder/'packet_logs'/'battle.json'
    try:
        if (not source.is_file() or source.is_symlink() or source.stat().st_size>2000000
                or not source.resolve().is_relative_to(folder.resolve())):return None
        doc=json.loads(source.read_text('utf-8-sig'))
        sid=doc['clock']['identityContext']['dungeonSid']
        party=doc['statistics']['actors']
        names={clean(v['name']) for v in party if v.get('nameSource')}
        if not sid or len(party) not in (5,10) or len(names)!=len(party) or '' in names:return None
        if not all(r[1] in names for r in rows):return None
        return str(sid),tuple(sorted(names))
    except (ValueError,KeyError,TypeError,OSError,AttributeError):return None

def group_bests(local):
    """Keep comparisons separate by encounter, dungeon ID and full group composition."""
    groups={}
    for r in local:
        if len(r)<=10 or not r[10] or r[9]!='boss_kill':continue
        sid,roster=r[10]
        group=groups.setdefault((r[6],sid),dict(teams=set(),kills=set(),best={}))
        group['teams'].add(roster);group['kills'].add(r[5])
        key=(r[1],r[2])
        if key not in group['best'] or r[3]>group['best'][key][3]:group['best'][key]=r
    pages=[]
    for (encounter,sid),group in groups.items():
        best=sorted(group['best'].values(),key=lambda r:-r[3])
        title=encounter.split(' · ')[-1]
        pages.append(dict(key=sid+'|'+encounter,title=title,encounter=encounter,
            teams=len(group['teams']),kills=len(group['kills']),rows=[[i,*r[1:]] for i,r in enumerate(best,1)]))
    return sorted(pages,key=lambda p:(-p['teams'],-p['kills'],p['title']))

def local_rows(workspace,ids,cancel=None,*,write_cache=True):
    from yylogs.data import Repository
    repo=Repository(workspace)
    directory=Path(workspace)/'indexes'
    if write_cache:directory.mkdir(parents=True,exist_ok=True)
    result=[]
    unready=0
    for rid in ids:
        if cancel and cancel.is_set():break
        if not rid.startswith('battle_') or not rid[7:].isalnum() or len(rid)!=31:continue
        try:
            folder=repo.battle_store/rid
            path=directory/(rid+'.dps.json')
            sources=[folder/'manifest.json',folder/'record_meta.json',folder/'packet_snapshot.json',folder/'packet_logs/manifest.json']
            key=[3]+[[f.stat().st_size,f.stat().st_mtime_ns] if f.is_file() else None for f in sources]
            cached=None
            if path.is_file() and path.stat().st_size<500000:
                try:cached=json.loads(path.read_text('utf8'))
                except (ValueError,OSError):pass
            if not isinstance(cached,dict) or key!=cached.get('key'):
                report=repo.load_record_detail(rid)
                rows=[[0,m.get('name') or '未知',m.get('style') or '待判定',m['dps'],report['duration'],rid,report.get('encounter_label','未标记'),report.get('timestamp',''),m.get('local') is True,report.get('record_outcome','')] for m in report.get('members',[]) if type(m.get('dps')) in (float,int) and m['dps']>0]
                cached=dict(key=key,rows=rows)
                if write_cache:atomic_json(path,cached)
            group=named_group(folder,cached['rows'])
            result.extend([*r,group] for r in cached['rows'])
        except (ValueError,KeyError,TypeError,OSError,AttributeError,OverflowError):unready+=1
    result.sort(key=lambda row:-row[3])
    for n,row in enumerate(result,1):row[0]=n
    return result,unready
