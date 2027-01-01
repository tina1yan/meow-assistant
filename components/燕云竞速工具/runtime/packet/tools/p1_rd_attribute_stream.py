"""Bounded replicated target resistance/defense observations for RD estimates."""
import math
from p1_buff_stream import BuffStream, hashed
from p1_boss_health_stream import unsalt

# Full-table, saved-wire audits validate the 64-bit XOR representation for
# these exact property tables. Gate by table hash so adapted images reusing a
# validated table are covered without a preset-id whitelist.
ATTRIBUTE_PRESET_TABLE_SHA256 = frozenset((
 'eb13cf539f70f1a4ac9fcd2e8007ea78f7c101acdc788ee38066f72dc0a7c015',  # cn-win64r-20261023
 '7256633c906531405e12ad2febcefe1c61781ac713bff9b5e258b2fb7328dcdb',  # cn-win64r-20261106 base
 '591b401e33e91a342018d2f6588db94ef599d60ff8e17b7ce5c46fd18844e75d',  # cn-20261127 resource
 '3cf0f39209fcb65915c4424315afdb035d4cd1704386ed71f2c038ab4ba35db8',  # cn-20261225 resource
 '614d4d751c3887624bd884a93d2539b66b7892290ee5487eb64d54d0bdd1b082',  # intl-win64rh/r67539
 '5721f806af0d96f9e5039a29592af553b67dbc76a86496e4924e5a83d0bf5305',  # intl-win64rh/r67957
))

def supports_attributes(preset):
 return getattr(preset,'sha256',None) in ATTRIBUTE_PRESET_TABLE_SHA256

FIELDS = frozenset(('W_ATK_PEN_RDC', 'W_DEF', 'PRO_DEF_A', 'PRO_DEF_B',
                    'PRO_DEF_C', 'PRO_DEF_D', 'PRO_DEF_E'))


class RdAttributeStream(BuffStream):
 def __init__(self,preset=None):
  super().__init__(preset);self.attributes={};self.pending=[]

 def invalidate(self,reason,actor=None,clear=True):
  super().invalidate(reason,actor,clear)
  for key in list(self.attributes):
   if actor is None or actor==key:
    self.attributes.pop(key,None)
    self.pending.append({'kind':'rd-attribute','actorHash':key,'invalidated':True,'reason':reason})

 def consume(self,msg):
  self.pending=[]
  if msg.DESCRIPTOR.name=='SpaceData' and msg.HasField('dict'):
   self.invalidate('space-data-reset');self.guids.clear();self.classes.clear()
   return list(self.pending)
  self._ids(msg);patches={};initials=set()
  def walk(m,path=(),actor=None,initial=False,depth=0):
   if depth>30:raise ValueError('RD attribute nesting exceeds limit')
   fields=m.DESCRIPTOR.fields_by_name
   if 'guid' in fields and m.HasField('guid'):actor=self.guids.get(m.guid,actor)
   if m.DESCRIPTOR.name=='AreaCreateEntityMsg':
    initial=True
    if m.id:actor=hashed(m.id)
    if actor:
     if len(self.attributes)>=5000 and actor not in self.attributes:self.invalidate('capacity')
     self.invalidate('initial-snapshot',actor);self.attributes[actor]={};initials.add(actor)
   if m.DESCRIPTOR.name=='PropItem':
    if m.HasField('eid') and m.eid:actor=hashed(m.eid)
    if m.path:path=tuple(self.preset.key(v) for v in m.path)
    if m.HasField('name'):path+=(self.preset.key(m.name),)
    if actor in self.attributes:
     if path==('attr',) and not initial:self.invalidate('attribute-container-replaced',actor);self.attributes[actor]={}
     if len(path)==2 and path[0]=='attr' and path[1] in FIELDS|{'salt'}:
      patches.setdefault(actor,{})[path[1]]=self.value(m.value) if m.HasField('value') and m.oper!=4 else None
   for f,v in m.ListFields():
    if f.type==f.TYPE_MESSAGE:
     for child in (v if f.is_repeated else [v]):walk(child,path,actor,initial,depth+1)
  walk(msg)
  output=list(self.pending)
  for actor,patch in patches.items():
   state=self.attributes[actor]
   if 'salt' in patch and patch['salt']!=state.get('salt'):
    for key in list(state):
     if key not in patch:state.pop(key)
    output.append({'kind':'rd-attribute','actorHash':actor,'invalidated':True,'reason':'salt-changed'})
   state.update(patch)
   for field in sorted(FIELDS if 'salt' in patch else FIELDS.intersection(patch)):
    value=unsalt(state.get(field),state.get('salt')) if supports_attributes(self.preset) else None
    valid=type(value) in (int,float) and math.isfinite(value) and abs(value)<=1e12
    output.append({'kind':'rd-attribute','actorHash':actor,'attribute':field,'value':value if valid else None,
     'available':valid,'initial':actor in initials,'propertyPreset':self.preset.id})
  return output
