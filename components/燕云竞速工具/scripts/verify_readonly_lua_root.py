"""Verify one exact Lua root via constructor-evidenced offsets; no scans.
At most header+one image slot+one 1816-byte allocation. No target writes/calls.
"""
from pathlib import Path
import argparse,ctypes,hashlib,json,sys,datetime
sys.path.insert(0,str(Path(__file__).resolve().parent))
import sample_readonly_lua_exports as common
from probe_process_readonly import ProbeFailure,READ_ACCESS,parse_pe_header
from probe_readonly_without_debug import execute_once
ROOT_SLOT=0x8b43988
BLOCK_BYTES=0x718
SUCCESS='lua_root_structure_verified'
EVIDENCE=common.ROOT/'logs_research/readonly_state_root_slot_20261024/probe_result.json'
EVIDENCE_SHA='9f992aff441516b86ddbc8ac9e56185b389d3309273fb0a3e48d2a8c6e80f0b7'


def qword(data,offset):return int.from_bytes(data[offset:offset+8],'little')
def verify_block(data,allocation,base,image_size):
    if len(data)!=BLOCK_BYTES:raise ProbeFailure('root_size',detail='Incomplete fixed allocation')
    L=allocation+8;g=allocation+0xe0;lo=8;go=0xe0
    checks={'state_gc_tag':data[lo+8]==8,'state_global_pointer':qword(data,lo+0x20)==g,
      'global_mainthread_pointer':qword(data,go+0x108)==L,
      'registry_table_tag':data[go+0x48]==0x45,
      'allocator_code_in_main_image':base<=qword(data,go)<base+image_size}
    if not all(checks.values()):
        exc=ProbeFailure('lua_root_invariants',detail='Constructor-evidenced root invariants failed; no traversal.');exc.checks=checks;raise exc
    return {'allocation':hex(allocation),'lua_state':hex(L),'global_state':hex(g),'checks':checks,
      'state':{'top':hex(qword(data,lo+0x18)),'callinfo':hex(qword(data,lo+0x28)),'stack_candidate':hex(qword(data,lo+0x38))},
      'global':{'allocator_rva':hex(qword(data,go)-base),'registry_table':hex(qword(data,go+0x40)),
       'mainthread':hex(qword(data,go+0x108))},'not_verified':'Current account, game main scripting realm, cached settlement and live table layout.'}


def collect(pid,root,pe,api=None):
    r={'pid':pid,'timestamp':datetime.datetime.now().astimezone().isoformat(),'status':'preflight',
       'scope':'One constructor-evidenced root allocation, no heap scanning or gameplay reads.',
       'maximum_read_calls':3,'maximum_read_bytes':4096+8+BLOCK_BYTES,'read_calls_attempted':0,'bytes_transferred':0,
       'target_writes':False,'injection_or_hook':False,'game_function_calls':False,'automatic_retry':False,
       'heap_scan':False,'targeted_heap_structure_read':False,'raw_memory_persisted':False,'combat_data_collected':False,
       'handle_closed':None,'account_identity':'not inspected'}
    handle=None
    try:
        common.validate_static(pe,root)
        raw=EVIDENCE.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=EVIDENCE_SHA:raise ProbeFailure('evidence_hash')
        source=json.loads(raw.decode('utf-8-sig'))
        slot=next(s for s in source['game_probe']['samples'] if s['label']=='first_state_allocation_slot')
        if source['pid']!=pid or int(slot['rva'],16)!=ROOT_SLOT or not source['game_probe']['handle_closed']:
            raise ProbeFailure('root_evidence',detail='Root evidence mismatch')
        api=api or common.ExactWindowsReadOnly();handle=api.open(pid,READ_ACCESS);r['handle_closed']=False
        image=api.image_path(handle)
        if common.ntpath.normcase(common.ntpath.normpath(image))!=common.ntpath.normcase(common.ntpath.normpath(str(pe.path))):raise ProbeFailure('path_identity')
        base=api.main_module(handle,image);r['main_image_base']=hex(base)
        def read(address,size):
            if r['read_calls_attempted']>=3 or r['bytes_transferred']+size>r['maximum_read_bytes']:raise ProbeFailure('budget')
            r['read_calls_attempted']+=1
            data=api.read_exact(handle,address,size);r['bytes_transferred']+=len(data)
            if len(data)!=size:raise ProbeFailure('short_read')
            return data
        header=read(base,4096)
        if parse_pe_header(header)['page_sha256']!=common.EXPECTED_HEADER_SHA:raise ProbeFailure('header_identity')
        allocation=int.from_bytes(read(base+ROOT_SLOT,8),'little')
        if allocation!=int(slot['qwords'][0]['value'],16) or allocation<0x10000 or allocation>0x7fffffffffff-BLOCK_BYTES or allocation%8:
            raise ProbeFailure('root_pointer_changed',detail='Exact evidenced allocation changed/invalid; no heap read.')
        r['targeted_heap_structure_read']=True
        data=read(allocation,BLOCK_BYTES)
        r['root']=verify_block(data,allocation,base,pe.image_size);r['allocation_sha256']=hashlib.sha256(data).hexdigest();r['status']=SUCCESS
    except ProbeFailure as exc:
        r.update(status='stopped_on_failure',failed_operation=exc.operation,win32_error=exc.code,error_detail=exc.detail)
        if hasattr(exc,'checks'):r['failed_checks']=exc.checks
    except Exception as exc:r.update(status='unexpected_error_no_retry',error_type=type(exc).__name__,error_detail=str(exc))
    finally:
        if handle is not None:
            try:api.close(handle);r['handle_closed']=True
            except Exception as exc:r.update(status='stopped_on_failure',handle_close_error=str(exc))
    return r


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--pid',required=True,type=int);p.add_argument('--game-root',required=True);p.add_argument('--out',required=True,type=Path);args=p.parse_args()
    with args.out.open('x',encoding='utf-8') as f:
        pe=common.PE(Path(args.game_root)/'Engine/Binaries/Win64r/yysls.exe')
        r=execute_once(args.pid,args.game_root,probe_fn=lambda pid,root:collect(pid,root,pe));r['scope']='Disable own debug privilege, verify one exact constructor-derived Lua root; no scan/writes/hooks/calls.'
        json.dump(r,f,ensure_ascii=False,indent=2)
    print(json.dumps({'status':r['status'],'reads':(r.get('game_probe') or {}).get('read_calls_attempted')}))
    return 0 if r['status']==SUCCESS else 2
if __name__=='__main__':raise SystemExit(main())
