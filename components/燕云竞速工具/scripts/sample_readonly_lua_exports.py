"""Finite exported-code sampling; no heap traversal, writes, hooks or game calls.
One header page plus five allowlisted 512-byte executable ranges, no retries.
"""
from __future__ import annotations
import argparse, ctypes, datetime, hashlib, json, ntpath, struct, sys
from functools import lru_cache
from copy import deepcopy
from threading import RLock
from ctypes import wintypes
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from probe_process_readonly import WindowsReadOnly, ProbeFailure, READ_ACCESS, parse_pe_header, verify_image_path
from probe_readonly_without_debug import execute_once
from inspect_pe_runtime import PE

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / 'logs_research/readonly_runtime_locator_20261024/main_image_static.json'
EXPECTED_SHA = '4483a00721a7b08a21f3cfb666eb6a8858dacf2e3830956be98c569bac746d1b'
EXPECTED_HEADER_SHA = 'eb6636802398ac6303d9d5168d89c52c1c5a90a127c7007cd90c42d6da76afa8'
ANCHORS = (
    ('luaopen_emmy_core', 0x04eb7f70),
    ('luaopen_lfs', 0x04e83e90),
    ('luaopen_memory_leak_checker', 0x04eb0760),
    ('luaopen_mime_core', 0x04e7b340),
    ('luaopen_socket_core', 0x04e7b0d0),
)
SAMPLE_BYTES = 512
MAX_CALLS = 6
MAX_BYTES = 4096 + len(ANCHORS) * SAMPLE_BYTES
SUCCESS = 'bounded_code_samples_complete_combat_data_not_collected'


def validate_static(pe, expected_root):
    digest = hashlib.sha256(pe.data).hexdigest()
    if digest != EXPECTED_SHA or not verify_image_path(str(pe.path), expected_root):
        raise ProbeFailure('static_identity', detail='Disk image hash or selected installation path differs; stop.')
    exports = {x['name']: x for x in pe.exports()}
    for name, rva in ANCHORS:
        entry = exports.get(name)
        if not entry or entry['rva'] != rva or entry['forwarded']:
            raise ProbeFailure('static_exports', detail='Allowlisted export changed: ' + name)
        sections = [s for s in pe.sections if s['flags'] & 0x20000000 and s['rva'] <= rva and rva + SAMPLE_BYTES <= s['rva'] + s['virtual_size']]
        if len(sections) != 1 or sections[0]['name'] != '.text':
            raise ProbeFailure('static_code_range', detail='Allowlisted code range is not wholly within .text')
    return digest


class ExactWindowsReadOnly(WindowsReadOnly):
    def read_exact(self, handle, address, size):
        buffer = ctypes.create_string_buffer(size)
        transferred = ctypes.c_size_t()
        ok = self.kernel.ReadProcessMemory(handle, address, buffer, size, ctypes.byref(transferred))
        if not ok or transferred.value != size:
            error = ctypes.get_last_error() if not ok else None
            exc = ProbeFailure('ReadProcessMemory', error, 'Failed/short bounded read; no retry.')
            exc.transferred_bytes = transferred.value
            raise exc
        return buffer.raw


class ReadBudget:
    def __init__(self, api, handle, base, report):
        self.api, self.handle, self.base, self.report = api, handle, base, report
        self.plan = [(0, 4096)] + [(rva, SAMPLE_BYTES) for _, rva in ANCHORS]
    def read(self, rva, size):
        index = self.report['read_calls_attempted']
        if index >= MAX_CALLS or (rva, size) != self.plan[index] or self.report['requested_bytes'] + size > MAX_BYTES:
            raise ProbeFailure('read_budget', detail='Read is outside the fixed ordered allowlist; stop.')
        self.report['read_calls_attempted'] += 1
        self.report['requested_bytes'] += size
        try:
            data = self.api.read_exact(self.handle, self.base + rva, size)
        except ProbeFailure as exc:
            self.report['bytes_transferred'] += getattr(exc, 'transferred_bytes', 0)
            raise
        self.report['bytes_transferred'] += len(data)
        if len(data) != size:
            raise ProbeFailure('ReadProcessMemory', detail='Short bounded read; no retry.')
        self.report['read_calls_completed'] += 1
        return data


@lru_cache(maxsize=1)
def make_decoder():
    sys.path.insert(0, str(ROOT / 'logs_research/readonly_runtime_locator_20261024/analysis_deps'))
    from capstone import Cs, CS_ARCH_X86, CS_MODE_64
    from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    lock = RLock()
    # Cache only pure disassembly of identical freshly read bytes/addresses.
    # No live object, property, source, or process-memory read is cached.
    @lru_cache(maxsize=128)
    def disassemble(data, address, base):
        instructions, direct_branches, rip_refs = [], [], []
        consumed = 0
        for ins in md.disasm(data, address):
            consumed += ins.size
            instructions.append({'rva': hex(ins.address - base), 'size': ins.size, 'mnemonic': ins.mnemonic, 'operands': ins.op_str})
            for operand in ins.operands:
                if operand.type == X86_OP_IMM and (ins.mnemonic == 'call' or ins.mnemonic.startswith('j')):
                    direct_branches.append({'from_rva': hex(ins.address - base), 'kind': ins.mnemonic, 'target_va': hex(operand.imm), 'target_rva': hex(operand.imm - base)})
                if operand.type == X86_OP_MEM and operand.mem.base == X86_REG_RIP:
                    target = ins.address + ins.size + operand.mem.disp
                    rip_refs.append({'from_rva': hex(ins.address - base), 'target_va': hex(target), 'target_rva': hex(target - base)})
        return {'instructions': instructions, 'decoded_bytes': consumed, 'undecoded_bytes': len(data) - consumed,
                'direct_branches_not_followed': direct_branches, 'rip_references_not_read': rip_refs,
                'semantic_status': 'Disassembly only; no Lua API/state/structure identity inferred.'}
    def decode(data, address, base):
        with lock:
            # Callers may annotate returned reports; never expose the cached dict.
            return deepcopy(disassemble(bytes(data), address, base))
    decode.cache_info = disassemble.cache_info
    decode.cache_clear = disassemble.cache_clear
    return decode


def sample(pid, root, pe, api=None, decoder=None):
    report = {'timestamp': datetime.datetime.now().astimezone().isoformat(), 'pid': pid,
              'scope': 'One 4096-byte PE header and five fixed 512-byte exported code ranges; no heap reads.',
              'requested_access': hex(READ_ACCESS), 'maximum_read_calls': MAX_CALLS, 'maximum_read_bytes': MAX_BYTES,
              'read_calls_attempted': 0, 'read_calls_completed': 0, 'requested_bytes': 0, 'bytes_transferred': 0,
              'samples': [], 'handle_closed': None, 'status': 'preflight', 'account_identity': 'not inspected',
              'raw_memory_persisted': False, 'combat_data_collected': False, 'heap_reads': False,
              'target_writes': False, 'injection_or_hook': False, 'game_function_calls': False, 'automatic_retry': False}
    handle = None
    try:
        if not isinstance(pid, int) or pid <= 0:
            raise ProbeFailure('pid', detail='Explicit positive PID required')
        report['disk_image_sha256'] = validate_static(pe, root)
        decoder = decoder if decoder is not None else make_decoder()
        api = api if api is not None else ExactWindowsReadOnly()
        handle = api.open(pid, READ_ACCESS)
        report['handle_closed'] = False
        image = api.image_path(handle)
        report['image_path'] = image
        if not verify_image_path(image, root) or ntpath.normcase(ntpath.normpath(image)) != ntpath.normcase(ntpath.normpath(str(pe.path))):
            raise ProbeFailure('process_identity', detail='Full executable path mismatch; no reads.')
        base = api.main_module(handle, image)
        report['main_image_base'] = hex(base)
        budget = ReadBudget(api, handle, base, report)
        header = budget.read(0, 4096)
        info = parse_pe_header(header)
        report['header'] = info
        if info['page_sha256'] != EXPECTED_HEADER_SHA:
            raise ProbeFailure('runtime_image_identity', detail='Runtime header differs from previously verified image; stop before code reads.')
        for name, rva in ANCHORS:
            data = budget.read(rva, SAMPLE_BYTES)
            item = {'export': name, 'rva': hex(rva), 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
            report['samples'].append(item)
            item['analysis'] = decoder(data, base + rva, base)
        report['status'] = SUCCESS
    except ProbeFailure as exc:
        report.update(status='stopped_on_failure', failed_operation=exc.operation, win32_error=exc.code, error_detail=exc.detail)
    except Exception as exc:
        report.update(status='unexpected_error_no_retry', error_type=type(exc).__name__, error_detail=str(exc))
    finally:
        if handle is not None:
            try:
                api.close(handle)
                report['handle_closed'] = True
            except Exception as exc:
                report.update(status='stopped_on_failure', handle_close_error=str(exc))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pid', required=True, type=int)
    parser.add_argument('--game-root', required=True)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    with args.out.open('x', encoding='utf-8') as stream:
        pe = PE(Path(args.game_root) / 'Engine/Binaries/Win64r/yysls.exe')
        report = execute_once(args.pid, args.game_root, probe_fn=lambda pid, root: sample(pid, root, pe))
        report['scope'] = 'Downgrade own debug privilege, then one finite allowlisted executable-code sampling batch; no combat/heap data.'
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write('\n')
    inner = report.get('game_probe') or {}
    print(json.dumps({'status': report['status'], 'reads': inner.get('read_calls_attempted'), 'bytes': inner.get('bytes_transferred'), 'handle_closed': inner.get('handle_closed')}))
    return 0 if report['status'] == SUCCESS else 2

if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    raise SystemExit(main())
