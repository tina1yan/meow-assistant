"""Disable SeDebugPrivilege on THIS collector only, verify, then run one probe.
No privilege is enabled or restored. No other process token is opened/changed.
Game access is delegated once to the existing fixed-budget read-only probe.
"""
from __future__ import annotations
import argparse,ctypes,datetime,hashlib,json,os
from ctypes import wintypes
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from probe_process_readonly import ProbeFailure,probe

class LUID(ctypes.Structure):
    _fields_=[('LowPart',wintypes.DWORD),('HighPart',wintypes.LONG)]
class LUID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_=[('Luid',LUID),('Attributes',wintypes.DWORD)]
class TOKEN_PRIVILEGES_ONE(ctypes.Structure):
    _fields_=[('PrivilegeCount',wintypes.DWORD),('Privileges',LUID_AND_ATTRIBUTES*1)]

class CurrentProcessToken:
    def __init__(self):
        if os.name!='nt' or ctypes.sizeof(ctypes.c_void_p)!=8:raise ProbeFailure('environment',detail='64-bit Windows required')
        self.k=ctypes.WinDLL('kernel32',use_last_error=True)
        self.a=ctypes.WinDLL('advapi32',use_last_error=True)
        self.k.GetCurrentProcess.argtypes=[];self.k.GetCurrentProcess.restype=wintypes.HANDLE
        self.k.CloseHandle.argtypes=[wintypes.HANDLE];self.k.CloseHandle.restype=wintypes.BOOL
        self.a.OpenProcessToken.argtypes=[wintypes.HANDLE,wintypes.DWORD,ctypes.POINTER(wintypes.HANDLE)]
        self.a.OpenProcessToken.restype=wintypes.BOOL
        self.a.LookupPrivilegeValueW.argtypes=[wintypes.LPCWSTR,wintypes.LPCWSTR,ctypes.POINTER(LUID)]
        self.a.LookupPrivilegeValueW.restype=wintypes.BOOL
        self.a.GetTokenInformation.argtypes=[wintypes.HANDLE,ctypes.c_int,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(wintypes.DWORD)]
        self.a.GetTokenInformation.restype=wintypes.BOOL
        self.a.AdjustTokenPrivileges.argtypes=[wintypes.HANDLE,wintypes.BOOL,ctypes.POINTER(TOKEN_PRIVILEGES_ONE),wintypes.DWORD,ctypes.c_void_p,ctypes.c_void_p]
        self.a.AdjustTokenPrivileges.restype=wintypes.BOOL
        self.token=None;self.luid=LUID()
    def fail(self,operation):
        code=ctypes.get_last_error();raise ProbeFailure(operation,code,ctypes.FormatError(code).strip())
    def open_self(self):
        token=wintypes.HANDLE()
        if not self.a.OpenProcessToken(self.k.GetCurrentProcess(),0x0028,ctypes.byref(token)):
            self.fail('OpenProcessToken_current_collector')
        self.token=token
    def debug_key(self):
        if not self.a.LookupPrivilegeValueW(None,'SeDebugPrivilege',ctypes.byref(self.luid)):
            self.fail('LookupPrivilegeValueW_SeDebugPrivilege')
        return (self.luid.LowPart,self.luid.HighPart)
    def snapshot(self):
        buffer=ctypes.create_string_buffer(8192);needed=wintypes.DWORD()
        if not self.a.GetTokenInformation(self.token,3,buffer,len(buffer),ctypes.byref(needed)):
            self.fail('GetTokenInformation_current_collector_privileges')
        if needed.value<4 or needed.value>len(buffer):raise ProbeFailure('own_token_layout',detail='Invalid token privilege length')
        count=wintypes.DWORD.from_buffer(buffer).value;offset=TOKEN_PRIVILEGES_ONE.Privileges.offset
        if offset+count*ctypes.sizeof(LUID_AND_ATTRIBUTES)>needed.value:
            raise ProbeFailure('own_token_layout',detail='Token privilege array outside reported buffer')
        result={}
        for i in range(count):
            item=LUID_AND_ATTRIBUTES.from_buffer(buffer,offset+i*ctypes.sizeof(LUID_AND_ATTRIBUTES))
            key=(item.Luid.LowPart,item.Luid.HighPart)
            if key in result:raise ProbeFailure('own_token_layout',detail='Duplicate privilege LUID')
            result[key]=item.Attributes
        return result
    def disable_debug(self):
        new=TOKEN_PRIVILEGES_ONE();new.PrivilegeCount=1
        new.Privileges[0].Luid=self.luid
        new.Privileges[0].Attributes=0  # disable only; NEVER SE_PRIVILEGE_ENABLED or REMOVED
        ctypes.set_last_error(0)
        ok=self.a.AdjustTokenPrivileges(self.token,False,ctypes.byref(new),0,None,None)
        code=ctypes.get_last_error()
        if not ok or code!=0:raise ProbeFailure('AdjustTokenPrivileges_disable_self_debug',code,ctypes.FormatError(code).strip())
    def close(self):
        if self.token is not None:
            token=self.token;self.token=None
            if not self.k.CloseHandle(token):self.fail('CloseHandle_current_collector_token')

def prepare_self(api,state):
    try:
        api.open_self();state['self_token_opened']=True
        key=api.debug_key();before=api.snapshot()
        state['debug_present_before']=key in before
        state['debug_enabled_before']=bool(before.get(key,0)&2)
        if state['debug_enabled_before']:
            state['disable_call_attempted']=True
            api.disable_debug();state['disable_call_succeeded']=True
        after=api.snapshot()
        state['debug_present_after']=key in after
        state['debug_enabled_after']=bool(after.get(key,0)&2)
        state['other_privileges_unchanged']={k:v for k,v in before.items() if k!=key}=={k:v for k,v in after.items() if k!=key}
        if state['debug_enabled_after'] or not state['other_privileges_unchanged']:
            raise ProbeFailure('verify_self_token',detail='Debug privilege still enabled or unrelated privilege changed; no target access')
        state['verified_debug_disabled']=True
    finally:
        api.close();state['self_token_closed']=True

def execute_once(pid,root,api=None,probe_fn=probe):
    report={'timestamp':datetime.datetime.now().astimezone().isoformat(),'collector_pid':os.getpid(),
            'pid':pid,'status':'preflight','scope':'Own collector token downgrade, then ONE bounded header-only probe',
            'self_token':{'scope':'current collector process only','self_token_opened':False,'self_token_closed':False,
                          'disable_call_attempted':False,'disable_call_succeeded':False,'verified_debug_disabled':False,
                          'privileges_enabled_by_tool':False,'restore_enabled_state':False},
            'game_probe_invocations':0,'game_probe':None,'target_token_modified':False,
            'system_policy_modified':False,'injection_or_hook':False,'automatic_retry':False}
    try:
        prepare_self(api if api is not None else CurrentProcessToken(),report['self_token'])
        report['game_probe_invocations']=1
        report['game_probe']=probe_fn(pid,root)
        report['status']=report['game_probe']['status']
    except ProbeFailure as exc:
        report.update(status='stopped_before_game_probe' if not report['game_probe_invocations'] else 'stopped',
                      failed_operation=exc.operation,win32_error=exc.code,error_detail=exc.detail)
    except Exception as exc:
        report.update(status='unexpected_error_no_retry',error_type=type(exc).__name__,error_detail=str(exc))
    return report

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pid',required=True,type=int);parser.add_argument('--game-root',required=True)
    parser.add_argument('--out',required=True,type=Path);args=parser.parse_args()
    with args.out.open('x',encoding='utf-8') as destination:
        report=execute_once(args.pid,args.game_root)
        json.dump(report,destination,ensure_ascii=False,indent=2);destination.write('\n')
    print(json.dumps(report,ensure_ascii=False,indent=2))
    return 0 if report['status']=='header_read_succeeded_combat_data_not_collected' else 2
if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8');raise SystemExit(main())
