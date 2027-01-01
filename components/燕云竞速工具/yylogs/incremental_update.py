"""Validate and apply a signed Packet replacement set inside its install directory."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
from zipfile import ZipFile

from yylogs.online_update import DELTA_SCHEMA, MAX_INSTALLER_BYTES, UPDATE_PROTOCOL, UpdateBuild

MARKER = 'yylogs-install.json'
JOURNAL = '.yylogs-update-pending'
ADDITIONS = '.yylogs-update-added.json'
PLAN = 'plan.json'
ALLOWED_ROOTS = {'runtime', 'yylogs', 'scripts', 'licenses'}
ALLOWED_FILES = {MARKER, 'source.zip', 'yylogs.exe'}
MAX_PLAN_BYTES = 1024 * 1024
HASH = re.compile('[0-9a-f]{64}')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def valid_path(name):
    if not isinstance(name, str) or len(name) > 220:
        return False
    parts = name.split('/')
    if name not in ALLOWED_FILES and (len(parts) < 2 or parts[0] not in ALLOWED_ROOTS):
        return False
    return all(re.fullmatch(r'[A-Za-z0-9_@.-]{1,100}', part) and not part.endswith('.')
               and part.split('.')[0].upper() not in {'CON', 'PRN', 'AUX', 'NUL',
                   *(f'COM{i}' for i in range(1, 10)), *(f'LPT{i}' for i in range(1, 10))}
               for part in parts)


def _checked_path(root, name, *, control=False):
    if not valid_path(name) and not (control and name == ADDITIONS):
        raise ValueError('增量包含有不受支持的路径')
    path = root
    parts = name.split('/')
    for index, segment in enumerate(parts):
        path /= segment
        try:
            meta = path.lstat()
        except FileNotFoundError:
            return root.joinpath(*parts), False
        if stat.S_ISLNK(meta.st_mode) or getattr(meta, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError('安装目录含有重定向路径')
        if index < len(parts) - 1:
            if not stat.S_ISDIR(meta.st_mode):
                raise ValueError('安装路径的上级不是目录')
        elif not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
            raise ValueError('增量只操作未被链接的安装文件')
    return path, True


def owned_path(root, name):
    path, present = _checked_path(root, name)
    if not present:
        raise FileNotFoundError(path)
    return path


def _read_json_file(path, limit):
    with path.open('rb') as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('更新文件过大')
    return json.loads(raw)


def marker_build(value):
    if (not isinstance(value, dict) or value.get('schema') != 'yylogs.install/1'
            or value.get('backend') != 'packet' or value.get('update_protocol') != UPDATE_PROTOCOL
            or value.get('data_directory') != 'YYLOGS-Packet'
            or value.get('automatic_capture') is not False):
        raise ValueError('此 Packet 安装需先覆盖安装支持跨版本更新的安装包')
    return UpdateBuild(value.get('version'), value.get('update_revision'))


def installed_build(root):
    return marker_build(_read_json_file(owned_path(root, MARKER), 4096))


def _read_plan(archive, base, target):
    info = archive.getinfo(PLAN)
    if info.file_size > MAX_PLAN_BYTES:
        raise ValueError('增量文件清单过大')
    plan = json.loads(archive.read(info))
    if (not isinstance(plan, dict) or plan.get('schema') != DELTA_SCHEMA
            or UpdateBuild(plan.get('base_version'), plan.get('base_revision')) != base
            or UpdateBuild(plan.get('version'), plan.get('revision')) != target):
        raise ValueError('增量包的适用版本或修订号不匹配')
    rows = plan.get('files')
    if not isinstance(rows, list) or not 1 <= len(rows) <= 4096:
        raise ValueError('增量文件清单无效')
    seen = set()
    total = 0
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'path', 'before', 'after', 'size'}:
            raise ValueError('增量文件清单无效')
        name, old, new, size = (row.get(k) for k in ('path', 'before', 'after', 'size'))
        if (not valid_path(name) or name.lower() in seen or type(size) is not int or size < 0
                or any(h is not None and (not isinstance(h, str) or not HASH.fullmatch(h)) for h in (old, new))
                or old == new or (new is None and size != 0)
                or (name in (MARKER, 'yylogs.exe') and (old is None or new is None))):
            raise ValueError('增量文件清单无效')
        seen.add(name.lower())
        total += size
        if new is not None:
            info = archive.getinfo('files/' + name)
            if info.file_size != size or info.is_dir():
                raise ValueError('增量文件大小不符')
    if (MARKER not in {row['path'] for row in rows} or total > MAX_INSTALLER_BYTES
            or sorted(archive.namelist()) != sorted([PLAN, *('files/' + row['path'] for row in rows if row['after'] is not None)])):
        raise ValueError('增量包清单与内容不一致')
    return sorted(rows, key=lambda row: (row['path'] == MARKER, row['path'] == 'yylogs.exe', row['path']))


def _preflight(archive, root, base, target):
    if not target > base or installed_build(root) != base:
        raise ValueError('本机安装版本或修订号不符合增量要求')
    if (root / JOURNAL).exists():
        raise ValueError('有未完成的安装操作，请完整覆盖修复')
    _read_additions(root)
    rows = _read_plan(archive, base, target)
    for row in rows:
        if _file_state(root, row['path'])[1] != row['before']:
            raise ValueError('本机安装文件与增量底版不一致')
    if archive.getinfo('files/' + MARKER).file_size > 4096:
        raise ValueError('安装标记过大')
    new_marker = json.loads(archive.read('files/' + MARKER))
    old_marker = _read_json_file(owned_path(root, MARKER), 4096)
    if marker_build(new_marker) != target or dict(old_marker, version=target.version, update_revision=target.revision) != new_marker:
        raise ValueError('更新不能改动安装类型或数据目录')
    if base.version != target.version and not any(row['path'] == 'yylogs.exe' for row in rows):
        raise ValueError('跨版本增量必须换入对应版本的主程序')
    return rows


def _file_state(root, name):
    path, present = _checked_path(root, name)
    return path, digest(path) if present else None


def _read_additions(root):
    path, present = _checked_path(root, ADDITIONS, control=True)
    entries = _read_json_file(path, MAX_PLAN_BYTES) if present else {}
    if not isinstance(entries, dict) or any(not valid_path(name) or '/' not in name
            and name not in {'source.zip'} or not isinstance(h, str) or not HASH.fullmatch(h)
            for name, h in entries.items()):
        raise ValueError('增量卸载清单有误')
    return path, present, entries


def _prune_empty(root, directories):
    for directory in sorted(set(directories), key=lambda path: len(path.parts), reverse=True):
        if directory != root and directory.is_relative_to(root):
            try:
                directory.rmdir()
            except OSError:
                pass


def clean_update_additions(root):
    """Run before Inno removes the original payload; keep changed/shared files."""
    root = root.resolve(strict=True)
    installed_build(root)
    ledger, _, entries = _read_additions(root)
    directories = []
    for name, expected in entries.items():
        try:
            path, current = _file_state(root, name)
            if current == expected:
                path.unlink()
                directories.extend(path.parents)
        except (OSError, ValueError):
            continue
    _prune_empty(root, directories)
    ledger.unlink(missing_ok=True)


def check_delta(package, root, base, target):
    from zipfile import BadZipFile
    try:
        with ZipFile(package) as archive:
            return _preflight(archive, root, base, target)
    except (KeyError, BadZipFile) as exc:
        raise ValueError('增量包内容无效') from exc


class RollbackFailed(OSError):
    pass


def apply_delta(package, root, base, target, *, replace=os.replace, postcheck=None):
    """Prepare verified replacements and backups before changing installed files."""
    root = root.resolve(strict=True)
    journal = root / JOURNAL
    with ZipFile(package) as archive:
        rows = _preflight(archive, root, base, target)
        ledger, ledger_present, additions = _read_additions(root)
        # Preparation precedes the active marker. A failed extract or copy
        # cannot leave an installation flagged as partially updated.
        work = Path(tempfile.mkdtemp(prefix='.yylogs-stage-', dir=root))
        active = False
        try:
            for index, row in enumerate(rows):
                name, before, after = row['path'], row['before'], row['after']
                original, present = _checked_path(root, name)
                old, new = work / f'{index}.old', work / f'{index}.new'
                if present != (before is not None):
                    raise ValueError('增量文件校验不符')
                if before is not None:
                    shutil.copy2(original, old)
                    if digest(old) != before:
                        raise ValueError('增量文件校验不符')
                if after is not None:
                    with archive.open('files/' + name) as stream, new.open('xb') as output:
                        shutil.copyfileobj(stream, output, 256 * 1024)
                    if digest(new) != after:
                        raise ValueError('增量文件校验不符')
                    if before is None or name in additions:
                        additions[name] = after
                else:
                    additions.pop(name, None)
            ledger_old, ledger_new = work / 'added.old', work / 'added.new'
            if ledger_present:
                shutil.copy2(ledger, ledger_old)
            if additions:
                ledger_new.write_text(json.dumps(additions, separators=(',', ':')), encoding='utf8')
                if ledger_new.stat().st_size > MAX_PLAN_BYTES:
                    raise ValueError('增量卸载清单超出限制')
            with journal.open('x', encoding='utf-8') as flag:
                flag.write(work.name)
                flag.flush()
                os.fsync(flag.fileno())
            active = True
            applied = []
            created = []
            ledger_changed = False
            try:
                for index, row in enumerate(rows):
                    dest, old_digest = _file_state(root, row['path'])
                    if old_digest != row['before']:
                        raise ValueError('安装文件在更新期间被修改')
                    if row['after'] is None:
                        dest.unlink()
                    else:
                        missing = []
                        for parent in dest.parents:
                            if parent == root or parent.exists():
                                break
                            missing.append(parent)
                        for parent in reversed(missing):
                            parent.mkdir()
                            created.append(parent)
                        replace(work / f'{index}.new', dest)
                    applied.append((index, dest, old_digest))
                if any(_file_state(root, row['path'])[1] != row['after'] for row in rows):
                    raise ValueError('覆盖后的文件校验未通过')
                if postcheck is not None:
                    postcheck(root, rows)
                if additions:
                    os.replace(ledger_new, ledger)
                    ledger_changed = True
                elif ledger_present:
                    ledger.unlink()
                    ledger_changed = True
                journal.unlink()
                active = False
            except BaseException:
                try:
                    if ledger_changed:
                        if ledger_present:
                            os.replace(ledger_old, ledger)
                        else:
                            ledger.unlink()
                    for index, dest, before in reversed(applied):
                        if before is None:
                            dest.unlink()
                        else:
                            os.replace(work / f'{index}.old', dest)
                    _prune_empty(root, created)
                    journal.unlink()
                    active = False
                except OSError as exc:
                    raise RollbackFailed('无法恢复全部文件；请用完整安装包修复') from exc
                raise
        finally:
            if not active:
                shutil.rmtree(work, ignore_errors=True)

