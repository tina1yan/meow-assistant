"""Separate installed application files from writable per-user records."""
import json
import os
import sys
from pathlib import Path


def install_root():
    return Path(__file__).resolve().parents[1]


def default_workspace(backend=None):
    return Path(os.environ.get('LOCALAPPDATA', Path.home() / 'AppData/Local')) / 'MeowAssistant'


def capture_directory():
    # Raw sessions stay in the local application data, even if a different
    # archive destination is selected for completed reports.
    return default_workspace() / 'logs_research' / 'manual_captures'


def configured_workspace(backend=None):
    settings = default_workspace(backend) / 'storage.json'
    if not settings.is_file():return None
    value = json.loads(settings.read_text(encoding='utf-8-sig'))
    if not isinstance(value, dict) or value.get('schema') != 'yylogs.storage/1':
        raise ValueError('Invalid data directory settings')
    root = value.get('root')
    if root is None:return None
    if not isinstance(root, str) or not root.strip() or not Path(root).is_absolute():
        raise ValueError('Invalid data directory path')
    target=Path(root).resolve()
    if target.is_relative_to(install_root()):raise ValueError('保存位置不能在程序内')
    return target


def save_workspace(root, backend=None):
    """Save a next-launch preference; never move or delete existing records."""
    import tempfile
    destination = Path(root) if root is not None else default_workspace(backend)
    if not destination.is_absolute():raise ValueError('请选择绝对路径')
    destination = destination.resolve()
    install = install_root()
    if install and destination.is_relative_to(install.resolve()):
        raise ValueError('请选择安装目录以外的数据文件夹')
    destination.mkdir(parents=True, exist_ok=True)
    # Check write access before committing the preference, including ACL errors.
    with tempfile.TemporaryFile(dir=destination) as probe:
        probe.write(b'yylogs');probe.flush()
    settings = default_workspace(backend) / 'storage.json'
    settings.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8',
                dir=settings.parent, prefix='.storage-', suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            json.dump({'schema': 'yylogs.storage/1',
                       'root': str(destination) if root is not None else None}, stream, ensure_ascii=False)
        temporary.replace(settings)
    finally:
        if temporary is not None:temporary.unlink(missing_ok=True)
    return destination


def user_workspace(backend=None):
    root = configured_workspace(backend) or default_workspace(backend)
    (root / "logs_research").mkdir(parents=True, exist_ok=True)
    return root.resolve()


