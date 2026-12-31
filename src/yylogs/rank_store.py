"""Validate imports and update only the matching local leaderboard snapshot."""
import csv
import hashlib
import json
from collections import defaultdict
from pathlib import Path
from yylogs.manual_recording import atomic_json
from yylogs.runtime_paths import default_workspace
from yylogs.rank_data import (clean, positive, parse_duration, stamp, stamp_ms, boards, normalize_page,
                              local_rows, new_bins, sorted_rows, group_bests, DUNGEONS, DAMAGE_MODES)


def store_dir():
    d=default_workspace()/'boards'
    d.mkdir(parents=True,exist_ok=True)
    return d
def parse_ranks(value,at):
    seasons={r['id']:clean(r['name']) for r in value.get('seasons',[]) if isinstance(r,dict)}
    periods={r['id']:r for r in value.get('periods',[]) if isinstance(r,dict)}
    if not isinstance(value['ranks'],dict) or len(periods)>1500:raise ValueError('榜单结构不符')
    if any(k not in periods for k,v in value['ranks'].items() if v):raise ValueError('缺少榜期')
    pages=[]
    for k,p in periods.items():
        items=value['ranks'].get(k) or []
        if not isinstance(items,list) or len(items)>50000:raise ValueError('榜单过长')
        rows=[]
        for i,row in enumerate(items,1):
            if row.get('gone'):continue
            position=positive(row.get('rank') or i,1000000)
            if int(position)!=position:raise ValueError('名次需为正整数')
            rows.append([int(position),clean(row.get('team')) or '匿名队伍',parse_duration(row['dur']),int(max(0,min(100,int(row.get('members') or 0))))])
        key=clean(k,150);title=clean(p.get('name'),150)
        if not key or not title:continue
        # Empty periods are directory entries only. Never overwrite valid rows.
        mode={1:'普通',2:'挑战'}.get(p.get('ptype')) or clean(p.get('mode'))
        size={1:10,2:5}.get(p.get('dungeonType'))
        pages.append(normalize_page(dict(kind='ranks',key=key,at=at,title=title,mode=mode,
            season=seasons.get(p.get('seasonId'),''),period=p.get('porder'),size=size,
            expected=max(0,int(p.get('rowCount') or 0)),dungeon=clean(p.get('dungeonName')),rows=rows)))
    return pages
def parse_dps(value,at):
    rows=[]
    for n,row in enumerate(value['rows'],1):
        if n>50000:raise ValueError('榜单过长')
        pos=positive(row.get('rank',n),1000000)
        if pos!=int(pos):raise ValueError('名次需为正整数')
        rows.append([int(pos),('匿名' if row.get('hidden') else clean(row.get('name'))) or '匿名',clean(row.get('style'),28) or '待判定',positive(row['dps']),parse_duration(row['duration']),None])
    keys=[clean(value.get(i)) for i in ('dungeon','boss','mode')]
    if not all(keys):raise ValueError('缺少副本、首领或竞速模式')
    if isinstance(value.get('at'),(int,float)) and 1000000000<value['at']<4000000000:at=value['at']
    if any('|' in k for k in keys):raise ValueError('名称中不能有竖线')
    return [normalize_page(dict(kind='dps',key='|'.join(keys),at=at,title=' · '.join(keys),dungeon=keys[0],rows=rows))] if rows else []
def from_csv(path,at):
    with path.open('r',encoding='utf-8-sig',newline='') as f:
        data=list(csv.DictReader(f))
    if not data or len(data)>50000:raise ValueError('表格为空或超过 5 万行')
    grouped=defaultdict(list)
    race='榜期' in data[0]
    for row in data:
        keys=tuple(clean(row.get(k)) for k in (('副本','模式','榜期') if race else ('副本','首领','模式')))
        if race and not keys[-1]:raise ValueError('请填写榜期')
        if not race and not all(keys):raise ValueError('请填写副本、首领和模式')
        grouped[keys].append(row)
    if len(grouped)>500:raise ValueError('单个文件最多支持 500 组榜单')
    pages=[]
    for (d,second,third),items in grouped.items():
        if race:
            key='|'.join(filter(None,(d,second,third)))
            ranks=[dict(rank=r.get('名次'),team=r['队伍'],dur=r['用时'],members=r.get('人数')) for r in items]
            pages.extend(parse_ranks(dict(periods=[dict(id=key,name=third,dungeonName=d,mode=second)],ranks={key:ranks}),at))
        else:
            pages.extend(parse_dps(dict(dungeon=d,boss=second,mode=third,rows=[
                dict(rank=r.get('名次') or i,name=r['队员'],style=r['流派'],dps=r['DPS'],duration=r['用时'])
                for i,r in enumerate(items,1)]),at))
    return pages
def import_board(path):
    path=Path(path)
    if not path.is_file() or path.is_symlink() or path.stat().st_size>12*1024*1024:raise ValueError('请选择 12 MB 内的本地榜单文件')
    at=path.stat().st_mtime
    if path.suffix.lower()=='.csv':pages=from_csv(path,at)
    else:
        data=json.loads(path.read_text('utf-8-sig'))
        if not isinstance(data,dict):raise ValueError('榜单根节点有误')
        if 'ranks' in data and 'periods' in data:pages=parse_ranks(data,at)
        elif 'rows' in data and 'boss' in data:pages=parse_dps(data,at)
        else:raise ValueError('需要竞速榜或伤害榜数据')
    if not any(p['rows'] for p in pages):raise ValueError('该榜单没有有效成绩')
    results=[]
    for page in pages:
        name=hashlib.sha256((page['kind']+'|'+page['key']).encode('utf8')).hexdigest()[:32]
        path=store_dir()/(name+'.json')
        if path.is_file():
            prev=json.loads(path.read_text('utf-8'))
            if (prev.get('rows') and not page['rows']) or (prev.get('rows') and prev.get('at',0)>page['at']):continue
            if prev==page:continue
        atomic_json(path,page)
        results.append(len(page['rows']))
    return sum(results)
