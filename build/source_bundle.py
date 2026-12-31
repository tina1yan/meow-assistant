"""Export exactly the reviewed files. Run with CPython 3.12."""
from pathlib import Path, PurePosixPath
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
import stat

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / 'build/source-files.txt'
DEST = ROOT / 'install' / 'MeowAssistant-1.2.2-Source.zip'


def bundle():
    names = MANIFEST.read_text(encoding='utf-8').splitlines()
    for name in names:
        p = PurePosixPath(name)
        if '..' in p.parts or p.is_absolute() or ':' in name or chr(92) in name or (ROOT/name).resolve().is_relative_to(ROOT) is False:
            raise ValueError(name)
    if DEST.parent.is_symlink() or DEST.parent.is_junction():
        raise ValueError('Unexpected output directory')
    DEST.parent.mkdir(exist_ok=True)
    if DEST.is_symlink() or DEST.resolve().parent != DEST.parent:
        raise ValueError('Unexpected output file')
    with ZipFile(DEST, 'w', compression=ZIP_DEFLATED, compresslevel=7) as z:
        for name in names:
            path = ROOT / PurePosixPath(name)
            if path.resolve() != path or not path.is_file():
                raise ValueError(name)
            entry = ZipInfo('MeowAssistant/' + name, (2000, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = (stat.S_IFREG | 0o644) << 16
            z.writestr(entry, path.read_bytes(), compress_type=ZIP_DEFLATED, compresslevel=7)
    with ZipFile(DEST) as z:
        if (z.testzip() is not None or
                z.namelist() != ['MeowAssistant/'+name for name in names] or
                any(z.read('MeowAssistant/'+name) != (ROOT/name).read_bytes() for name in names)):
            raise RuntimeError('Source archive verification failed')
    print('PASS source archive', len(names), 'files,', DEST.stat().st_size, 'bytes')


if __name__ == '__main__':
    bundle()
