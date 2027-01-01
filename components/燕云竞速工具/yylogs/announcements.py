"""Remote announcement loading with bounded, validated content and local fallback."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import re
from urllib.error import URLError
from urllib.request import Request, urlopen
from urllib.parse import urlsplit


ANNOUNCEMENT_URL = "https://gitee.com/liangzihan6/yylogs-announcements/raw/master/announcement.json"
RELEASE_URL = "https://gitee.com/liangzihan6/yylogs-announcements/raw/master/release.json"
SCHEMA = "yylogs.announcement/1"
RELEASE_FEED_SCHEMA = "yylogs.release-feed/1"
MAX_RESPONSE_BYTES = 64 * 1024
MAX_CACHE_AGE = timedelta(days=30)
REQUEST_TIMEOUT_SECONDS = 5
RELEASE_SNOOZE_DURATION = timedelta(days=7)
RELEASE_SNOOZE_SCHEMA = "yylogs.release-snoozes/1"


def cache_path(backend=None, feed="announcement"):
    from yylogs.runtime_paths import default_workspace
    if feed not in ("announcement", "release"):
        raise ValueError("Unknown announcement feed")
    filename = "cache.json" if feed == "announcement" else "release_cache.json"
    return default_workspace(backend) / "announcements" / filename


def release_snoozes_path(backend=None):
    from yylogs.runtime_paths import default_workspace
    return default_workspace(backend) / "announcements" / "release_snoozes.json"


def _version_parts(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d+(?:\.\d+){1,3}", value):
        raise ValueError("Invalid release version")
    parts = tuple(int(part) for part in value.split("."))
    return parts + (0,) * (4 - len(parts))


def is_newer_release(announcement, current_version):
    if announcement and announcement.get("schema") == RELEASE_FEED_SCHEMA:
        announcement = latest_release(announcement)
    if (not announcement or not announcement.get("enabled")
            or announcement.get("category") != "release"):
        return False
    try:
        return _version_parts(announcement["release_version"]) > _version_parts(current_version)
    except (KeyError, TypeError, ValueError):
        return False


def latest_release(feed):
    if not feed or not feed.get("enabled") or not feed.get("releases"):
        return None
    release = max(feed["releases"], key=lambda item: _version_parts(item["release_version"]))
    return {**release, "enabled": feed["enabled"]}


def _active_release_snoozes(path, now):
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(stored, dict) or stored.get("schema") != RELEASE_SNOOZE_SCHEMA:
        return {}
    expires = stored.get("until")
    if not isinstance(expires, dict):
        return {}
    active = {}
    for version, value in expires.items():
        if not _valid_version(version):
            continue
        try:
            until = _timestamp(value, "release snooze expiry")
        except (ValueError, OverflowError):
            continue
        if now < until <= now + RELEASE_SNOOZE_DURATION:
            active[version] = value
    return active


def release_is_snoozed(release_version, path=None, *, backend=None, now=None):
    destination = Path(path or release_snoozes_path(backend))
    return release_version in _active_release_snoozes(destination, now or datetime.now(timezone.utc))


def snooze_release(release_version, path=None, *, backend=None, now=None):
    _version_parts(release_version)
    destination = Path(path or release_snoozes_path(backend))
    current = now or datetime.now(timezone.utc)
    active = _active_release_snoozes(destination, current)
    active[release_version] = (current + RELEASE_SNOOZE_DURATION).isoformat()
    _write_json_atomic(destination, {"schema": RELEASE_SNOOZE_SCHEMA, "until": active})


def _valid_version(value):
    try:
        _version_parts(value)
        return True
    except ValueError:
        return False


def _timestamp(value, field):
    if value is None and field == "expires_at":
        return None
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError(f"Invalid announcement {field}")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Invalid announcement {field}") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"Announcement {field} must include a timezone")
    return parsed.astimezone(timezone.utc)


def validate_release_feed(value):
    if not isinstance(value, dict) or value.get("schema") != RELEASE_FEED_SCHEMA:
        raise ValueError("Unsupported release feed format")
    if type(value.get("enabled")) is not bool:
        raise ValueError("Release feed enabled must be a boolean")
    entries = value.get("releases")
    if not isinstance(entries, list) or len(entries) != int(value["enabled"]):
        raise ValueError("Invalid release feed entries")
    releases = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("Invalid release entry")
        version = entry.get("version")
        _version_parts(version)
        title, body = entry.get("title"), entry.get("body")
        links = entry.get("links", [])
        if not isinstance(title, str) or not title or len(title) > 120:
            raise ValueError("Invalid release title")
        if not isinstance(body, str) or len(body) > 12000:
            raise ValueError("Invalid release body")
        if not isinstance(links, list) or len(links) > 8:
            raise ValueError("Invalid release links")
        checked_links = []
        for link in links:
            if not isinstance(link, dict):
                raise ValueError("Invalid release link")
            label, target = link.get("label"), link.get("url")
            if not isinstance(label, str) or not label or len(label) > 80:
                raise ValueError("Invalid release link label")
            if not isinstance(target, str) or len(target) > 2048:
                raise ValueError("Invalid release link URL")
            parsed = urlsplit(target)
            if parsed.scheme.lower() != "https" or not parsed.hostname or parsed.username or parsed.password:
                raise ValueError("Release links must use HTTPS")
            checked_links.append({"label": label, "url": target})
        releases.append({"category": "release", "release_version": version,
                         "title": title, "body": body, "links": checked_links})
    return {"schema": RELEASE_FEED_SCHEMA, "enabled": value["enabled"], "releases": releases}


def validate_announcement(value, *, now=None):
    if not isinstance(value, dict) or value.get("schema") != SCHEMA:
        raise ValueError("Unsupported announcement format")
    if type(value.get("enabled")) is not bool:
        raise ValueError("Announcement enabled must be a boolean")
    title = value.get("title")
    body = value.get("body")
    category = value.get("category", "general")
    release_version = value.get("release_version")
    if category not in ("general", "release"):
        raise ValueError("Invalid announcement category")
    if category == "release":
        if value["enabled"] or release_version is not None:
            _version_parts(release_version)
    elif release_version is not None:
        raise ValueError("Only release announcements may include a release version")
    links = value.get("links", [])
    if not isinstance(title, str) or len(title) > 120:
        raise ValueError("Invalid announcement title")
    if not isinstance(body, str) or len(body) > 12000:
        raise ValueError("Invalid announcement body")
    if not isinstance(links, list) or len(links) > 8:
        raise ValueError("Invalid announcement links")
    published_at = _timestamp(value.get("published_at"), "published_at")
    expires_at = _timestamp(value.get("expires_at"), "expires_at")
    checked_links = []
    for link in links:
        if not isinstance(link, dict):
            raise ValueError("Invalid announcement link")
        label, target = link.get("label"), link.get("url")
        if not isinstance(label, str) or not label or len(label) > 80:
            raise ValueError("Invalid announcement link label")
        if not isinstance(target, str) or len(target) > 2048:
            raise ValueError("Invalid announcement link URL")
        parsed = urlsplit(target)
        if parsed.scheme.lower() != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("Announcement links must use HTTPS")
        checked_links.append({"label": label, "url": target})
    current = now or datetime.now(timezone.utc)
    if not current.tzinfo:
        current = current.replace(tzinfo=timezone.utc)
    enabled = value["enabled"] and (expires_at is None or expires_at > current)
    return {
        "schema": SCHEMA,
        "enabled": enabled,
        "title": title,
        "body": body,
        "category": category,
        "release_version": release_version,
        "published_at": published_at.isoformat() if published_at else None,
        "expires_at": expires_at.isoformat() if expires_at else None,
        "links": checked_links,
    }


def _validate_feed(value, feed, *, now=None):
    if feed == "release":
        return validate_release_feed(value)
    announcement = validate_announcement(value, now=now)
    if announcement["category"] != "general":
        raise ValueError("Release announcement must use the release feed")
    return announcement


def _read_cache(path, *, feed="announcement", now=None):
    try:
        stored = json.loads(Path(path).read_text(encoding="utf-8"))
        fetched_at = _timestamp(stored.get("fetched_at"), "cache timestamp")
        current = now or datetime.now(timezone.utc)
        if current - fetched_at > MAX_CACHE_AGE or fetched_at > current + timedelta(minutes=5):
            return None
        raw = stored.get("announcement")
        announcement = _validate_feed(raw, feed, now=current)
        return announcement if announcement["enabled"] else None
    except (OSError, ValueError, TypeError, AttributeError, json.JSONDecodeError):
        return None


def load_cached_announcement(path=None, *, backend=None, now=None, feed="announcement"):
    try:
        destination = path or cache_path(backend, feed)
    except (OSError, ValueError, TypeError):
        return None
    return _read_cache(destination, feed=feed, now=now)


def _write_json_atomic(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                         prefix=".announcement-", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(value, stream, ensure_ascii=False)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _write_cache(path, announcement, *, now=None):
    _write_json_atomic(path, {"fetched_at": (now or datetime.now(timezone.utc)).isoformat(),
                              "announcement": announcement})


def fetch_announcement(*, feed="announcement", path=None, backend=None, opener=urlopen, now=None):
    """Fetch a validated public announcement; return a still-valid cache on failure."""
    if feed not in ("announcement", "release"):
        raise ValueError("Unknown announcement feed")
    try:
        destination = path or cache_path(backend, feed)
    except (OSError, ValueError, TypeError):
        return None, "unavailable"
    try:
        endpoint = ANNOUNCEMENT_URL if feed == "announcement" else RELEASE_URL
        request = Request(endpoint, headers={"User-Agent": "YYLOGS/1.78", "Accept": "application/json"})
        with opener(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ValueError("Announcement response is too large")
        parsed = json.loads(raw.decode("utf-8-sig"))
        announcement = _validate_feed(parsed, feed, now=now)
        _write_cache(destination, parsed, now=now)
        return (announcement if announcement["enabled"] else None), "network"
    except (OSError, URLError, TimeoutError, UnicodeError, ValueError, TypeError, json.JSONDecodeError):
        cached = _read_cache(destination, feed=feed, now=now)
        return cached, "cache" if cached else "unavailable"
