"""Watch an explicit folder of already exported files. All originals stay in place."""
import json, os, time, hashlib
from pathlib import Path
from yylogs.manual_recording import atomic_json
from yylogs.battle_records import import_file, store_path
from yylogs.rank_store import import_board
from yylogs.runtime_paths import default_workspace

def settings(workspace):
    path=Path(workspace)/'inbox.json'
    try:
        value=json.loads(path.read_text('utf8'))
        if not isinstance(value,dict):raise ValueError()
    except (OSError,ValueError):value={}
    root=value.get('folder') or str(Path(workspace)/'收件夹')
    if not isinstance(root,str) or not Path(root).is_absolute() or root.startswith('\\\\'):root=str(Path(workspace)/'收件夹')
    return Path(root),value.get('auto',True) is True

def set_folder(workspace,folder,auto):
    folder=Path(folder).resolve()
    if not folder.is_dir() or folder.is_junction() or folder.is_symlink() or str(folder).startswith('\\\\') or folder==Path(folder.anchor):
        raise ValueError('请选择本地普通文件夹')
    if folder.is_relative_to(store_path(workspace).parent) or folder.is_relative_to(Path(__file__).resolve().parents[1]):
        raise ValueError('请选择战报库和程序目录以外的文件夹')
    atomic_json(Path(workspace)/'inbox.json',dict(folder=str(folder),auto=bool(auto)))

class Inbox:
    def __init__(self,workspace):
        self.workspace=Path(workspace)
        (self.workspace/'收件夹').mkdir(exist_ok=True)
        self.index=self.workspace/'received.json'
        try:
            self.seen=json.loads(self.index.read_text('utf8'))
            if not isinstance(self.seen,dict):self.seen={}
        except (OSError,ValueError):self.seen={}
        self.last={}
        self.bad={}
        self.path,self.auto=settings(self.workspace)

    def scan(self,manual=False):
        path,self.auto=settings(self.workspace)
        if not manual and not self.auto:return dict(hold=False)
        if not path.is_dir() or path.is_junction() or path.is_symlink():raise ValueError('收件夹不可用，请选择有效位置')
        current={}
        result=dict(ids=[],ranks=0,errors=0,skipped=0,hold=False)
        touched=False
        n=0
        for file in path.iterdir():
            if file.suffix.lower() not in ('.yylogs','.json','.zip','.csv') or file.name.startswith(('.', '~')) or file.name.lower()=='live.json':continue
            try:
                if not file.is_file() or file.is_symlink() or file.is_junction():continue
                stat=file.stat()
                sig=[stat.st_size,stat.st_mtime_ns]
                name=hashlib.sha256(str(file).casefold().encode()).hexdigest()
                current[name]=sig
                if self.seen.get(name)==sig:
                    result['skipped']+=1
                    continue
                if not manual and self.bad.get(name)==sig:continue
                if n>=5 or (not manual and self.last.get(name)!=sig):
                    result['hold']=True
                    continue
                if not stat.st_size or stat.st_size>256*1024*1024:raise ValueError('战报大小超限或文件为空')
                n+=1
                is_board=file.suffix.lower()=='.csv'
                if file.suffix.lower()=='.json' and stat.st_size<=12*1024*1024:
                    obj=json.loads(file.read_text('utf-8-sig'))
                    is_board=isinstance(obj,dict) and (('ranks' in obj and 'periods' in obj) or ('rows' in obj and 'boss' in obj))
                if is_board:
                    result['ranks']+=import_board(file)
                else:
                    rec=import_file(file,store_path(self.workspace))
                    result['ids'].append(rec['id'])
                if sig!=[file.stat().st_size,file.stat().st_mtime_ns]:
                    result['hold']=True;continue
                touched=True
                self.seen[name]=sig
                self.bad.pop(name,None)
            except Exception as exc:
                if 'name' in locals() and name in current:self.bad[name]=current[name]
                result['errors']+=1
                result['last_error']=file.name[:60]+' · '+(str(exc)[:64] if isinstance(exc,ValueError) else '格式或内容校验未通过')
        self.last=current
        self.path=path
        if touched:
            self.seen=dict(list(self.seen.items())[-10000:])
            atomic_json(self.index,self.seen)
        return result
