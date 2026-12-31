"""Boss registry and personal reminders anchored to the verified encounter clock."""
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
import json,math,re
from yylogs.runtime_paths import default_workspace
from yylogs.manual_recording import atomic_json

AUTO='跟随当前首领'
MIAO='妙算'
XU='虚妄身'

def number(value):
    return int(value) if type(value) in (str,int) and re.fullmatch('[0-9]{1,12}',str(value)) else 0

@lru_cache(maxsize=1)
def index():
    data=json.loads((Path(__file__).parent/'resources/pve_dungeons.json').read_text('utf8'))['entries']
    by_dungeon=defaultdict(set);by_group=defaultdict(set);by_template=defaultdict(set)
    ten=set()
    for k,row in data.items():
        title=row.get('name','')
        if not title or '测试' in title:continue
        for b in row.get('boss_names',[]):
            n=b.get('name')
            if not n:continue
            by_dungeon[number(k)].add(n)
            if '10人' in title:ten.add(n)
            for g in (b.get('boss_id'),row.get('boss_group_id')):
                if number(g):by_group[number(g)].add(n)
            if number(b.get('boss_no')):by_template[number(b.get('boss_no'))].add(n)
    names=set().union(*by_dungeon.values())
    return sorted(names,key=lambda s:(0 if s==MIAO else 1 if s==XU else 2 if s in ten else 3,s)),by_dungeon,by_group,by_template

def boss_name(sid=None,group=None,npcs=()):
    _,d,g,t=index()
    pool=d.get(number(sid),set())
    members=g.get(number(group),set())
    templates=set()
    for row in npcs:
        if isinstance(row,dict):templates.update(t.get(number(row.get('npcTemplateNo')),()))
    found=None
    for part in (pool,members,templates):
        if not part:continue
        found=part if found is None else found & part
        if not found:return ''
    if found and len(found)==1:return next(iter(found))
    return ''

def config_path():return default_workspace()/'boss-plans.json'

def valid(row):
    return (isinstance(row,dict) and type(row.get('name'))==str and 0<len(row['name'].strip())<=30
            and type(row.get('hint',''))==str and len(row.get('hint',''))<=42
            and type(row.get('first')) is int and 1<=row['first']<=10800
            and type(row.get('period')) is int and 0<=row['period']<=10800
            and type(row.get('risk')) is bool and type(row.get('on')) is bool)

def read():
    try:
        if config_path().stat().st_size>800000:raise ValueError()
        r=json.loads(config_path().read_text('utf8'))
        choice=r.get('choice','')
        return {'choice':choice if choice in index()[0] else '',
                'entries':{k:[v for v in values[:32] if valid(v)] for k,values in r['entries'].items() if k in index()[0] and type(values)==list}}
    except (OSError,ValueError,KeyError,AttributeError,TypeError):
        return {'choice':'','entries':{}}

def save(data):atomic_json(config_path(),data)

def due(rows,now,lead):
    result=[]
    for row in rows:
        if not valid(row) or not row['on']:continue
        start,step=row['first'],row['period']
        if step and now>start:start+=math.ceil((now-start)/step)*step
        sec=math.ceil(start-now)
        if 1<=sec<=lead:
            result.append((not row['risk'],sec,row['name'],row.get('hint','')))
    if not result:return ''
    normal,sec,name,hint=min(result)
    return ('预计  ' if normal else '高危 · 预计  ')+name+f'  {sec} 秒'+('  ·  '+hint if hint else '')

def description(boss,count=0):
    if boss==MIAO:return '立契通货、转镜与算珠点名。以单猫事件校时，两轮分别约 17 秒和 21 秒。'
    if boss==XU:return '实测锁真气后约 18 秒出现首波全队伤害。机制持续时，后续两波可能每隔约 4 秒出现。'
    return '按 YYLOGS 副本和首领匹配。添加本队的高危时间点后可提前倒计时。'

def selection(settings,detected):
    # Never use a manually pinned timer for a positively identified different boss.
    pinned=settings.get('choice') or ''
    return detected or pinned

def hint_for(settings,boss,elapsed,lead,enabled):
    if not enabled or not boss or (settings.get('choice') and settings['choice']!=boss):return ''
    return due(settings.get('entries',{}).get(boss,[]),elapsed,lead)
