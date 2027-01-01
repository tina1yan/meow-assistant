"""Server-derived identity context; no guessed or hardcoded Chinese labels."""
import hashlib
from property_preset import get_preset
def actor_hash(value):return hashlib.sha256(value).hexdigest()[:16]
def scalar(v):
 for name in ('sindex','ivalue','fvalue','dvalue','bvalue','svalue'):
  if v.HasField(name):return getattr(v,name)
 return None
def properties(items,parent=(),preset=None):
 decode=preset.key if preset else scalar
 for item in items:
  path=tuple(decode(v) for v in item.path) if item.path else parent
  if item.HasField('name'):path+= (decode(item.name),)
  path=tuple(x for x in path if x is not None)
  if item.HasField('value'):yield path,scalar(item.value),item.oper
  if item.HasField('dict'):yield from properties(item.dict.item,path,preset)

class EncounterIdentity:
 def __init__(self):self.preset=get_preset();self.npcs={};self.spaces={};self.guid_spaces={};self.emitted={}
 def consume(self,msg):
  typ=msg.DESCRIPTOR.name
  if typ=='SpaceData' and msg.HasField('dict'):
   out=[{'kind':'encounter-space-reset','spaceHash':sh,'reason':'space-data-reset'} for sh in self.spaces]
   self.spaces.clear();self.guid_spaces.clear();self.npcs.clear();self.emitted.clear()
   return out
  if typ=='AoiGuid':
   out=[]
   for field in ('leave','remove'):
    for guid in getattr(msg,field):
     sh=self.guid_spaces.pop(guid,None)
     if sh is not None:
      self.spaces.pop(sh,None);self.emitted.pop(sh,None)
      out.append({'kind':'encounter-space-reset','spaceHash':sh,'reason':'observed_aoi_'+field})
   return out
  if typ=='AreaCreateEntityMsg' and msg.guid in self.guid_spaces and (msg.name!=b'SpaceData' or self.guid_spaces[msg.guid]!=actor_hash(msg.id)):
   sh=self.guid_spaces.pop(msg.guid);self.spaces.pop(sh,None);self.emitted.pop(sh,None)
   return [{'kind':'encounter-space-reset','spaceHash':sh,'reason':'guid-rebound'}]+self.consume(msg)
  if typ=='AreaCreateEntityMsg' and msg.name==b'Npc':
   row={'actorHash':actor_hash(msg.id),'entityClass':'Npc'}
   mapping={'No':'npcTemplateNo','custom_value_id':'customValueId','serial_id':'serialId'}
   for path,v,op in properties(msg.props.props,preset=self.preset):
    if len(path)==1 and path[0] in mapping and isinstance(v,int):row[mapping[path[0]]]=v
   self.npcs[row['actorHash']]=row
   return self.contexts()
  if typ=='AreaCreateEntityMsg' and msg.name==b'SpaceData':
   sh=actor_hash(msg.id);self.guid_spaces[msg.guid]=sh;self.spaces[sh]={'spaceHash':sh,'npcSerials':{}};items=msg.props.props
  elif typ=='AoiProp':
   items=msg.props
   if msg.guid not in self.guid_spaces:
    if self.guid_spaces:return []
    pending=list(items)
    while pending:
     item=pending.pop()
     if item.HasField('eid'):return []
     if item.HasField('dict'):pending.extend(item.dict.item)
    # Binding after entry misses SpaceData's create packet. Only the exact
    # pinned dungeon property paths identify this GUID as a scene container.
    # The local key is not a claim about the absent wire entity ID.
    rows=list(properties(items,preset=self.preset))
    paths=(path for path,value,op in rows)
    if not any(path in (('dungeon','is_in_boss_battle'),('dungeon','dungeon_finish'),('dungeon','dungeon_game_id')) or
               len(path)==3 and path[:2]==('dungeon','npcs') and isinstance(path[2],bytes) for path in paths):return []
    sh=actor_hash(('unresolved-space-guid:'+str(msg.guid)).encode('ascii'))
    self.guid_spaces[msg.guid]=sh
    self.spaces[sh]={'spaceHash':sh,'npcSerials':{},'identityBasis':'wire.dungeon-properties.guid'}
   sh=self.guid_spaces[msg.guid]
  else:return []
  state=self.spaces[sh];changed=False
  for path,v,op in properties(items,preset=self.preset):
   key={('dungeon_sid',):'dungeonSid',('dungeon','dungeon_game_id'):'dungeonGameId'}.get(path)
   if key and type(v) is int:state[key]=v;changed=True
   if typ=='AreaCreateEntityMsg':
    key={('dungeon','dungeon_is_all_dead'):'initialAllDead',
         ('dungeon','dungeon_finish'):'initialFinished',
         ('dungeon','is_in_boss_battle'):'initialInBattle'}.get(path)
    if key and type(v) in (bool,int) and v in (0,1):state[key]=bool(v);changed=True
   # Exact preset dictionary: 2817=dungeon, 6125=npcs.
   if len(path)==3 and path[:2]==('dungeon','npcs') and isinstance(path[2],bytes) and isinstance(v,int):
    state['npcSerials'][actor_hash(path[2])]=v;changed=True
  return self.emit([state]) if changed else []
 def context(self,state):
  return {'kind':'encounter-identity','spaceHash':state['spaceHash'],'dungeonSid':state.get('dungeonSid'),'dungeonGameId':state.get('dungeonGameId'),'npcs':[{**self.npcs[h],'dungeonSerialId':serial} for h,serial in state['npcSerials'].items() if h in self.npcs],'preset':self.preset.id,'nameSource':None,
          **{key:state[key] for key in ('initialAllDead','initialFinished','initialInBattle') if key in state},
          **({'identityBasis':state['identityBasis']} if 'identityBasis' in state else {})}
 def emit(self,states):
  out=[]
  for state in states:
   row=self.context(state);key=state['spaceHash']
   if self.emitted.get(key)==row:continue
   self.emitted[key]=row;out.append(row)
  return out
 def contexts(self):return self.emit(s for s in self.spaces.values() if any(h in self.npcs for h in s['npcSerials']))
