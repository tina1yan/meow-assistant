// Evidence-backed match roster decoder. Never infers identities from damage totals.
const {decode}=require('@msgpack/msgpack');
const crypto=require('crypto');
const {nickname}=require('./p1-local-character.cjs');
const MATCH_ROSTER_METHOD=1376711304;
function namesFromMatchWrapper(bytes,methodIndex=MATCH_ROSTER_METHOD){
 if(methodIndex!==MATCH_ROSTER_METHOD)return [];
 const a=decode(bytes,{useBigInt64:true});
 if(!Array.isArray(a)||a.length!==3||a[0]!==3||a[1]!==0)return [];
 const players=a[2]?.players_data;
 if(!players||Array.isArray(players)||typeof players!=='object')return [];
 const rows=[];
 for(const [id,p] of Object.entries(players)){
  if(!p||typeof p!=='object'||typeof p.pid!=='string'||p.pid!==id||!id.length)continue;
  if(typeof p.nickname!=='string'||!p.nickname.trim()||Buffer.byteLength(p.nickname,'utf8')>256||/[\u0000-\u001f\u007f]/u.test(p.nickname))continue;
  rows.push({idHash:crypto.createHash('sha256').update(id,'utf8').digest('hex').slice(0,16),name:p.nickname,nameSource:'wire.match.players_data.nickname',identityEvidence:{methodIndex:MATCH_ROSTER_METHOD,argumentPath:'args[2].players_data[pid].nickname',pidEqualsDictionaryKey:true}});
 }
 return rows;
}
// A detailed settlement names targets inside each participant's breakdown.
// Only a target with the exact key of a participant is a character name here.
function namesFromSettlement(decoded, actors) {
 if(actors.length>500)return [];
 const hashes=new Set(actors.map(row=>row.actorHash)), roster=new Map(), names=new Map();
 for(const key of Object.keys(decoded.combat_stat)){
  const idHash=crypto.createHash('sha256').update(key).digest('hex').slice(0,16);
  if(hashes.has(idHash))roster.set(key,idHash);
 }
 for(const actor of Object.values(decoded.combat_stat)){
  for(const group of [actor.combat_stat_detail, actor.own_skill_detail]){
   for(const [target, row] of Object.entries(group || {})){
    const idHash=roster.get(target), name=idHash && nickname(row.name);
    if(!name)continue;
    if(!names.has(idHash))names.set(idHash,name);
    else if(names.get(idHash)!==name)names.set(idHash,null);
   }
  }
 }
 return [...names].filter(([,name])=>name).map(([idHash,name])=>({
  idHash,name,nameSource:'wire.dungeon_settlement.target.name',
  identityEvidence:{methodIndex:779606888,targetEqualsParticipantKey:true},
 }));
}
module.exports={MATCH_ROSTER_METHOD,namesFromMatchWrapper,namesFromSettlement};
