"""One finite named connection-cache METHOD metadata check, never reads message payloads.
Only already-loaded class metadata, bounded parents and native code; no credentials,
network sessions, message buffers, native calls, injection, hook or scans.
"""
from pathlib import Path
import argparse,hashlib,json,sys
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'scripts'),str(ROOT)]
import probe_readonly_native_receive_metadata as n
own=n.own;a=n.a;c=n.c;w=n.w
METHOD='process_cache_message'
MAX_CLASSES=8
CLASS_PATH=('package','loaded','client.AsioGateClient','AsioGateClient')
SUCCESS='transport_cache_method_metadata_only_not_event_capture'

def raw_path(s,globals_address,path,seed):
    value={'type':'table','tag':0x45,'pointer':hex(globals_address)};trail=[]
    for key in path:
        if value.get('type')!='table' and value.get('tag') not in (0x4a,0x5a,0x4b):
            return {'type':'missing'},trail+[dict(key=key,status='unsupported_raw_container_not_followed')]
        value=a.optional(s,value,key,seed);trail.append(dict(key=key,type=value.get('type'),tag=value.get('tag')))
        if not a.exists(value):break
    return value,trail

def class_method_chain(s,value,seed,base,image_size):
    rows=[];seen=set()
    if not a.exists(value):return dict(rows=rows,status='class_missing_no_fallback')
    for _ in range(MAX_CLASSES):
        if value.get('tag')!=0x4b:
            return dict(rows=rows,status='unsupported_parent_metadata_not_followed',tag=value.get('tag'))
        address=int(value['pointer'],16)
        if address in seen:raise c.ProbeFailure('transport_class_cycle')
        seen.add(address);raw=s.read(address,72)
        if raw[8]!=11 or raw[64]!=0x5a:raise c.ProbeFailure('transport_class_layout')
        name=c.lua.value(raw[24:40])
        if name.get('type')!='string':raise c.ProbeFailure('transport_class_name_type')
        method=s.map_lookup(int.from_bytes(raw[56:64],'little'),METHOD,seed)
        row=dict(class_name=w.scalar(s,name),method_type=method.get('type'),method_tag=method.get('tag'))
        identity=n.native_identity(s,method,base,image_size);row['method_identity']=identity
        if s.read(address,72)!=raw:raise c.ProbeFailure('transport_class_metadata_changed')
        rows.append(row)
        if a.exists(method):
            return dict(rows=rows,status='method_found_metadata_only',method=method)
        parent=c.lua.value(raw[40:56])
        if parent.get('type')=='nil':return dict(rows=rows,status='method_not_in_checked_class_chain')
        value=parent
    raise c.ProbeFailure('transport_class_chain_bound')

def inspect_context(s,ctx,pe,decoder):
    base=s.api.main_module(s.handle,str(pe.path));seed=ctx['seed'];result={}
    s.report['transport_metadata_partial']=result
    klass,trail=raw_path(s,ctx['globals'],CLASS_PATH,seed);result['class_trail']=trail
    chain=class_method_chain(s,klass,seed,base,pe.image_size);method=chain.pop('method',None);result['class_chain']=chain
    if method is not None:
        identity=n.native_identity(s,method,base,pe.image_size)
        if identity['status']=='native_entry_identity_only':
            rva=int(identity['rva'],16)
            if not any(x['name']=='.text' and x['flags']&0x20000000 and x['rva']<=rva and rva+n.CODE_BYTES<=x['rva']+x['virtual_size'] for x in pe.sections):
                raise c.ProbeFailure('transport_method_code_not_text')
            data=s.read(base+rva,n.CODE_BYTES)
            if s.read(base+rva,n.CODE_BYTES)!=data:raise c.ProbeFailure('transport_method_code_changed')
            result['sample']=dict(label=METHOD,rva=hex(rva),bytes=len(data),sha256=hashlib.sha256(data).hexdigest(),code_hex=data.hex(),analysis=decoder(data,base+rva,base))
    return dict(status=SUCCESS,own_entity_id=ctx['entity_id'],metadata=result,
        message_payload_read=False,session_or_key_material_read=False,
        native_cache_identity_verified=False,native_cache_lifetime_verified=False,
        lossless_capture_verified=False,next_combat_test_ready=False)

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--pid',type=int,required=True);ap.add_argument('--game-root',required=True);ap.add_argument('--out',type=Path,required=True);args=ap.parse_args()
    if args.out.exists():raise FileExistsError('Never overwrite raw evidence')
    config=json.loads((args.out.parent/'launch_config.json').read_text(encoding='utf-8-sig'))
    if config.get('inspect_native_transport_metadata') is not True:raise ValueError('explicit_transport_metadata_scope')
    pe=c.common.PE(Path(args.game_root)/'Engine/Binaries/Win64r/yysls.exe');plan=own.identity.load_plan();decoder=c.common.make_decoder()
    original=own.Session;own.Session=n.GuardedSession
    try:
        report=n.execute_once(args.pid,args.game_root,probe_fn=lambda pid,root:own.collect(pid,root,pe,config,plan,api=n.CodeAPI(),inspector=lambda s,ctx:inspect_context(s,ctx,pe,decoder)))
    finally:own.Session=original
    report['scope']='One exact loaded-class method/parent/code check; no messages, sessions, keys, heap scan, target call/write, hook, injection or retry.'
    with args.out.open('x',encoding='utf-8') as f:json.dump(report,f,ensure_ascii=False,indent=2,allow_nan=False)
    print(json.dumps({'status':report['status'],'combat_payload_read':False}))
    return 0 if report['status']==own.SUCCESS else 2
if __name__=='__main__':raise SystemExit(main())
