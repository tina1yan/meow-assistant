"""Launch and watch the bundled packet engine. Does not decrypt traffic."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from capture.live_log import line
from capture.paths import capture_root, engine_root
from yylogs.client_gate import file_sha256, find_exe

SERVICE_NAMES = (
    "scripts/run_yylogs_packet_service.py",
    "scripts/run_yylogs_packet_capture.py",
)


def _python(engine: Path):
    for rel in ("runtime/python.exe", "packet/runtime/python/python.exe", "packet/runtime/python.exe"):
        path = engine / rel
        if path.is_file():
            return path
    return None


def _service(engine: Path):
    for rel in SERVICE_NAMES:
        path = engine / rel
        if path.is_file():
            return path
    return None


class CaptureSupervisor:
    def __init__(self, install=None, workspace=None):
        self.engine = engine_root(install)
        self.captures = capture_root(workspace)
        self.proc = None

    def status(self):
        service = _service(self.engine)
        python = _python(self.engine)
        ready = bool(service and python and (self.engine / "packet" / "yylogs-runtime.json").is_file())
        running = bool(self.proc and self.proc.poll() is None)
        return {
            "ready": ready,
            "running": running,
            "engine": str(self.engine),
            "captures": str(self.captures),
            "service": str(service) if service else "",
        }

    def start(self):
        info = self.status()
        if not info["ready"] or info["running"]:
            return info
        self.captures.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env["MEOW_CAPTURE_DIR"] = str(self.captures)
        env["YYLOGS_DATA_DIR"] = str(self.captures)
        log = self.captures / "engine.log"
        stream = log.open("ab")
        self.proc = subprocess.Popen(
            [str(_python(self.engine)), "-B", str(_service(self.engine))],
            cwd=str(self.engine),
            env=env,
            stdout=stream,
            stderr=subprocess.STDOUT,
        )
        info = self.status()
        info["pid"] = self.proc.pid
        line("capture session start")
        return info

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None


def matched_build(engine: Path):
    path = engine / "packet" / "config" / "client-build.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return ""
    builds = data.get("builds") if isinstance(data, dict) else None
    if not isinstance(builds, list):
        return ""
    hashes = {}
    for variant in ("win64rh", "win64r"):
        exe = find_exe(variant)
        if exe is not None:
            hashes[file_sha256(exe)] = variant
    for row in builds:
        if not isinstance(row, dict):
            continue
        digest = str(row.get("imageSha256") or "").lower()
        if digest in hashes and isinstance(row.get("id"), str):
            return row["id"]
    return ""


def self_check(install=None, workspace=None):
    supervisor = CaptureSupervisor(install, workspace)
    info = supervisor.status()
    config = supervisor.engine / "packet" / "config" / "client-build.json"
    captures = supervisor.captures / "logs_research" / "manual_captures"
    info["config"] = str(config)
    info["config_ok"] = config.is_file()
    info["captures_ok"] = captures.is_dir() or supervisor.captures.is_dir()
    info["build"] = matched_build(supervisor.engine)
    info["ready"] = bool(info["ready"] and info["config_ok"])
    info["python"] = sys.executable
    return info
