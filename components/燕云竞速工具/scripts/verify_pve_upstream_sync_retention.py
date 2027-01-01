"""Compile-only proofs for seven upstream receive methods, NOT a collector.
Finding the unpack/dispatch boundary does NOT intercept or decrypt anything.
"""
from pathlib import Path
import hashlib, json, sys
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'scripts'), str(ROOT)]
from inspect_grey_lua import walk, OPNAMES
from verify_pve_combat_stat_schema import compile_only, opcode_map
from verify_pve_client_sync_source import compare_proto, binding, typed
BASE = ROOT / 'logs_research/pve_realtime_skill_source_0356083817_20261025'
SOURCE = BASE / 'static/sync_properties/hexm__client__entities__server__common_members__sync_base.json'
HYP = BASE / 'static/upstream_retention/hypotheses'
METHODS = [
 ('main.0', 'batch_client_sync', 17), ('main.1', 'sync_from_event_data', 15),
 ('main.2', 'client_sync', 76), ('main.3', 'sync_to_others_in_room', 22),
 ('main.4', 'client_sync_local_batch', 38), ('main.5', 'client_sync_local', 28),
 ('main.6', 'client_sync_by_eid', 31)]

def scoped_map():
    m = opcode_map()
    m.update({'8':'LOADNIL', '15':'GETI', '81':'TESTSET', '89':'TFORPREP',
              '90':'TFORCALL', '91':'TFORLOOP', '68':'CLOSE'})
    return m

def compare_batch(stock, game, local_batch):
    """Finite generic-for conversion; no global register/branch normalization."""
    count,stack = (38,17) if local_batch else (17,13)
    if len(stock['code']) != count or len(game['code']) != count:
        return [{'reason':'batch_instruction_count'}]
    issues = []
    for key in ('params','vararg','upvalues'):
        if stock[key] != game[key]: issues.append({'reason':'prototype_'+key})
    if stock['stack'] != stack or game['stack'] != stack+1:
        issues.append({'reason':'extra_iterator_state_contract'})
    if typed(stock['constants']) != typed(game['constants']):
        issues.append({'reason':'typed_constants'})
    if stock['protos'] or game['protos']: issues.append({'reason':'unexpected_child'})
    mapping = scoped_map()
    for pc,(sw,gw) in enumerate(zip(stock['code'],game['code'])):
        name = OPNAMES[sw & 127] if sw & 127 < len(OPNAMES) else 'unsupported'
        tw = sw
        generator = 6 if local_batch else 7
        if pc == generator:
            if name != 'CALL' or sw >> 24 != 5: issues.append({'pc':pc,'reason':'iterator_results'})
            tw += 1 << 24
        if local_batch and 8 <= pc <= 33:
            if pc not in (19,22,24): tw += 1 << 7  # branches do not use register A
            if pc in (9,11,12,14,15,16,20,26,28,29,30,31,32): tw += 1 << 16
        elif not local_batch and 9 <= pc <= 12:
            tw += 1 << 7
            if pc == 10: tw += 1 << 16  # raw argument only; self remains R0
        if mapping.get(str(gw & 127)) != name: issues.append({'pc':pc,'reason':'opcode'})
        elif tw >> 7 != gw >> 7: issues.append({'pc':pc,'reason':'operand_bits'})
    return issues

def verify():
    raw=SOURCE.read_bytes(); root=json.loads(raw)['chunk']; cases=[]
    for path,method,count in METHODS:
        source=(HYP/(method+'.lua')).read_bytes()
        stock=compile_only(source)['protos'][0]
        game=next(p for p in walk(root) if p['path']==path)
        issues = compare_batch(stock,game,method=='client_sync_local_batch') if method in ('batch_client_sync','client_sync_local_batch') else compare_proto(stock,game,scoped_map())
        if len(game['code']) != count: issues.append({'reason':'expected_words'})
        if not binding(root,path,method,scoped_map()): issues.append({'reason':'method_binding'})
        cases.append(dict(method=method,path=path,passed=not issues,issues=issues,
                          verified_words=count,hypothesis=str(HYP/(method+'.lua')),
                          hypothesis_sha256=hashlib.sha256(source).hexdigest()))
    return dict(kind='offline_upstream_sync_retention_proof', passed=all(x['passed'] for x in cases),
        source=str(SOURCE), source_sha256=hashlib.sha256(raw).hexdigest(), cases=cases,
        verified_scope='Exactly these seven receive/forward methods; no native callback or serializer lifetime proof',
        findings={
          'payload_format_at_this_boundary':'cmsgpack.unpack / MessagePack decoding; NOT proof of network decryption or framing',
          'single_methods':'decode arguments/kwargs then push_sync_event; no retained per-hit journal written in these bodies',
          'batch_methods':'iterate supplied batch, forward each entry; no copy to persistent combat history in these bodies',
          'batch_input_lifetime':'argument/native iterator lifetime not established; transient batch != retained history',
          'metadata':'client_sync optionally copies _sync_id_, _time_, _pos_, _yaw_ from sync_pos',
          'metadata_condition':'kwargs truthy, decoded successfully, and sync_pos truthy',
          'metadata_not_proven':'not established as unique hit sequence, damage timestamp, loss detection, or team coverage',
          'event_data_path':'sync_from_event_data checks skeleton readiness then forwards to client_sync',
          'no_lossless_external_polling_source_established':True},
        runtime_receiver_identity_verified=False, actual_fight_entrypoint_verified=False,
        native_receive_buffer_retention_verified=False, network_packet_format_verified=False,
        whole_team_delivery_verified=False, lossless_capture_verified=False,
        game_process_access=False, game_code_executed=False, changed_acquisition_mode=False,
        next_required_evidence='Native receive/iterator buffer lifetime or another retained journal, including event identity and gap/overflow detection; do not request another identical combat sample')

if __name__=='__main__':
    result=verify()
    (BASE/'upstream_sync_retention_proof.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False,indent=2));raise SystemExit(0 if result['passed'] else 2)
