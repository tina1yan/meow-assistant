"""Discover a YYLOGS installation and query release metadata without running it."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
import json
import os
from pathlib import Path
import re
import tempfile
import time

from yylogs.runtime_paths import default_workspace, install_root

RELEASES = "https://github.com/liangzihan616/yylogs/releases/latest"
API = "https://api.github.com/repos/liangzihan616/yylogs/releases/latest"
SITE = "https://raw.githubusercontent.com/liangzihan616/yylogs-site/main/downloads.json"
CHECK_INTERVAL = 4 * 3600
CACHE_NAME = "yylogs-release-v1.json"
VERSION = r"\d{1,4}(?:\.\d{1,4}){1,3}(?:[ _-]?r\d{1,6})?"
FULL = re.compile(r"^YYLOGS_(?:Packet_)?(?:Setup_)?(" + VERSION + r")(?=[_-]|\.exe)", re.I)
DATE = re.compile(r"(?:^|[_-])(20\d{6})(?=[_.-])")
LIMIT = 1024 * 1024


def version_key(value: str):
    match = re.fullmatch(r"(\d{1,4}(?:\.\d{1,4}){1,3})(?:[ _-]?r(\d{1,6}))?", value, re.I)
    if not match:
        return ()
    parts = [int(n) for n in match[1].split(".")]
    return (*parts, *([0] * (4 - len(parts))), int(match[2] or 0))


def build_day(name):
    stamp = DATE.search(name)
    if stamp:
        try:
            return datetime.strptime(stamp[1], "%Y%m%d").date().isoformat()
        except ValueError:
            pass
    return ""


@dataclass(frozen=True)
class Installed:
    version: str = ""
    day: str = ""
    origin: str = ""
    other: str = ""
    folder: Path | None = None


@dataclass(frozen=True)
class Release:
    version: str
    day: str
    identity: str
    source: str
    etag: str = ""
    checked: int = 0


@dataclass(frozen=True)
class Result:
    local: Installed
    release: Release | None
    changed: bool = False
    error: str = ""
    # Only live API responses may supply assets. Never trust the disk cache for installs.
    github: dict | None = None


def _directories():
    # Only read the publisher's version marker. Never execute a discovered file.
    configured = os.environ.get("MEOW_PACKET_BASE") or os.environ.get("MEOW_ZHANJIAN_INSTALL")
    if configured:
        yield Path(configured), "喵喵当前配置"
    yield install_root() / "components" / "燕云竞速工具", "喵喵本机组件"
    for key in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"):
        if not os.environ.get(key):
            continue
        place = Path(os.environ[key])
        if key == "LOCALAPPDATA":
            place /= "Programs"
        for name in ("YYLOGS-Packet", "YYLOGS", "燕云竞速工具"):
            yield place / name, "本机安装"
    if os.name != "nt":
        return
    import winreg
    key = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive, view in ((winreg.HKEY_CURRENT_USER, 0),
                       (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY),
                       (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY)):
        try:
            with winreg.OpenKey(hive, key, 0, winreg.KEY_READ | view) as root:
                for index in range(winreg.QueryInfoKey(root)[0]):
                    try:
                        with winreg.OpenKey(root, winreg.EnumKey(root, index)) as item:
                            label = str(winreg.QueryValueEx(item, "DisplayName")[0])
                            if not re.match(r"^(?:YYLOGS\b|燕云竞速工具)", label, re.I):
                                continue
                            folder = winreg.QueryValueEx(item, "InstallLocation")[0]
                            if isinstance(folder, str):
                                yield Path(folder), "本机安装"
                    except OSError:
                        continue
        except OSError:
            continue


def _read_file(file):
    try:
        if not file.is_file() or file.is_symlink() or file.stat().st_size > 16384:
            return {}
        with file.open("rb") as stream:
            data = json.loads(stream.read(16385).decode("utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (ValueError, OSError, RecursionError):
        return {}


def installed():
    found, seen = [], set()
    for folder, origin in _directories():
        if not folder.is_absolute() or folder in seen or str(folder).startswith("\\\\"):
            continue
        seen.add(folder)
        data = _read_file(folder / "yylogs-install.json")
        if data.get("schema") != "yylogs.install/1" or data.get("backend") != "packet":
            continue
        number = str(data.get("version", "")).strip().lstrip("vV")
        if not version_key(number):
            continue
        raw = str(data.get("build_date") or data.get("release_date") or "")
        day = build_day("_" + raw[:10].replace("-", "") + "_")
        found.append(Installed(number, day, origin, folder=folder))
    if not found:
        return Installed()
    first = found[0]
    newer = max(found, key=lambda x: version_key(x.version))
    if version_key(newer.version) > version_key(first.version):
        return Installed(first.version, first.day, first.origin, newer.version, first.folder)
    return first


def _public_json(url, etag=""):
    # Fixed, anonymous HTTPS endpoints. Do not send the local version or any logs.
    from urllib import request, error

    class NoRedirect(request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    headers = {"User-Agent": "MeowAssistant-UpdateCheck", "Accept": "application/json"}
    if etag and len(etag) <= 128 and re.fullmatch(r'(?:W/)?"[A-Za-z0-9_.:-]+"', etag):
        headers["If-None-Match"] = etag
    req = request.Request(url, headers=headers)
    try:
        with request.build_opener(NoRedirect).open(req, timeout=7) as response:
            raw = response.read(LIMIT + 1)
            if len(raw) > LIMIT or response.geturl() != url:
                raise ValueError("unexpected response")
            doc = json.loads(raw.decode("utf-8-sig"))
            if not isinstance(doc, dict):
                raise ValueError("unexpected metadata")
            return doc, response.headers.get("ETag", "")[:128]
    except error.HTTPError as exc:
        exc.close()
        if exc.code == 304 and "If-None-Match" in headers:
            return None, etag
        raise


def _setup(name):
    if not isinstance(name, str) or len(name) > 180 or not name.lower().endswith(".exe"):
        return None
    if re.search(r"(delta|test|beta|preview|alpha|debug|archive|arm64|测试|历史)", name, re.I):
        return None
    parsed = FULL.match(name)
    if not parsed:
        return None
    return parsed[1], build_day(name)


def _github(doc, etag):
    if doc.get("draft") is not False or doc.get("prerelease") is not False:
        raise ValueError("not a stable release")
    title = str(doc.get("name", ""))
    if re.search(r"测试|历史|beta|archive|preview", title, re.I):
        raise ValueError("non-current channel")
    release = re.search(r"\bYYLOGS\s*v?(" + VERSION + r")", title, re.I)
    choices = []
    for asset in doc.get("assets") or []:
        if not isinstance(asset, dict) or asset.get("state") != "uploaded":
            continue
        pair = _setup(asset.get("name"))
        if not pair or not isinstance(asset.get("id"), int):
            continue
        version, day = pair
        if release and version_key(release[1])[:4] != version_key(version)[:4]:
            continue
        ident = str(asset["id"]) + ":" + str(asset.get("updated_at") or "")[:30]
        choices.append((version_key(version), day, str(asset.get("updated_at")), version, ident))
    if not choices:
        raise ValueError("missing stable Windows setup")
    _, day, _, version, identity = max(choices)
    return Release(version, day, identity, "GitHub", etag, int(time.time()))


def _site():
    # The site can advertise a newer build on the same release tag. Use the
    # filename for comparison only. Never follow a mirror or a cached URL.
    data, _ = _public_json(SITE)
    url = str(data.get("download_page", ""))
    if not url.startswith("https://") or "github.com/liangzihan616/yylogs/releases/download/" not in url:
        raise ValueError("unrecognised announcement")
    pair = _setup(url.partition("?")[0].rsplit("/", 1)[-1])
    if not pair:
        raise ValueError("missing announcement")
    return Release(*pair, "", "官网公告", "", int(time.time()))


def _restore(doc):
    try:
        item = Release(**doc["release"])
        if (not all(isinstance(v, str) and len(v) <= 160 for v in
                    (item.version, item.day, item.identity, item.source, item.etag))
                or not version_key(item.version) or item.source not in ("GitHub", "官网公告")
                or (item.day and not re.fullmatch(r"20\d\d-\d\d-\d\d", item.day))
                or type(item.checked) is not int or not 0 < item.checked <= time.time() + 60):
            return None
        return item
    except (TypeError, ValueError, KeyError):
        return None


def cached_result():
    doc = _read_file(default_workspace() / CACHE_NAME)
    remote = _restore(doc)
    if not remote:
        return None
    # The summary is only used while a new check is not due. Manual checks
    # always discover the current installation again, even with an HTTP 304.
    raw = doc.get("local_version")
    number = raw if isinstance(raw, str) and version_key(raw) else ""
    return Result(Installed(number), remote, doc.get("changed") is True)


def _save(data):
    base = default_workspace()
    temp = None
    try:
        base.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf8", dir=base, prefix=".release-", delete=False) as f:
            temp = Path(f.name)
            json.dump(data, f, ensure_ascii=False)
        os.replace(temp, base / CACHE_NAME)
    except OSError:
        if temp:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass


def check():
    from http.client import HTTPException

    local = installed()
    doc = _read_file(default_workspace() / CACHE_NAME)
    old = _restore(doc)
    changed = bool(old and doc.get("changed") is True)
    last_id = doc.get("github_id") if isinstance(doc.get("github_id"), str) else ""
    try:
        token = old.etag if old and old.source == "GitHub" and not local.version else ""
        response, etag = _public_json(API, token)
        if response is None and old:
            latest = Release(**{**asdict(old), "checked": int(time.time())})
        else:
            latest = _github(response, etag)
    except (OSError, ValueError, TypeError, RecursionError, HTTPException):
        try:
            response = None
            latest = _site()
        except (OSError, ValueError, TypeError, RecursionError, HTTPException):
            return Result(local, old, changed, "未能连接更新源，请稍后重试。")
    if old and version_key(latest.version) == version_key(old.version):
        newer_day = bool(latest.day and old.day and latest.day > old.day)
        replaced = bool(last_id and latest.identity and last_id != latest.identity)
        changed = changed or newer_day or replaced
    else:
        changed = False
        last_id = ""
    if old and (version_key(latest.version), latest.day) < (version_key(old.version), old.day):
        return Result(local, old, bool(doc.get("changed")), "更新源的版本比上次旧，已保留上次结果。")
    if local.version and version_key(local.version) >= version_key(latest.version) and (
            version_key(local.version) > version_key(latest.version) or
            (local.day and latest.day and local.day >= latest.day)):
        changed = False
    _save({"release": asdict(latest), "changed": changed, "github_id": latest.identity or last_id,
           "local_version": local.version})
    return Result(local, latest, changed, github=response)
