"""Query only the exact requested range; never scan or change target pages."""
import ctypes
from ctypes import wintypes
from probe_process_readonly import ProbeFailure

class MemoryBasicInformation(ctypes.Structure):
    _fields_=[('BaseAddress',ctypes.c_void_p),('AllocationBase',ctypes.c_void_p),
              ('AllocationProtect',wintypes.DWORD),('PartitionId',wintypes.WORD),
              ('RegionSize',ctypes.c_size_t),('State',wintypes.DWORD),
              ('Protect',wintypes.DWORD),('Type',wintypes.DWORD)]

def require_readable_region(address,size,region):
    if type(address) is not int or type(size) is not int or size<=0 or address<0x10000 or address+size>0x800000000000:
        raise ProbeFailure('readonly_range_invalid')
    base=region['base'];length=region['size'];protection=region['protect']
    if region['state']!=0x1000 or protection & (0x100|0x01) or (protection & 0xff) not in (0x02,0x04,0x08,0x20,0x40,0x80):
        raise ProbeFailure('readonly_range_unavailable',detail='Exact candidate range is not committed/readable; no read, protection change, materialization or retry.')
    if base>address or length<=0 or address+size>base+length:
        raise ProbeFailure('readonly_range_crosses_region',detail='Do not split or expand uncertain derived ranges.')

class ReadableRangeMixin:
    def query_readable(self,handle,address,size):
        if type(address) is not int or type(size) is not int or size<=0 or address<0x10000 or address+size>0x800000000000:
            raise ProbeFailure('readonly_range_invalid')
        fn=self.kernel.VirtualQueryEx
        fn.argtypes=[wintypes.HANDLE,ctypes.c_void_p,ctypes.POINTER(MemoryBasicInformation),ctypes.c_size_t]
        fn.restype=ctypes.c_size_t
        result=MemoryBasicInformation()
        count=fn(handle,address,ctypes.byref(result),ctypes.sizeof(result))
        if count!=ctypes.sizeof(result):
            raise ProbeFailure('VirtualQueryEx',ctypes.get_last_error(),'Exact-range query failed; no read or retry.')
        region=dict(base=result.BaseAddress or 0,size=result.RegionSize,state=result.State,protect=result.Protect)
        require_readable_region(address,size,region)
        return region
