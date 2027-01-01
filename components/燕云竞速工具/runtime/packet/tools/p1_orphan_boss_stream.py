"""无实体创建包（试炼/挑战等中途接入）战斗空间的 Boss 血量/真气原始观测。

抓包从战斗空间内部开始时拿不到 AreaCreateEntityMsg 与 attr/salt：
- attr/HP 是加盐的 64 位浮点位型（op=7/45 ivalue），salt 未知，解码器内解不出来；
- attr/dynamic_attr['2'] 是明文真气当前值（op=7/8 数值）。
本流不改动有身份路径（BossHealthStream / TargetResourceStream 仍只认 class=='Npc'），
只把这些「类未知」实体的原始样本交给内核；内核用已知满血上限反推 salt 并逐包校验，
校验失败就放弃（不猜值）。
"""
import math

from p1_buff_stream import BuffStream, hashed

MAX_ORPHAN_ACTORS = 64


class OrphanBossStream(BuffStream):
 kind = 'orphan-resource'

 def __init__(self, preset=None):
  super().__init__(preset)
  self.positive = set()
  self.tracked = set()

 def key(self, v):
  # dynamic_attr 的键是 svalue=b'2'/b'2_MAX'，默认 key() 会把 bytes 变成 bytesHash。
  try:
   if v.HasField('svalue') and v.svalue in (b'2', b'2_MAX'):
    return v.svalue.decode('ascii')
  except (ValueError, TypeError):
   pass
  return super().key(v)

 def invalidate(self, reason, actor=None, clear=True):
  super().invalidate(reason, actor, clear)
  if actor is None:
   self.positive.clear()
  else:
   self.positive.discard(actor)

 def consume(self, msg):
  if msg.DESCRIPTOR.name == 'SpaceData' and msg.HasField('dict'):
   self.invalidate('space-data-reset')
   self.guids.clear()
   self.classes.clear()
   return []
  self._ids(msg)
  out = []

  def offer(actor):
   if not actor:
    return False
   if actor in self.tracked:
    return True
   if len(self.tracked) >= MAX_ORPHAN_ACTORS:
    return False
   self.tracked.add(actor)
   return True

  def walk(m, path=(), actor=None):
   fields = m.DESCRIPTOR.fields_by_name
   if 'guid' in fields and m.HasField('guid'):
    actor = self.guids.get(m.guid, actor)
   if m.DESCRIPTOR.name == 'PropItem':
    if m.HasField('eid') and m.eid:
     actor = hashed(m.eid)
    if m.path:
     path = tuple(self.key(x) for x in m.path)
    if m.HasField('name'):
     path = path + (self.key(m.name),)
    if actor and self.classes.get(actor) != 'Npc':
     value = self.value(m.value) if m.HasField('value') else None
     if path == ('attr', 'HP') and m.oper in (7, 45) and type(value) is int and offer(actor):
      out.append({'kind': 'orphan-hp', 'actorHash': actor, 'hpRaw': str(value), 'oper': m.oper})
     elif len(path) == 3 and path[:2] == ('attr', 'dynamic_attr') and path[2] == '2':
      if m.oper == 4 or value is None:
       self.positive.discard(actor)
       if actor in self.tracked:
        out.append({'kind': 'orphan-qi', 'targetActorHash': actor, 'reason': 'attribute-removed'})
      elif type(value) in (int, float) and math.isfinite(value) and value >= 0 and offer(actor):
       weak = False if value > 0 else (True if actor in self.positive else None)
       if value > 0:
        self.positive.add(actor)
       out.append({'kind': 'orphan-qi', 'targetActorHash': actor, 'currentQi': float(value), 'weak': weak})
     elif len(path) == 3 and path[:2] == ('attr', 'dynamic_attr') and path[2] == '2_MAX' \
         and type(value) in (int, float) and math.isfinite(value) and value > 0 and offer(actor):
      out.append({'kind': 'orphan-qi-max', 'targetActorHash': actor, 'maxQi': float(value)})
   for f, v in m.ListFields():
    if f.type == f.TYPE_MESSAGE:
     for sub in (v if f.is_repeated else [v]):
      walk(sub, path, actor)

  walk(msg)
  return out