"""Read-only Lua chunk parser: do not execute game code."""
from pathlib import Path
import struct,json,sys
OPNAMES='MOVE LOADI LOADF LOADK LOADKX LOADFALSE LFALSESKIP LOADTRUE LOADNIL GETUPVAL SETUPVAL GETTABUP GETTABLE GETI GETFIELD SETTABUP SETTABLE SETI SETFIELD NEWTABLE SELF ADDI ADDK SUBK MULK MODK POWK DIVK IDIVK BANDK BORK BXORK SHRI SHLI ADD SUB MUL MOD POW DIV IDIV BAND BOR BXOR SHL SHR MMBIN MMBINI MMBINK UNM BNOT NOT LEN CONCAT CLOSE TBC JMP EQ LT LE EQK EQI LTI LEI GTI GEI TEST TESTSET CALL TAILCALL RETURN RETURN0 RETURN1 FORLOOP FORPREP TFORPREP TFORCALL TFORLOOP SETLIST CLOSURE VARARG VARARGPREP EXTRAARG'.split()
class Reader:
 def __init__(self,b):
  self.b=b;self.p=31
  if b[:6]!=b'\x1bLuaT\x00':raise ValueError('Not supported format-zero Lua 5.4 chunk')
 def take(self,n):
  if n<0 or n>100000000 or self.p+n>len(self.b):raise ValueError(('range',self.p,n,len(self.b)))
  r=self.b[self.p:self.p+n];self.p+=n;return r
 def byte(self):return self.take(1)[0]
 def ui(self):
  x=0
  for _ in range(10):
   b=self.byte();x=(x<<7)|(b&127)
   if b&128:return x
  raise ValueError(('varint',self.p))
 def string(self):
  n=self.ui()
  return self.take(n-1).decode('utf-8','replace') if n else None
 def proto(self,parent=None,path='main'):
  start=self.p;source=self.string() or parent;line=self.ui();endline=self.ui();params=self.byte();vararg=self.byte();stack=self.byte();ncode=self.ui()
  if ncode>1000000:raise ValueError(('ncode',ncode,self.p))
  code=[struct.unpack('<I',self.take(4))[0] for _ in range(ncode)];ks=[]
  for _ in range(self.ui()):
   t=self.byte()
   if t in [0,1,17]:v={0:None,1:False,17:True}[t]
   elif t==3:v=struct.unpack('<q',self.take(8))[0]
   elif t==19:v=struct.unpack('<d',self.take(8))[0]
   elif t in [4,20]:v=self.string()
   else:raise ValueError(('constant_tag',t,self.p,path))
   ks.append(v)
  ups=[list(self.take(3)) for _ in range(self.ui())]
  protos=[self.proto(source,f'{path}.{i}') for i in range(self.ui())]
  lineinfo=list(self.take(self.ui()));absline=[(self.ui(),self.ui()) for _ in range(self.ui())]
  locs=[{'name':self.string(),'startpc':self.ui(),'endpc':self.ui()} for _ in range(self.ui())]
  unames=[self.string() for _ in range(self.ui())]
  return dict(path=path,source=source,start=start,end=self.p,line=line,endline=endline,params=params,vararg=vararg,stack=stack,code=code,constants=ks,upvalues=ups,upvalue_names=unames,lineinfo=lineinfo,abslineinfo=absline,locals=locs,protos=protos)
 def read(self):
  nu=self.byte();p=self.proto()
  if self.p!=len(self.b):raise ValueError(('trailing',self.p,len(self.b)))
  return {'main_upvalue_count':nu,'bytes_consumed':self.p,'chunk':p}
def walk(p):
 yield p
 for x in p['protos']:yield from walk(x)
def disasm(p):
 out=[f"FUNCTION {p['path']} {p['source']} lines {p['line']}:{p['endline']} params={p['params']} stack={p['stack']}", 'LOCALS '+json.dumps(p['locals'],ensure_ascii=False),'UPVALUES '+str(p['upvalue_names'])]
 k=p['constants'];out+=['K'+str(i)+' = '+json.dumps(x,ensure_ascii=False) for i,x in enumerate(k)]
 for pc,w in enumerate(p['code']):
  op=w&127;a=(w>>7)&255;b=(w>>16)&255;c=(w>>24)&255;flag=(w>>15)&1;bx=w>>15
  name=OPNAMES[op] if op<len(OPNAMES) else 'CUSTOM_'+str(op);refs=[]
  for idx in {b,c,bx}:
   if idx<len(k) and isinstance(k[idx],str):refs.append(f'K{idx}={k[idx]!r}')
  out.append(f'{pc:04} {w:08x} {name:13} A={a:3} B={b:3} C={c:3} k={flag} Bx={bx:6}  '+'; '.join(refs))
 return '\n'.join(out)
if __name__=='__main__':
 sys.stdout.reconfigure(encoding='utf-8')
 src=Path(sys.argv[1]);r=Reader(src.read_bytes()).read();out=Path(sys.argv[2]);out.mkdir(exist_ok=True,parents=True)
 (out/(src.stem+'.parsed.json')).write_text(json.dumps(r,ensure_ascii=False,indent=2),encoding='utf-8')
 (out/(src.stem+'.disasm.txt')).write_text('\n\n'.join(disasm(x) for x in walk(r['chunk'])),encoding='utf-8')
 print('PARSED',r['bytes_consumed'], 'FUNCTIONS',[(x['path'],x['line'],x['endline'],len(x['code']),len(x['constants'])) for x in walk(r['chunk'])]);print(disasm(r['chunk']))
