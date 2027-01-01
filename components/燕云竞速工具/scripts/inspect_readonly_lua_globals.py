"""Exact named Lua table lookups via verified engine layout; bounded reads.
No heap search, function execution, writes, injection, or network capture.
"""
from pathlib import Path
import sys,argparse,datetime,json,hashlib,struct
sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_readonly_lua_root as rootmod
import sample_readonly_lua_exports as common
from probe_process_readonly import ProbeFailure,READ_ACCESS,parse_pe_header
from probe_readonly_without_debug import execute_once
MAX_BYTES=524288;MAX_CALLS=4096
SUCCESS='named_lua_globals_inspected'
PATHS=[('_G',),('G',),('MEngine',),('global',),('package','loaded','hexm.client.G'),('G','player'),('G','player_avatar'),('G','local_avatar'),('G','get_player_avatar'),('G','get_player'),('global','player'),('G','entities')]


def valid_pointer(p,size=1):
    if not isinstance(p,int) or p<0x10000 or p>0x7fffffffffff-size:raise ProbeFailure('pointer_range',detail='Invalid derived pointer; no read.')


def lua_hash(text,seed):
    data=text.encode('utf-8');h=(seed^len(data))&0xffffffff
    for c in reversed(data):h=(h^(((h<<5)+(h>>2)+c)&0xffffffff))&0xffffffff
    return h


def value(data):
    tag=data[8];raw=int.from_bytes(data[:8],'little');kind=tag&15
    if kind==0:return {'type':'nil','tag':tag}
    if kind==1:return {'type':'boolean','tag':tag,'value':bool(tag&16)}
    if kind==3:return {'type':'integer' if tag==3 else 'number','tag':tag,'value':int.from_bytes(data[:8],'little',signed=True) if tag==3 else struct.unpack('<d',data[:8])[0]}
    return {'type':{2:'lightuserdata',4:'string',5:'table',6:'function',7:'userdata',8:'thread'}.get(kind,'unknown'),'tag':tag,'pointer':hex(raw)}


class Session:
    def __init__(self,api,handle,report,*,max_calls=None,max_bytes=None):
        # Defaults preserve finite diagnostic/HP limits. A separate Boss Buff
        # session may explicitly pass its independently bounded sample budget.
        self.max_calls=MAX_CALLS if max_calls is None else max_calls
        self.max_bytes=MAX_BYTES if max_bytes is None else max_bytes
        if any(type(v) is not int or v<=0 for v in (self.max_calls,self.max_bytes)):
            raise ValueError('invalid_named_lookup_limits')
        self.api,self.handle,self.report=api,handle,report;self.cache={}
    def read(self,address,size):
        valid_pointer(address,size)
        if self.report['read_calls_attempted']>=self.max_calls or self.report['requested_bytes']+size>self.max_bytes:raise ProbeFailure('read_budget',detail='Finite named-lookup budget exhausted; stop.')
        self.report['read_calls_attempted']+=1;self.report['requested_bytes']+=size
        try:data=self.api.read_exact(self.handle,address,size)
        except ProbeFailure as exc:
            self.report['bytes_transferred']+=getattr(exc,'transferred_bytes',0);raise
        self.report['bytes_transferred']+=len(data)
        if len(data)!=size:raise ProbeFailure('short_read',detail='Short read; no retry.')
        return data
    def table(self,address):
        valid_pointer(address,64);b=self.read(address,64)
        if b[8]!=5 or b[17]>24:raise ProbeFailure('table_layout',detail='GC tag/node exponent mismatch.')
        return {'address':address,'array':int.from_bytes(b[24:32],'little'),'nodes':int.from_bytes(b[32:40],'little'),'alimit':int.from_bytes(b[20:24],'little'),'lognodes':b[17],'metatable':int.from_bytes(b[48:56],'little')}
    def string(self,address,expected=None):
        valid_pointer(address,32);b=self.read(address,32)
        if b[8] not in (4,20):raise ProbeFailure('string_tag',detail='String GC tag mismatch')
        length=b[17] if b[8]==4 else int.from_bytes(b[24:32],'little')
        if length>256:raise ProbeFailure('string_length',detail='Named-lookup string bound exceeded')
        if expected is not None and length!=len(expected.encode('utf-8')):return None
        text=self.read(address+32,length+1)
        if text[-1]!=0:raise ProbeFailure('string_terminator')
        return text[:-1].decode('utf-8','strict')
    def lookup(self,address,key,seed):
        table=self.table(address);count=1<<table['lognodes'];index=lua_hash(key,seed)&(count-1);seen=set()
        for _ in range(128):
            if index in seen or not 0<=index<count:raise ProbeFailure('table_chain',detail='Invalid/cyclic collision chain')
            seen.add(index);node=self.read(table['nodes']+index*24,24)
            if node[9] in (0x44,0x54):
                ptr=int.from_bytes(node[16:24],'little')
                if self.string(ptr,key)==key:return value(node)
            delta=int.from_bytes(node[12:16],'little',signed=True)
            if not delta:return {'type':'missing','lookup':'raw_only_no_metatable_execution'}
            index+=delta
        raise ProbeFailure('table_chain_budget')


def inspect(pid,root,pe,api=None):
    r={'pid':pid,'timestamp':datetime.datetime.now().astimezone().isoformat(),'status':'preflight','scope':'Exact allowlisted global table paths only; no heap scan or user data enumeration.',
      'maximum_read_calls':MAX_CALLS,'maximum_read_bytes':MAX_BYTES,'read_calls_attempted':0,'requested_bytes':0,'bytes_transferred':0,'paths':[],
      'handle_closed':None,'target_writes':False,'injection_or_hook':False,'game_function_calls':False,'automatic_retry':False,'heap_scan':False,'combat_data_collected':False,'account_identity':'not inspected'}
    handle=None
    try:
        common.validate_static(pe,root);api=api or common.ExactWindowsReadOnly();handle=api.open(pid,READ_ACCESS);r['handle_closed']=False
        image=api.image_path(handle)
        if common.ntpath.normcase(common.ntpath.normpath(image))!=common.ntpath.normcase(common.ntpath.normpath(str(pe.path))):raise ProbeFailure('path_identity')
        base=api.main_module(handle,image);r['main_image_base']=hex(base);s=Session(api,handle,r)
        if parse_pe_header(s.read(base,4096))['page_sha256']!=common.EXPECTED_HEADER_SHA:raise ProbeFailure('header_identity')
        allocation=int.from_bytes(s.read(base+rootmod.ROOT_SLOT,8),'little');valid_pointer(allocation,rootmod.BLOCK_BYTES)
        b=s.read(allocation,rootmod.BLOCK_BYTES);r['root']=rootmod.verify_block(b,allocation,base,pe.image_size)
        g=0xe0;seed=int.from_bytes(b[g+0x60:g+0x64],'little');registry=int.from_bytes(b[g+0x40:g+0x48],'little')
        table=s.table(registry)
        if table['alimit']<2:raise ProbeFailure('registry_globals',detail='Registry array lacks globals index 2')
        globals_value=value(s.read(table['array']+16,16))
        if globals_value['type']!='table':raise ProbeFailure('registry_globals',detail='Registry globals index is not a table')
        globals_pointer=int(globals_value['pointer'],16);r['globals_table']=hex(globals_pointer)
        for path in PATHS:
            current={'type':'table','pointer':hex(globals_pointer)};trail=[]
            for key in path:
                if current['type']!='table':break
                current=s.lookup(int(current['pointer'],16),key,seed);trail.append({'key':key,'result':current})
            r['paths'].append({'path':list(path),'result':current,'resolved_components':len(trail),'trail':trail})
        r['status']=SUCCESS
    except ProbeFailure as exc:r.update(status='stopped_on_failure',failed_operation=exc.operation,win32_error=exc.code,error_detail=exc.detail)
    except Exception as exc:r.update(status='unexpected_error_no_retry',error_type=type(exc).__name__,error_detail=str(exc))
    finally:
        if handle is not None:
            try:api.close(handle);r['handle_closed']=True
            except Exception as exc:r.update(status='stopped_on_failure',handle_close_error=str(exc))
    return r


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--pid',required=True,type=int);p.add_argument('--game-root',required=True);p.add_argument('--out',required=True,type=Path);args=p.parse_args()
    with args.out.open('x',encoding='utf-8') as f:
        pe=common.PE(Path(args.game_root)/'Engine/Binaries/Win64r/yysls.exe');r=execute_once(args.pid,args.game_root,probe_fn=lambda pid,root:inspect(pid,root,pe));r['scope']='Own debug disabled; finite exact named Lua table lookups, no writes/hooks/game calls.';json.dump(r,f,ensure_ascii=False,indent=2)
    print(json.dumps({'status':r['status'],'reads':(r.get('game_probe') or {}).get('read_calls_attempted')}))
    return 0 if r['status']==SUCCESS else 2
if __name__=='__main__':raise SystemExit(main())
