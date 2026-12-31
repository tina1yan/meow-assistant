"""Offline consistency checks. Requires CPython 3.12, not Qt or any game data."""
from __future__ import annotations
import ast
import json
import re
import struct
import subprocess
import sys
import zlib
from pathlib import Path, PurePosixPath
from urllib.parse import unquote
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / 'build/source-files.txt'
ALLOWED = {'.cs', '.cpp', '.cmd', '.ps1', '.py', '.txt', '.rc', '.manifest', '.ico', '.wav',
           '.svg', '.lucide', '.md', '.z', '.json', '.iss', '.isl', '.png'}
EXACT = {'.gitignore', 'README.md', 'src/COPYING'}
PNG = b'\x89PNG\r\n\x1a\n'
COUNTS = {'.wav': 27, '.png': 6}


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def validate_name(name):
    p = PurePosixPath(name)
    require(name == p.as_posix() and not p.is_absolute() and '..' not in p.parts and
            not any(c in name for c in '\\:\0') and (name in EXACT or
            (p.parts[0] in {'docs', 'build', 'src', 'tests'} and p.suffix in ALLOWED)), name)
    require(not set(p.parts) & {'install', 'qa', 'payload', 'vendor', 'logs_research', 'sessions',
                                'manual_captures', '__pycache__', 'test-bin', 'backend'}, name)
    if p.suffix == '.json':
        require(p.parent.as_posix() == 'src/yylogs/resources', name)
    if p.suffix == '.wav':
        require(re.fullmatch(r'src/voice-v3/v\d+\.wav', name), name)
    f = ROOT / p
    require(f.is_file() and f.resolve() == f and not f.is_symlink(), name)
    for parent in f.relative_to(ROOT).parents:
        require(not (ROOT/parent).is_symlink() and not (ROOT/parent).is_junction(), name)
    return f


def validate_md(path, names):
    doc = path.read_text(encoding='utf-8-sig')
    for raw in re.findall(r'\[[^\]\n]*\]\(([^)\n]+)\)', doc):
        if raw.startswith(('https://', 'http://')):
            continue
        target, _, anchor = unquote(raw).partition('#')
        f = (path.parent / target).resolve() if target else path
        require(f.relative_to(ROOT).as_posix() in names, (path.name, raw))
        if anchor:
            headings = re.findall(r'^#+\s+([^\n]+)', f.read_text(encoding='utf-8-sig'), re.M)
            require(anchor in [s.lower().replace(' ', '-') for s in headings], (path.name, raw))


def check():
    entries = MANIFEST.read_text(encoding='utf-8').splitlines()
    require(entries == sorted(set(entries)) and len({n.casefold() for n in entries}) == len(entries),
            'Expected a sorted list of unique paths')
    names = set(entries)
    require(EXACT | {'build/source-files.txt', 'build/Meow.iss', 'src/start.py',
                     'tests/check_source.py', 'tests/Test-Mirrors.ps1', 'tests/MirrorExamples.cs',
                     'src/NOTICE.txt', 'src/THIRD-PARTY.txt', 'src/LGPL-3.0.txt',
                     'src/yylogs/resources/icons/LICENSE.lucide'} <= names, 'Missing core files')
    for ext, count in COUNTS.items():
        require(sum(n.endswith(ext) for n in names)==count, 'Unexpected file count for '+ext)
    for name in entries:
        f = validate_name(name)
        data = f.read_bytes()
        require(not data.startswith(b'MZ'), name)
        if f.suffix == '.py':
            ast.parse(data.decode('utf-8-sig'), name)
        elif f.suffix == '.json':
            json.loads(data)
        elif f.suffix == '.z':
            catalog = json.loads(zlib.decompress(data))
            require({'buff','skill'} <= catalog.keys(), name)
        elif f.suffix == '.md':
            validate_md(f, names)
        elif f.suffix == '.png':
            require(data[:8]==PNG and data[12:16]==b'IHDR' and
                    all(x > 0 for x in struct.unpack('>II', data[16:24])), name)
        elif f.suffix == '.wav':
            require(data[:4]==b'RIFF' and data[8:12]==b'WAVE', name)
        elif f.suffix == '.ico':
            require(data[:4]==b'\x00\x00\x01\x00', name)
        elif f.suffix in {'.svg', '.manifest'}:
            ET.fromstring(data)
    subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', str(ROOT/'build/effects_doc.py'), '--check'],
                   check=True)
    print('PASS manifest, links and resources:', len(entries), 'files')


if __name__ == '__main__':
    check()
