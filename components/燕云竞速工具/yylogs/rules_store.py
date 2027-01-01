"""解析规则热更新：拉取服务端规则包，按内容寻址缓存到用户目录，供各加载器覆盖内置 JSON。

服务端文件布局：
    /files/rules/latest.json                      清单（schema/version/files）
    /files/rules/<version>/<owner>/<file>.json    版本化规则文件

本地布局（用户数据目录/rules）：
    state.json                                    当前生效版本与每个文件的 sha256 / 路径
    store/<sha前24位>/<owner>/<file>.json         内容寻址文件
"""
from __future__ import annotations

import gzip
import hashlib
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.request
from functools import lru_cache
from pathlib import Path

LOG = logging.getLogger("yanyun.rules")
MANIFEST_SCHEMA = "yyls.rules-manifest/1"
STATE_SCHEMA = "yyls.rules-state/1"
LOCAL_STATE_SCHEMA = "yyls.rules-local/1"
DEFAULT_BASES = ("https://yyjsgj.cn/files", "http://43.161.202.234/files")
USER_AGENT = "YanyunRankBoard/2 rules"
MAX_FILE_BYTES = 64 * 1024 * 1024

# 允许热更新的规则文件（owner/文件名）。同一文件名在 yylogs 与 vendor 里含义可能不同
# （例如 martial_styles.json 两边 schema 不同），所以按 owner 分目录隔离。
RULE_FILES = {
    "yylogs": (
        "game_names.json",
        "skill_display_names.json",
        "entity_names.json",
        "member_buff_catalog.json",
        "pve_dungeons.json",
        "boss_observation_templates.json",
        "calcpoint_kinds.json",
        "final_count_ownership.json",
        "martial_styles.json",
        "rd_policy.json",
        "rd_user_policy.json",
    ),
    "vendor": (
        "buff_effects.json",
        "member_buff_catalog.json",
        "pve_dungeons.json",
        "martial_styles.json",
        "skill_names.json",
    ),
    "runtime": (
        "boss-entities.json",
    ),
}
OWNERS = ("yylogs", "vendor", "runtime")
ALLOWED_KEYS = frozenset(
    f"{owner}/{name}" for owner, names in RULE_FILES.items() for name in names
)


def _is_allowed_key(file_key) -> bool:
    """允许三个规则目录下的任意一级 .json 文件，便于以后加新规则表而不必升级客户端白名单。"""
    if not isinstance(file_key, str):
        return False
    parts = file_key.split("/")
    if len(parts) != 2:
        return False
    owner, name = parts
    return (owner in OWNERS and bool(name) and not name.startswith(".")
            and "/" not in name and "\\" not in name
            and name.endswith(".json") and len(name) <= 128)

_SCHEMAS = {
    "yylogs/game_names.json": "yylogs.game-names/1",
    "yylogs/skill_display_names.json": "yylogs.game-names/1",
    "yylogs/entity_names.json": (
        "yylogs.entity-name-catalog/2", "yylogs.entity-name-catalog/1"),
    "yylogs/member_buff_catalog.json": "yylogs.member-buff-catalog/1",
    "yylogs/pve_dungeons.json": "yylogs.pve-dungeon-catalog/1",
    "yylogs/boss_observation_templates.json": "yylogs.boss-observation-templates/1",
    "yylogs/calcpoint_kinds.json": "yylogs.calcpoint-kinds/1",
    "yylogs/final_count_ownership.json": "yylogs.final-count-ownership/1",
    "yylogs/martial_styles.json": "yylogs.martial-styles/1",
    "yylogs/rd_policy.json": "yylogs.rd-classifiers/1",
    "yylogs/rd_user_policy.json": "yylogs.user-rd-policy/1",
    "vendor/buff_effects.json": "zhanjian.buff-effects/1",
    "vendor/member_buff_catalog.json": "yylogs.member-buff-catalog/1",
    "vendor/pve_dungeons.json": "yylogs.pve-dungeon-catalog/1",
    "vendor/martial_styles.json": "zhanjian.martial-styles/1",
    "vendor/skill_names.json": "zhanjian.skill-names/1",
    "runtime/boss-entities.json": None,
}

_STATE_LOCK = threading.RLock()
_STATE_CACHE = {"key": None, "value": {}}
_CLEARERS = []


def _version_tuple(value) -> tuple[int, ...]:
    parts = re.findall(r"\d+", str(value or ""))
    return tuple(int(part) for part in parts[:4]) or (0,)


def _version_ok(app_version, min_version) -> bool:
    """客户端版本 >= 规则要求的最低版本；没提供版本号时不做限制。"""
    if not min_version or not app_version:
        return True
    return _version_tuple(app_version) >= _version_tuple(min_version)


def _schema_supported(file_key: str, schema) -> bool:
    """清单里声明了 schema 且本客户端不认识时，跳过该文件、回退内置规则。"""
    schema = str(schema or "").strip()
    if not schema:
        return True
    expected = _SCHEMAS.get(file_key, "_generic")
    if expected == "_generic" or expected is None:
        return True
    allowed = (expected,) if isinstance(expected, str) else expected
    return schema in allowed


def register_cache_clearer(clearer) -> None:
    """注册规则加载缓存的清理函数；规则切换后在主线程调用 clear_rule_caches()。"""
    if callable(clearer) and clearer not in _CLEARERS:
        _CLEARERS.append(clearer)


def clear_rule_caches() -> None:
    for clearer in list(_CLEARERS):
        try:
            clearer()
        except Exception:
            pass


def rules_root() -> Path:
    override = str(os.environ.get("YYLOGS_RULES_DIR") or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return _default_rules_root()


@lru_cache(maxsize=1)
def _default_rules_root() -> Path:
    try:
        from yylogs.runtime_paths import configured_workspace, default_workspace
        base = configured_workspace("packet") or default_workspace("packet")
    except Exception:
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "战鉴"
    return (Path(base) / "rules").resolve()


def state_path() -> Path:
    return rules_root() / "state.json"


def _safe_rel(value) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.replace("\\", "/")
    path = Path(text)
    if path.is_absolute() or ".." in path.parts:
        return None
    parts = [part for part in path.parts if part not in ("", ".")]
    if not parts:
        return None
    return "/".join(parts)


def _clean_entry(entry):
    if not isinstance(entry, dict):
        return None
    sha = str(entry.get("sha256") or "").lower()
    size = entry.get("size")
    if not re.fullmatch(r"[0-9a-f]{64}", sha):
        return None
    if type(size) is not int or size < 0 or size > MAX_FILE_BYTES:
        return None
    if entry.get("bundled") is True:
        return {"sha256": sha, "size": size, "bundled": True}
    rel = _safe_rel(entry.get("path"))
    if rel is None:
        return None
    return {"sha256": sha, "size": size, "path": rel}


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _bundled_file(file_key: str) -> Path | None:
    """定位随程序内置的规则文件，内容与清单一致时可免下载。"""
    owner, name = file_key.split("/", 1)
    candidates = []
    if owner == "yylogs":
        candidates.append(Path(__file__).resolve().parent / "resources" / name)
    elif owner == "runtime":
        candidates.append(Path(__file__).resolve().parents[1] / "runtime" / "packet" / "config" / name)
    elif owner == "vendor":
        candidates.append(Path(__file__).resolve().parents[1] / "vendor" / "zhanjian" / "resources" / name)
        try:
            import pack_loader
            root = Path(pack_loader._asset_root())
            candidates.insert(0, root / "vendor" / "zhanjian" / "resources" / name)
        except Exception:
            pass
    for path in candidates:
        try:
            if path.is_file():
                return path
        except OSError:
            pass
    return None


def _load_state() -> dict:
    path = state_path()
    try:
        st = path.stat()
        key = (str(path), st.st_mtime_ns, st.st_size)
    except OSError:
        return {}
    with _STATE_LOCK:
        if _STATE_CACHE.get("key") == key and isinstance(_STATE_CACHE.get("value"), dict):
            return _STATE_CACHE["value"]
        try:
            doc = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return {}
        if not isinstance(doc, dict) or doc.get("schema") != STATE_SCHEMA:
            return {}
        raw_files = doc.get("files")
        files = {}
        if isinstance(raw_files, dict):
            for file_key, entry in raw_files.items():
                if not _is_allowed_key(file_key):
                    continue
                clean = _clean_entry(entry)
                if clean is not None:
                    files[file_key] = clean
        value = {
            "schema": STATE_SCHEMA,
            "version": str(doc.get("version") or ""),
            "notes": str(doc.get("notes") or ""),
            "applied_at": int(doc.get("applied_at") or 0),
            "files": files,
        }
        _STATE_CACHE["key"] = key
        _STATE_CACHE["value"] = value
        return value


def local_version() -> str:
    return str(_load_state().get("version") or "")


def rule_status() -> dict:
    doc = _load_state()
    return {
        "version": doc.get("version") or "",
        "notes": doc.get("notes") or "",
        "applied_at": doc.get("applied_at") or 0,
        "files": len(doc.get("files") or {}),
    }


def _override_file(file_key: str) -> Path | None:
    if not _is_allowed_key(file_key):
        return None
    entry = (_load_state().get("files") or {}).get(file_key)
    if isinstance(entry, dict):
        rel = _safe_rel(entry.get("path"))
        if rel:
            candidate = rules_root() / rel
            try:
                if candidate.is_file():
                    return candidate
            except OSError:
                pass
    return None


def resource_path(owner: str, filename: str, bundled) -> Path:
    """优先返回热更新规则文件；没有可用覆盖时返回内置文件路径。"""
    override = _override_file(f"{owner}/{filename}")
    return override if override is not None else Path(bundled)


def read_rule_bytes(owner: str, filename: str, bundled, *, validate: bool = True) -> bytes:
    """读规则文件字节；热更新文件损坏/不兼容时自动回退内置文件，不影响客户端启动。"""
    file_key = f"{owner}/{filename}"
    override = _override_file(file_key)
    if override is not None:
        try:
            raw = override.read_bytes()
            if validate:
                _validate_rule_file(file_key, raw)
            return raw
        except Exception as exc:  # noqa: BLE001
            LOG.warning("热更新规则 %s 不可用，已回退内置：%s", file_key, exc)
    return Path(bundled).read_bytes()


def read_rule_json(owner: str, filename: str, bundled, *, validate: bool = True,
                   validator=None):
    """读规则 JSON；单个热更新文件异常只回退该文件的内置版本，其它规则照常生效。

    validator 用于做业务层校验/转换：热更新文件没通过时自动改用内置文件。
    """
    file_key = f"{owner}/{filename}"

    def parse(raw: bytes):
        if validate:
            _validate_rule_file(file_key, raw)
        doc = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(doc, dict):
            raise ValueError("顶层不是对象")
        return validator(doc) if validator is not None else doc

    bundled_path = Path(bundled)
    override = _override_file(file_key)
    if override is not None:
        try:
            return parse(override.read_bytes())
        except Exception as exc:  # noqa: BLE001
            LOG.warning("热更新规则 %s 不可用，已回退内置：%s", file_key, exc)
    return parse(bundled_path.read_bytes())


def _validate_rule_file(file_key: str, raw: bytes) -> None:
    try:
        doc = json.loads(raw.decode("utf-8-sig"))
    except Exception as exc:
        raise ValueError(f"{file_key} 不是合法 JSON") from exc
    if not isinstance(doc, dict):
        raise ValueError(f"{file_key} 顶层不是对象")
    if file_key == "runtime/boss-entities.json":
        if not isinstance(doc.get("entities"), dict) or not isinstance(doc.get("groups"), dict):
            raise ValueError(f"{file_key} 缺少 entities/groups")
        return
    expected = _SCHEMAS.get(file_key)
    if expected:
        allowed = (expected,) if isinstance(expected, str) else expected
        if doc.get("schema") not in allowed:
            raise ValueError(f"{file_key} schema 不匹配")


def _clean_bases(bases) -> list[str]:
    out: list[str] = []
    for base in list(bases or []) + list(DEFAULT_BASES):
        text = str(base or "").strip().rstrip("/")
        if text and text not in out:
            out.append(text)
    return out


def _fetch_manifest(bases: list[str], timeout: float):
    last_error = ""
    for base in bases:
        url = f"{base}/rules/latest.json?t={time.time_ns()}"
        req = urllib.request.Request(url, headers={
            "User-Agent": USER_AGENT, "Accept": "application/json", "Cache-Control": "no-cache"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read(2_000_000)
            doc = json.loads(body.decode("utf-8-sig"))
            manifest = _validate_manifest(doc)
            return base, manifest, ""
        except Exception as exc:
            last_error = f"{base}: {exc}"
    return "", None, last_error or "没有可用的规则服务地址"


def _validate_manifest(doc) -> dict:
    if not isinstance(doc, dict) or doc.get("schema") != MANIFEST_SCHEMA:
        raise ValueError("规则清单 schema 不匹配")
    version = str(doc.get("version") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", version):
        raise ValueError("规则清单版本号不合法")
    raw_files = doc.get("files")
    if not isinstance(raw_files, dict):
        raise ValueError("规则清单缺少 files")
    files = {}
    for file_key, meta in raw_files.items():
        if not _is_allowed_key(file_key) or not isinstance(meta, dict):
            continue
        sha = str(meta.get("sha256") or "").lower()
        size = meta.get("size")
        if (not re.fullmatch(r"[0-9a-f]{64}", sha) or type(size) is not int
                or size < 0 or size > MAX_FILE_BYTES):
            raise ValueError(f"规则清单条目无效：{file_key}")
        entry = {"sha256": sha, "size": size}
        schema = str(meta.get("schema") or "").strip()
        if schema:
            entry["schema"] = schema
        min_app = str(meta.get("min_app") or "").strip()
        if min_app:
            entry["min_app"] = min_app
        files[file_key] = entry
    if not files:
        raise ValueError("规则清单没有可识别的规则文件")
    return {
        "version": version,
        "published_at": int(doc.get("published_at") or 0),
        "notes": str(doc.get("notes") or ""),
        "min_app": str(doc.get("min_app") or "").strip(),
        "files": files,
    }


def _download_file(base: str, version: str, file_key: str, sha: str, size: int,
                   timeout: float) -> bytes:
    url = f"{base}/rules/{version}/{file_key}"
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT, "Accept-Encoding": "gzip", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read(MAX_FILE_BYTES + 1)
        encoding = (resp.headers.get("Content-Encoding") or "").lower()
    if len(body) > MAX_FILE_BYTES:
        raise ValueError("响应过大")
    if encoding == "gzip" or body[:2] == b"\x1f\x8b":
        body = gzip.decompress(body)
    if len(body) > MAX_FILE_BYTES or len(body) != size:
        raise ValueError(f"大小不符（{len(body)} != {size}）")
    actual = hashlib.sha256(body).hexdigest()
    if actual != sha:
        raise ValueError("sha256 不符")
    _validate_rule_file(file_key, body)
    return body


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def _save_state(doc: dict) -> None:
    path = state_path()
    _write_atomic(path, json.dumps(doc, ensure_ascii=False, indent=1).encode("utf-8"))
    try:
        st = path.stat()
        key = (str(path), st.st_mtime_ns, st.st_size)
    except OSError:
        key = None
    with _STATE_LOCK:
        _STATE_CACHE["key"] = key
        _STATE_CACHE["value"] = doc


def check_for_updates(bases=None, *, timeout: float = 8.0, app_version: str = "") -> dict:
    """检查并应用规则热更新。

    自动适配策略：
    - 清单/单文件声明 min_app 且当前客户端太旧时，跳过它，不阻断其它规则；
    - 声明了本客户端不支持的 schema 时，单文件跳过并回退内置规则；
    - 下载失败或校验失败时保留当前状态不动。
    """
    cleaned = _clean_bases(bases)
    base, manifest, error = _fetch_manifest(cleaned, timeout)
    if manifest is None:
        return {"ok": False, "updated": False, "error": error}
    version = manifest["version"]
    prev = _load_state()
    prev_version = str(prev.get("version") or "")
    if not _version_ok(app_version, manifest.get("min_app")):
        return {"ok": True, "updated": False, "skipped": True, "version": prev_version,
                "prev_version": prev_version, "changed": 0, "files": 0, "bytes": 0,
                "notes": manifest.get("notes", ""),
                "error": f"规则包 {version} 需要客户端 {manifest['min_app']} 及以上"}
    files = {}
    skipped_files = []
    for file_key, meta in manifest["files"].items():
        if not _version_ok(app_version, meta.get("min_app")):
            skipped_files.append(file_key)
            continue
        if not _schema_supported(file_key, meta.get("schema")):
            skipped_files.append(file_key)
            continue
        files[file_key] = meta
    if not files:
        return {"ok": True, "updated": False, "skipped": True, "version": prev_version,
                "prev_version": prev_version, "changed": 0, "files": 0, "bytes": 0,
                "skipped_files": skipped_files, "notes": manifest.get("notes", ""),
                "error": f"规则包 {version} 与本客户端不兼容，继续使用内置/当前规则"}
    prev_files = prev.get("files") or {}
    root = rules_root()

    entries = {}
    todo = []
    for file_key, meta in files.items():
        old = prev_files.get(file_key) if isinstance(prev_files, dict) else None
        if old and old.get("sha256") == meta["sha256"] and old.get("size") == meta["size"]:
            if old.get("bundled") is True:
                entries[file_key] = {"sha256": meta["sha256"], "size": meta["size"],
                                     "bundled": True}
                continue
            rel = _safe_rel(old.get("path"))
            if rel and (root / rel).is_file():
                entries[file_key] = {"sha256": meta["sha256"], "size": meta["size"], "path": rel}
                continue
        bundled = _bundled_file(file_key)
        if bundled is not None:
            try:
                if (bundled.stat().st_size == meta["size"]
                        and _sha256_file(bundled) == meta["sha256"]):
                    entries[file_key] = {"sha256": meta["sha256"], "size": meta["size"],
                                         "bundled": True}
                    continue
            except OSError:
                pass
        todo.append((file_key, meta))

    if not todo and version == prev_version:
        return {"ok": True, "updated": False, "version": version, "prev_version": prev_version,
                "changed": 0, "files": len(entries), "bytes": 0,
                "skipped_files": skipped_files, "notes": manifest.get("notes", "")}

    ordered_bases = [base] + [item for item in cleaned if item != base]
    downloaded_bytes = 0
    for file_key, meta in todo:
        raw = None
        failures = []
        for candidate_base in ordered_bases:
            try:
                raw = _download_file(candidate_base, version, file_key, meta["sha256"],
                                     meta["size"], timeout)
                break
            except Exception as exc:
                failures.append(f"{candidate_base}: {exc}")
        if raw is None:
            return {"ok": False, "updated": False, "version": prev_version,
                    "error": f"规则下载失败：{file_key}（{failures[-1] if failures else '无响应'}）"}
        rel = f"store/{meta['sha256'][:24]}/{file_key}"
        target = root / rel
        _write_atomic(target, raw)
        entries[file_key] = {"sha256": meta["sha256"], "size": meta["size"], "path": rel}
        downloaded_bytes += len(raw)

    new_state = {
        "schema": STATE_SCHEMA,
        "version": version,
        "notes": manifest.get("notes", ""),
        "applied_at": int(time.time()),
        "files": entries,
    }
    _save_state(new_state)
    return {"ok": True, "updated": True, "version": version, "prev_version": prev_version,
            "changed": len(todo), "files": len(entries), "bytes": downloaded_bytes,
            "skipped_files": skipped_files, "notes": manifest.get("notes", "")}