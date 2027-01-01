/* One allowlisted decode entry. Not a complete combat recorder.
 * Interceptor.attach changes execution routing; no replace/write/game calls.
 * No raw payload export, protection bypass, sessions, keys, or scans.
 */
'use strict';
const C=__CONFIG__;
let listener=null,armed=false,closed=false,seen=0,sequence=0,records=0,errors=0;
let settlementDiagnosticSequence=0;
const counters={callbacks:0,unsupportedReturns:0,truncated:0,
 decodedRootTags:{},visitedContainerTags:{},skippedValueTags:{},
 allowlistedKeyOccurrences:{},allowlistedValueTags:{},incompleteDamageNodes:{},completeDamageNodes:0,receiverRoutes:{},receiverEventValueTags:{},receiverNumericEventIds:{},receiverNumericEventIdsOverflow:0,receiverEventNonInteger:0,receiverCallsiteOffsets:{},receiverCallsiteMiss:0,receiverNonBehit:0,receiverInputMismatch:0,receiverInputMatched:0,receiverInputMatchedRoutes:{},receiverEventBound:0,receiverBoundEvents:{},receiverNoKnownFrame:0,positionalUnsupportedRoute:0,positionalUnsupportedRoot:0,positionalLengthRejected:0,positionalTypesRejected:0,positionalCandidates:0};
// Aggregate tags and fixed allowlist names only. Never export arbitrary keys/values.
function bump(bucket,key){const k=String(key);bucket[k]=(bucket[k]||0)+1;}
function decodedReturn(L,ret,context=null){if(context&&context.event_name==='HarmText'){try{settlementDiagnostic(L,ret,context);}catch(e){bump(counters.settlementDiagnostics||(counters.settlementDiagnostics={}), 'read_rejected');}return [];}if(C.receiver_binding&&C.receiver_binding.deferred_body_verification===true&&!context)return [];const n=ret.toInt32();if(n!==1){counters.unsupportedReturns++;return [];}
 if(!trainingReceiverAllowed(context))return [];const v=L.add(0x18).readPointer().sub(16),out=[];bump(counters.decodedRootTags,v.add(8).readU8());walk(v,out,{left:256});if(context&&out.length===0)out.push(...receiverPositional(v,context));return out;}
const FIELDS=new Set(['fromer_id','target_id','skill_id','calcpoint_id','damage','damage_type','special_hit','hurt','absorbed_heal','flag']);
const SETTLEMENT_SKILLS=new Set([23700043,20901210,23700033,2050310511]);
const SETTLEMENT_FIELDS=new Set(['fromer_id','target_id','skill_id','calcpoint_id','damage','damage_type','harmtext_damage','harmtext_id']);
// Quarantine one exact named dictionary only. No recursion, arbitrary payload
// export, positional damage guess, extra Hook or inclusion in ordinary sums.
function settlementDiagnostic(L,ret,context){
 if(ret.toInt32()!==1||context.payload_kind!=='kwargs'||context.diagnostic_only!==true||context.receiver_identity_verified!==true||C.training_scope)return;
 if(settlementDiagnosticSequence>=512){bump(counters.settlementDiagnostics||(counters.settlementDiagnostics={}), 'record_bound');return;}
 bump(counters.settlementDiagnostics||(counters.settlementDiagnostics={}), 'named_callbacks');
 const v=L.add(0x18).readPointer().sub(16),tag=v.add(8).readU8();
 if(![0x45,0x4a].includes(tag)){bump(counters.settlementDiagnostics,'unsupported_root');return;}
 const p=v.readPointer(),h=bytes(p,tag===0x45?64:40);
 if(h[8]!== (tag&0x3f))throw Error('settlement_dictionary_tag');
 const exp=h[tag===0x45?17:20];if(exp>9){bump(counters.settlementDiagnostics,'dictionary_bound');return;}
 const nodes=p.add(tag===0x45?32:24).readPointer(),fields={};
 for(let i=0;i<2**exp;i++){
  const n=nodes.add(i*24),vt=n.add(8).readU8();if((vt&15)===0)continue;
  const kt=n.add(9).readU8();if(kt!==0x44&&kt!==0x54)continue;
  const key=keyString(n.add(16).readPointer());if(!SETTLEMENT_FIELDS.has(key))continue;
  bump(counters.settlementNamedFields||(counters.settlementNamedFields={}),key);
  const x=scalar(n);
  if((['fromer_id','target_id'].includes(key)&&typeof x==='string'&&x.length>0&&x.length<=128)||
     (!['fromer_id','target_id'].includes(key)&&typeof x==='number'&&Number.isFinite(x)))fields[key]=x;
 }
 if(!Number.isSafeInteger(fields.skill_id)||!SETTLEMENT_SKILLS.has(fields.skill_id)){bump(counters.settlementDiagnostics,'not_allowlisted_skill');return;}
 if(typeof fields.fromer_id!=='string'||typeof fields.target_id!=='string'||
    !['damage','harmtext_damage'].some(k=>typeof fields[k]==='number')){bump(counters.settlementDiagnostics,'missing_named_identity_or_amount');return;}
 const scene=currentScene();if(!scene||scene.scene_id!==C.scene_id||scene.dungeon_sid!==C.dungeon_sid)throw Error('settlement_scene_changed');
 send({kind:'settlement_diagnostic',diagnostic_sequence:++settlementDiagnosticSequence,observed_unix_ms:Date.now(),fields,scene,receiver_context:context,event_identity_bound:true,semantics_verified:false,included_in_damage:false,amount_is_independent_damage_verified:false});
}
function bytes(p,n){if(n<0||n>32768)throw Error('read_size');return new Uint8Array(p.readByteArray(n));}
function keyString(p,max=64){const h=bytes(p,32),tag=h[8];if(tag!==4&&tag!==20)throw Error('string_tag');const len=tag===4?h[17]:Number(p.add(24).readU64());if(!Number.isSafeInteger(len)||len<0||len>max)return null;return p.add(32).readUtf8String(len);}
function scalar(p){const tag=p.add(8).readU8();if(tag===3){const n=Number(p.readS64());return Number.isSafeInteger(n)?n:null;}if(tag===19){const n=p.readDouble();return Number.isFinite(n)?n:null;}if((tag&15)===4)return keyString(p.readPointer(),128);if((tag&15)===1)return (tag&16)!==0;return null;}
// Training is an exact scene/NPC diagnostic, not permission for arbitrary SID -1 or PVP.
function sceneAllowed(n,s,no){const t=C.training_scope;if(!t)return Number.isSafeInteger(n)&&n>0&&C.in_verified_pve===true&&n===C.dungeon_sid&&typeof s==='string'&&s===C.scene_id;return t.kind==='training_dummy_probe'&&t.dungeon_sid===-1&&[24029,240291].includes(t.space_no)&&(t.space_no!==240291||(!!t.participant_scope&&trainingSourceIds()!==null))&&n===-1&&s===t.scene_id&&no===t.space_no&&C.own_entity_id===t.own_entity_id;}
function trainingReceiverAllowed(context){const t=C.training_scope;if(!t)return true;return !!context&&context.receiver_identity_verified===true&&['Behit','BehitWithoutAnim','HpHarmText'].includes(context.event_name)&&Array.isArray(t.npc_candidates)&&t.npc_candidates.length>=1&&t.npc_candidates.length<=2&&t.npc_candidates.some(x=>x.entity_id===context.receiver_entity_id);}
function trainingSourceIds(){const t=C.training_scope;if(!t)return null;const p=t.participant_scope;if(p===undefined)return [C.own_entity_id];if(!p||p.kind!=='two_player_training_probe'||!Array.isArray(p.source_entity_ids)||p.source_entity_ids.length!==2)return null;const ids=p.source_entity_ids;if(ids.some(x=>typeof x!=='string'||!x)||new Set(ids).size!==2||!ids.includes(C.own_entity_id)||!Array.isArray(t.npc_candidates)||t.npc_candidates.some(x=>ids.includes(x.entity_id)))return null;return ids;}
function damageAllowed(fields,context){if(C.receiver_binding&&C.receiver_binding.deferred_body_verification===true&&!context)return false;if(!C.training_scope)return true;const ids=trainingSourceIds();return !!ids&&ids.includes(fields.fromer_id)&&trainingReceiverAllowed(context);} 
function currentScene(){const id=lookup(ptr(C.G),'main_player_id',false);if(!id||scalar(id)!==C.own_entity_id)throw Error('actor_changed');const sv=lookup(ptr(C.G),'space',false);if(!sv)return null;const st=sv.add(8).readU8(),sp=sv.readPointer();let map,isMap;if(st===0x4c){const h=bytes(sp,48);if(h[8]!==12||h[40]!==0x5a)throw Error('space_layout');map=sp.add(32).readPointer();isMap=true;}else if(st===0x45){map=sp;isMap=false;}else{return null;}const sid=lookup(map,'dungeon_sid',isMap),scene=lookup(map,'_space_id',isMap);if(!sid||!scene)return null;const n=scalar(sid),s=scalar(scene),noSlot=C.training_scope?lookup(map,'_space_no',isMap):null,no=noSlot?scalar(noSlot):null;return sceneAllowed(n,s,no)?{dungeon_sid:n,scene_id:s}:null;}
function hash(s){let h=(C.seed^s.length)>>>0;for(let i=s.length-1;i>=0;i--)h=(h^((((h<<5)>>>0)+(h>>>2)+s.charCodeAt(i))>>>0))>>>0;return h;}
function lookup(p,key,map){const h=bytes(p,map?40:64);if(h[8]!== (map?26:5))throw Error('lookup_container');const exp=h[map?20:17];if(exp>20)throw Error('lookup_bound');const count=2**exp,nodes=p.add(map?24:32).readPointer();let index=hash(key)&(count-1);const seen=new Set();for(let k=0;k<128;k++){if(index<0||index>=count||seen.has(index))throw Error('lookup_chain');seen.add(index);const node=nodes.add(index*24),tag=node.add(9).readU8();if((tag===0x44||tag===0x54)&&keyString(node.add(16).readPointer())===key)return node;const delta=node.add(12).readS32();if(!delta)return null;index+=delta;}throw Error('lookup_limit');}
function walk(v,out,budget,depth=0,active=new Set()){
 if(depth>3||--budget.left<0){counters.truncated++;return;}
 const tag=v.add(8).readU8();if(![0x45,0x49,0x4a].includes(tag)){bump(counters.skippedValueTags,tag);return;}bump(counters.visitedContainerTags,tag);const p=v.readPointer();
 const k=p.toString();if(active.has(k))return;active.add(k);
 const h=bytes(p,tag===0x45?64:40);if(h[8]!== (tag&0x3f))throw Error('decoded_container_tag');
 let children=[],fields={},matchedKeys=new Set();
 if(tag===0x49){const count=p.add(16).readU32();if(count>128){counters.truncated++;active.delete(k);return;}const a=p.add(24).readPointer();for(let i=0;i<count;i++)children.push(a.add(i*16));}
 else{const exp=h[tag===0x45?17:20];if(exp>9){counters.truncated++;active.delete(k);return;}const count=2**exp,nodes=p.add(tag===0x45?32:24).readPointer();if(tag===0x45){const n=p.add(20).readU32();if(n>128){counters.truncated++;active.delete(k);return;}const a=p.add(24).readPointer();for(let i=0;i<n;i++)children.push(a.add(i*16));}
  for(let i=0;i<count;i++){const n=nodes.add(i*24),vt=n.add(8).readU8();if((vt&15)===0)continue;const kt=n.add(9).readU8();let key=null;if(kt===0x44||kt===0x54)key=keyString(n.add(16).readPointer());if(FIELDS.has(key)){matchedKeys.add(key);bump(counters.allowlistedKeyOccurrences,key);bump(counters.allowlistedValueTags,key+':'+vt);const x=scalar(n);if(x!==null)fields[key]=x;}if([0x45,0x49,0x4a].includes(vt))children.push(n);}
 }
 if(typeof fields.fromer_id==='string'&&typeof fields.skill_id==='number'&&typeof fields.damage==='number'){counters.completeDamageNodes++;out.push(fields);}
 else if(matchedKeys.size){for(const [key,type] of [['fromer_id','string'],['skill_id','number'],['damage','number']]){if(!matchedKeys.has(key))bump(counters.incompleteDamageNodes,'missing_'+key);else if(typeof fields[key]!==type)bump(counters.incompleteDamageNodes,'unsupported_'+key);}}
 for(const child of children)walk(child,out,budget,depth+1,active);active.delete(k);
}
function stop(reason){if(closed)return;closed=true;armed=false;if(listener){listener.detach();listener=null;}send({kind:'stopped',reason,counters,decoded_calls:seen,records,errors,full_logging_verified:false});}
rpc.exports={
 start(){if(closed)throw Error('closed');const m=Process.getModuleByName('yysls.exe'),p=m.base.add(C.rva);const actual=Array.from(bytes(p,C.expected_prefix.length/2)).map(x=>x.toString(16).padStart(2,'0')).join('');if(actual!==C.expected_prefix)throw Error('entry_code_changed');if(Process.codeSigningPolicy==='required')throw Error('code_signing_required_stop');
 listener=Interceptor.attach(p,{onEnter(args){this.L=null;this.receiver=null;counters.callbacks++;if(!armed)return;const L=args[0];try{if(!L.add(0x20).readPointer().equals(ptr(C.global_state)))return;this.L=L;if(C.receiver_binding)this.receiver=receiverContext(L);}catch(e){errors++;send({kind:'diagnostic_error',message:String(e)});stop('state_or_receiver_read_failed');}},onLeave(ret){if(!this.L||!armed||closed)return;try{if(++seen>C.max_decode_calls&&C.max_decode_calls!==0){stop('decode_budget');return;}const scene=currentScene();if(!scene||scene.scene_id!==C.scene_id||scene.dungeon_sid!==C.dungeon_sid){stop('left_verified_pve');return;}const out=decodedReturn(this.L,ret,this.receiver);for(const fields of out){if(!damageAllowed(fields,this.receiver))continue;if(++records>C.max_records&&C.max_records!==0){stop('record_budget');return;}send({kind:'damage_candidate',sequence:++sequence,observed_unix_ms:Date.now(),thread_id:Process.getCurrentThreadId(),fields,scene,receiver_context:this.receiver,event_identity_bound:this.receiver!==null,semantics_verified:false,source_role:fields.fromer_id===C.own_entity_id?'own':'other_unverified_not_automatically_teammate'});}}catch(e){errors++;send({kind:'diagnostic_error',message:String(e)});stop('read_or_layout_failure');}}});
 setTimeout(()=>stop('agent_deadline'),C.agent_deadline_ms);send({kind:'ready',mode:'disarmed',pid:Process.id,entry_rva:C.rva,payload_capture_active:false});return true;},
 scope(){return currentScene();},
 arm(){if(closed)throw Error('closed');const s=currentScene();if(!s||s.scene_id!==C.scene_id||s.dungeon_sid!==C.dungeon_sid)throw Error('not_in_same_verified_pve');armed=true;send({kind:'armed',scene:s});return true;},
 stop(){stop('host_requested');return true;}
};
