"""Version-pinned Avatar HP and team HP properties, never damage estimates."""
import math
from p1_boss_health_stream import BossHealthStream, unsalt, supports_health
from p1_buff_stream import hashed


def health_number(value):
 return type(value) in (int,float) and math.isfinite(value) and 0<=value<=1e15


class MemberHealthStream(BossHealthStream):
 kind='member-health'
 entity_classes=('Avatar','AIAvatar')

 def __init__(self,preset=None):
  super().__init__(preset);self.team_hp={}

 def invalidate(self,reason,actor=None,clear=True):
  extra=[key for key in self.team_hp if (actor is None or key==actor) and key not in self.hp]
  super().invalidate(reason,actor,clear)
  for key in list(self.team_hp):
   if actor is None or key==actor:self.team_hp.pop(key,None)
  for key in extra:
   self.pending.append({'kind':self.kind,'actorHash':key,'available':False,'reason':reason})

 def consume(self,msg):
  out=super().consume(msg)
  for row in out:
   row.pop('npcTemplateNo',None)
   row.update(state=True,basis='wire.avatar.attr')
  if not supports_health(self.preset):return out
  for row in out:
   actor=row.get('actorHash')
   patch=self.health_patches.get(actor,{})
   # A new attr maximum/salt is not another HP measurement. Preserve the
   # latest direct team HP until an actual current-HP update or scope loss.
   if (actor in self.team_hp and 'currentHp' not in patch
       and (row.get('available') or row.get('reason')=='incomplete-health-snapshot')):
    maximum=unsalt(self.hp.get(actor,{}).get('maxHp'),self.hp.get(actor,{}).get('salt'))
    current=self.team_hp[actor]
    if not health_number(maximum) or maximum<=0 or current>maximum:maximum=None
    row.update(currentHp=current,maxHp=maximum,available=True,reason=None,
               basis='wire.team_nostub_data.HP')
   elif row.get('available') and actor in self.team_hp:
    # An attr HP update is newer than the previously received direct value.
    self.team_hp[actor]=row['currentHp']
  patches={};reset=False

  def walk(m,path=(),depth=0):
   nonlocal reset
   if depth>30:raise ValueError('Member health property nesting exceeds limit')
   if m.DESCRIPTOR.name=='PropItem':
    if m.path:path=tuple(self.preset.key(v) for v in m.path)
    if m.HasField('name'):path+=(self.preset.key(m.name),)
    if path in (('team_nostub_data',),('team_nostub_data','HP')):
     # A complete dictionary replacement invalidates any omitted members.
     if m.oper==4 or m.HasField('dict'):reset=True
    if len(path)==3 and path[:2]==('team_nostub_data','HP') and isinstance(path[2],bytes) and path[2]:
     patches[hashed(path[2])]=self.value(m.value) if m.HasField('value') and m.oper!=4 else None
   for f,value in m.ListFields():
    if f.type==f.TYPE_MESSAGE:
     for child in (value if f.is_repeated else [value]):walk(child,path,depth+1)

  walk(msg)
  if reset:
   for actor in self.team_hp:
    if actor not in patches:
     out.append({'kind':self.kind,'actorHash':actor,'available':False,
                 'reason':'team-health-replaced','state':True,'basis':'wire.team_nostub_data.HP'})
   self.team_hp.clear()
  for actor,current in patches.items():
   valid=health_number(current)
   if valid:self.team_hp[actor]=current
   else:self.team_hp.pop(actor,None)
   attr=self.hp.get(actor,{})
   maximum=unsalt(attr.get('maxHp'),attr.get('salt'))
   if not health_number(maximum) or maximum<=0:maximum=None
   if maximum is not None and valid and current>maximum:maximum=None
   out.append({'kind':self.kind,'actorHash':actor,'currentHp':current if valid else None,
    'maxHp':maximum,'available':valid,'reason':None if valid else 'team-health-invalidated',
    'state':True,'basis':'wire.team_nostub_data.HP','propertyPreset':self.preset.id})
  return out
