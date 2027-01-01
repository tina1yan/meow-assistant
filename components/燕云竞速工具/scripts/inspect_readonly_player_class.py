"""Inspect only known player object's class __index slot; never execute it."""
from pathlib import Path
import sys,argparse,json,datetime
sys.path.insert(0,str(Path(__file__).resolve().parent))
import inspect_readonly_lua_globals as lua
import verify_readonly_lua_root as rootmod
from probe_readonly_without_debug import execute_once
from probe_process_readonly import ProbeFailure,READ_ACCESS,parse_pe_header
common=lua.common
SUCCESS='player_index_function_inspected'


def attach(pid,root,pe,api,r):
 common.validate_static(pe,root);handle=api.open(pid,READ_ACCESS);r['handle_closed']=False
 return handle

def locate(s,base,pe,r):
 if parse_pe_header(s.read(base,4096))['page_sha256']!=common.EXPECTED_HEADER_SHA:raise ProbeFailure('header_identity')
 allocation=int.from_bytes(s.read(base+rootmod.ROOT_SLOT,8),'little');b=s.read(allocation,rootmod.BLOCK_BYTES)
 r['root']=rootmod.verify_block(b,allocation,base,pe.image_size);seed=int.from_bytes(b[0xe0+0x60:0xe0+0x64],'little')
 registry=int.from_bytes(b[0xe0+0x40:0xe0+0x48],'little');reg=s.table(registry)
 if reg['alimit']<2:raise ProbeFailure('registry_globals')
 gv=lua.value(s.read(reg['array']+16,16))
 if gv['type']!='table':raise ProbeFailure('globals_type')
 globals_ptr=int(gv['pointer'],16);G=s.lookup(globals_ptr,'G',seed)
 if G['type']!='table':raise ProbeFailure('game_globals_type')
 player=s.lookup(int(G['pointer'],16),'main_player',seed)
 return seed,globals_ptr,G,player


def collect(pid,root,pe,api=None):
 r={'pid':pid,'timestamp':datetime.datetime.now().astimezone().isoformat(),'status':'preflight','read_calls_attempted':0,'requested_bytes':0,'bytes_transferred':0,'maximum_read_bytes':lua.MAX_BYTES,'maximum_read_calls':lua.MAX_CALLS,'handle_closed':None,'target_writes':False,'injection_or_hook':False,'game_function_calls':False,'heap_scan':False,'automatic_retry':False,'combat_data_collected':False}
 handle=None
 try:
  api=api or common.ExactWindowsReadOnly();handle=attach(pid,root,pe,api,r)
  image=api.image_path(handle)
  if common.ntpath.normcase(common.ntpath.normpath(image))!=common.ntpath.normcase(common.ntpath.normpath(str(pe.path))):raise ProbeFailure('path_identity')
  base=api.main_module(handle,image);r['main_image_base']=hex(base);s=lua.Session(api,handle,r)
  seed,globals_ptr,G,player=locate(s,base,pe,r);r['player']=player
  if player.get('tag')!=0x4c:raise ProbeFailure('custom_player_type')
  pidval=s.lookup(int(G['pointer'],16),'main_player_id',seed)
  if pidval['type']=='string':r['main_player_entity_id']=s.string(int(pidval['pointer'],16))
  addr=int(player['pointer'],16);obj=s.read(addr,32)
  if obj[8]!=12:raise ProbeFailure('custom_player_gc_tag')
  klass=int.from_bytes(obj[16:24],'little');r['class_pointer']=hex(klass)
  chain=[];seen=set();slot={'type':'nil'}
  for _ in range(32):
   if klass in seen:raise ProbeFailure('class_inheritance_cycle')
   seen.add(klass)
   slot=lua.value(s.read(klass+0x88,16));baseclass=lua.value(s.read(klass+0x28,16))
   chain.append({'class':hex(klass),'index':slot,'base':baseclass})
   if slot['type']!='nil' or baseclass['type']=='nil':break
   klass=int(baseclass['pointer'],16)
  r['class_chain']=chain;r['index_metamethod']=slot
  if slot['type']!='function':raise ProbeFailure('custom_index_function_missing')
  if slot['tag']==0x16:fn=int(slot['pointer'],16)
  elif slot['tag']==0x66:
   closure=s.read(int(slot['pointer'],16),40)
   if closure[8]!=0x26:raise ProbeFailure('c_closure_tag')
   fn=int.from_bytes(closure[32:40],'little')
  else:raise ProbeFailure('unsupported_index_closure',detail='No remote execution fallback')
  if not base<=fn<base+pe.image_size:raise ProbeFailure('index_outside_main_image')
  r['index_function_rva']=hex(fn-base)
  pidval=s.lookup(int(G['pointer'],16),'main_player_id',seed)
  if pidval['type']=='string':r['main_player_entity_id']=s.string(int(pidval['pointer'],16))
  r['status']=SUCCESS
 except ProbeFailure as exc:r.update(status='stopped_on_failure',failed_operation=exc.operation,win32_error=exc.code,error_detail=exc.detail)
 except Exception as exc:r.update(status='unexpected_error_no_retry',error_type=type(exc).__name__,error_detail=str(exc))
 finally:
  if handle is not None:
   try:api.close(handle);r['handle_closed']=True
   except Exception as exc:r.update(status='stopped_on_failure',handle_close_error=str(exc))
 return r

def main():
 p=argparse.ArgumentParser();p.add_argument('--pid',required=True,type=int);p.add_argument('--game-root',required=True);p.add_argument('--out',required=True,type=Path);args=p.parse_args()
 with args.out.open('x',encoding='utf-8') as output:
  pe=common.PE(Path(args.game_root)/'Engine/Binaries/Win64r/yysls.exe');r=execute_once(args.pid,args.game_root,probe_fn=lambda pid,root:collect(pid,root,pe));r['scope']='Own debug disabled, exact player class __index metadata only; never execute metamethod.';json.dump(r,output,ensure_ascii=False,indent=2)
 print(json.dumps({'status':r['status']}));return 0 if r['status']==SUCCESS else 2
if __name__=='__main__':raise SystemExit(main())
