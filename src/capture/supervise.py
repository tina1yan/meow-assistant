"""Launch and watch the bundled packet engine. Does not decrypt traffic."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from capture.paths import capture_root, engine_root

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
        return info

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None


def self_check(install=None, workspace=None):
    supervisor = CaptureSupervisor(install, workspace)
    info = supervisor.status()
    info["python"] = sys.executable
    return info
