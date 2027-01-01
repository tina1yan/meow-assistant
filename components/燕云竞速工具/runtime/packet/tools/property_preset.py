"""Version-pinned property names shared by buffs, identities and encounters."""
import hashlib,json,pathlib,sys
ROOT=pathlib.Path(__file__).resolve().parents[1]

class PropertyPreset:
 def __init__(self,build_hash=None,resource_hash=None):
  config=json.loads((ROOT/'config/client-build.json').read_text(encoding='utf-8-sig'))
  if build_hash:
   profiles=[p for p in config['builds'] if p['imageSha256']==build_hash]
   if len(profiles)!=1:raise ValueError('Unknown property preset build')
   profile=profiles[0]
  else:
   for entry in json.loads((ROOT/'config/win64rh-builds.json').read_text(encoding='utf-8-sig'))['builds']:
    profiles=[p for p in config['builds'] if p['id']==entry['decodingProfile']]
    if len(profiles)==1 and profiles[0]['imageSha256']==entry['imageSha256']:
     profile=profiles[0];break
   else:raise ValueError('Win64rh property preset build unavailable')
  spec=profile['propertyPreset']
  if resource_hash is not None:
   options=[row for row in profile.get('propertyResources',[]) if row['resourceSha256']==resource_hash]
   if len(options)!=1:raise ValueError('Unknown property preset resource')
   spec=options[0]
  data=(ROOT/spec['file']).read_bytes()
  if hashlib.sha256(data).hexdigest()!=spec['sha256']:raise ValueError('Property preset evidence changed')
  parsed=json.loads(data)
  self.names=dict(enumerate(parsed['names'])) if 'names' in parsed else {r['index']:r['name'] for r in parsed['rows']}
  self.indexes={v:k for k,v in self.names.items()};self.id=profile['id'];self.sha256=spec['sha256']
  self.resource_sha256=resource_hash
 def key(self,v):
  if v.HasField('sindex'):return self.names.get(v.sindex,'sindex:'+str(v.sindex))
  if v.HasField('svalue'):
   try:text=v.svalue.decode('utf8')
   except UnicodeDecodeError:return v.svalue
   return text if text in self.indexes else v.svalue
  for name in ('ivalue','fvalue','dvalue','bvalue'):
   if v.HasField(name):return getattr(v,name)
  return None

_preset=None
def get_preset():
 global _preset
 if _preset is None:
  build=sys.argv[sys.argv.index('--client-build')+1] if '--client-build' in sys.argv else None
  resource=sys.argv[sys.argv.index('--property-resource')+1] if '--property-resource' in sys.argv else None
  _preset=PropertyPreset(build,resource)
 return _preset
