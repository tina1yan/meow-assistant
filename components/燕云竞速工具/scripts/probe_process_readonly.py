"""Bounded Windows read-only feasibility probe for the explicitly selected game.

Requests QUERY_INFORMATION | VM_READ only. Never elevates, adjusts privileges,
injects, hooks, modifies target memory, or changes target page protection.
Stops on the first failure. At most one 4096-byte main-image header read;
no raw memory is persisted, no gameplay/account fields are collected.
"""
from __future__ import annotations
import argparse
import ctypes
from ctypes import wintypes
import datetime as dt
import hashlib
import json
import ntpath
import os
from pathlib import Path
import struct

PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
READ_ACCESS = PROCESS_QUERY_INFORMATION | PROCESS_VM_READ
HEADER_READ_BYTES = 4096
DEFAULT_GAME_ROOT = r'D:\yysls\yysls_medium'

class ProbeFailure(Exception):
    def __init__(self, operation, code=None, detail=None):
        super().__init__(detail or operation)
        self.operation, self.code, self.detail = operation, code, detail

def verify_image_path(path, root):
    image, root = ntpath.normcase(ntpath.abspath(path)), ntpath.normcase(ntpath.abspath(root))
    try:
        return ntpath.commonpath([image, root]) == root and ntpath.basename(image) == 'yysls.exe'
    except ValueError:
        return False

def parse_pe_header(data):
    if len(data) != HEADER_READ_BYTES or data[:2] != b'MZ':
        raise ProbeFailure('validate_image_header', detail='No complete 4096-byte MZ header; stop without further reads.')
    offset = struct.unpack_from('<I', data, 0x3c)[0]
    if offset < 0x40 or offset + 26 > len(data) or data[offset:offset+4] != b'PE\0\0':
        raise ProbeFailure('validate_image_header', detail='PE header absent within the fixed page; stop without further reads.')
    return {'machine':hex(struct.unpack_from('<H', data, offset+4)[0]),
            'optional_header_magic':hex(struct.unpack_from('<H', data, offset+24)[0]),
            'page_sha256':hashlib.sha256(data).hexdigest()}

class WindowsReadOnly:
    def __init__(self):
        if os.name != 'nt' or ctypes.sizeof(ctypes.c_void_p) != 8:
            raise ProbeFailure('environment', detail='Requires native 64-bit Python on Windows.')
        self.kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        self.psapi = ctypes.WinDLL('psapi', use_last_error=True)
        self.kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
        self.kernel.OpenProcess.restype=wintypes.HANDLE
        self.kernel.QueryFullProcessImageNameW.argtypes=[wintypes.HANDLE,wintypes.DWORD,wintypes.LPWSTR,ctypes.POINTER(wintypes.DWORD)]
        self.kernel.QueryFullProcessImageNameW.restype=wintypes.BOOL
        self.kernel.ReadProcessMemory.argtypes=[wintypes.HANDLE,ctypes.c_void_p,ctypes.c_void_p,ctypes.c_size_t,ctypes.POINTER(ctypes.c_size_t)]
        self.kernel.ReadProcessMemory.restype=wintypes.BOOL
        self.kernel.CloseHandle.argtypes=[wintypes.HANDLE]
        self.kernel.CloseHandle.restype=wintypes.BOOL
        self.psapi.EnumProcessModulesEx.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.HMODULE),wintypes.DWORD,ctypes.POINTER(wintypes.DWORD),wintypes.DWORD]
        self.psapi.EnumProcessModulesEx.restype=wintypes.BOOL
        self.psapi.GetModuleFileNameExW.argtypes=[wintypes.HANDLE,wintypes.HMODULE,wintypes.LPWSTR,wintypes.DWORD]
        self.psapi.GetModuleFileNameExW.restype=wintypes.DWORD

    def fail(self, operation):
        code=ctypes.get_last_error()
        raise ProbeFailure(operation, code, ctypes.FormatError(code).strip())

    def open(self, pid, access):
        handle=self.kernel.OpenProcess(access,False,pid)
        if not handle:self.fail('OpenProcess')
        return handle

    def image_path(self, handle):
        buffer=ctypes.create_unicode_buffer(32768);size=wintypes.DWORD(len(buffer))
        if not self.kernel.QueryFullProcessImageNameW(handle,0,buffer,ctypes.byref(size)):
            self.fail('QueryFullProcessImageNameW')
        return buffer.value

    def main_module(self, handle, image_path):
        modules=(wintypes.HMODULE*1024)();needed=wintypes.DWORD()
        if not self.psapi.EnumProcessModulesEx(handle,modules,ctypes.sizeof(modules),ctypes.byref(needed),3):
            self.fail('EnumProcessModulesEx')
        if needed.value > ctypes.sizeof(modules) or not needed.value:
            raise ProbeFailure('EnumProcessModulesEx',detail='Module inventory empty/over capacity; no retry.')
        # Locate the executable by its verified full path, never assume index zero.
        expected=ntpath.normcase(ntpath.normpath(image_path))
        for module in list(modules)[:needed.value//ctypes.sizeof(wintypes.HMODULE)]:
            name=ctypes.create_unicode_buffer(32768)
            length=self.psapi.GetModuleFileNameExW(handle,module,name,len(name))
            if not length:self.fail('GetModuleFileNameExW')
            if ntpath.normcase(ntpath.normpath(name.value))==expected:
                return int(module)
        raise ProbeFailure('main_image_lookup',detail='Verified image not found; no scanning.')

    def read_header(self, handle, address):
        data=ctypes.create_string_buffer(HEADER_READ_BYTES);read=ctypes.c_size_t()
        ok=self.kernel.ReadProcessMemory(handle,address,data,HEADER_READ_BYTES,ctypes.byref(read))
        if not ok:self.fail('ReadProcessMemory')
        if read.value != HEADER_READ_BYTES:
            raise ProbeFailure('ReadProcessMemory',detail='Short read; no retry.')
        return data.raw

    def close(self, handle):
        if not self.kernel.CloseHandle(handle):self.fail('CloseHandle')

def probe(pid, root=DEFAULT_GAME_ROOT, backend=None):
    result={'timestamp':dt.datetime.now().astimezone().isoformat(),'pid':pid,'expected_root':root,
            'account_identity':'not inspected; selected process only',
            'scope':'One bounded read-only access test, not a combat collector.',
            'requested_access':hex(READ_ACCESS),'read_budget_bytes':HEADER_READ_BYTES,
            'read_calls_attempted':0,'bytes_read':0,'raw_memory_persisted':False,
            'status':'not_started','handle_closed':None,
            'boundaries':{'target_writes':False,'injection_or_hook':False,'privilege_adjustment':False,
                          'driver_install':False,'protection_bypass':False,'network_capture':False,
                          'game_rpc':False,'game_code_execution':False,'automatic_retry':False},
            'steps':[]}
    handle=None
    try:
        if not isinstance(pid,int) or pid <= 0:
            raise ProbeFailure('validate_pid',detail='A positive explicit PID is required.')
        api=backend if backend is not None else WindowsReadOnly()
        result['steps'].append('OpenProcess')
        handle=api.open(pid,READ_ACCESS)
        result['handle_closed']=False
        result['steps'].append('verify_process_identity')
        image=api.image_path(handle)
        result['image_path']=image
        if not verify_image_path(image,root):
            raise ProbeFailure('verify_process_identity',detail='PID does not match the expected yysls.exe under the selected installation root.')
        result['steps'].append('locate_main_image')
        base=api.main_module(handle,image)
        result['main_image_base']=hex(base)
        result['steps'].append('ReadProcessMemory_header_only')
        result['read_calls_attempted']=1
        header=api.read_header(handle,base)
        result['bytes_read']=len(header)
        result['pe_header']=parse_pe_header(header)
        result['status']='header_read_succeeded_combat_data_not_collected'
    except ProbeFailure as exc:
        result.update(status='stopped_on_failure',failed_operation=exc.operation,
                      win32_error=exc.code,error_detail=exc.detail)
    finally:
        if handle is not None:
            try:
                api.close(handle);result['handle_closed']=True
            except ProbeFailure as exc:
                result['handle_close_error']={'operation':exc.operation,'code':exc.code,'detail':exc.detail}
                result['status']='stopped_on_failure'
    return result

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pid',required=True,type=int)
    parser.add_argument('--game-root',default=DEFAULT_GAME_ROOT)
    parser.add_argument('--out',required=True,type=Path)
    args=parser.parse_args()
    # Ensure reporting can be saved before opening any target handle; never overwrite evidence.
    with args.out.open('x',encoding='utf-8') as output:
        report=probe(args.pid,args.game_root)
        json.dump(report,output,ensure_ascii=False,indent=2)
        output.write('\n')
    print(json.dumps(report,ensure_ascii=False,indent=2))
    return 0 if report['status']=='header_read_succeeded_combat_data_not_collected' else 2

if __name__=='__main__':
    import sys
    sys.stdout.reconfigure(encoding='utf-8')
    raise SystemExit(main())
