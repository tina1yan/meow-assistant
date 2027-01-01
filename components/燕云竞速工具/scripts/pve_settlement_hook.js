/* Explicitly armed, bounded natural callback observation only.
 * No RPC/getter/provider invocation, native calls, replace or gameplay writes.
 * Cumulative skill amounts are NEVER emitted as timestamped damage hits.
 */
'use strict';
const C=__CONFIG__;
let listener=null,armed=false,closed=false,sequence=0;
const counters={callbacks:0,matchedCallbacks:0,unsupportedPayloads:0,errors:0};
const schemaSeen=new Set();
function bump(bucket,key){bucket[key]=(bucket[key]||0)+1;}
function bytes(p,n){if(!Number.isSafeInteger(n)||n<0||n>32768)throw Error('read_bound');return new Uint8Array(p.readByteArray(n));}
function keyString(p,max=128){const tag=p.add(8).readU8();if(tag!==4&&tag!==20)throw Error('string_tag');const n=tag===4?p.add(17).readU8():Number(p.add(24).readU64());if(!Number.isSafeInteger(n)||n<0||n>max)throw Error('string_bound');return p.add(32).readUtf8String(n);}
function scalar(p){const tag=p.add(8).readU8();if(tag===3){const n=Number(p.readS64());return Number.isSafeInteger(n)?n:null;}if(tag===19){const n=p.readDouble();return Number.isFinite(n)?n:null;}if(tag===0x44||tag===0x54)return keyString(p.readPointer(),128);if(tag===1||tag===17)return tag===17;return null;}
function hash(key){let h=(C.seed^key.length)>>>0;for(let i=key.length-1;i>=0;i--)h=(h^((((h<<5)>>>0)+(h>>>2)+key.charCodeAt(i))>>>0))>>>0;return h;}
function dictionary(slot){
 const tag=slot.add(8).readU8(),p=slot.readPointer();
 if(tag===0x4c){const h=bytes(p,48);if(h[8]!==12||h[40]!==0x5a)throw Error('instance_layout');return {p:p.add(32).readPointer(),tag:26,table:false};}
 if(tag===0x45||tag===0x4a||tag===0x5a)return {p,tag:tag&0x3f,table:tag===0x45};
 return null;
}
function mapHeader(d){const h=bytes(d.p,d.table?64:40);if(h[8]!==d.tag)throw Error('dictionary_tag');const exp=h[d.table?17:20];if(exp>11)throw Error('dictionary_bound');return {h,count:2**exp,nodes:d.p.add(d.table?32:24).readPointer()};}
function lookupMap(d,key){
 const {count,nodes}=mapHeader(d);let index=hash(key)&(count-1);const visited=new Set();
 for(let i=0;i<128;i++){if(index<0||index>=count||visited.has(index))throw Error('map_chain');visited.add(index);const n=nodes.add(index*24),tag=n.add(9).readU8();if((tag===0x44||tag===0x54)&&keyString(n.add(16).readPointer())===key)return (n.add(8).readU8()&15)===0?null:n;const delta=n.add(12).readS32();if(!delta)return null;index+=delta;}
 throw Error('map_chain_bound');
}
function field(slot,key){if(!slot)return null;const d=dictionary(slot);return d?lookupMap(d,key):null;}
function globalField(key){return lookupMap({p:ptr(C.G),tag:5,table:true},key);}
function currentScene(){
 const own=globalField('main_player_id');if(!own||scalar(own)!==C.own_entity_id)throw Error('own_actor_changed');
 const space=globalField('space'),sid=field(space,'dungeon_sid'),scene=field(space,'_space_id');
 if(!sid||!scene||scalar(sid)!==C.dungeon_sid||scalar(scene)!==C.scene_id)throw Error('scene_changed');
 const gui=globalField('gui_dispatcher');if(!gui||gui.add(8).readU8()!==0x4c||!gui.readPointer().equals(ptr(C.gui_dispatcher)))throw Error('gui_dispatcher_changed');
 return {scene_id:C.scene_id,dungeon_sid:C.dungeon_sid};
}
function sameSlot(a,b){return a.add(8).readU8()===b.add(8).readU8()&&a.readPointer().equals(b.readPointer());}
function callbackContext(L){
 const binding=C.rpc_receiver_binding||C.receiver_binding,events=C.rpc_events||C.events;
 const ci=L.add(0x28).readPointer(),fn=ci.readPointer(),self=fn.add(16),eventSlot=fn.add(32),data=fn.add(48);
 if(self.add(8).readU8()!==0x4c||!self.readPointer().equals(ptr(C.gui_dispatcher)))return null;
 const top=Number(L.add(0x18).readPointer().sub(fn).toString());
 // Unrelated GUI notifications can have more arguments. Only enforce this
 // callback's argument bound after proving its exact caller and callsite.
 let previous=ci.add(0x10).readPointer();const visited=new Set();
 for(let depth=0;depth<6&&!previous.isNull();depth++){
  if(visited.has(previous.toString()))throw Error('frame_cycle');visited.add(previous.toString());
  const f=previous.readPointer();
  if(f.add(8).readU8()===0x46){
   const closure=f.readPointer(),prototype=closure.add(32).readPointer(),pin=binding.routes[0];
   if(prototype.equals(ptr(pin.prototype))){
    if(!closure.equals(ptr(pin.closure)))throw Error('callback_closure_changed');
    const route=receiverNaturalBody(closure,prototype,pin);if(!route)return null;
    const pc=previous.add(0x20).readPointer(),site=events.find(e=>pc.equals(ptr(route.code_pointer).add((e.pc+1)*4)));
    if(!site)throw Error('callback_dispatch_site');
    if(!Number.isSafeInteger(top)||top<64||top>256||top%16)throw Error('dispatch_stack_bound');
    const base=f.add(16),owner=base,original=base.add(16),end=site.pc===70;
    if(owner.add(8).readU8()!==0x4c||!owner.readPointer().equals(ptr(C.server_player))||!sameSlot(base.add((end?6:4)*16),self)||!sameSlot(base.add((end?7:5)*16),eventSlot)||!sameSlot(base.add((end?8:6)*16),data)||(!end&&!sameSlot(original,data)))throw Error('callback_argument_identity');
    return {event:site,data:original};
   }
  }
  previous=previous.add(0x10).readPointer();
 }
 return null;
}
const STRUCTURAL=new Set(['CRI_DMG','BASH_DMG','ORD_DMG','ABR_DMG','CRI_HEAL']);
const SETTLEMENT=new Set([23700043,20901210,23700033,2050310511]);
function numericAmount(v){const n=v?scalar(v):null;if(typeof n!=='number'||!Number.isFinite(n)||n<0||n>Number.MAX_SAFE_INTEGER)throw Error('invalid_damage_amount');return n;}
function eachEntry(slot,visit,budget){
 const d=dictionary(slot);if(!d)throw Error('unresolved_dictionary');const {h,count,nodes}=mapHeader(d);
 if(d.table&&d.p.add(20).readU32()!==0)throw Error('array_not_damage_dictionary');
 if((budget.bytes+=count*24)>C.max_snapshot_bytes)throw Error('snapshot_byte_bound');
 for(let i=0;i<count;i++){const n=nodes.add(i*24);if((n.add(8).readU8()&15)===0)continue;if(++budget.entries>4096)throw Error('snapshot_entry_bound');const tag=n.add(9).readU8();let key;if(tag===0x44||tag===0x54)key=keyString(n.add(16).readPointer());else if(tag===3){key=Number(n.add(16).readS64());if(!Number.isSafeInteger(key))throw Error('numeric_key_bound');}else throw Error('damage_key_type');visit(key,n);}
 const after=bytes(d.p,h.length);if(!after.every((x,i)=>x===h[i]))throw Error('snapshot_changed');
}
function skillSnapshot(data,actor=C.own_entity_id,budget={bytes:0,entries:0}){
 const players=field(data,'combat_stat'),own=field(players,actor);if(!own)return null;
 const detail=field(own,'combat_stat_detail');if(!detail)return null;
 const totals=new Map();let targets=0;
 eachEntry(detail,(target,stat)=>{
  if(typeof target!=='string'||++targets>32)throw Error('target_map_bound');
  const damage=field(stat,'damage');if(!damage)return;
  const seen=new Set();
  eachEntry(damage,(key,value)=>{
   if(STRUCTURAL.has(key))return;
   if(typeof key==='string'&&!/^[1-9][0-9]*$/.test(key))throw Error('unknown_damage_structure');
   const id=Number(key);if(!Number.isSafeInteger(id)||id<=0||seen.has(id))throw Error('duplicate_or_invalid_skill');seen.add(id);
   const amount=(totals.get(id)||0)+numericAmount(value);if(!Number.isFinite(amount)||amount>Number.MAX_SAFE_INTEGER)throw Error('damage_sum_bound');
   totals.set(id,amount);if(totals.size>512)throw Error('skill_count_bound');
  },budget);
 },budget);
 return Array.from(totals,([skill_id,damage])=>({skill_id,damage})).sort((a,b)=>a.skill_id-b.skill_id);
}
function observe(L){
 const context=callbackContext(L);if(!context)return;counters.matchedCallbacks++;
 const scene=currentScene(),mode=field(context.data,'stat_type');if(!mode||scalar(mode)!==context.event.stat_type)throw Error('stat_type_event_mismatch');
 const players=field(context.data,'combat_stat');
 if(!players){counters.unsupportedPayloads++;reportSchema(context);return;}
 const actors=[],actorSlots=new Map(),budget={bytes:0,entries:0};
 eachEntry(players,(actor,value)=>{
  if(typeof actor!=='string'||!actor.trim()||actor.length>128||/[\x00-\x1f\x7f]/.test(actor)||actors.includes(actor))throw Error('statistic_actor_identity');
  if(actors.length>=32)throw Error('statistic_actor_bound');actors.push(actor);
  actorSlots.set(actor,{tag:value.add(8).readU8(),pointer:value.readPointer()});
 },budget);
 actors.sort((a,b)=>a===b?0:a===C.own_entity_id?-1:b===C.own_entity_id?1:a.localeCompare(b));
 const snapshots=[];
 for(const actor of actors){const skills=skillSnapshot(context.data,actor,budget);if(skills!==null)snapshots.push({actor,skills});else bump(counters,'actorDetailMissing');}
 const stableActors=[];eachEntry(players,(actor,value)=>{
  const original=actorSlots.get(actor);
  if(!original||value.add(8).readU8()!==original.tag||!value.readPointer().equals(original.pointer))throw Error('statistic_actor_changed');
  stableActors.push(actor);
 },budget);
 if(stableActors.length!==actors.length||stableActors.some(actor=>!actors.includes(actor)))throw Error('statistic_actors_changed');
 if(!snapshots.length){counters.unsupportedPayloads++;reportSchema(context);return;}
 const duration=field(context.data,'time_cost'),durationCandidate=duration?numericAmount(duration):null;
 currentScene();
 if(sequence+snapshots.length>C.max_records){stop('record_budget');return;}
 for(const {actor,skills} of snapshots){
 bump(counters.actorSnapshots||(counters.actorSnapshots=Object.create(null)),actor);
 send({kind:'settlement_stat_snapshot',sequence:++sequence,own_entity_id:C.own_entity_id,scene,event:context.event,
  actor_entity_id:actor,actor_identity_verified:true,
  source:'natural_rpc_dungeon_show_statistic',receiver_identity_verified:true,observed_unix_ms:Date.now(),
  timestamp_kind:'callback_observed_not_hit_time',duration_candidate:durationCandidate,skills,
  settlement_skills:skills.filter(x=>SETTLEMENT.has(x.skill_id)),included_in_damage:false,fight_link_verified:false});
 }
}
function reportSchema(context){
 const tag=v=>v?v.add(8).readU8():null;
 const data=context.data,players=field(data,'combat_stat'),own=field(players,C.own_entity_id);
 const fields={data:tag(data),combat_stat:tag(players),own:tag(own)};
 for(const key of ['statistic','time_cost'])fields[key]=tag(field(data,key));
 for(const key of ['combat_stat_detail','own_skill_counter','own_skill_detail'])fields[key]=tag(field(own,key));
 const key=JSON.stringify([context.event.mode,fields]);if(schemaSeen.has(key)||schemaSeen.size>=8)return;schemaSeen.add(key);
 send({kind:'settlement_schema_diagnostic',event:context.event,own_entity_id:C.own_entity_id,scene:currentScene(),fields,
  included_in_damage:false,raw_payload_exported:false});
}
function stop(reason){if(closed)return;closed=true;armed=false;if(listener){listener.detach();listener=null;}send({kind:'stopped',reason,counters,snapshots:sequence,included_in_damage:false});}
rpc.exports={
 start(){
  if(closed||listener)throw Error('already_started_or_closed');if(Process.codeSigningPolicy==='required')throw Error('code_signing_required_stop');
  const entry=Process.getModuleByName('yysls.exe').base.add(C.rva),actual=Array.from(bytes(entry,C.expected_prefix.length/2)).map(x=>x.toString(16).padStart(2,'0')).join('');
  const shared=C.shared_dispatch;
  if(shared){
   if(shared.rva!==C.rva||shared.original_prefix!==C.expected_prefix||typeof shared.attached_prefix!=='string'||shared.attached_prefix.length!==C.expected_prefix.length||!/^[0-9a-f]+$/.test(shared.attached_prefix))throw Error('shared_dispatch_receipt_invalid');
   if(actual!==shared.attached_prefix)throw Error('shared_dispatch_changed');
  }else if(actual!==C.expected_prefix)throw Error('dispatch_code_changed');
  currentScene();
  listener=Interceptor.attach(entry,{onEnter(args){if(!armed||closed)return;if(++counters.callbacks>C.max_callbacks){stop('callback_budget');return;}try{const L=args[0];if(!L.add(0x20).readPointer().equals(ptr(C.global_state)))return;if(C.panel_mode){observePanel(L);if(C.rpc_receiver_binding&&!closed)observe(L);}else observe(L);}catch(e){counters.errors++;send({kind:'diagnostic_error',message:String(e),included_in_damage:false});stop('layout_or_scope_failure');}}});
  setTimeout(()=>stop('agent_deadline'),C.agent_deadline_ms);send({kind:'ready',mode:'disarmed',included_in_damage:false});return true;
 },
 arm(){if(closed||!listener||armed)throw Error('not_ready');currentScene();armed=true;send({kind:'armed',included_in_damage:false});return true;},
 stop(){stop('host_requested');return true;}
};
