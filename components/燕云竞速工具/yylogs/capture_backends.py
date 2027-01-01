"""Separate capture editions. Importing this module never inspects the game."""
from pathlib import Path
import json
import os
import sys

BACKENDS = ('hook', 'packet')


def default_backend():
    root = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1]))
    file = root / 'yylogs/resources/capture_edition.json'
    value = json.loads(file.read_text('utf8')).get('backend') if file.is_file() else 'hook'
    if value not in BACKENDS:
        raise ValueError('Invalid capture edition')
    return value


def packet_runtime(code_root=None):
    from yylogs.runtime_paths import install_root
    root = install_root() or (Path(sys.executable).parent if getattr(sys,'frozen',False) else Path(code_root or Path(__file__).resolve().parents[1]))
    return root / 'runtime/packet'


def derived_python_cache(name, files):
    """Only disposable CPython caches with a separately hashed source qualify."""
    from importlib.util import source_from_cache
    from pathlib import PurePosixPath
    relative = PurePosixPath(name)
    if (relative.is_absolute() or "\\" in name or ":" in name
            or ".." in relative.parts or str(relative) != name
            or len(relative.parts) < 2 or relative.parts[-2] != '__pycache__'
            or relative.suffix != '.pyc'):
        return False
    try:
        source = Path(source_from_cache(name)).as_posix()
    except ValueError:
        return False
    return source in files and source.endswith('.py')


def check_packet_runtime(root, *, verify_hashes=False):
    root = Path(root)
    required = ['yylogs-runtime.json', 'COPYING', 'NOTICE.txt', 'runtime/node.exe',
                'runtime/python/python.exe', 'runtime/wireshark/tshark.exe',
                'tools/p2-session-service.cjs', 'tools/p1-live-pipeline.cjs', 'tools/live-buff-monitor.cjs',
                'tools/battle-checkpoint.cjs',
                'tools/list-game-processes.ps1', 'tools/node_modules/@msgpack/msgpack/package.json',
                'evidence/p0/runtime-rpc-analysis/common.proto.descriptor.bin',
                'evidence/p0/runtime-rpc-analysis/client_gate.proto.descriptor.bin',
                'evidence/p1/encounter-retest/index-names.json']
    missing = [name for name in required if not (root / name).is_file()]
    if missing:
        raise ValueError('缺少抓包组件：'+ '、'.join(missing[:4]))
    manifest = json.loads((root / 'yylogs-runtime.json').read_text('utf8'))
    if manifest.get('schema') != 'yylogs.packet-runtime/1':
        raise ValueError('抓包组件版本清单无效')
    if verify_hashes:
        import hashlib
        from concurrent.futures import ThreadPoolExecutor
        resolved_root = root.resolve()
        files = manifest.get('files', {})
        def verify(entry):
            name, expected = entry
            path=(resolved_root / name).resolve()
            if not path.is_relative_to(resolved_root):
                raise ValueError('抓包组件路径无效：'+name)
            # Python rewrites these on import after installation. Their .py
            # source remains hash-checked; do not treat a derived cache as code
            # distributed with an immutable identity. Orphan bytecode is strict.
            if derived_python_cache(name, files):
                return
            if not path.is_file():
                raise ValueError('抓包组件路径无效：'+name)
            with path.open('rb') as stream:actual=hashlib.file_digest(stream,'sha256').hexdigest()
            if actual!=expected:raise ValueError('抓包组件校验失败：'+name)
        # All non-derived declared files are hashed on every elevated start.
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix='packet-integrity') as pool:
            for _ in pool.map(verify, files.items()):pass
    return root


def npcap_installed():
    from yylogs.npcap_dependency import npcap_status
    return npcap_status().ready
