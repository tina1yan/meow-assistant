"""Create an offline Windows payload using the current 64-bit Python and the local Qt wheel cache."""
import ast,sys,shutil,zipfile,os,json
from pathlib import Path
from hashlib import sha256
here=Path(__file__).resolve().parent
src=here.parent/'src'
base=Path(sys.base_prefix)
assert sys.version_info[:2]==(3,12) and sys.maxsize>2**32
qt=Path(os.environ.get('MEOW_WHEEL_CACHE',here/'vendor')).resolve()
if not (qt/'PySide6/Qt6Widgets.dll').is_file():
    raise RuntimeError('请将独立版 deps 目录指定为 MEOW_WHEEL_CACHE，或把 Qt 依赖放入 build/vendor。')
dest=here/'payload'
dest.mkdir(exist_ok=True)
assert not dest.is_symlink() and not dest.is_junction() and dest.resolve().parent==here
made=set()
def target(rel):
    p=dest/rel
    assert p.resolve().is_relative_to(dest.resolve()) and not p.is_symlink() and not p.is_junction()
    p.parent.mkdir(parents=True,exist_ok=True)
    made.add(p)
    return p
def take(root,rel,to=None):
    f=Path(root)/rel
    assert f.is_file() and not f.is_symlink(),f
    d=target(to or rel)
    if not d.exists() or d.stat().st_mtime_ns!=f.stat().st_mtime_ns or d.stat().st_size!=f.stat().st_size:
        shutil.copy2(f,d)
def tree(root,pattern,wrapper,permitted):
    for f in Path(root).glob(pattern):
        if f.is_file() and '__pycache__' not in f.parts and permitted(f):
            r=f.relative_to(root)
            take(root,r,Path(wrapper)/r)
# Sources and permitted resources. Nothing from a previous installation, settings, or QA data.
take(src,'MeowAssistant.exe','喵喵小助手.exe')
for name in ['start.py','COPYING','NOTICE.txt','LGPL-3.0.txt','THIRD-PARTY.txt']:
    take(src,name)
tree(src,'*','',lambda f:f.suffix in ('.cpp','.rc','.cmd'))
tree(src,'lens/*','',lambda f:f.suffix in ('.cs','.manifest','.ps1') or f.name=='MeowLens.exe')
tree(src,'voice-v3/*','',lambda f:f.stem.startswith('v') and f.stem[1:].isdigit() and f.suffix=='.wav')
tree(src,'yylogs/**/*.py','',lambda f:True)
for package in ('capture','analysis','ui'):
    tree(src,package+'/**/*.py','',lambda f:True)
for icon in ('转镜连续提示','双猫先出优先','双猫优先切换','双猫共用镜子','团队增益设置'):
    take(src,'指南/'+icon+'.png')
take(src,'指南/实战浮窗.md')
tree(src,'yylogs/resources/**/*','',lambda f:f.suffix in ('.json','.ico','.svg','.lucide','.z') and 'branding' not in f.parts and f.name!='yylogs.svg')
for f in src.rglob('*.py'):
    ast.parse(f.read_text('utf-8-sig'),str(f))
# Minimal CPython runtime. Import isolation is enforced by the adjacent ._pth.
for name in ['python3.dll','python312.dll','vcruntime140.dll','vcruntime140_1.dll','LICENSE.txt']:
    take(base,name,'runtime/'+name)
tree(base,'DLLs/*','runtime',lambda f:f.suffix in ('.dll','.pyd') and f.stem not in ('_msi','_wmi'))
target('runtime/python312._pth').write_text('python312.zip\nDLLs\n.\n',encoding='ascii')
exclude={'site-packages','ensurepip','idlelib','venv','test','tests','lib2to3','tkinter','turtledemo','__pycache__'}
lib=base/'Lib'
z=target('runtime/python312.zip')
if not z.exists() or os.path.getmtime(z)<os.path.getmtime(__file__):
    with zipfile.ZipFile(z,'w',zipfile.ZIP_DEFLATED,compresslevel=4) as arch:
        for path in sorted(lib.rglob('*.py')):
            r=path.relative_to(lib)
            if not set(r.parts)&exclude and r.name!='turtle.py':arch.write(path,r.as_posix())
# Qt modules actually imported by the application.
for mod in ['Core','Widgets','Gui','Svg']:
    for item in [f'Qt6{mod}.dll',f'Qt{mod}.pyd']:
        take(qt,'PySide6/'+item,'deps/PySide6/'+item)
for mod in ['shiboken6','PySide6']:
    tree(qt,mod+'/*','deps',lambda f:f.suffix=='.py' or (f.suffix=='.dll' and f.name.startswith(('concrt','msvcp','vcruntime','pyside6.abi3','shiboken6.abi3'))) or f.name=='Shiboken.pyd')
for rel in ['platforms/qoffscreen','platforms/qwindows','iconengines/qsvgicon','styles/qmodernwindowsstyle','imageformats/qico','imageformats/qjpeg','imageformats/qsvg','imageformats/qwebp','imageformats/qgif']:
    name='PySide6/plugins/'+rel+'.dll'
    take(qt,name,'deps/'+name)
tree(qt,'PySide6/translations/qtbase_zh_CN.qm','deps',lambda f:True)
for dist in ('pyside6_essentials-6.12.1.dist-info','shiboken6-6.12.1.dist-info'):
    if not (qt/dist/'METADATA').is_file():raise ValueError('Missing Qt package metadata: '+dist)
    tree(qt,dist+'/**/*','deps',lambda f:'licenses' in f.parts or f.name=='METADATA')
if (src/'使用说明.md').exists():take(src,'使用说明.md')
index=here/'payload-list.json'
before=set(json.loads(index.read_text('utf8'))) if index.exists() else set()
after={f.relative_to(dest).as_posix() for f in made}
for outdated in before-after:
    f=dest/outdated
    if f.is_file() and f.resolve().is_relative_to(dest.resolve()) and not f.is_symlink():f.unlink()
extra={f.relative_to(dest).as_posix() for f in dest.rglob('*') if f.is_file()}-after
assert not extra,extra
assert {r for r in after if r.endswith(".exe")}=={"喵喵小助手.exe","lens/MeowLens.exe"}
public=(here/'source-files.txt').read_text('utf-8').splitlines()
inputs={p[4:] for p in public if p.startswith('src/')}
installed={r for r in after if not r.startswith(('deps/','runtime/')) and not r.endswith('.exe')}
if installed!=inputs:raise ValueError("Unexpected application content",sorted(installed^inputs))
assert not [r for r in after if r.startswith(("backend/","logs_research/","qa/")) or 'zhanjian_backend' in r]
assert not [r for r in after if r.endswith(('.ini','.lnk','.obj','.pyc','.yylogs','.ylz','.sqlite','.pfx'))]
index.write_text(json.dumps(sorted(after),ensure_ascii=False),encoding='utf8')
print('payload files',len(made),'MiB',round(sum(f.stat().st_size for f in made)/1048576,1))
print('binaries',sorted(str(f.relative_to(dest)) for f in made if f.suffix=='.exe'))
