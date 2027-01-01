/* Finite, single server-data-dispatch branch. NOT complete combat logging.
 * Only explicitly bound recipients; no target lock. No gameplay writes/calls.
 * Unknown source remains unknown. Raw snapshots are separate from event time.
 */
'use strict';
const C=__CONFIG__;
let hook=null,armed=false,closed=false,sequence=0,callbacks=0,records=0;
let image=null,bossEventDisabled=false,bossBaselineAttempted=false;
let armPending=false,lastDisplayState=null,lastDisplayObservedMs=null;
let callbackWindowStarted=null,windowCallbacks=0;
function recordBudgetExceeded(){return ++records>C.max_records&&C.max_records!==0;}
function callbackBudgetExceeded(){
 callbacks++;
 if(C.manual_joint_capture!==true)return callbacks>C.max_callbacks;
 const now=Date.now();
 if(callbackWindowStarted===null||now-callbackWindowStarted>=C.callback_window_ms){callbackWindowStarted=now;windowCallbacks=0;}
 return ++windowCallbacks>C.max_callbacks;
}
const diagnostics={recipientMatches:0,buffNotifications:0,unsupportedActions:0,errors:0};
function hash(key){let h=(C.seed^key.length)>>>0;for(let i=key.length-1;i>=0;i--)h=(h^((((h<<5)>>>0)+(h>>>2)+key.charCodeAt(i))>>>0))>>>0;return h;}
function readBytes(p,n){if(!Number.isSafeInteger(n)||n<0||n>16384)throw Error('read_bound');return new Uint8Array(p.readByteArray(n));}
function luaString(p,max=128){const tag=p.add(8).readU8();if(tag!==4&&tag!==20)throw Error('string_gc');const n=tag===4?p.add(17).readU8():Number(p.add(24).readU64());if(!Number.isSafeInteger(n)||n<0||n>max)throw Error('string_bound');return p.add(32).readUtf8String(n);}
function scalar(slot){if(!slot)return null;const tag=slot.add(8).readU8();if((tag&15)===0)return null;if(tag===3){const v=Number(slot.readS64());return Number.isSafeInteger(v)?v:null;}if(tag===19){const v=slot.readDouble();return Number.isFinite(v)?v:null;}if((tag&15)===4)return luaString(slot.readPointer());if((tag&15)===1)return !!(tag&16);return null;}
function lookup(map,key,isTable=false){
 const tag=map.add(8).readU8();if(tag!==(isTable?5:26))throw Error('map_gc');
 const exp=map.add(isTable?17:20).readU8();if(exp>14)throw Error('map_bound');
 const count=2**exp,nodes=map.add(isTable?32:24).readPointer();let index=hash(key)&(count-1);const seen=new Set();
 for(let i=0;i<128;i++){
  if(index<0||index>=count||seen.has(index))throw Error('map_chain');seen.add(index);
  const node=nodes.add(index*24),tag=node.add(9).readU8();
  if((tag===0x44||tag===0x54)&&luaString(node.add(16).readPointer(),64)===key)return node;
  const delta=node.add(12).readS32();if(!delta)return null;index+=delta;
 }throw Error('map_chain_bound');
}
function field(obj,key){
 if(!obj)return null;const tag=obj.add(8).readU8(),p=obj.readPointer();
 if(tag===0x45)return lookup(p,key,true);
 if(tag===0x4a||tag===0x5a){if(p.add(8).readU8()!==(tag&0x3f))throw Error('dict_gc');return lookupRaw(p,key,tag&0x3f);}
 if(tag===0x4c){if(p.add(8).readU8()!==12||p.add(40).readU8()!==0x5a)throw Error('instance_layout');return lookup(p.add(32).readPointer(),key);}
 return null;
}
function lookupRaw(p,key,expected){
 if(expected===26)return lookup(p,key);
 if(expected!==10)throw Error('unsupported_dict');
 // A normal custom dict shares the exact hash-node layout, not its GC tag.
 const exp=p.add(20).readU8();if(exp>14)throw Error('dict_bound');const count=2**exp,nodes=p.add(24).readPointer();let index=hash(key)&(count-1);const seen=new Set();
 for(let i=0;i<128;i++){if(index<0||index>=count||seen.has(index))throw Error('dict_chain');seen.add(index);const n=nodes.add(index*24),t=n.add(9).readU8();if((t===0x44||t===0x54)&&luaString(n.add(16).readPointer(),64)===key)return n;const d=n.add(12).readS32();if(!d)return null;index+=d;}throw Error('dict_chain_bound');
}
function nativeString(p){
 const n=Number(p.add(16).readU64()),cap=Number(p.add(24).readU64());
 if(!Number.isSafeInteger(n)||!Number.isSafeInteger(cap)||n<0||n>256||n>cap||cap>4096||(cap<16&&n>15))throw Error('native_string_bound');
 const data=cap<16?p:p.readPointer();if(data.add(n).readU8()!==0)throw Error('native_string_terminator');return data.readUtf8String(n);
}
function className(p){
 if(p.add(8).readU8()!==12||p.add(24).readU8()!==0x4b)throw Error('instance_gc');
 const k=p.add(16).readPointer();if(k.add(8).readU8()!==11)throw Error('class_gc');
 const v=k.add(24);return scalar(v);
}
const BUFF_FIELDS=['ID','No','fromid','charge_level','skill_id','level','duration','start_ts'];
function nativeFields(obj){
 const size=Number(obj.add(48).readU64());if(!Number.isSafeInteger(size)||size<16||size>4096)throw Error('native_payload_bound');
 const expected=image.base.add(C.native_type_rva).readU16();if(obj.add(64).readU16()!==expected)throw Error('native_map_type');
 const native=obj.add(72).readPointer(),state=native.add(0x20).readPointer(),override=state.add(0x18).readPointer();
 if(override.isNull())return {status:'native_no_override',fields:{}};
 const schema=override.add(0x10).readPointer();if(schema.isNull())return {status:'native_no_schema',fields:{}};
 const sentinel=schema.add(8).readPointer(),buckets=schema.add(24).readPointer(),end=schema.add(32).readPointer(),mask=Number(schema.add(48).readU64());
 if(!Number.isSafeInteger(mask)||mask<1||mask>4095||(mask&(mask+1))||Number(end.sub(buckets).toString())!==16*(mask+1))throw Error('schema_bound');
 const data=override.add(24).readPointer(),fields={},states={};
 for(const key of BUFF_FIELDS){
  const hv=hash(key),bucket=buckets.add(16*(hv&mask)),last=bucket.readPointer();let node=bucket.add(8).readPointer();const seen=new Set();let complete=false;
  if(node.equals(sentinel)){states[key]='absent';continue;}
  for(let i=0;i<8;i++){
   const token=node.toString();if(seen.has(token))throw Error('schema_cycle');seen.add(token);
   const keyp=node.add(16).readPointer().and(ptr('0xfffffffffffffff8'));
   if(Number(keyp.add(8).readU64())===hv&&keyp.add(20).readU8()===1){
    const n=Number(keyp.add(40).readU64()),cap=Number(keyp.add(48).readU64());
    if(!Number.isSafeInteger(n)||!Number.isSafeInteger(cap)||n>cap||cap>4096)throw Error('property_key_bound');
    const kp=cap<16?keyp.add(24):keyp.add(24).readPointer();
    if(n===key.length&&kp.readUtf8String(n)===key){
     const descriptor=node.add(24).readPointer(),index=descriptor.readS32();if(index<0||index>=512)throw Error('property_index');
     const slot=data.add(16*index),kind=slot.add(8).readU8(),handler=kind<6?image.base.add(C.native_handlers_rva+kind*4).readU32():0;
     let value=null;
     if(handler===0x2ff2b41){const n=Number(slot.readS64());if(Number.isSafeInteger(n))value=n;}
     else if(handler===0x2ff2b70){const n=slot.readDouble();if(Number.isFinite(n))value=n;}
     else if(handler===0x2ff2aff)value=slot.readU8()!==0;
     else if(handler===0x2ff2ba0&&(key==='ID'||key==='fromid'))value=nativeString(slot.readPointer());
     states[key]=value===null?'unsupported_native_value':'exact_native_key';if(value!==null)fields[key]=value;complete=true;break;
    }
   }
   if(node.equals(last)){states[key]='absent';complete=true;break;}node=node.add(8).readPointer();
  }if(!complete)throw Error('schema_collision_bound');
 }
 return {status:'native_fields_observed',fields,field_statuses:states};
}
function snapshot(v){
 if(!v||(v.add(8).readU8()&15)===0)return {status:'absent',fields:{}};
 const tag=v.add(8).readU8();
 if(tag===0x4c){const obj=v.readPointer(),name=className(obj);if(!['BuffAC','BuffOC','BuffItem'].includes(name))return {status:'unsupported_instance_class',class_name:name,fields:{}};return {...nativeFields(obj),class_name:name};}
 if([0x45,0x4a,0x5a].includes(tag)){const fields={};for(const key of BUFF_FIELDS){const value=scalar(field(v,key));if(value!==null)fields[key]=value;}return {status:'raw_fields_observed',fields};}
 return {status:'scalar',value:scalar(v),fields:{}};
}
function sourceObservations(snapshots,changedKey){
 // These are separate reported observations, NOT a resolved lifecycle caster.
 // A removal/refresh may contain stale or contradictory snapshots; do not merge.
 return Object.entries(snapshots).map(([snapshotName,s])=>{
  const fields=s.fields||{},hasField=Object.prototype.hasOwnProperty.call(fields,'fromid');
  const scalarChange=changedKey==='fromid'&&s.status==='scalar'&&['old_snapshot','new_snapshot'].includes(snapshotName);
  const observed=hasField||scalarChange,raw=hasField?fields.fromid:(scalarChange?s.value:null);
  const source=typeof raw==='string'&&raw.trim()?raw:null;
  return {snapshot:snapshotName,source_entity_id:source,source_status:source?'reported_unverified':'unknown',
   field_observed:observed,raw_fromid:raw,attribution_basis:hasField?'snapshot_fromid':(scalarChange?'changed_fromid_scalar':'not_observed'),
   carried_from_previous_event:false};
 });
}
function scene(){
 const G=ptr(C.G),id=scalar(lookup(G,'main_player_id',true));if(id!==C.own_entity_id)throw Error('actor_changed');
 const s=lookup(G,'space',true),sid=scalar(field(s,'dungeon_sid')),sceneId=scalar(field(s,'_space_id'));
 if(sid!==C.dungeon_sid||sceneId!==C.scene_id)throw Error('left_verified_pve');
 if(C.training_scope){
  const t=C.training_scope,no=scalar(field(s,'_space_no'));
  if(t.kind!=='self_buff_training_probe'||t.user_confirmed_location!=='training_dummy'||sid!==-1||t.dungeon_sid!==-1||
   !Number.isSafeInteger(no)||![24029,240291].includes(no)||no!==t.space_no||sceneId!==t.scene_id||id!==t.own_entity_id)
   throw Error('left_exact_training_scene');
  return {scene_id:sceneId,dungeon_sid:sid,space_no:no,pve_verified:false,training_verified:true};
 }
 if(!Number.isSafeInteger(sid)||sid<=0||C.pve_verified!==true||sid!==C.dungeon_sid)throw Error('left_verified_pve');
 return {scene_id:sceneId,dungeon_sid:sid,pve_verified:true,training_verified:false};
}
// Bounded current self state, observed inside the already-selected realm callback.
// Baseline presence is left-censored, never a fabricated application at arm time.
const DISPLAY_STATE_FIELDS=['buff_id','buff_no','is_debuff','show_priority','fromer_id','owner_id','end_ts','duration','charge_level','is_only_show'];
function stateActor(){
 const spec=C.self_state_observation;
 if(!spec||spec.enabled!==true||spec.target_entity_id!==C.own_entity_id)throw Error('self_state_scope');
 const actor=lookup(ptr(C.G),'main_player',true);
 if(!actor||actor.add(8).readU8()!==0x4c||!actor.readPointer().equals(ptr(spec.actor)))throw Error('self_state_actor_changed');
 if(scalar(field(actor,'id'))!==C.own_entity_id)throw Error('self_state_actor_identity');
 return actor;
}
function stateEntries(bag){
 if(!bag||(bag.add(8).readU8()&15)===0)return {available:false,reason:'map_unavailable_not_empty',entries:[],verify(){}};
 const tag=bag.add(8).readU8(),p=bag.readPointer(),isTable=tag===0x45;
 if(!isTable&&tag!==0x4a)throw Error('self_state_map_type');
 const headerSize=isTable?64:40,head=Array.from(readBytes(p,headerSize));
 if(head[8]!== (isTable?5:10))throw Error('self_state_map_gc');
 const exponent=head[isTable?17:20];if(exponent>9)throw Error('self_state_node_bound');
 if(isTable&&p.add(20).readU32()!==0)throw Error('self_state_array_unsupported');
 const count=2**exponent,nodes=p.add(isTable?32:24).readPointer(),raw=Array.from(readBytes(nodes,count*24)),entries=[],keys=new Set();
 for(let i=0;i<count;i++){
  const node=nodes.add(i*24);if((node.add(8).readU8()&15)===0)continue;
  if(entries.length>=256)throw Error('self_state_item_bound');
  const kt=node.add(9).readU8();let key;
  if(kt===3){key=Number(node.add(16).readS64());if(!Number.isSafeInteger(key))throw Error('self_state_key_bound');}
  else if(kt===0x44||kt===0x54)key=luaString(node.add(16).readPointer(),128);
  else throw Error('self_state_key_type');
  const token=typeof key+':'+String(key);if(keys.has(token))throw Error('self_state_duplicate_key');keys.add(token);
  if(![0x45,0x4a,0x4c].includes(node.add(8).readU8()))throw Error('self_state_item_type');
  entries.push({key,slot:node});
 }
 function verify(){
  if(JSON.stringify(Array.from(readBytes(p,headerSize)))!==JSON.stringify(head)||JSON.stringify(Array.from(readBytes(nodes,count*24)))!==JSON.stringify(raw))throw Error('self_state_map_changed');
 }
 return {available:true,entries,verify};
}
function selfDisplayState(actor){
 const bag=field(actor,'_only_show_buff'),items=stateEntries(bag),out=[];
 for(const item of items.entries){
  if(!Number.isSafeInteger(item.key)||item.key<=0)throw Error('self_display_numeric_key_required');
  function read(){const fields={};for(const name of DISPLAY_STATE_FIELDS)fields[name]=scalar(field(item.slot,name));return fields;}
  const fields=read();
  if(fields.owner_id!==C.own_entity_id)throw Error('self_display_owner_identity');
  if(fields.buff_no!==item.key||fields.buff_id!==String(item.key)||fields.is_only_show!==true)throw Error('self_display_item_identity');
  if(JSON.stringify(read())!==JSON.stringify(fields))throw Error('self_display_fields_changed');
  out.push({buff_no:item.key,fields,source_entity_id:null,source_status:'unknown',source_reason:'display_method_can_default_missing_source_to_self'});
 }
 items.verify();
 const again=field(actor,'_only_show_buff');
 if((bag===null)!==(again===null)||(bag&&again&&(bag.add(8).readU8()!==again.add(8).readU8()||!bag.readPointer().equals(again.readPointer()))))throw Error('self_display_map_binding_changed');
 out.sort((a,b)=>a.buff_no-b.buff_no);
 return {available:items.available,reason:items.reason||null,items:out};
}
function selfReplicatedBaseline(actor,recipientId=C.own_entity_id){
 const bag=field(actor,'_buffs'),items=stateEntries(bag),out=[];
 for(const item of items.entries){
  const owner=scalar(field(item.slot,'owner_id'));if(owner!==recipientId)throw Error('self_initial_buff_owner');
  const fields={};for(const name of ['id','buff_no','owner_id','fromer_id'])fields[name]=scalar(field(item.slot,name));
  const payload=snapshot(field(item.slot,'_server_buff'));
  out.push({map_key:item.key,wrapper_fields:fields,payload_snapshot:payload,
   source_observations:sourceObservations({initial_snapshot:payload},null),
   cached_wrapper_source_is_caster_proof:false,application_time_known:false});
 }
 items.verify();
 const again=field(actor,'_buffs');
 if((bag===null)!==(again===null)||(bag&&again&&(bag.add(8).readU8()!==again.add(8).readU8()||!bag.readPointer().equals(again.readPointer()))))throw Error('self_initial_buff_binding_changed');
 return {available:items.available,reason:items.reason||null,items:out};
}
function displayStateChanges(before,after){
 if(!after.available||before&&!before.available)return [];
 if(before===null)return after.items.map(item=>({buff_no:item.buff_no,change:'present_at_capture_start',before:null,after:item,left_censored:true}));
 const previous=new Map(before.items.map(item=>[item.buff_no,item])),current=new Map(after.items.map(item=>[item.buff_no,item])),out=[];
 for(const item of after.items){const old=previous.get(item.buff_no);if(!old)out.push({buff_no:item.buff_no,change:'observed_present',before:null,after:item});else if(JSON.stringify(old.fields)!==JSON.stringify(item.fields))out.push({buff_no:item.buff_no,change:'observed_fields_changed',before:old,after:item});}
 for(const item of before.items)if(!current.has(item.buff_no))out.push({buff_no:item.buff_no,change:'observed_absent',before:item,after:null});
 return out;
}
function emitSelfState(phase,notificationSequence=null){
 const currentScene=scene(),actor=stateActor(),spec=C.self_state_observation;
 const displayEnabled=spec.display_state_enabled!==false;
 const display=displayEnabled?selfDisplayState(actor):{available:false,reason:spec.display_unavailable_reason,items:[]};
 const now=Date.now();
 const replicated=phase==='baseline'?selfReplicatedBaseline(actor):{available:null,reason:'event_channel_preserved_not_resampled',items:[]};
 stateActor();scene();
 if(phase==='baseline'&&(!replicated.available||(displayEnabled&&!display.available)))throw Error('self_initial_state_unavailable');
 const changes=displayStateChanges(lastDisplayState,display),continuity=lastDisplayState===null?'initial_left_censored':(lastDisplayState.available&&display.available?'successive_observed_states':'unavailable_gap_no_delta_inference');
 if(recordBudgetExceeded()){stop('record_budget');return false;}
 send({kind:'self_buff_state_snapshot',sequence:++sequence,observed_unix_ms:now,scene:currentScene,
  target_entity_id:C.own_entity_id,recipient_kind:'self',phase,notification_sequence:notificationSequence,
  display,replicated_baseline:replicated,display_changes:changes,continuity,
  preceding_observation_unix_ms:lastDisplayObservedMs,change_time_basis:'between_observed_states_not_exact_apply_remove_time',
  initial_application_time_known:false,display_presence_is_gameplay_effect:false,
  count_as_buff_application:false,merge_with_replicated_buff:false,coverage_verified:false});
 lastDisplayState=display;lastDisplayObservedMs=now;return true;
}
function inspectDisplay(self,event,payload){
 const d=C.display_observation;
 if(!d||d.enabled!==true||!self.readPointer().equals(ptr(d.dispatcher)))return false;
 if((event.add(8).readU8()&15)!==4||scalar(event)!==d.event_name)return true;
 const current=scene();
 const bound=lookup(ptr(C.G),'gui_data_dispatcher',true);
 if(!bound||bound.add(8).readU8()!==0x4c||!bound.readPointer().equals(ptr(d.dispatcher)))throw Error('display_dispatcher_changed');
 if(d.target_entity_id!==C.own_entity_id||d.event_name!=='Buff-'+C.own_entity_id)throw Error('display_recipient_scope');
 if(scalar(field(payload,'is_only_show'))!==true)return true;
 const id=scalar(field(payload,'ID')),no=scalar(field(payload,'buff_no'));
 if(id!==null&&(!Number.isSafeInteger(id)||id<=0))throw Error('display_id_type');
 if(no!==null&&(!Number.isSafeInteger(no)||no<=0))throw Error('display_no_type');
 if(id!==null&&no!==null&&id!==no)throw Error('display_id_conflict');
 diagnostics.displayNotifications=(diagnostics.displayNotifications||0)+1;
 if(recordBudgetExceeded()){stop('record_budget');return true;}
 send({kind:'display_status_notification',sequence:++sequence,observed_unix_ms:Date.now(),scene:current,
  target_entity_id:C.own_entity_id,recipient_kind:'self',notification_scope:'only_show',
  reported_id:id,reported_buff_no:no,action:'notification_change_unspecified',
  source_entity_id:null,source_status:'unknown',source_reason:'display_method_can_default_missing_source_to_self',
  observation_channel:'gui_display_only',count_as_buff_application:false,merge_with_replicated_buff:false,
  timestamp_basis:'client_dispatch_observation_not_server_apply_time',coverage_verified:false});
 if(C.self_state_observation)emitSelfState('display_notification',sequence);
 return true;
}
function bossActor(){
 const b=C.boss_event_observation;if(!b||b.enabled!==true||b.scope_verified!==true||![0x45,0x4a].includes(b.server_registry_tag))throw Error('boss_event_scope');
 const spaceSlot=lookup(ptr(C.G),'space',true),entities=field(spaceSlot,'_entities'),actor=field(entities,b.target_entity_id);
 if(!actor||actor.add(8).readU8()!==0x4c||!actor.readPointer().equals(ptr(b.local_actor))||scalar(field(actor,'id'))!==b.target_entity_id)throw Error('boss_event_target_changed');
 const manager=ptr(b.server_manager);
 if(manager.add(8).readU8()!==11||manager.add(64).readU8()!==0x5a)throw Error('boss_event_server_manager_changed');
 const registryField=lookup(manager.add(56).readPointer(),'_entities');
 if(!registryField||registryField.add(8).readU8()!==b.server_registry_tag||!registryField.readPointer().equals(ptr(b.server_registry)))throw Error('boss_event_server_registry_changed');
 const registry=ptr(b.server_registry),server=b.server_registry_tag===0x45?lookup(registry,b.target_entity_id,true):lookupRaw(registry,b.target_entity_id,10);
 if(!server||server.add(8).readU8()!==0x4c||!server.readPointer().equals(ptr(b.actor))||scalar(field(server,'id'))!==b.target_entity_id)throw Error('boss_event_server_target_changed');
 const dispatcher=field(server,'data_dispatcher');
 if(!dispatcher||dispatcher.add(8).readU8()!==0x4c||!dispatcher.readPointer().equals(ptr(b.dispatcher)))throw Error('boss_event_dispatcher_changed');
 return actor;
}
function bossEventGap(error,disabled=true){
 if(bossEventDisabled)return;bossEventDisabled=disabled;
 send({kind:'boss_buff_event_gap',sequence:++sequence,observed_unix_ms:Date.now(),scene:scene(),
  target_entity_id:C.boss_event_observation.target_entity_id,recipient_kind:'boss',reason:String(error),
  channel_disabled:disabled,coverage_verified:false});
}
function emitBossBaseline(){
 if(bossBaselineAttempted||!C.boss_event_observation)return;bossBaselineAttempted=true;
 try{
  const actor=bossActor(),state=selfReplicatedBaseline(actor,C.boss_event_observation.target_entity_id);
  if(!state.available)throw Error(state.reason||'boss_event_baseline_unavailable');bossActor();
  send({kind:'boss_buff_state_baseline',sequence:++sequence,observed_unix_ms:Date.now(),scene:scene(),
   target_entity_id:C.boss_event_observation.target_entity_id,recipient_kind:'boss',state,
   application_time_known:false,coverage_verified:false});
 }catch(error){bossEventGap(error,/boss_event_(scope|target_changed|server_target_changed|server_manager_changed|server_registry_changed|dispatcher_changed)/.test(String(error)));}
}
function inspect(L){
 if(!L.add(32).readPointer().equals(ptr(C.global_state)))return;
 if(armPending){if(!emitSelfState('baseline'))return;emitBossBaseline();armPending=false;armed=true;send({kind:'armed',scope:'self_only_initial_buff_validation',initial_state_acknowledged:true});}
 const fn=L.add(40).readPointer().readPointer(),top=L.add(24).readPointer(),bytes=Number(top.sub(fn).toString());
 if(!Number.isSafeInteger(bytes)||bytes<48||bytes>256||bytes%16)throw Error('stack_bound');
 const self=fn.add(16);if(self.add(8).readU8()!==0x4c)return;
 const event=fn.add(32);
 if(C.display_observation&&self.readPointer().equals(ptr(C.display_observation.dispatcher))){
  if((event.add(8).readU8()&15)!==4||scalar(event)!==C.display_observation.event_name)return;
  if(bytes<64)throw Error('display_missing_payload');inspectDisplay(self,event,fn.add(48));return;
 }
 const recipient=C.recipients.find(x=>self.readPointer().equals(ptr(x.dispatcher)));if(!recipient)return;
 diagnostics.recipientMatches++;
 if((event.add(8).readU8()&15)!==4||scalar(event)!=='Buff')return;
 diagnostics.buffNotifications++;
 if(recipient.kind==='boss'){
  if(bossEventDisabled)return;
  try{bossActor();inspectBuffPayload(fn,bytes,recipient);}catch(error){bossEventGap(error);}return;
 }
 inspectBuffPayload(fn,bytes,recipient);
}
function inspectBuffPayload(fn,bytes,recipient){
 if(bytes<64)throw Error('missing_payload');
 const current=scene(),payload=fn.add(48),eid=scalar(field(payload,'eid'));
 if(eid!==recipient.entity_id)throw Error('recipient_payload_identity');
 const actionId=scalar(field(payload,'action')),action=C.actions.find(x=>x.id===actionId);
 if(!action){diagnostics.unsupportedActions++;if(recipient.kind==='boss')throw Error('boss_event_unknown_action');return;}
 const old=snapshot(field(payload,'old')),fresh=snapshot(field(payload,'new')),map=snapshot(field(payload,'map_obj')),update=snapshot(field(payload,'value'));
 // Boss classification is deliberately NOT inferred from NPC type or Buff ID.
 // The host may not bind Boss recipients until classification is verified.
 const changedKey=scalar(field(payload,'key'));
 const record={kind:'buff_property_observation',sequence:++sequence,observed_unix_ms:Date.now(),scene:current,
  target_entity_id:eid,recipient_kind:recipient.kind,action:action.name,action_id:actionId,
  instance_id:scalar(field(payload,'ID')),changed_key:changedKey,
  old_snapshot:old,new_snapshot:fresh,map_snapshot:map,update_snapshot:update,
  source_observations:sourceObservations({old_snapshot:old,new_snapshot:fresh,map_snapshot:map,update_snapshot:update},changedKey),
  timestamp_basis:'client_dispatch_observation_not_server_apply_time',coverage_verified:false};
 if(recipient.kind==='boss')bossActor();
 if(recordBudgetExceeded()){stop('record_budget');return;}send(record);
}
function stop(reason){if(closed)return;closed=true;armed=false;armPending=false;if(hook){hook.detach();hook=null;}send({kind:'stopped',reason,callbacks,records,diagnostics,hook_detached:hook===null,full_coverage_verified:false});}
rpc.exports={
 start(){if(closed)throw Error('closed');image=Process.getModuleByName('yysls.exe');
  if(C.max_records===0&&(C.manual_joint_capture!==true||C.pve_verified!==true||C.callback_window_ms!==1000||!Number.isSafeInteger(C.agent_deadline_ms)||C.agent_deadline_ms<=0||C.agent_deadline_ms>725000))throw Error('manual_streaming_scope_required');
  if(Process.codeSigningPolicy==='required')throw Error('required_code_signing_stop');
  if(!C.recipients||![1,2].includes(C.recipients.length)||C.recipients[0].kind!=='self'||C.recipients[0].entity_id!==C.own_entity_id)throw Error('self_only_initial_scope');
  if(C.training_scope&&(C.recipients.length!==1||C.boss_event_observation))throw Error('training_self_only_no_boss');
  if(C.recipients.length===2){
   const b=C.boss_event_observation,r=C.recipients[1];
   if(!b||b.enabled!==true||b.scope_verified!==true||C.pve_verified!==true||!Number.isSafeInteger(C.dungeon_sid)||C.dungeon_sid<=0||![0x45,0x4a].includes(b.server_registry_tag)||![b.actor,b.local_actor,b.server_manager,b.server_registry,b.dispatcher].every(x=>typeof x==='string'&&!ptr(x).isNull())||r.kind!=='boss'||r.entity_id!==b.target_entity_id||r.entity_id===C.own_entity_id||r.dispatcher!==b.dispatcher||ptr(r.dispatcher).equals(ptr(C.recipients[0].dispatcher)))throw Error('boss_event_binding_scope');
  }else if(C.boss_event_observation)throw Error('boss_event_recipient_missing');
  if(C.display_observation&&(C.display_observation.enabled!==true||C.display_observation.target_entity_id!==C.own_entity_id||C.display_observation.event_name!=='Buff-'+C.own_entity_id||ptr(C.display_observation.dispatcher).equals(ptr(C.recipients[0].dispatcher))))throw Error('display_binding_scope');
  if(C.self_state_observation){
   const state=C.self_state_observation;
   const nativeOnly=state.display_state_enabled===false&&state.display_unavailable_reason==='prototype_metadata_unmaterialized'&&!C.display_observation;
   if(state.enabled!==true||state.target_entity_id!==C.own_entity_id||(!C.display_observation&&!nativeOnly))throw Error('self_state_requires_display');
   if(state.display_state_enabled!==undefined&&typeof state.display_state_enabled!=='boolean')throw Error('self_state_display_flag');
   if(state.display_state_enabled===false&&!nativeOnly)throw Error('self_state_display_disabled_contract');
  }
  if(!Array.isArray(C.actions)||C.actions.length!==4||new Set(C.actions.map(x=>x.id)).size!==4||!['insert','delete','modify','update'].every(name=>C.actions.some(x=>x.name===name&&Number.isSafeInteger(x.id))))throw Error('action_bindings_required');
  if(!Array.isArray(C.code_pins)||C.code_pins.length<3)throw Error('code_pins_required');
  for(const pin of C.code_pins){const hex=Array.from(readBytes(image.base.add(pin.rva),pin.hex.length/2)).map(x=>x.toString(16).padStart(2,'0')).join('');if(hex!==pin.hex)throw Error('code_pin_changed');}
  const entryPin=C.code_pins.find(pin=>pin.rva===C.rva),originalPrefix=entryPin?entryPin.hex.slice(0,64):null;
  scene();hook=Interceptor.attach(image.base.add(C.rva),{onEnter(args){if((!armed&&!armPending)||closed)return;if(callbackBudgetExceeded()){stop('callback_budget');return;}try{inspect(args[0]);}catch(e){diagnostics.errors++;send({kind:'diagnostic_error',message:String(e)});stop('layout_failure');}}});
  let sharedDispatch=null;
  if(originalPrefix){Interceptor.flush();sharedDispatch={rva:C.rva,original_prefix:originalPrefix,attached_prefix:Array.from(readBytes(image.base.add(C.rva),originalPrefix.length/2)).map(x=>x.toString(16).padStart(2,'0')).join('')};}
  setTimeout(()=>stop('agent_deadline'),C.agent_deadline_ms);send({kind:'ready',mode:'disarmed',payload_capture_active:false});return sharedDispatch||true;},
 arm(){if(closed||armed||armPending)throw Error('closed_or_already_armed');scene();if(C.self_state_observation){armPending=true;return true;}emitBossBaseline();armed=true;send({kind:'armed',scope:C.boss_event_observation?'self_and_verified_boss':'self_only_initial_buff_validation'});return true;},
 stop(){stop('host_requested');return true;}
};
