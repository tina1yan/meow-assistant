"""Server NPC HP snapshots, independent of counters and qi.

Attr.HP / HP_MAX / salt are ALL_CLIENTS properties. The HUD's second bar on
dual-bar Bosses comes from the paired soul entity's own HP, not from another
attribute on the body entity. Never infer either HP value from damage or from
similarly named attributes.
"""
import math, struct
import json, pathlib

_CATALOG = pathlib.Path(__file__).resolve().parents[1] / 'config' / 'boss-entities.json'
try:
 _CATALOG_DATA = json.loads(_CATALOG.read_text('utf8'))
 _BOSS_TEMPLATES = {int(value) for value in _CATALOG_DATA.get('observationTemplateIds', [])}
 _BOSS_TEMPLATES.update(int(value) for group in _CATALOG_DATA.get('bossNameTemplates', {}).values()
                        for values in group.values() for value in values)
except (OSError, ValueError, TypeError):
 _BOSS_TEMPLATES = set()

# These tables are bound to exact file hashes by PropertyPreset. Gate by the
# property-table content hash rather than preset.id so an adapted image that
# reuses the same table (and gets a hash-suffixed preset id) stays supported.
HEALTH_PRESET_TABLE_SHA256 = frozenset((
 'eb13cf539f70f1a4ac9fcd2e8007ea78f7c101acdc788ee38066f72dc0a7c015',  # cn-win64r-20261023
 '7256633c906531405e12ad2febcefe1c61781ac713bff9b5e258b2fb7328dcdb',  # cn-win64r-20261106 base
 '591b401e33e91a342018d2f6588db94ef599d60ff8e17b7ce5c46fd18844e75d',  # cn-20261127 resource
 '3cf0f39209fcb65915c4424315afdb035d4cd1704386ed71f2c038ab4ba35db8',  # cn-20261225 resource
 '614d4d751c3887624bd884a93d2539b66b7892290ee5487eb64d54d0bdd1b082',  # intl-win64rh/r67539
 '5721f806af0d96f9e5039a29592af553b67dbc76a86496e4924e5a83d0bf5305',  # intl-win64rh/r67957
))

def supports_health(preset):
 return getattr(preset,'sha256',None) in HEALTH_PRESET_TABLE_SHA256

from p1_buff_stream import BuffStream, hashed

def unsalt(value, salt):
 if type(value) is not int:return None
 if value==0:return 0.0
 if type(salt) is not int:return None
 if not -(1<<63)<=value<(1<<64) or not -(1<<63)<=salt<(1<<64):return None
 return struct.unpack('<d',struct.pack('<Q',(value^salt)&((1<<64)-1)))[0]


class BossHealthStream(BuffStream):
 kind='npc-health'
 entity_classes=('Npc',)
 def __init__(self, preset=None):
  super().__init__(preset); self.hp={}; self.pending=[]; self.health_patches={}
 def _ids(self, m):
  fields=m.DESCRIPTOR.fields_by_name
  if m.DESCRIPTOR.name=='AoiGuid':
   for field in ('leave','remove'):
    for guid in getattr(m,field):
     if guid in self.guids:self.invalidate('observed_aoi_'+field,self.guids[guid])
  if 'guid' in fields and 'id' in fields and fields['id'].type==fields['id'].TYPE_BYTES and m.id:
   actor=hashed(m.id)
   if m.guid in self.guids and self.guids[m.guid]!=actor:self.invalidate('guid_rebound',self.guids[m.guid])
   self.guids[m.guid]=actor
   if m.DESCRIPTOR.name=='AreaCreateEntityMsg':self.classes[actor]=m.name.decode('ascii',errors='replace')
  for f,v in m.ListFields():
   if f.type==f.TYPE_MESSAGE:
    for sub in (v if f.is_repeated else [v]):self._ids(sub)
 def invalidate(self, reason, actor=None, clear=True):
  super().invalidate(reason, actor, clear)
  for key in list(self.hp):
   if actor is None or actor==key:
    old=self.hp.pop(key)
    self.pending.append({'kind':self.kind, 'actorHash':key, 'npcTemplateNo':old.get('npcTemplateNo'),
                         'available':False, 'reason':reason})
 def consume(self, msg):
  self.pending=[];self.health_patches={}
  if msg.DESCRIPTOR.name=='SpaceData':
   # IGateClient.set_space_data carries the engine's complete space dictionary
   # on entry, before AOI entity creation. Its key/value form is only a patch.
   # The separately created entity named SpaceData is NOT this boundary: in
   # party dungeons it can arrive after the Boss's initial HP snapshot.
   if msg.HasField('dict'):
    self.invalidate('space-data-reset')
    self.guids.clear();self.classes.clear()
   return list(self.pending)
  self._ids(msg); changed=set(); patches={}; late_templates={}
  def walk(m, path=(), actor=None, initial=False):
   fields=m.DESCRIPTOR.fields_by_name
   if 'guid' in fields and m.HasField('guid'):actor=self.guids.get(m.guid,actor)
   if m.DESCRIPTOR.name=='AreaCreateEntityMsg':
    initial=True
    if self.classes.get(actor) in self.entity_classes:
     self.hp[actor]={'salt':0};changed.add(actor)
    elif actor in self.hp:self.invalidate('entity-class-changed',actor)
   if m.DESCRIPTOR.name=='PropItem':
    if m.HasField('eid') and m.eid:actor=hashed(m.eid)
    if m.path:path=tuple(self.preset.key(x) for x in m.path)
    if m.HasField('name'):path+= (self.preset.key(m.name),)
    if actor:
     value=self.value(m.value) if m.HasField('value') and m.oper!=4 else None
     if path==('No',) and type(value) is int and value in _BOSS_TEMPLATES:
      late_templates[actor]=value
     key={('No',):'npcTemplateNo',('attr','HP'):'currentHp',
          ('attr','HP_MAX'):'maxHp',('attr','salt'):'salt'}.get(path)
     if key and (actor in self.hp or key!='npcTemplateNo'):
      patches.setdefault(actor,{})[key]=value;changed.add(actor)
     if actor in self.hp and path==('attr',) and not initial:
      # A replaced/removed attr container must not retain the old maximum.
      self.hp[actor]={k:v for k,v in self.hp[actor].items() if k=='npcTemplateNo'}
      changed.add(actor)
   for f,v in m.ListFields():
    if f.type==f.TYPE_MESSAGE:
     for sub in (v if f.is_repeated else [v]):walk(sub,path,actor,initial)
  walk(msg)
  # A collector attached mid-fight may miss AreaCreateEntityMsg. A pinned Boss
  # template number on an AOI property patch is sufficient NPC identity for
  # this narrow resource stream; never infer HP from damage or a Buff target.
  for actor,template in late_templates.items():
   self.classes[actor]='Npc'
   self.hp.setdefault(actor,{'salt':0,'npcTemplateNo':template})
   self.hp[actor]['npcTemplateNo']=template
  self.health_patches=patches
  for actor,patch in patches.items():
   if actor not in self.hp:continue
   row=self.hp[actor]
   if 'salt' in patch and patch['salt']!=row.get('salt'):
    # Different salt cannot decode a previous snapshot's HP bits. Apply a
    # message's fields together, independent of their protobuf order.
    for key in ('currentHp','maxHp'):
     if key not in patch:row.pop(key,None)
   row.update(patch)
  out=list(self.pending)
  for actor in sorted(changed):
   if actor not in self.hp:continue
   row=self.hp[actor]
   validated=supports_health(self.preset)
   cur=unsalt(row.get('currentHp'),row.get('salt')) if validated else None
   maximum=unsalt(row.get('maxHp'),row.get('salt')) if validated else None
   valid=lambda n:isinstance(n,(int,float)) and not isinstance(n,bool) and math.isfinite(n)
   available=valid(cur) and valid(maximum) and 0<=cur<=maximum<=1e15 and maximum>0
   out.append({'kind':self.kind,'actorHash':actor,'npcTemplateNo':row.get('npcTemplateNo'),
    'currentHp':cur if available else None,'maxHp':maximum if available else None,
    'available':available,'reason':None if available else 'unsupported-health-build' if not validated else 'incomplete-health-snapshot',
    'propertyPreset':self.preset.id})
  return out
