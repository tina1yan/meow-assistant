"""Copy prior local files by explicit allowlist. Never start or modify a source application."""
from pathlib import Path
import os, re, shutil, json, tempfile, time
from yylogs.runtime_paths import user_workspace,default_workspace
from yylogs.manual_recording import atomic_json
from yylogs.rank_store import import_board
from yylogs.battle_records import load_record, load_record_index
from yylogs.data import Repository

EVENTS=('action-events','buff-events','damage-events','encounter-events','timer-events','sync-events','statistics','settlement-details')
SIDECARS={'manifest.json','packet_snapshot.json','timeline_snapshot.json','packet_index.json','record_meta.json',
          'packet_logs/event-layout.json','packet_logs/manifest.json','packet_logs/battle.json','packet_logs/identities.json'}
SIDECARS.update(f'packet_logs/events/{e}.jsonl{z}' for e in EVENTS for z in ('','.ylz'))
def regular(target,relative,limit):
    file=target
    if target.is_symlink() or target.is_junction():return False
    for part in Path(relative).parts:
        if part in ('.','..') or ':' in part:return False
        file=file/part
        if file.is_symlink() or file.is_junction():return False
    return file.is_file() and file.stat().st_size<=limit and file.resolve().is_relative_to(target.resolve())
def copy_if_missing(root,sub,to,limit=2000000):
    if to.exists() or not regular(root,sub,limit):return False
    to.parent.mkdir(parents=True,exist_ok=True)
    tmp=to.with_suffix('.copying')
    if tmp.exists():return False
    try:
        shutil.copyfile(root/sub,tmp)
        if to.suffix=='.json' and not isinstance(json.loads(tmp.read_text('utf-8-sig')),dict):return False
        tmp.rename(to)
        return True
    finally:tmp.unlink(missing_ok=True)
def stage_battle(battle,store):
    key=battle.name
    if not re.fullmatch(r'battle_[a-f0-9]{24}',key):raise ValueError('无法识别记录号')
    dest=store/key
    if dest.exists():
        if (dest/'manifest.json').read_bytes()!=(battle/'manifest.json').read_bytes():raise ValueError('遇到同名不同内容的记录，已保留原件')
        load_record_index(dest)
        return False
    if not regular(battle,'manifest.json',64000):raise ValueError('缺少战报清单')
    manifest=json.loads((battle/'manifest.json').read_text('utf-8-sig'))
    from yylogs.battle_records import FILES
    required=manifest.get('files')
    if not isinstance(required,dict) or not set(required)<=FILES:raise ValueError('无法识别战报')
    store.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=store,prefix='.import-') as tmp:
        work=Path(tmp)/key
        for name in sorted(SIDECARS|set(required)):
            if not regular(battle,name,260*1024*1024):continue
            (work/name).parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(battle/name,work/name)
        record=load_record(work,defer_labels=True)
        if record['id']!=key or not record.get('members'):raise ValueError('战报不完整')
        load_record_index(work)
        work.rename(dest)
    return True
def transfer(legacy=None,assistant=None,include_boards=True,progress=None):
    local=Path(os.environ['LOCALAPPDATA'])
    home=default_workspace()
    dst=user_workspace()
    src=Path(legacy) if legacy else local/'战鉴'
    if not legacy and regular(src,'storage.json',65536):
        try:
            path=json.loads((src/'storage.json').read_text('utf-8-sig')).get('root')
            if path and Path(path).is_absolute() and not str(path).startswith('\\\\') and Path(path).is_dir():src=Path(path)
        except (OSError,ValueError,TypeError):pass
    if (src/'yylogs_imported').is_dir():src=src.parent
    old=src/'logs_research'
    new=dst/'logs_research'
    if src.resolve()==dst.resolve():raise ValueError('请选择其他战报目录')
    store=Repository(dst).battle_store
    result=dict(copied=0,existed=0,failed=0,prefs=0,ranks=0,dps=0,at=int(time.time()))
    warnings=[]
    def problem(kind,error):
        warnings.append(kind+' · '+type(error).__name__)
        result['failed']+=1
    if old.is_dir():
        folders=sorted((old/'yylogs_imported/battles').glob('battle_*'))
        for n,folder in enumerate(folders):
            if progress:progress(f'校验并复制第 {n+1} / {len(folders)} 场战报')
            try:
                if stage_battle(folder,store):result['copied']+=1
                else:result['existed']+=1
            except Exception as e:problem(f'第 {n+1} 场',e)
        for rel in ('ui_preferences.json','yylogs_imported/record_preferences.json','boss_mechanic_overlay.json'):
            try:result['prefs']+=int(copy_if_missing(old,rel,new/rel))
            except Exception as e:problem('本地设置',e)
        from yylogs.damage_journal import load_journal
        for f in (old/'yylogs_imported/damage_reports').glob('*.json'):
            try:
                if regular(f.parent,f.name,80*1024*1024):
                    load_journal(f)
                    result['copied']+=int(copy_if_missing(f.parent,f.name,new/'yylogs_imported/damage_reports'/f.name,80*1024*1024))
            except Exception as e:problem('伤害战报',e)
    if assistant:
        path=Path(assistant)
        for name in ['meow.ini','status-watch.json','status-observed.json','lens/Zhaoying-map.txt','lens/Zhaoying-points.txt','lens/Zhaoying-position.txt','lens/Zhaoying-health.txt','lens/Meow-view.txt']:
            try:result['prefs']+=int(copy_if_missing(path,name,home/name))
            except Exception as e:problem('浮窗设置',e)
    if include_boards:
        for name,kind in [('cache.json','ranks'),('dps_board.json','dps')]:
            base=local/'YanyunRankBoard2'
            if regular(base,name,12*1024*1024):
                try:result[kind]=import_board(base/name)
                except Exception as e:problem('榜单',e)
    result['warnings']=warnings[:20]
    atomic_json(home/'migration.json',result)
    return result
