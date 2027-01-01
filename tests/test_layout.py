"""Offline checks for engine migration and capture layout."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from capture.migrate import migrate_layout
from capture.paths import capture_root, engine_root
from capture.supervise import matched_build


def test_migrate_copies_engine_and_keeps_local_build():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        install = root / "Programs" / "MeowAssistant"
        old = install / "components" / "燕云竞速工具"
        packet = old / "runtime" / "packet"
        (packet / "config").mkdir(parents=True)
        (old / "scripts").mkdir()
        (old / "runtime").mkdir(exist_ok=True)
        (packet / "yylogs-runtime.json").write_text("{}", encoding="utf-8")
        (packet / "config" / "client-build.json").write_text(json.dumps({
            "builds": [{"id": "cn-win64rh-20261231", "imageSha256": "ba" * 32}]
        }), encoding="utf-8")
        (packet / "COPYING").write_text("GPL", encoding="utf-8")
        (old / "scripts" / "run_yylogs_packet_service.py").write_text("print('service')\n", encoding="utf-8")
        (old / "runtime" / "python.exe").write_bytes(b"py")
        (old / "燕云竞速工具_py.exe").write_bytes(b"shell")
        data = root / "MeowAssistant"
        old_out = data / "logs_research" / "manual_captures" / "s1"
        old_out.mkdir(parents=True)
        (old_out / "controller_status.json").write_text("{}", encoding="utf-8")
        report = migrate_layout(install, data, backup_root=root / "backup")
        engine = engine_root(install)
        assert (engine / "packet" / "config" / "client-build.json").is_file()
        saved = json.loads((engine / "packet" / "config" / "client-build.json").read_text(encoding="utf-8"))
        assert saved["builds"][0]["id"] == "cn-win64rh-20261231"
        assert (engine / "scripts" / "run_yylogs_packet_service.py").is_file()
        assert not (engine / "燕云竞速工具_py.exe").exists()
        assert (capture_root(data) / "logs_research" / "manual_captures" / "s1" / "controller_status.json").is_file()
        assert (old / "runtime" / "packet" / "config" / "client-build.json").is_file()
        assert report["deleted"] is False
        assert (root / "backup").is_dir()
        assert (engine / "packet" / "config" / "client-build.json").is_file()
        assert matched_build(engine) in ("", "cn-win64rh-20261231")


if __name__ == "__main__":
    test_migrate_copies_engine_and_keeps_local_build()
    print("PASS layout checks")
