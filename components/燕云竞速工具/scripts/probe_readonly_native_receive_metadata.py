"""One finite named-native-code diagnostic; NOT combat or buffer acquisition.
No target calls/writes, scanning, stack inspection, debug enabling or retry.
"""
from pathlib import Path
import argparse, hashlib, json, sys
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'scripts'),str(ROOT)]
import probe_readonly_own_skill_metadata as own
from readonly_range_guard import ReadableRangeMixin
from probe_readonly_without_debug import execute_once
c,a,w=own.c,own.a,own.w
TARGETS=(('package','loaded','cmsgpack','unpack'),('listlib','iterunpack'),
         ('listlib','unpack'),('listlib','makesize'),('asiocore','rpc_arg_list'),
         ('asiocore','rpc_method'),('list',))
CODE_BYTES=512
MAX_NATIVE_SAMPLES=7
SUCCESS='named_native_receive_metadata_only'

class CodeAPI(ReadableRangeMixin,c.common.ExactWindowsReadOnly): pass

class GuardedSession(own.Session):
    def read(self,address,size):
        self.api.query_readable(self.handle,address,size)
        return super().read(address,size)

def native_identity(s,value,image_base,image_size):
    """Only known light-C-function / CClosure layouts. Never call target."""
    tag=value.get('tag')
    if tag==0x16:
        pointer=int(value['pointer'],16); closure=None
    elif tag==0x66:
        address=int(value['pointer'],16); closure=s.read(address,40)
        if closure[8]!=0x26 or closure[16]>8:raise c.ProbeFailure('native_receive_cclosure_layout')
        pointer=int.from_bytes(closure[32:40],'little')
        if s.read(address,40)!=closure:raise c.ProbeFailure('native_receive_closure_changed')
    else:
        return dict(status='not_native_function_no_fallback',tag=tag,type=value.get('type'))
    if not image_base<=pointer<image_base+image_size:
        raise c.ProbeFailure('native_receive_function_outside_selected_image')
    return dict(status='native_entry_identity_only',rva=hex(pointer-image_base),
                closure_verified=closure is not None,game_function_called=False)

def inspect_context(s,ctx,pe,decoder):
    seed=ctx['seed'];base=s.api.main_module(s.handle,str(pe.path));results=[]
    s.report['native_receive_partial_targets']=results
    for path in TARGETS:
        current={'type':'table','tag':0x45,'pointer':hex(ctx['globals'])}
        trail=[]
        for key in path:
            if current.get('type')!='table' and current.get('tag') not in (0x4a,0x5a):
                trail.append(dict(key=key,status='non_raw_container_not_followed'));current={'type':'missing'};break
            current=a.optional(s,current,key,seed)
            trail.append(dict(key=key,type=current.get('type'),tag=current.get('tag')))
            if not a.exists(current):break
        result=dict(path=list(path),trail=trail,identity=native_identity(s,current,base,pe.image_size))
        if result['identity']['status']=='native_entry_identity_only':
            rva=int(result['identity']['rva'],16)
            if not any(x['name']=='.text' and x['flags']&0x20000000 and x['rva']<=rva and rva+CODE_BYTES<=x['rva']+x['virtual_size'] for x in pe.sections):
                raise c.ProbeFailure('native_receive_code_not_text')
            data=s.read(base+rva,CODE_BYTES)
            if s.read(base+rva,CODE_BYTES)!=data:raise c.ProbeFailure('native_receive_code_changed')
            result['sample']=dict(rva=hex(rva),bytes=CODE_BYTES,sha256=hashlib.sha256(data).hexdigest(),
                                 code_hex=data.hex(),analysis=decoder(data,base+rva,base))
        results.append(result)
        if len([r for r in results if 'sample' in r])>MAX_NATIVE_SAMPLES:
            raise c.ProbeFailure('native_receive_sample_budget')
    return dict(status=SUCCESS,own_entity_id=ctx['entity_id'],targets=results,
                purpose='Locate exact named parser/list/descriptor native entries; no event data read',
                native_buffer_ownership_verified=False,native_buffer_lifetime_verified=False,
                lossless_capture_verified=False,combat_payload_read=False)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pid',required=True,type=int);parser.add_argument('--game-root',required=True)
    parser.add_argument('--out',required=True,type=Path);args=parser.parse_args()
    if args.out.exists():raise FileExistsError('Never overwrite original evidence')
    config=json.loads((args.out.parent/'launch_config.json').read_text(encoding='utf-8-sig'))
    if config.get('inspect_native_receive_metadata') is not True:raise ValueError('explicit_native_metadata_scope')
    pe=c.common.PE(Path(args.game_root)/'Engine/Binaries/Win64r/yysls.exe')
    plan=own.identity.load_plan();decoder=c.common.make_decoder()
    # Own collect verifies image, creation ticks and own actor; guarded read checks every exact range.
    original=own.Session;own.Session=GuardedSession
    try:
        report=execute_once(args.pid,args.game_root,probe_fn=lambda pid,root:
            own.collect(pid,root,pe,config,plan,api=CodeAPI(),
                        inspector=lambda s,ctx:inspect_context(s,ctx,pe,decoder)))
    finally:own.Session=original
    report['scope']='One finite exact-name native code identity check; no combat payload, heap scan, target call, hook, injection or retry.'
    with args.out.open('x',encoding='utf-8') as f:json.dump(report,f,ensure_ascii=False,indent=2,allow_nan=False)
    print(json.dumps({'status':report['status'],'combat_payload_read':False}))
    return 0 if report['status']==own.SUCCESS else 2

if __name__=='__main__':raise SystemExit(main())
