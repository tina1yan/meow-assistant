/* Isolated per-actor panel candidates, never timestamped damage events. */
const panelActors=new Set();
function panelIdentity(owner){
 let container=owner;
 for(const [key,prefix] of [['page_data','panelPageData'],['target_info','panelTargetInfo']]){
  container=field(container,key);
  if(!container){bump(counters,prefix+'Missing');return null;}
  if(![0x4c,0x45,0x4a,0x5a].includes(container.add(8).readU8())){bump(counters,prefix+'UnsupportedType');return null;}
 }
 const pid=field(container,'pid');
 if(!pid){bump(counters,'panelPidMissing');return null;}
 if(![0x44,0x54].includes(pid.add(8).readU8())){bump(counters,'panelPidUnsupportedType');return null;}
 const text=pid.readPointer(),tag=text.add(8).readU8();
 if(tag!==4&&tag!==20)throw Error('panel_pid_string_tag');
 const length=tag===4?text.add(17).readU8():Number(text.add(24).readU64());
 if(!Number.isSafeInteger(length)||length<1||length>128){bump(counters,'panelPidInvalidValue');return null;}
 const actor=scalar(pid);
 if(typeof actor!=='string'||!actor.trim()||actor.length>128||/[\x00-\x1f\x7f]/.test(actor)){bump(counters,'panelPidInvalidValue');return null;}
 return actor;
}
function panelContext(L){
 const ci=L.add(0x28).readPointer(),fn=ci.readPointer(),self=fn.add(16),event=fn.add(32),payload=fn.add(48);
 if(self.add(8).readU8()!==0x4c||!self.readPointer().equals(ptr(C.gui_dispatcher)))return null;
 let previous=ci.add(0x10).readPointer();const visited=new Set();
 for(let depth=0;depth<6&&!previous.isNull();depth++){
  if(visited.has(previous.toString()))throw Error('panel_frame_cycle');visited.add(previous.toString());
  const f=previous.readPointer();
  if(f.add(8).readU8()===0x46){
   const closure=f.readPointer(),prototype=closure.add(32).readPointer(),pin=C.receiver_binding.routes[0];
   if(prototype.equals(ptr(pin.prototype))){
    if(!closure.equals(ptr(pin.closure)))throw Error('panel_closure_changed');
    const route=receiverNaturalBody(closure,prototype,pin);if(!route)return null;
    const pc=previous.add(32).readPointer(),site=C.events.find(e=>pc.equals(ptr(route.code_pointer).add((e.pc+1)*4)));
    if(!site||site.pc!==84)throw Error('panel_dispatch_site');
    const top=Number(L.add(24).readPointer().sub(fn).toString());
    if(!Number.isSafeInteger(top)||top<64||top>256||top%16)throw Error('panel_dispatch_stack_bound');
    const base=f.add(16),owner=base;
    if(!sameSlot(base.add(8*16),self)||!sameSlot(base.add(9*16),event)||!sameSlot(base.add(10*16),payload))throw Error('panel_argument_identity');
    if(owner.add(8).readU8()!==0x4c)throw Error('panel_controller_tag');
    const object=owner.readPointer(),header=bytes(object,48);
    if(header[8]!==12||header[24]!==0x4b||header[40]!==0x5a||!object.add(16).readPointer().equals(ptr(C.panel_class)))throw Error('panel_controller_class');
    const pid=panelIdentity(owner);if(pid===null)return null;
    // Natural visible target only; never relabel a peer as the local player.
    if(!panelActors.has(pid)&&panelActors.size>=32)throw Error('panel_actor_bound');
    const mode=field(owner,'statistic_type'),tag=mode?mode.add(8).readU8():null;
    if(tag!==3||scalar(mode)!==C.panel_types.DAMAGE_TYPE){bump(counters,'panelNonDamageSkipped');return null;}
    const data=base.add(16),list=field(data,'show_skills'),out=field(payload,'show_skills');
    if(!list||!out||!sameSlot(list,base.add(5*16))||!sameSlot(list,out))throw Error('panel_list_identity');
    const total=field(data,'total_dmg'),duration=field(data,'total_time');
    if(!total||!duration||!sameSlot(total,base.add(3*16))||!sameSlot(duration,base.add(2*16)))throw Error('panel_totals_identity');
    return {owner,object,header,pid,mode:scalar(mode),event:site,list,total,duration};
   }
  }
  previous=previous.add(16).readPointer();
 }
 return null;
}
function panelSkills(list){
 const p=list.readPointer(),tag=list.add(8).readU8();let size,count,start;
 if(tag===0x49){size=40;count=p.add(16).readU32();start=p.add(24).readPointer();}
 else if(tag===0x45){size=64;count=p.add(20).readU32();start=p.add(24).readPointer();}
 else throw Error('panel_list_type');
 const head=bytes(p,size);
 if(head[8]!== (tag&0x3f)||count>512)throw Error('panel_list_bound');
 // Existing Lua-table layout: array capacity is not its logical length.
 // Reject hybrid/sparse hash lists rather than guessing their ordering.
 if(tag===0x45){const d=dictionary(list),h=mapHeader(d);for(let i=0;i<h.count;i++)if((h.nodes.add(i*24+8).readU8()&15)!==0)throw Error('panel_list_hash_items');}
 if(size+count*16>C.max_snapshot_bytes)throw Error('snapshot_byte_bound');
 const original=bytes(start,count*16),seen=new Set(),skills=[];let budget=size+count*16;
 for(let i=0;i<count;i++){
  const row=start.add(i*16);if(row.add(8).readU8()===0){if(tag===0x49)throw Error('panel_list_nil');continue;}
  const d=dictionary(row);if(!d)throw Error('panel_skill_row_type');
  const h=mapHeader(d);budget+=h.h.length+h.count*24;
  if(budget>C.max_snapshot_bytes)throw Error('snapshot_byte_bound');
  const id=field(row,'skill_id'),amount=field(row,'damage');
  if(!id||!amount||![3,19].includes(id.add(8).readU8()))throw Error('panel_skill_schema');
  const skill_id=scalar(id),damage=numericAmount(amount);
  if(!Number.isSafeInteger(skill_id)||skill_id<=0||seen.has(skill_id))throw Error('duplicate_or_invalid_skill');
  seen.add(skill_id);skills.push({skill_id,damage});
  if(!bytes(d.p,h.h.length).every((v,j)=>v===h.h[j])||scalar(field(row,'skill_id'))!==skill_id||numericAmount(field(row,'damage'))!==damage)throw Error('panel_skill_changed');
 }
 if(!bytes(p,size).every((v,i)=>v===head[i])||!bytes(start,count*16).every((v,i)=>v===original[i]))throw Error('panel_list_changed');
 return skills.sort((a,b)=>a.skill_id-b.skill_id);
}
function observePanel(L){
 const context=panelContext(L);if(!context)return;counters.matchedCallbacks++;
 const scene=currentScene(),duration=numericAmount(context.duration),total=numericAmount(context.total),skills=panelSkills(context.list);
 if(!bytes(context.object,48).every((v,i)=>v===context.header[i])||scalar(field(context.owner,'statistic_type'))!==context.mode||panelIdentity(context.owner)!==context.pid)throw Error('panel_identity_changed');
 currentScene();if(sequence>=C.max_records){stop('record_budget');return;}
 panelActors.add(context.pid);
 bump(counters.actorSnapshots||(counters.actorSnapshots=Object.create(null)),context.pid);
 send({kind:'settlement_stat_snapshot',sequence:++sequence,own_entity_id:C.own_entity_id,scene,event:context.event,
  actor_entity_id:context.pid,actor_identity_verified:true,
  source:'natural_damage_statistic_panel',receiver_identity_verified:true,panel_identity_verified:true,
  statistic_type:C.panel_types.DAMAGE_TYPE,total_damage_candidate:total,observed_unix_ms:Date.now(),
  timestamp_kind:'callback_observed_not_hit_time',duration_candidate:duration,skills,
  settlement_skills:skills.filter(x=>SETTLEMENT.has(x.skill_id)),included_in_damage:false,fight_link_verified:false});
}
