"""Offline PE reader for explicitly selected game binaries. Never loads a DLL,
executes game code or accesses live process memory. Rejects unmapped RVAs.
"""
from pathlib import Path
import argparse,hashlib,json,struct

class PEError(ValueError):pass
class PE:
    def __init__(self,path):
        self.path=Path(path);self.data=self.path.read_bytes()
        self._need(0,64)
        if self.data[:2]!=b'MZ':raise PEError('Not MZ')
        self.pe=self.u32(0x3c);self._need(self.pe,24)
        if self.data[self.pe:self.pe+4]!=b'PE\0\0':raise PEError('Not PE')
        self.machine=self.u16(self.pe+4);count=self.u16(self.pe+6);size=self.u16(self.pe+20)
        self.opt=self.pe+24;self._need(self.opt,size)
        if self.u16(self.opt)!=0x20b:raise PEError('Selected binary must be PE32+')
        self.image_base=self.u64(self.opt+24);self.image_size=self.u32(self.opt+56);self.headers_size=self.u32(self.opt+60)
        n=min(self.u32(self.opt+108),16);self.directories=[(self.u32(self.opt+112+i*8),self.u32(self.opt+116+i*8)) for i in range(n)]
        self.sections=[]
        if not 1<=count<=96:raise PEError('Unexpected section count')
        for i in range(count):
            off=self.opt+size+40*i;self._need(off,40)
            self.sections.append({'name':self.data[off:off+8].rstrip(b'\0').decode('ascii','replace'),
                'virtual_size':self.u32(off+8),'rva':self.u32(off+12),'raw_size':self.u32(off+16),'raw_offset':self.u32(off+20),'flags':self.u32(off+36)})
    def _need(self,off,size):
        if off<0 or size<0 or off+size>len(self.data):raise PEError('Read outside file')
    def u16(self,o):self._need(o,2);return struct.unpack_from('<H',self.data,o)[0]
    def u32(self,o):self._need(o,4);return struct.unpack_from('<I',self.data,o)[0]
    def u64(self,o):self._need(o,8);return struct.unpack_from('<Q',self.data,o)[0]
    def rva_offset(self,rva,size=1):
        if 0<=rva<self.headers_size:
            if rva+size>self.headers_size:raise PEError('Header boundary')
            self._need(rva,size);return rva
        for s in self.sections:
            delta=rva-s['rva']
            if 0<=delta and delta+size<=s['raw_size']:
                off=s['raw_offset']+delta;self._need(off,size);return off
        raise PEError('RVA has no backed file bytes: '+hex(rva))
    def offset_rva(self,off):
        if 0<=off<self.headers_size:return off
        for s in self.sections:
            if s['raw_offset']<=off<s['raw_offset']+s['raw_size']:
                return s['rva']+off-s['raw_offset']
        return None
    def cstr(self,off,limit=2048):
        self._need(off,1);end=self.data.find(b'\0',off,min(off+limit,len(self.data)))
        if end<0:raise PEError('Unterminated string')
        return self.data[off:end].decode('ascii','replace')
    def imports(self):
        if len(self.directories)<2 or not self.directories[1][0]:return []
        rva,size=self.directories[1];result=[]
        for i in range(min(size//20,4096)):
            off=self.rva_offset(rva+i*20,20);original,stamp,forward,name,first=struct.unpack_from('<5I',self.data,off)
            if not any([original,stamp,forward,name,first]):break
            module=self.cstr(self.rva_offset(name));items=[];thunk=original or first
            for j in range(16384):
                value=self.u64(self.rva_offset(thunk+j*8,8))
                if not value:break
                label='#'+str(value&0xffff) if value>>63 else self.cstr(self.rva_offset(value+2))
                items.append({'name':label,'iat_rva':first+j*8})
            result.append({'module':module,'symbols':items})
        return result
    def exports(self):
        if not self.directories or not self.directories[0][0]:return []
        rva,size=self.directories[0];off=self.rva_offset(rva,40)
        base,nfunc,nnames,funcs,names,ords=struct.unpack_from('<6I',self.data,off+16)
        if max(nfunc,nnames)>200000:raise PEError('Export count too large')
        result=[]
        for i in range(nnames):
            name=self.cstr(self.rva_offset(self.u32(self.rva_offset(names+i*4,4))))
            index=self.u16(self.rva_offset(ords+i*2,2))
            if index>=nfunc:raise PEError('Bad export ordinal')
            address=self.u32(self.rva_offset(funcs+index*4,4))
            result.append({'name':name,'rva':address,'ordinal':base+index,'forwarded':rva<=address<rva+size})
        return result
    def find_exact(self,text,limit=20):
        needle=text.encode('ascii');pos=0;result=[]
        while len(result)<limit:
            pos=self.data.find(needle,pos)
            if pos<0:break
            rva=self.offset_rva(pos)
            result.append({'offset':pos,'rva':rva});pos+=len(needle)
        return result
    def summary(self):
        imports=self.imports();exports=self.exports()
        anchors={s:self.find_exact(s) for s in ['lua_newstate','luaL_newstate','lua_gettop','lua_getglobal','lua_pushcclosure','lua_pcallk','Lua 5.4','lua_State','_dungeon_combat_stat_data','rpc_dungeon_show_statistic','luaopen_','lua/','lua\\']}
        return {'path':str(self.path),'sha256':hashlib.sha256(self.data).hexdigest(),'file_bytes':len(self.data),
            'machine':hex(self.machine),'image_base':hex(self.image_base),'image_size':self.image_size,'sections':self.sections,
            'imports':imports,'exports':exports,'anchors':anchors,'scope':'Offline bytes only; import/string matches do not establish runtime state or heap layout.'}

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('file',type=Path);parser.add_argument('--out',required=True,type=Path)
    args=parser.parse_args();result=PE(args.file).summary()
    with args.out.open('x',encoding='utf-8') as f:json.dump(result,f,ensure_ascii=False,indent=2)
    print(json.dumps({'path':result['path'],'bytes':result['file_bytes'],'sections':result['sections'],
        'import_modules':[{'module':x['module'],'symbol_count':len(x['symbols']),'lua_symbols':[y for y in x['symbols'] if 'lua' in y['name'].lower()]} for x in result['imports']],
        'export_count':len(result['exports']),'lua_exports':[x for x in result['exports'] if 'lua' in x['name'].lower()],'anchors':{k:v for k,v in result['anchors'].items() if v}},ensure_ascii=False,indent=2))
if __name__=='__main__':
    import sys;sys.stdout.reconfigure(encoding='utf-8');main()
