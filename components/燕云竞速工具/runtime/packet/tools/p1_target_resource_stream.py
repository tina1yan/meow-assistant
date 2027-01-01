"""Replicated NPC qi/max state; never per-player qi damage output."""
import math
from p1_buff_stream import BuffStream, hashed
from p1_boss_health_stream import _BOSS_TEMPLATES

class TargetResourceStream(BuffStream):
 def __init__(self):
  super().__init__(); self.positive=set(); self.maximum={}
 def invalidate(self,reason,actor=None,clear=True):
  super().invalidate(reason,actor,clear)
  if actor is None:self.positive.clear();self.maximum.clear()
  else:self.positive.discard(actor);self.maximum.pop(actor,None)
 def key(self,v):
  if v.HasField('svalue') and v.svalue in (b'2',b'2_MAX'):return v.svalue.decode('ascii')
  return super().key(v)
 def consume(self,msg):
  old=set(self.positive)
  if msg.DESCRIPTOR.name=='SpaceData' and msg.HasField('dict'):
   self.invalidate('space-data-reset');self.guids.clear();self.classes.clear()
  self._ids(msg);out=[]
  for actor in old-self.positive:out.append({'targetActorHash':actor,'kind':'target-qi-state','weak':None,'reason':'identity-invalidated'})
  initial=msg.DESCRIPTOR.name=='AreaCreateEntityMsg'
  # When capture starts mid-combat, the full entity-create packet may already
  # have passed. A later property batch carrying the pinned Boss template No
  # can safely restore NPC class for the associated actor ID before processing
  # any Qi properties from that same batch.
  def discover(m, path=(), actor=None):
   if 'guid' in m.DESCRIPTOR.fields_by_name and m.HasField('guid'):
    actor=self.guids.get(m.guid,actor)
   if m.DESCRIPTOR.name=='PropItem':
    if m.HasField('eid') and m.eid:actor=hashed(m.eid)
    path=[self.key(x) for x in m.path] if m.path else list(path)
    if m.HasField('name'):path=path+[self.key(m.name)]
    if path==['No'] and actor and m.HasField('value') and m.oper!=4:
     template=self.value(m.value)
     if type(template) is int and template in _BOSS_TEMPLATES:self.classes[actor]='Npc'
   for f,v in m.ListFields():
    if f.type==f.TYPE_MESSAGE:
     for sub in (v if f.is_repeated else [v]):discover(sub,path,actor)
  discover(msg)
  def walk(m,path,actor=None):
   fields=m.DESCRIPTOR.fields_by_name
   if 'guid' in fields and m.HasField('guid'):actor=self.guids.get(m.guid,actor)
   if m.DESCRIPTOR.name=='AreaCreateEntityMsg':
    self.positive.discard(actor);self.maximum.pop(actor,None)
   if m.DESCRIPTOR.name=='PropItem':
    if m.HasField('eid') and m.eid:actor=hashed(m.eid)
    if m.path:path=[self.key(x) for x in m.path]
    if m.HasField('name'):path=path+[self.key(m.name)]
    if path in (['attr'],['attr','dynamic_attr']) and not initial and self.classes.get(actor)=='Npc':
     self.invalidate('resource-container-replaced',actor)
     out.append({'kind':'target-qi-state','targetActorHash':actor,'reason':'resource-container-replaced'})
    if len(path)==3 and path[:2]==['attr','dynamic_attr'] and path[2]=='2_MAX' and self.classes.get(actor)=='Npc':
     val=self.value(m.value) if m.HasField('value') and m.oper!=4 else None
     if isinstance(val,(int,float)) and not isinstance(val,bool) and math.isfinite(val) and val>0:self.maximum[actor]=val
     else:self.maximum.pop(actor,None)
    if len(path)==3 and path[:2]==['attr','dynamic_attr'] and path[2] in ('2',2) and self.classes.get(actor)=='Npc':
     if m.oper==4 or not m.HasField('value'):
      self.invalidate('resource-invalidated',actor);out.append({'kind':'target-qi-state','targetActorHash':actor,'reason':'resource-invalidated'})
      return
     val=self.value(m.value)
     if initial:self.positive.discard(actor)
     if isinstance(val,(float,int)) and not isinstance(val,bool) and math.isfinite(val) and val>=0:
      if val>0:self.positive.add(actor)
      weak=False if val>0 else True if actor in self.positive else None
      out.append({'kind':'target-qi-state','targetActorHash':actor,'currentQi':val,'weak':weak,'initial':initial,'operation':m.oper,'basis':'received resource2 state; prior positive value establishes nonzero capacity; no attacker output inferred'})
     else:
      self.invalidate('resource-value-invalid',actor);out.append({'kind':'target-qi-state','targetActorHash':actor,'reason':'resource-value-invalid'})
   for f,v in m.ListFields():
    if f.type==f.TYPE_MESSAGE:
     for sub in (v if f.is_repeated else [v]):walk(sub,path,actor)
  walk(msg,[])
  for row in out:
   if row.get('currentQi') is not None and row.get('targetActorHash') in self.maximum:row['maxQi']=self.maximum[row['targetActorHash']]
  return out
