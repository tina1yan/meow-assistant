"""Evidence-pinned prototype readiness, NOT a materializer or decoder.
Never treat prototype+0x30 as a pointer until the engine readiness byte is1.
No native function is invoked, and uninitialized metadata is never expanded.
"""
from pathlib import Path
import hashlib,json
from probe_process_readonly import ProbeFailure
ROOT=Path(__file__).resolve().parents[1]
EVIDENCE=ROOT/"logs_research/pve_realtime_skill_source_0356083817_20261025/prototype_readiness_code_041211_pid13172_once/probe_result.json"
EVIDENCE_SHA="89bbf772fe4527efc148a4176c96fd6cb2cded00279eb24087dc03d5ee473bb6"
ROUTINE_RVA=0x4ec0fc0
ROUTINE_SIZE=512
ROUTINE_SHA='786bfa738de3ecd2fcbdc669c557913d591259f133f68ac5cf825e145b1199b4'
CHECKS={
 '0x4ec0fc6':('cmp','byte ptr [rdx + 0x18], 0'),
 '0x4ec0fca':('mov','rbx, rdx'),
 '0x4ec0fcd':('jne','0x144ec1003'),
 '0x4ec0fcf':('movsxd','rax, dword ptr [rdx + 0x34]'),
 '0x4ec0fd6':('movsxd','r9, dword ptr [rdx + 0x30]'),
 '0x4ec0fda':('mov','rdx, qword ptr [rdx + 0x40]'),
 '0x4ec0fde':('add','rdx, 0x20'),
 '0x4ec0fef':('call','qword ptr [rip + 0x3c8299b]'),
 '0x4ec0ff5':('mov','rax, qword ptr [rbx + 0x30]'),
 '0x4ec0ff9':('mov','rax, qword ptr [rax + 0x18]'),
 '0x4ec1003':('mov','rax, qword ptr [rdx + 0x30]'),
 '0x4ec1007':('mov','rax, qword ptr [rax + 0x18]'),
}

def compare_engine_evidence(report):
    if report.get('status')!='fixed_image_ranges_complete':return ['incomplete_engine_sample']
    game=report.get('game_probe') or {}
    if not game.get('handle_closed') or game.get('game_function_calls') is not False:return ['unsafe_or_open_sample']
    samples=[x for x in game.get('samples',[]) if x.get('rva')==hex(ROUTINE_RVA)]
    if len(samples)!=1:return ['routine_sample_not_unique']
    sample=samples[0]
    if sample.get('bytes')!=ROUTINE_SIZE or sample.get('sha256')!=ROUTINE_SHA:return ['routine_identity']
    instructions=sample.get('analysis',{}).get('instructions',[])
    for rva,expected in CHECKS.items():
        actual=[(x['mnemonic'],x['operands']) for x in instructions if x['rva']==rva]
        if actual!=[expected]:return ['readiness_instruction:'+rva]
    return []

def verify_engine_evidence():
    raw=EVIDENCE.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=EVIDENCE_SHA:raise ProbeFailure('prototype_readiness_evidence_changed')
    issues=compare_engine_evidence(json.loads(raw))
    if issues:raise ProbeFailure('prototype_readiness_evidence',detail=str(issues))
    return dict(passed=True,readiness_byte=0x18,unready_slot_0x30='signed32_input_not_pointer',
                ready_slot_0x30='metadata_pointer',game_function_called=False)

def metadata_state(header):
    if len(header)!=72 or header[8]!=14:raise ProbeFailure('prototype_readiness_header')
    flag=header[0x18]
    if flag==0:
        return dict(status='unmaterialized_not_followed',readiness_byte=0,metadata_pointer_available=False,
                    encoded_input_0x30=int.from_bytes(header[0x30:0x34],'little',signed=True),
                    encoded_input_0x34=int.from_bytes(header[0x34:0x38],'little',signed=True),
                    game_function_called=False)
    if flag!=1:raise ProbeFailure('prototype_readiness_unknown_state')
    pointer=int.from_bytes(header[0x30:0x38],'little')
    if pointer<0x10000 or pointer>=0x800000000000 or pointer%8:raise ProbeFailure('prototype_readiness_pointer')
    return dict(status='metadata_materialized_body_not_yet_verified',readiness_byte=1,
                metadata_pointer_available=True,metadata_pointer=pointer,game_function_called=False)

def require_materialized(header):
    state=metadata_state(header)
    if not state['metadata_pointer_available']:
        raise ProbeFailure('prototype_metadata_unmaterialized',detail='Engine uses two signed32 inputs here until readiness byte+0x18 is1. No source/metadata read, game call or retry.')
    return state['metadata_pointer']

def verify_live_engine(s,base):
    verify_engine_evidence()
    data=s.read(base+ROUTINE_RVA,ROUTINE_SIZE)
    if hashlib.sha256(data).hexdigest()!=ROUTINE_SHA:raise ProbeFailure('prototype_readiness_live_engine_changed')
    return dict(rva=hex(ROUTINE_RVA),bytes=ROUTINE_SIZE,sha256=ROUTINE_SHA,matched=True,game_function_called=False)
