"""One evidence-gated connection-cache binding/code check. No message payloads.
Resolve only first C-closure descriptor into selected image; never native state.
"""
from pathlib import Path
import argparse,hashlib,json,sys
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'scripts'),str(ROOT)]
import probe_readonly_native_transport_metadata as t
n=t.n;own=t.own;a=t.a;c=t.c;w=t.w
WRAPPER_RVA=0x1da0050
WRAPPER_SHA='89396c185eac4be3c8cc55e1f6c2993735b86ad07733998c083b1511cb4b6f02'
HELPERS=[('upvalue_to_pointer',0x4e70160,512,'45dc9ea6c58e7079ddcc83e85a6e186b5c5259c8ac59b89f9e46e9b3bdb13008'),
         ('index_to_value',0x4e74280,512,'ce20a45da0c0e077dfa96e2b4b3c960c5eb0331e9811195bc5d55eac252c8806')]
SUCCESS='native_transport_binding_code_only_not_event_capture'

def in_section(pe,rva,size,executable=False):
    return any(sec['rva']<=rva and rva+size<=sec['rva']+sec['virtual_size'] and
               sec['flags']&(0x20000000 if executable else 0x40000000) for sec in pe.sections)

def read_code(s,base,pe,rva,label,decoder,size=512):
    if not in_section(pe,rva,size,True):raise c.ProbeFailure('transport_binding_code_not_selected_text')
    raw=s.read(base+rva,size)
    if s.read(base+rva,size)!=raw:raise c.ProbeFailure('transport_binding_code_changed')
    return dict(label=label,rva=hex(rva),bytes=size,sha256=hashlib.sha256(raw).hexdigest(),code_hex=raw.hex(),analysis=decoder(raw,base+rva,base))

def read_binding(s,method,base,pe,decoder):
    if method.get('tag')!=0x66:raise c.ProbeFailure('transport_binding_expected_cclosure')
    wrapper=read_code(s,base,pe,WRAPPER_RVA,'process_cache_message_wrapper',decoder)
    if wrapper['sha256']!=WRAPPER_SHA:raise c.ProbeFailure('transport_binding_wrapper_changed')
    helpers=[]
    for label,rva,size,sha in HELPERS:
        sample=read_code(s,base,pe,rva,label,decoder,size)
        if sample['sha256']!=sha:raise c.ProbeFailure('transport_binding_helper_changed')
        helpers.append(sample)
    address=int(method['pointer'],16);raw=s.read(address,56)
    if raw[8]!=0x26 or not 1<=raw[16]<=8 or int.from_bytes(raw[32:40],'little')!=base+WRAPPER_RVA:
        raise c.ProbeFailure('transport_binding_closure_layout')
    upvalue=c.lua.value(raw[40:56])
    if upvalue.get('tag')!=2:raise c.ProbeFailure('transport_binding_first_capture_not_lightuserdata')
    ptr=int(upvalue['pointer'],16);rva=ptr-base
    if not in_section(pe,rva,16):raise c.ProbeFailure('transport_binding_descriptor_outside_image')
    descriptor=s.read(ptr,16);callback=int.from_bytes(descriptor[8:16],'little');callback_rva=callback-base
    sample=read_code(s,base,pe,callback_rva,'process_cache_message_callback',decoder)
    if s.read(address,56)!=raw or s.read(ptr,16)!=descriptor:raise c.ProbeFailure('transport_binding_metadata_changed')
    return dict(wrapper=wrapper,helpers=helpers,closure_upvalue_count=raw[16],first_capture_tag=upvalue['tag'],
        descriptor_rva=hex(rva),descriptor_sha256=hashlib.sha256(descriptor).hexdigest(),callback=sample,
        native_instance_payload_read=False,message_payload_read=False,game_function_called=False,
        native_cache_lifetime_verified=False,lossless_capture_verified=False)

def inspect_context(s,ctx,pe,decoder):
    base=s.api.main_module(s.handle,str(pe.path));klass,trail=t.raw_path(s,ctx['globals'],t.CLASS_PATH,ctx['seed'])
    chain=t.class_method_chain(s,klass,ctx['seed'],base,pe.image_size);method=chain.pop('method',None)
    result=dict(class_trail=trail,class_chain=chain);s.report['transport_binding_partial']=result
    if method is None:raise c.ProbeFailure('transport_binding_named_method_not_found')
    result['binding']=read_binding(s,method,base,pe,decoder)
    return dict(status=SUCCESS,own_entity_id=ctx['entity_id'],metadata=result,
        combat_payload_read=False,session_or_key_material_read=False,lossless_capture_verified=False,next_combat_test_ready=False)

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--pid',type=int,required=True);ap.add_argument('--game-root',required=True);ap.add_argument('--out',type=Path,required=True);args=ap.parse_args()
    if args.out.exists():raise FileExistsError('Never overwrite evidence')
    config=json.loads((args.out.parent/'launch_config.json').read_text(encoding='utf-8-sig'))
    if config.get('inspect_native_transport_binding') is not True:raise ValueError('explicit_binding_scope')
    pe=c.common.PE(Path(args.game_root)/'Engine/Binaries/Win64r/yysls.exe');plan=own.identity.load_plan();decoder=c.common.make_decoder()
    original=own.Session;own.Session=n.GuardedSession
    try:
        report=n.execute_once(args.pid,args.game_root,probe_fn=lambda pid,root:own.collect(pid,root,pe,config,plan,api=n.CodeAPI(),inspector=lambda s,ctx:inspect_context(s,ctx,pe,decoder)))
    finally:own.Session=original
    report['scope']='One verified method C-closure/static descriptor/code check. No native instance payload, messages, keys, target calls, injection, hook, scans or retry.'
    with args.out.open('x',encoding='utf-8') as f:json.dump(report,f,ensure_ascii=False,indent=2,allow_nan=False)
    print(json.dumps({'status':report['status'],'combat_payload_read':False}))
    return 0 if report['status']==own.SUCCESS else 2
if __name__=='__main__':raise SystemExit(main())
