"""Separate installed application files from writable per-user records."""
import json
import os
import sys
from pathlib import Path


def install_root():
    home = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
    marker = home / "yylogs-install.json"
    if not marker.is_file():
        return None
    if json.loads(marker.read_text(encoding="utf-8")).get("schema") != "yylogs.install/1":
        raise ValueError("Invalid 战鉴 installation marker")
    return home


def default_workspace(backend=None):
    install = install_root()
    marker = json.loads((install / 'yylogs-install.json').read_text('utf8')) if install else {}
    directory = marker.get('data_directory', '战鉴' if backend == 'packet' else '战鉴Hook')
    if directory not in ('战鉴','战鉴Hook'):raise ValueError('Invalid edition data directory')
    return Path(os.environ.get('LOCALAPPDATA', Path.home() / 'AppData/Local')) / directory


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
    return Path(root).resolve()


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


def capture_workspace(code_root):
    return user_workspace() if (Path(code_root) / "yylogs-install.json").is_file() else Path(code_root)


def capture_runtime(workspace):
    root = install_root()
    if root is not None:
        return root / "runtime/python.exe", root / "scripts/run_yylogs_manual_capture.py"
    if workspace is None:
        raise ValueError("Cannot locate the capture runtime")
    workspace = Path(workspace)
    return workspace / ".venv_yylogs/Scripts/python.exe", workspace / "scripts/run_yylogs_manual_capture.py"


def evidence_path(value, code_root):
    """Relocate saved evidence references without changing hash checks."""
    root = Path(code_root)
    if not (root / "yylogs-install.json").is_file():
        return Path(value)
    parts = str(value).replace("\\", "/").split("/")
    if "logs_research" not in parts:
        raise ValueError("Evidence reference outside the packaged proof directory")
    target = (root / Path(*parts[parts.index("logs_research"):])).resolve()
    if not target.is_relative_to((root / "logs_research").resolve()):
        raise ValueError("Invalid packaged evidence reference")
    return target
