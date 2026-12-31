"""Install only the publisher's Packet runtime in a versioned user folder.

The public reader never starts a collector or installs a driver. A compatible
host can select the prepared folder on its next normal start. We never launch
the YYLOGS installer, import its updater or change the original installation.
"""
from __future__ import annotations

import base64
from contextlib import contextmanager
import ctypes
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tempfile
import time
from urllib import parse, request
import zipfile

from yylogs import yylogs_release as api
from yylogs.runtime_paths import default_workspace

ASSET_BASE = "https://github.com/liangzihan616/yylogs/releases/download/yylogs/"
MANIFEST = "YYLOGS_Packet_Update.json"
SCHEMA = "yylogs.packet-update/2"
# Fingerprint of the publisher's Windows release verification key. The public
# blob itself is read as data from the existing distribution, never imported.
KEY_ID = "3eaf0154754440273b6d86b981eb4b6cea68537f3d40f67029c4a611ca01ef1d"
UTILITY_URL = ("https://github.com/jrathlev/InnoUnpacker-Windows-GUI/"
               "releases/download/ui_2_2_14/innounp-2.zip")
ZIP_HASH = "078ddb005aa17e669f0b5545980bff92200f7401418174172dca0d75f9e5d8f0"
TOOL_HASH = "516be0ae6b7d7e402e31e6bc2c9f81f6f0b5552beb68e88676da7af4bd95b16d"
# 1.87 r1 also exists as customized installations. Compare a future release
# with the upstream payload, so an interface-only build cannot replace those.
REFERENCE_187 = "2ad18dc2f0ae8878e2df8ce859f148b14dc1c1ab0e1962cbe7a8e0c57cab735e"
RUNTIME = "runtime/packet/yylogs-runtime.json"
WORKERS = ("scripts/run_yylogs_packet_capture.py", "scripts/run_yylogs_packet_service.py")
IDENTITY_FILES = (*WORKERS, "yylogs/packet_recording.py", "yylogs/capture_backends.py",
                  "yylogs/packet_job.py")
REQUIRED = ("yylogs-install.json", RUNTIME, "runtime/python.exe", "yylogs/runtime_paths.py",
            "yylogs/update_public_key.py", "yylogs/__init__.py", *IDENTITY_FILES)
# Host-side imports of PacketRecordingController and the two published workers.
# Leave out the launcher, UI, advertising, updater and the source distribution.
MODULES = frozenset("""
__init__ actor_names battle_records capture_backends damage_candidates damage_effects
damage_kinds damage_summary damage_timing dungeon_identity encounter_timeline
final_count_ownership game_names healing_summary live_buff_monitor manual_recording
member_status npcap_dependency observation_preferences overlay_diagnostics
packet_action_archive packet_auto_save packet_battle_logs packet_entities packet_hit_results
packet_job packet_limits packet_observations packet_recording packet_records packet_round_choice
packet_round_saver packet_settlement_timeline player_actions rdps_estimate rdps_gaps
rdps_history rdps_model runtime_paths runtime_scope self_buff_timeline settlement_accounting
settlement_details settlement_summary skill_styles update_public_key
""".split())
MAX_SETUP = 768 * 1024 * 1024
MAX_MANIFEST = 16384
HEX = re.compile(r"[a-f0-9]{64}")


class UpdateError(Exception):
    """A short, local message suitable for display. No paths or HTTP headers."""


class Cancelled(UpdateError):
    pass


def require(condition, message="更新文件校验失败，已保留原采集组件。"):
    if not condition:
        raise UpdateError(message)


def _cancel(event):
    if event.is_set():
        raise Cancelled("已停止本次更新，原采集组件不变。")


def _safe_dir(path):
    return (path.is_absolute() and not str(path).startswith("\\\\")
            and path.resolve() == path and path.is_dir()
            and not path.is_symlink() and not path.is_junction())


def _regular(path):
    return path.is_file() and not path.is_symlink() and path.resolve() == path


def _hash(path):
    require(_regular(path))
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _small(path, limit):
    require(_regular(path) and path.stat().st_size <= limit)
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    require(len(data) <= limit)
    return data


def _runtime(folder):
    doc = json.loads(_small(folder / RUNTIME, 2 * 1024 * 1024).decode("utf-8-sig"))
    require(isinstance(doc, dict) and doc.get("schema") == "yylogs.packet-runtime/1"
            and api.version_key(str(doc.get("version", ""))) and isinstance(doc.get("files"), dict)
            and 0 < len(doc["files"]) <= 12000 and doc.get("driver_redistributed") is False,
            "采集包格式发生变化，未切换组件。")
    return doc


def _identity(folder, runtime):
    files = dict(runtime["files"])
    for item in IDENTITY_FILES:
        files["host:" + Path(item).name] = _hash(folder / item)
    return hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _key(folder):
    data = _small(folder / "yylogs/update_public_key.py", 8192)
    match = re.search(rb"""RSA_PUBLIC_BLOB\s*=\s*bytes\.fromhex\(['"]([A-Fa-f0-9]{822})['"]\)""", data)
    blob = bytes.fromhex(match[1].decode("ascii")) if match else b""
    require(hashlib.sha256(blob).hexdigest() == KEY_ID, "未能确认 YYLOGS 发布者，已暂停自动更新。")
    return blob


def _verify(key, data, signature):
    """Verify the published PKCS#1 SHA-256 signature with Windows CNG."""
    ptr, string, size = ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_ulong
    cng = ctypes.WinDLL("bcrypt.dll", winmode=0x800)
    params = {
        "BCryptOpenAlgorithmProvider": [ctypes.POINTER(ptr), string, string, size],
        "BCryptImportKeyPair": [ptr, ptr, string, ctypes.POINTER(ptr), ptr, size, size],
        "BCryptVerifySignature": [ptr, ptr, ptr, size, ptr, size, size],
        "BCryptDestroyKey": [ptr], "BCryptCloseAlgorithmProvider": [ptr, size],
    }
    for name, types in params.items():
        func = getattr(cng, name)
        func.argtypes, func.restype = types, ctypes.c_long
    provider, handle = ptr(), ptr()
    digest = hashlib.sha256(data).digest()
    # BCRYPT_PKCS1_PADDING_INFO has a single LPCWSTR member.
    algorithm = string("SHA256")
    try:
        require(cng.BCryptOpenAlgorithmProvider(ctypes.byref(provider), "RSA", None, 0) == 0)
        require(cng.BCryptImportKeyPair(provider, None, "RSAPUBLICBLOB", ctypes.byref(handle),
                                        key, len(key), 0) == 0)
        require(cng.BCryptVerifySignature(handle, ctypes.byref(algorithm), digest, len(digest),
                                          signature, len(signature), 2) == 0,
                "官方更新签名校验失败，已保留原采集组件。")
    finally:
        if handle.value:
            cng.BCryptDestroyKey(handle)
        if provider.value:
            cng.BCryptCloseAlgorithmProvider(provider, 0)


class _GitHubRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parts = parse.urlsplit(newurl)
        require(parts.scheme == "https" and parts.netloc in
                ("release-assets.githubusercontent.com", "objects.githubusercontent.com")
                and not parts.fragment, "更新下载地址异常，已停止。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _download(url, target, size, sha, event, progress):
    require(url == UTILITY_URL or (url.startswith(ASSET_BASE) and
            re.fullmatch(r"[A-Za-z0-9_.-]+", url[len(ASSET_BASE):])))
    _cancel(event)
    req = request.Request(url, headers={"User-Agent": "MeowAssistant-PacketUpdate",
                                        "Accept": "application/octet-stream", "Accept-Encoding": "identity"})
    digest = hashlib.sha256()
    count = 0
    deadline = time.monotonic() + 1200
    with request.build_opener(_GitHubRedirect).open(req, timeout=18) as response:
        require(response.status == 200 and int(response.headers.get("Content-Length", size)) == size)
        with target.open("xb") as stream:
            while True:
                _cancel(event)
                require(time.monotonic() <= deadline, "下载超时，请稍后重试。")
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                count += len(chunk)
                require(count <= size)
                stream.write(chunk)
                digest.update(chunk)
                if progress:
                    progress(count * 100 // size)
    require(count == size and digest.hexdigest() == sha, "下载不完整或校验值不符，未切换采集组件。")


def _asset(doc, name):
    matched = [a for a in doc.get("assets", ()) if isinstance(a, dict) and a.get("name") == name
               and a.get("state") == "uploaded" and a.get("browser_download_url") == ASSET_BASE + name]
    require(len(matched) == 1, "未找到可验证的 YYLOGS 正式包。")
    a = matched[0]
    require(type(a.get("size")) is int and 0 < a["size"] <= MAX_SETUP and
            re.fullmatch(r"sha256:[a-f0-9]{64}", str(a.get("digest", ""))))
    return a["size"], a["digest"][7:]


def _signed_manifest(doc, remote, folder, event):
    require(doc.get("tag_name") == "yylogs" and doc.get("draft") is False
            and doc.get("prerelease") is False, "仅支持 YYLOGS 正式更新通道。")
    size, sha = _asset(doc, MANIFEST)
    require(size <= MAX_MANIFEST)
    with tempfile.TemporaryDirectory(prefix="meow-release-") as tmp:
        dest = Path(tmp) / "manifest.json"
        _download(ASSET_BASE + MANIFEST, dest, size, sha, event, None)
        value = json.loads(_small(dest, MAX_MANIFEST).decode("utf-8-sig"))
    require(isinstance(value, dict))
    fields = ("schema", "edition", "version", "revision", "tag", "asset", "size", "sha256")
    require(all(isinstance(value.get(f), str) for f in fields if f not in ("revision", "size")))
    require(value["schema"] == SCHEMA and value["edition"] == "packet" and value["tag"] == "yylogs"
            and value["version"] == remote.version and type(value.get("revision")) is int
            and 1 <= value["revision"] < 100000 and type(value.get("size")) is int)
    name = value["asset"]
    require(re.fullmatch("YYLOGS_Packet_Setup_" + re.escape(remote.version) +
                         r"_[A-Za-z0-9._-]{1,100}\.exe", name) and
            api._setup(name) == (remote.version, remote.day) and
            _asset(doc, name) == (value["size"], value["sha256"]))
    signature = value.get("signature")
    require(isinstance(signature, str) and len(signature) == 512)
    message = "".join(str(value[f]) + "\n" for f in fields).encode("ascii")
    _verify(_key(folder), message, base64.b64decode(signature, validate=True))
    return value


def _storage(original):
    # Separate unrelated installations, even if their version numbers match.
    tag = hashlib.sha256(str(original).casefold().encode("utf8")).hexdigest()[:16]
    return default_workspace() / "components" / "YYLOGS-Packet" / tag


def _write_json(target, data):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf8", dir=target.parent,
                                     delete=False, prefix=".update-") as tmp:
        path = Path(tmp.name)
        json.dump(data, tmp, ensure_ascii=True, sort_keys=True)
    try:
        os.replace(path, target)
    finally:
        path.unlink(missing_ok=True)


def _build(version, revision):
    return (api.version_key(version), revision)


def _local_build(folder):
    meta = api._read_file(folder / "yylogs-install.json")
    number = str(meta.get("version", "")).lstrip("vV")
    require(meta.get("schema") == "yylogs.install/1" and meta.get("backend") == "packet"
            and api.version_key(number), "未识别已有的 YYLOGS 采集端。")
    revision = meta.get("update_revision") or meta.get("revision")
    if type(revision) is not int:
        source = folder / "yylogs/online_update.py"
        match = (re.search(rb"(?m)^BUILD_REVISION\s*=\s*(\d{1,5})\s*$", _small(source, 262144))
                 if _regular(source) else None)
        revision = int(match[1]) if match else 0
    require(0 <= revision < 100000)
    return _build(number, revision)


def _newer(m, folder):
    current = _local_build(folder)
    incoming = _build(m["version"], m["revision"])
    if current[0] == incoming[0] and not current[1]:
        return False
    if current != incoming:
        return incoming > current
    # Only a strictly later date covered by the publisher's signature can
    # advance a repack with unchanged version and revision.
    record = api._read_file(folder / ".meow-ready.json")
    date = record.get("day") or ("2026-12-15" if current == _build("1.87", 1) else "")
    return bool(date and api.build_day(m["asset"]) > date)


def selected_folder(original):
    """Only return an intact, previously committed slot, never a cached URL/path."""
    try:
        store = _storage(original)
        current = api._read_file(store / "current.json")
        name = current.get("slot")
        if not isinstance(name, str) or not HEX.fullmatch(name):
            return original
        target = store / name
        require(_safe_dir(store) and _safe_dir(target))
        record = api._read_file(target / ".meow-ready.json")
        require(record.get("slot") == name and record.get("files") == current.get("files"))
        for rel in REQUIRED:
            require(_hash(target / rel) == record["files"][rel])
        require(_local_build(target) >= _local_build(original))
        require(api.version_key(_runtime(target)["version"]) >= api.version_key(_runtime(original)["version"]))
        _key(target)
        return target
    except (KeyError, TypeError, ValueError, OSError, RuntimeError, UpdateError):
        return original


def restore(original):
    # Keep the prepared version on disk, only switch the selection.
    store = _storage(original)
    require(_safe_dir(store))
    _write_json(store / "current.json", {})


@dataclass(frozen=True)
class Plan:
    base: Path
    previous: Path
    manifest: dict
    engine: str
    reference: str


@dataclass(frozen=True)
class Status:
    engine: str = ""
    selected: bool = False
    note: str = ""
    plan: Plan | None = None
    failure: bool = False


def inspect_release(result, event):
    """An app release is only a candidate. Compare actual capture payloads before switching."""
    base = result.local.folder
    if not base or os.name != "nt":
        return Status(note="未检测到现有 Packet 采集端，不会自动安装。")
    engine, selected = "", False
    try:
        require(_safe_dir(base) and all(_regular(base / item) for item in REQUIRED),
                "现有采集端目录不完整，已保留原文件。")
        folder = selected_folder(base)
        selected = folder != base
        runtime = _runtime(folder)
        engine = runtime["version"]
        local = _local_build(folder)
        if not result.github or not result.release or result.error:
            return Status(engine, selected, "未取得可验证的正式包，暂不更新。")
        if api.version_key(result.release.version) < local[0]:
            return Status(engine, selected, "本机版本较新，保留当前采集组件。")
        m = _signed_manifest(result.github, result.release, base, event)
        new = _build(m["version"], m["revision"])
        if new < local or (new[0] == local[0] and not local[1]):
            return Status(engine, selected, "不能确认是更高修订版，原采集组件不变。")
        if not _newer(m, folder):
            note = ("同一修订号的发布记录有变动，未自动覆盖。" if result.changed
                    else "没有更新的签名采集发布。")
            return Status(engine, selected, note)
        if result.local.other and api.version_key(result.local.other) >= new[0]:
            return Status(engine, selected, "已有另一份新版 YYLOGS，未改动现有安装。")
        reference = (REFERENCE_187 if not selected and local == _build("1.87", 1)
                     else _identity(folder, runtime))
        seen = api._read_file(_storage(base) / "checked.json")
        if seen.get("sha256") == m["sha256"] and seen.get("reference") == reference:
            return Status(engine, selected, "已核对官方包，采集内容没有更新。")
        return Status(engine, selected, "有新版发布，将单独核对采集组件。",
                      Plan(base, folder, m, engine, reference))
    except Cancelled:
        raise
    except UpdateError as exc:
        return Status(engine, selected, str(exc), failure=True)
    except Exception:
        return Status(engine, selected, "暂时无法核实采集更新，稍后可重试。", failure=True)


def _utility(work, event):
    # The standalone archive reader is a separate pinned dependency; never
    # fetch a moving latest version or take an executable path from a manifest.
    archive = work / "reader.zip"
    tool = work / "innounp.exe"
    _download(UTILITY_URL, archive, 621366, ZIP_HASH, event, None)
    with zipfile.ZipFile(archive) as bundle:
        entry = bundle.getinfo("innounp.exe")
        require(entry.file_size == 1801216)
        with bundle.open(entry) as src, tool.open("xb") as dst:
            shutil.copyfileobj(src, dst)
    require(_hash(tool) == TOOL_HASH)
    return tool


@contextmanager
def _locked(path, expected):
    """Deny writes/deletion during verification and extraction on Windows."""
    import msvcrt
    dll = ctypes.WinDLL("kernel32.dll", use_last_error=True, winmode=0x800)
    open_file = dll.CreateFileW
    open_file.argtypes = (ctypes.c_wchar_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p,
                          ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p)
    open_file.restype = ctypes.c_void_p
    require(_regular(path))
    handle = open_file(str(path), 0x80000000, 1, None, 3, 0x80, None)
    require(handle is not None and handle != ctypes.c_void_p(-1).value)
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except Exception:
        dll.CloseHandle(ctypes.c_void_p(handle))
        raise
    with os.fdopen(fd, "rb") as stream:
        require(hashlib.file_digest(stream, "sha256").hexdigest() == expected)
        yield


def _run(tool, package, event, masks=()):
    args = [str(tool), "-x" if masks else "-s", "-b", "-u", "-n", "-o",
            *(["-q"] if masks else []), str(package), *masks]
    _cancel(event)
    with tempfile.TemporaryFile() as output:
        with subprocess.Popen(args, cwd=tool.parent, stdin=subprocess.DEVNULL, stdout=output,
                              stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW) as proc:
            deadline = time.monotonic() + 300
            while proc.poll() is None:
                if event.wait(0.18) or time.monotonic() > deadline:
                    proc.terminate()
                    proc.wait()
                    _cancel(event)
                    raise UpdateError("读取发布包超时，未切换采集组件。")
            require(proc.returncode == 0, "当前发布格式暂不支持单独提取采集组件。")
        output.seek(0)
        raw = output.read(4 * 1024 * 1024 + 1)
        require(len(raw) <= 4 * 1024 * 1024)
        return raw.decode("utf-8-sig").splitlines()


def _safe_name(name):
    p = PurePosixPath(name)
    return (0 < len(name) <= 240 and re.fullmatch(r"[a-zA-Z0-9_ .@/+-]+", name)
            and not p.is_absolute() and p.as_posix() == name and
            all(s not in (".", "..") and not s.endswith((" ", ".")) and
                not Path(s).is_reserved() for s in p.parts))


def _include(name):
    p = PurePosixPath(name)
    if name == "yylogs-install.json" or name in WORKERS:
        return True
    if name.startswith(("runtime/", "licenses/")):
        return not name.lower().endswith((".sys", ".lnk"))
    if p.parent.as_posix() == "yylogs/resources":
        return p.suffix == ".json"
    return p.parent.as_posix() == "yylogs" and p.suffix == ".py" and p.stem in MODULES


def _extract(tool, package, event):
    entries, wanted = set(), set()
    for line in _run(tool, package, event):
        line = line.strip()
        if not line.startswith("{app}\\"):
            continue
        name = line[6:].replace("\\", "/")
        require(_safe_name(name) and name.casefold() not in entries, "官方包目录结构异常。")
        entries.add(name.casefold())
        if _include(name):
            wanted.add(name)
    require(set(REQUIRED) <= wanted and len(entries) < 15000,
            "发布包缺少独立采集文件，已保留原版。")
    # Use a closed set of masks, never pass untrusted names as command options.
    roots = ["runtime\\*", "licenses\\*", "yylogs-install.json", "yylogs\\resources\\*.json"]
    roots.extend(item.replace("/", "\\") for item in WORKERS)
    roots.extend("yylogs\\" + name + ".py" for name in sorted(MODULES)
                 if "yylogs/" + name + ".py" in wanted)
    _run(tool, package, event, ["{app}\\" + item for item in roots])
    target = tool.parent / "{app}"
    require(_safe_dir(target))
    found = set()
    for item in target.rglob("*"):
        _cancel(event)
        if item.is_dir():
            require(_safe_dir(item))
        else:
            require(_regular(item))
            found.add(item.relative_to(target).as_posix())
    require(wanted == found, "目录与发布清单不一致，没有切换采集组件。")
    return target


def _verify_payload(root, plan, event):
    m = plan.manifest
    require(_local_build(root) == _build(m["version"], m["revision"]))
    require(api._read_file(root / "yylogs-install.json").get("data_directory") == "YYLOGS-Packet")
    _key(root)
    runtime = _runtime(root)
    require(api.version_key(runtime["version"]) >= api.version_key(plan.engine),
            "官方包内的采集版本较旧，未切换。")
    require(runtime.get("automatic_capture") is not True)
    folder = root / "runtime/packet"
    listed = runtime["files"]
    present = {item.relative_to(folder).as_posix() for item in folder.rglob("*") if item.is_file()}
    require(present == set(listed) | {"yylogs-runtime.json"})
    for name, expected in listed.items():
        _cancel(event)
        require(_safe_name(name) and HEX.fullmatch(str(expected)) and _hash(folder / name) == expected,
                "采集文件与运行清单不符，未切换。")
    return runtime


def install(plan, event, report):
    """Prepare an immutable slot. Cancellation before commit never changes the selection."""
    manifest = plan.manifest
    slot = manifest["sha256"]
    require(HEX.fullmatch(slot))
    store = _storage(plan.base)
    store.mkdir(exist_ok=True, parents=True)
    require(_safe_dir(store) and selected_folder(plan.base) == plan.previous)
    require(shutil.disk_usage(store).free > manifest["size"] * 4 + 150 * 1024 * 1024,
            "磁盘空间不足，未下载更新。")
    with tempfile.TemporaryDirectory(prefix=".staging-", dir=store, ignore_cleanup_errors=True) as tmp:
        work = Path(tmp)
        require(_safe_dir(work))
        target = work / "YYLOGS.archive"
        report("正在下载官方包", 0)
        _download(ASSET_BASE + manifest["asset"], target, manifest["size"], slot, event,
                  lambda n: report("正在下载官方包", n))
        report("正在准备归档工具", None)
        tool = _utility(work, event)
        report("只提取采集组件", None)
        with _locked(tool, TOOL_HASH), _locked(target, slot):
            extracted = _extract(tool, target, event)
        report("正在核对采集文件", None)
        runtime = _verify_payload(extracted, plan, event)
        fingerprint = _identity(extracted, runtime)
        _cancel(event)
        if fingerprint == plan.reference and runtime["version"] == plan.engine:
            _write_json(store / "checked.json", {"sha256": slot, "reference": plan.reference})
            return Status(plan.engine, plan.previous != plan.base, "发布包的采集内容未变，保留原组件。")
        ready = {"slot": slot, "day": api.build_day(manifest["asset"]),
                 "files": {rel: _hash(extracted / rel) for rel in REQUIRED}}
        _write_json(extracted / ".meow-ready.json", ready)
        dest = store / slot
        require(selected_folder(plan.base) == plan.previous and
                _newer(manifest, plan.previous), "本机版本已变化，请重新检查。")
        _cancel(event)
        if dest.exists():
            # Re-selecting an old slot after rollback is allowed only if it matches
            # an independently verified extraction, including the host files.
            require(_safe_dir(dest))
            def inventory(parent):
                return {p.relative_to(parent).as_posix(): _hash(p)
                        for p in parent.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
            require(inventory(dest) == inventory(extracted), "已保存的组件内容发生变化，未切换。")
        else:
            extracted.rename(dest)
        _cancel(event)
        _write_json(store / "current.json", ready)
        if selected_folder(plan.base) != dest:
            _write_json(store / "current.json",
                        api._read_file(plan.previous / ".meow-ready.json") if plan.previous != plan.base else {})
            raise UpdateError("新组件未通过目录核验，已保留原版本。")
    return Status(runtime["version"], True, "采集组件准备完成。")
