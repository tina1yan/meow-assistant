/* Same unpack Hook only. Read fixed caller frames; do not scan or invoke game APIs.
 * Only statically/live preflight-verified receiver prototypes and callsites qualify.
 */
// Per-session, exact pinned pending routes only. This does not invoke the
// engine materializer. Verify after the game's own call made the body readable.
const receiverNaturalBodies=new Map();
function receiverNaturalBody(closure,prototype,route){
 if(route.verification_state!=='pending_natural_callback')return route;
 if(!closure.equals(ptr(route.closure)))throw Error('receiver_deferred_closure_changed');
 const key=route.method+':'+route.prototype;
 if(receiverNaturalBodies.has(key))return receiverNaturalBodies.get(key);
 const words=route.expected_code,constants=route.expected_constants,types=route.expected_constant_types;
 if(!Array.isArray(words)||words.length!==route.word_count||words.length<1||words.length>128||words.some(x=>!Number.isInteger(x)||x<0||x>0xffffffff)
    ||!Array.isArray(constants)||constants.length>32||!Array.isArray(types)||constants.length!==types.length
    ||typeof route.expected_source!=='string'||route.expected_source.length>256)throw Error('receiver_deferred_contract_bound');
 const cb=bytes(closure,40),pb=bytes(prototype,72);
 if(cb[8]!==6||!closure.add(32).readPointer().equals(prototype)||pb[8]!==14)throw Error('receiver_deferred_layout');
 if(pb[24]===0){counters.receiverPendingCallbacks=(counters.receiverPendingCallbacks||0)+1;return null;}
 if(pb[24]!==1)throw Error('receiver_deferred_readiness_unknown');
 const meta=prototype.add(48).readPointer();
 if(meta.isNull()||meta.toInt32()%8!==0)throw Error('receiver_deferred_metadata_pointer');
 if(keyString(prototype.add(64).readPointer(),256)!==route.expected_source)throw Error('receiver_deferred_source_mismatch');
 const mh=bytes(meta,32),code=meta.add(24).readPointer(),kp=meta.add(16).readPointer();
 const actual=bytes(code,words.length*4);
 for(let i=0;i<words.length;i++)if(code.add(i*4).readU32()!==words[i])throw Error('receiver_deferred_body_mismatch');
 for(let i=0;i<constants.length;i++){
  const slot=kp.add(i*16),tag=slot.add(8).readU8(),type=types[i],expected=constants[i];let got;
  if(type==='nil'){if(tag!==0)throw Error('receiver_deferred_constant_type');got=null;}
  else if(type==='integer'){if(tag!==3)throw Error('receiver_deferred_constant_type');got=scalar(slot);}
  else if(type==='number'){if(tag!==19)throw Error('receiver_deferred_constant_type');got=scalar(slot);}
  else if(type==='boolean'){if(tag!==1&&tag!==17)throw Error('receiver_deferred_constant_type');got=scalar(slot);}
  else if(type==='string'){if(tag!==0x44&&tag!==0x54)throw Error('receiver_deferred_constant_type');got=keyString(slot.readPointer(),256);}
  else throw Error('receiver_deferred_constant_type');
  if(got!==expected)throw Error('receiver_deferred_constant_mismatch');
 }
 const same=(p,b)=>{const now=bytes(p,b.length);return now.every((x,i)=>x===b[i]);};
 if(!same(closure,cb)||!same(prototype,pb)||!same(meta,mh)||!same(code,actual))throw Error('receiver_deferred_body_changed');
 const verified={...route,code_pointer:code.toString(),exact_body_verified:true,verification_state:'verified_natural_callback'};
 receiverNaturalBodies.set(key,verified);
 bump(counters.receiverNaturalVerified||(counters.receiverNaturalVerified={}),route.method);
 send({kind:'receiver_body_verified',method:route.method,verification_state:'verified_natural_callback',observed_unix_ms:Date.now(),game_function_called:false});
 return verified;
}

function receiverContext(L){
 const cfg=C.receiver_binding;if(!cfg)return null;
 let ci=L.add(cfg.frame_offsets.state_ci).readPointer();const visited=new Set();
 for(let depth=0;depth<cfg.max_frames;depth++){
  if(ci.isNull())break;const key=ci.toString();if(visited.has(key))throw Error('receiver_frame_cycle');visited.add(key);
  const f=ci.readPointer(),tag=f.add(8).readU8();
  if(tag===0x46){
   const closure=f.readPointer();if(closure.add(8).readU8()!==6)throw Error('receiver_closure_tag');
   const prototype=closure.add(32).readPointer(),bound=cfg.routes.find(x=>prototype.equals(ptr(x.prototype)));
    const route=bound?receiverNaturalBody(closure,prototype,bound):null;
    if(bound&&!route)return null;
   if(route){
    bump(counters.receiverRoutes,route.method);
    const pc=ci.add(cfg.frame_offsets.saved_pc).readPointer();
    const site=route.sites.find(x=>pc.equals(ptr(route.code_pointer).add((x.call_pc+1)*4)));
    if(!site){counters.receiverCallsiteMiss++;const delta=pc.sub(ptr(route.code_pointer)).toInt32();if(delta>=0&&delta<=route.word_count*4&&delta%4===0)bump(counters.receiverCallsiteOffsets,route.method+':'+(delta/4));return null;}
    // Validate caller argument registers for every matched route, even when its
    // event is not a damage event. Otherwise an incorrect frame base can masquerade
    // as123 non-Behit events without ever testing the input identity hypothesis.
    const base=f.add(16),current=L.add(cfg.frame_offsets.state_ci).readPointer().readPointer();
    const input=current.add(16),expected=base.add(site.input_register*16);
    const it=input.add(8).readU8(),et=expected.add(8).readU8();
    if((it&15)!==4||(et&15)!==4||!input.readPointer().equals(expected.readPointer())){counters.receiverInputMismatch++;return null;}
    counters.receiverInputMatched++;bump(counters.receiverInputMatchedRoutes,route.method+':'+site.payload_kind);
    // Event diagnostics retain bounded numeric IDs/type tags only, never strings
    // or arbitrary payloads. A missing Behit can be type mismatch or another ID.
    const eventSlot=base.add(route.event_register*16),eventTag=eventSlot.add(8).readU8();
    bump(counters.receiverEventValueTags,eventTag);
    const event=(eventTag===3||eventTag===19)?scalar(eventSlot):null;
    if(!Number.isSafeInteger(event)){counters.receiverEventNonInteger++;counters.receiverNonBehit++;return null;}
    const eventKey=String(event);
    if(Object.prototype.hasOwnProperty.call(counters.receiverNumericEventIds,eventKey)||Object.keys(counters.receiverNumericEventIds).length<32)bump(counters.receiverNumericEventIds,eventKey);
    else counters.receiverNumericEventIdsOverflow++;
    const schema=(cfg.event_schemas||[{event_id:cfg.behit_event_id,event_name:'Behit'}]).find(row=>row.event_id===event);
    if(!schema){counters.receiverNonBehit++;return null;}
    counters.receiverEventBound++;bump(counters.receiverBoundEvents,schema.event_name);const result={method:route.method,event_id:event,event_name:schema.event_name,payload_kind:site.payload_kind,frame_depth:depth};if(schema.diagnostic_only===true)result.diagnostic_only=true;if(route.target_binding)Object.assign(result,receiverTarget(base,route.target_binding));return result;
   }
  }
  ci=ci.add(cfg.frame_offsets.previous).readPointer();
 }
 counters.receiverNoKnownFrame++;return null;
}
function receiverPositional(v,context){
 if(!context||context.payload_kind!=='args')return [];
 // client_sync_local starts args with eid, unlike the proven Behit positional
 // contract. Recognize its route for diagnostics; do not guess its damage offset.
 if(context.method==='client_sync_local'){counters.positionalUnsupportedRoute++;return [];}
 // Custom list semantics are evidenced; no guessed integer-keyed dictionary coercion.
 if(v.add(8).readU8()!==0x49){counters.positionalUnsupportedRoot++;return [];}
 const p=v.readPointer(),head=bytes(p,40);if(head[8]!==9)throw Error('receiver_list_tag');
 const name=context.event_name||'Behit',hp=name==='HpHarmText';
 if(!['Behit','BehitWithoutAnim','HpHarmText'].includes(name)){counters.positionalUnsupportedRoute++;return [];}
 const count=p.add(16).readU32();if(hp?count!==3:(count<5||count>17)){counters.positionalLengthRejected++;return [];}
 const a=p.add(24).readPointer(),fields={};
 const slots=hp?[['damage',0],['fromer_id',1],['skill_id',2]]:[['damage',0],['fromer_id',2],['skill_id',3],['calcpoint_id',4]];
 for(const [key,index] of slots){
  const x=scalar(a.add(index*16));if(x!==null)fields[key]=x;
 }
 if(typeof fields.fromer_id!=='string'||!Number.isSafeInteger(fields.skill_id)||typeof fields.damage!=='number'||!Number.isFinite(fields.damage)){counters.positionalTypesRejected++;return [];}
 // Keep only numeric optional schema fields. Do not infer damage type, flag
 // meaning, absorption or HP loss; absent/unsupported values remain absent.
 if(!hp){for(const [key,index] of [['hurt',1],['absorbed_heal',11],['flag',14]]){
  if(index>=count)continue;
  const x=scalar(a.add(index*16));
  if(typeof x==='number'&&Number.isFinite(x)&&(key!=='flag'||Number.isSafeInteger(x)))fields[key]=x;
 }}
 counters.positionalCandidates++;return [fields];
}

// Receiver identity is separate from source and from unproven final damage semantics.
// Read only a statically pinned local register and instance-owned id. No getter,
// class fallback, game invocation, arbitrary memory scan or target reconstruction.
function receiverTarget(base,cfg){
 const result={receiver_entity_id:null,receiver_identity_verified:false,
  receiver_identity_status:'unresolved_instance_id',damage_target_semantics_verified:false};
 if(cfg.status!=='static_receiver_register_verified_not_live_target'||cfg.id_field!=='id'||![5,6].includes(cfg.entity_register))throw Error('receiver_target_contract');
 const slot=base.add(cfg.entity_register*16),tag=slot.add(8).readU8(),entity=slot.readPointer();
 let map,isMap;
 if(tag===0x4c){const h=bytes(entity,48);if(h[8]!==12||h[40]!==0x5a)throw Error('receiver_target_instance_layout');map=entity.add(32).readPointer();isMap=true;}
 else if(tag===0x45){map=entity;isMap=false;}
 else{result.receiver_identity_status='unsupported_receiver_value';return result;}
 const idSlot=lookup(map,cfg.id_field,isMap),id=idSlot?scalar(idSlot):null;
 if(typeof id!=='string'||id.length===0)return result;
 if(cfg.requested_eid_register!==null){
  if(cfg.requested_eid_register!==1)throw Error('receiver_target_eid_register');
  const requested=scalar(base.add(16));
  if(typeof requested!=='string'||requested!==id)throw Error('receiver_target_eid_mismatch');
  result.receiver_requested_eid=requested;
 }
 if(!slot.readPointer().equals(entity)||slot.add(8).readU8()!==tag)throw Error('receiver_target_changed');
 if(isMap&&!entity.add(32).readPointer().equals(map))throw Error('receiver_target_map_changed');
 const again=lookup(map,cfg.id_field,isMap);
 if(!again||scalar(again)!==id)throw Error('receiver_target_id_changed');
 result.receiver_entity_id=id;result.receiver_identity_verified=true;result.receiver_identity_status='verified_caller_receiver_instance_id';return result;
}
