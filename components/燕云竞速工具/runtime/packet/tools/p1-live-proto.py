"""Persistent, offline-only schema gate. No networking or process access."""
import sys,pathlib,json,base64,struct,hashlib
# The embedded Windows runtime uses a ._pth file and does not add this script's
# directory to sys.path automatically.
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parent))
from p1_encounter_schema import EncounterSchema
from p1_buff_stream import BuffStream
from p1_target_resource_stream import TargetResourceStream
from p1_identity_stream import DUNGEON_STATISTIC, IdentityStream
from p1_action_stream import ActionStream
from p1_boss_health_stream import BossHealthStream
from p1_orphan_boss_stream import OrphanBossStream
from p1_member_health_stream import MemberHealthStream
from p1_rd_attribute_stream import RdAttributeStream
from p1_area_target import resolve_target
from p1_mirror_stream import MirrorStream
rd_attribute_stream=RdAttributeStream()
boss_health_stream=BossHealthStream()
orphan_boss_stream=OrphanBossStream()
member_health_stream=MemberHealthStream()
action_stream=ActionStream()
identity_stream=IdentityStream()
encounter_schema=EncounterSchema()
buff_stream=BuffStream()
mirror_stream=MirrorStream()
target_resource_stream=TargetResourceStream()
fanhua_diagnostic=None
if '--fanhua-diagnostic-file' in sys.argv:
 try:
  from p1_fanhua_diagnostic import FanhuaDiagnostic
  fanhua_diagnostic=FanhuaDiagnostic(sys.argv[sys.argv.index('--fanhua-diagnostic-file')+1],identity_stream)
 except (ImportError,IndexError,OSError):
  print('Fanhua diagnostic unavailable; decoder unaffected.',file=sys.stderr,flush=True)
root=pathlib.Path(__file__).resolve().parents[1]/'evidence/p0/runtime-rpc-analysis'
sys.path.insert(0,str(root/'pydeps'))
from google.protobuf import descriptor_pool,message_factory
pool=descriptor_pool.DescriptorPool()
for name in ('common.proto','client_gate.proto'):pool.AddSerializedFile((root/(name+'.descriptor.bin')).read_bytes())
service=pool.FindServiceByName('mobile.server.lua.IGateClient')
types=[message_factory.GetMessageClass(m.input_type) for m in service.methods]
def walk(msg,out,events,identities,path,depth=0,local_recipient=None):
 if depth>30:raise ValueError('Message nesting exceeds limit')
 if msg.DESCRIPTOR.name=='AreaMessage' and msg.method.index in (DUNGEON_STATISTIC,337743449):
  wrapper={'methodIndex':msg.method.index,'data':base64.b64encode(msg.smsgpack).decode()}
  if local_recipient is not None:wrapper['localRecipient']=local_recipient
  out.append(wrapper)
 if msg.DESCRIPTOR.name=='AreaMessage' and msg.method.index in (1164740750,1000155338):
  target,basis=resolve_target(msg,identity_stream.guids)
  events.append({'methodIndex':msg.method.index,'targetActorHash':target,'targetIdentityBasis':basis,'path':path,'data':base64.b64encode(msg.smsgpack).decode()})
 if msg.DESCRIPTOR.name=='AreaMessage' and msg.method.index==1376711304:
  identities.append({'methodIndex':msg.method.index,'path':path,'data':base64.b64encode(msg.smsgpack).decode()})
 for f,v in msg.ListFields():
  if f.type==f.TYPE_MESSAGE:
   if f.is_repeated:
    for index,item in enumerate(v):
     recipient=(identity_stream.statistic_recipient(msg,item,item.msg)
                if depth==0 and msg.DESCRIPTOR.name=='AoiProp' and f.name=='props' and item.HasField('msg')
                else None)
     walk(item,out,events,identities,path+'.'+f.name+'['+str(index)+']',depth+1,recipient)
   else:walk(v,out,events,identities,path+'.'+f.name,depth+1,local_recipient if f.name=='msg' else None)
print(json.dumps({'ready':True,'methods':len(types)}),flush=True)
rd_live=None
for line in sys.stdin:
 try:
  job=json.loads(line)
  if 'fanhuaRecipient' in job:
   if fanhua_diagnostic is not None:fanhua_diagnostic.confirm_recipient(job['fanhuaRecipient'])
   continue
  if 'rdUpdate' in job:
   try:
    if rd_live is None:
     app_root=next(p for p in pathlib.Path(__file__).resolve().parents if (p/'yylogs/rdps_live.py').is_file())
     sys.path.insert(0,str(app_root))
     from yylogs.rdps_live import LiveRd
     rd_live=LiveRd()
    estimate=rd_live.consume(job['rdUpdate'])
    if estimate is not None:print(json.dumps({'rdLive':estimate}),flush=True)
   except Exception as error:print(json.dumps({'rdLive':{'status':'unavailable','reason':type(error).__name__}}),flush=True)
   continue
  b=base64.b64decode(job['body'],validate=True);mi=struct.unpack_from('<H',b)[0]
  if not 0<=mi<len(types):raise ValueError('Server method index outside recorded schema')
  msg=types[mi]();msg.ParseFromString(b[2:])
  if not msg.IsInitialized():raise ValueError('Missing required protobuf fields')
  # Keep damage target resolution on the same pre-message GUID view as before.
  out=[];events=[];identities=[];walk(msg,out,events,identities,msg.DESCRIPTOR.name)
  identity_rows=identity_stream.consume(msg)
  if fanhua_diagnostic is not None:fanhua_diagnostic.consume(msg,job,out)
  encounter_events=encounter_schema.consume(msg)
  encounter_events.extend(target_resource_stream.consume(msg))
  encounter_events.extend(boss_health_stream.consume(msg))
  encounter_events.extend(orphan_boss_stream.consume(msg))
  encounter_events.extend(member_health_stream.consume(msg))
  encounter_events.extend(rd_attribute_stream.consume(msg))
  buff_events=buff_stream.consume(msg)
  maoniang_mirror=mirror_stream.consume(msg,job.get('observedAt'))
  result={'id':job['id'],'ok':True,'statistics':out,'events':events,'identities':identities,'identityRows':identity_rows,'encounterEvents':encounter_events,'buffEvents':buff_events,'actionSyncs':action_stream.consume(msg,buff_stream.guids),'buffCoverage':buff_stream.coverage() if job['id']%100==0 else None}
  if maoniang_mirror is not None:result['maoniangMirror']=maoniang_mirror
  if identity_stream.binding_change is not None:result['roleBinding']=identity_stream.binding_change
  if identity_stream.guid_nickname is not None:result['identityGuidNickname']=identity_stream.guid_nickname
  if msg.DESCRIPTOR.name=='AoiGuid' and msg.leave:
   result['identityGuidLeaves']=[str(g) for g in msg.leave] if len(msg.leave)<=5000 else True
  print(json.dumps(result),flush=True)
 except Exception as e:print(json.dumps({'id':job.get('id') if 'job' in locals() else None,'ok':False,'error':type(e).__name__+': '+str(e)}),flush=True)
