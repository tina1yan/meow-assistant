"""One display-only reader for all four status windows. No character controls."""

from collections import defaultdict
from pathlib import Path
from time import monotonic, time

from yylogs.boss_mechanic_live import BossMechanicLive
from yylogs.live_buff_monitor import (
    MAX_ROWS,
    LiveBuffReader,
    _active_display,
    _id,
    boss_slot,
)
from yylogs.tracking_profile import (
    PANELS,
    SISHI,
    family,
    ids_for,
    slot,
    watch_selection,
)

MAX_TEAM = 100
STALE_MS = 3500


def empty():
    return {key: [] for key in PANELS}


def roster_of(latest):
    members = latest.get("actors")
    if not isinstance(members, list) or not 1 <= len(members) <= MAX_TEAM:
        return set()
    clean = set()
    for member in members:
        actor = member.get("idHash") if isinstance(member, dict) else None
        if not _id(actor) or actor in clean:
            return set()
        clean.add(actor)
    return clean


def team_rows(snapshot, profile, roster, now, me):
    by_effect = defaultdict(dict)
    selected = {r["id"] for r in profile["team"]}
    raw = snapshot.get("buffs")
    if not roster or not selected or not isinstance(raw, list) or len(raw) > MAX_ROWS:
        return {}
    # A duplicate for the *same* raw effect is ambiguous. Distinct, valid
    # strength variants on one person are a single recipient (e.g. 扶风).
    variants = {}
    for row in raw:
        if not isinstance(row, dict):
            continue
        actor, no = row.get("actor"), row.get("buffNo")
        if not _id(actor) or actor not in roster or type(no) is not int:
            continue
        n = family("team", no)
        if n not in selected or row.get("slot") != slot(no):
            continue
        value = _active_display(row, now)
        if value is None:
            continue
        key = (n, actor, no)
        variants[key] = value if key not in variants else None
    for (n, actor, _), value in variants.items():
        if value is None:
            continue
        previous = by_effect[n].get(actor)
        by_effect[n][actor] = choose_one((previous, value)) if previous else value
    output = {}
    for n, persons in by_effect.items():
        if not persons:
            continue
        deadlines = [r for r in persons.values() if r.get("expires")]
        soonest = min(deadlines, key=lambda r: r["expires"]) if deadlines else {}
        output[n] = {
            "id": n,
            "count": len(persons),
            "total": len(roster),
            "self_in": me in persons,
            "expires": soonest.get("expires"),
            "duration": soonest.get("duration"),
            # Only relative ownership and times travel to the GUI thread.
            "recipients": tuple(
                (v.get("expires"), v.get("duration"), actor == me) for actor, v in persons.items()
            ),
        }
    return output


def advance_team(row, now):
    """Age the aggregate without flashing between two player deadlines."""
    if row.get("expires") is None or row["expires"] > now:
        return row
    active = tuple(
        recipient
        for recipient in row.get("recipients", ())
        if recipient[0] is None or recipient[0] > now
    )
    if not active:
        return None
    deadline, duration, _ = min(
        (r for r in active if r[0] is not None), key=lambda r: r[0], default=(None, None, False)
    )
    return {
        **row,
        "expires": deadline,
        "duration": duration,
        "self_in": any(r[2] for r in active),
        "count": len(active),
        "recipients": active,
    }


class PersonalCasts(BossMechanicLive):
    """Read only appended cast records in the current public action journal."""

    def __init__(self):
        super().__init__()
        self.clear_all()

    def clear_all(self):
        self._reset_battle()
        self.identity = self.battle = self.journal = None
        self.discover_at = 0
        self.last = {}
        self.seconds = {}

    def action(self, event):
        if not self.identity or event.get("actionKind") != "cast" or event.get("initial"):
            return
        session, actor, start, _ = self.identity
        source = event.get("source")
        if (
            event.get("sourceActorHash") != actor
            or not isinstance(source, dict)
            or source.get("sessionId") != session
            or source.get("mode") != "live"
        ):
            return
        n = event.get("rawSkillId")
        if isinstance(n, str) and n.isascii() and n.isdecimal() and len(n) < 16:
            n = int(n)
        if type(n) is not int or n not in self.seconds:
            return
        ts = self._parse_ts(event.get("observedAt"))
        if not ts or ts < start or ts > self.now + 0.5:
            return
        # Repeated synchronization of the very same cast cannot extend its deadline.
        if ts > self.last.get(n, 0):
            self.last[n] = ts

    def read(self, latest_file, latest, session, actor, profile, now):
        timer = latest.get("battleTimer") or {}
        start = self._parse_ts(timer.get("startObservedAt")) if isinstance(timer, dict) else None
        settings = {r["id"]: r["seconds"] for r in profile["cd"] if r["id"] != SISHI}
        if (
            not actor
            or not settings
            or not start
            or not latest_file
            or timer.get("phase") != "active"
            or start > now / 1000 + 0.5
        ):
            if self.identity:
                self.clear_all()
            return {}
        identity = (session, actor, start, timer.get("key"))
        if identity != self.identity or settings != self.seconds:
            self.clear_all()
            self.identity, self.seconds = identity, settings
        self.now = now / 1000
        capture = Path(latest_file).parent
        if monotonic() >= self.discover_at:
            path = self._find_battle_dir(capture)
            if path and (
                path.is_symlink()
                or path.is_junction()
                or not path.resolve().is_relative_to(capture.resolve())
            ):
                path = None
            if self.battle != path:
                self._reset_battle()
                self.last.clear()
                self.battle = path
                self.journal = None
            self.discover_at = monotonic() + (0.65 if path else 0.25)
        if not self.battle:
            return {}
        log = self.battle / "events" / "action-events.jsonl"
        if log.parent.is_symlink() or log.parent.is_junction():
            return {}
        src = log if log.exists() else Path(str(log) + ".ylz")
        if not src.is_file() or src.is_symlink():
            self.journal = None
            self.last.clear()
            return {}
        stat = src.stat()
        journal = (src, stat.st_dev, stat.st_ino)
        if self.journal != journal or stat.st_size < self._action_off:
            self._reset_battle()
            self.last.clear()
            self.journal = journal
        if stat.st_size - self._action_off > 16 * 1024 * 1024:
            return {}
        self._read_lines(log, self.action, "action")
        return {
            n: {
                "id": n,
                "expires": (ts + settings[n]) * 1000,
                "duration": settings[n],
                "estimated": True,
                "cast": True,
            }
            for n, ts in self.last.items()
            if ts + settings[n] > self.now
        }


def choose_one(values):
    # Do not add stack counts or durations of alternate IDs.
    if values:
        return max(values, key=lambda v: (v.get("expires") or 0, v.get("stacks") or 0))


def enrich(watch, value):
    return {**value, "name": watch["name"], "key": watch["id"], "color": watch.get("color")}


class StatusFeed:
    def __init__(self, profile):
        self.profile = profile
        self.reader = LiveBuffReader(selection=watch_selection(profile))
        self.casts = None
        self.previous = None

    def reset(self):
        self.previous = None
        if self.casts:
            self.casts.clear_all()
        self.reader.cache.clear()

    def read(self, folder, state, enabled=PANELS, now=None):
        if not folder or state != "recording" or not enabled:
            self.reset()
            return empty(), {}, None
        now = time() * 1000 if now is None else now
        try:
            path, buff, _, reason = self.reader.read_snapshot(folder, state)
            if not buff or not path or reason:
                self.reset()
                return empty(), {"snapshot": reason or "missing"}, None
            latest = self.reader._read(path, path.parent.resolve())
            return self.present(latest, buff, now, enabled, path)
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            RecursionError,
            OverflowError,
        ):
            self.reset()
            return empty(), {"snapshot": "invalid"}, None

    def present(self, latest, buff, now, enabled=PANELS, path=None, *, read_casts=True):
        result = empty()
        source = latest.get("source") or {}
        session = source.get("sessionId")
        health = latest.get("health") or {}
        scene = latest.get("encounterScene") or {}
        timer = latest.get("battleTimer") or {}
        phase = timer.get("phase")
        stamp = BossMechanicLive._parse_ts(latest.get("lastPacketObservedAt"))
        if (
            not _id(session)
            or source.get("mode") != "live"
            or session != (buff.get("source") or {}).get("sessionId")
            or health.get("status") not in ("healthy", "waiting")
            or health.get("session") != "valid"
            or health.get("gap")
            or health.get("stale")
            or scene.get("present") is False
            or not stamp
            or not -1200 <= now - stamp * 1000 <= STALE_MS
            or phase in ("finalized", "interrupted", "stopped", "ended")
        ):
            self.reset()
            return result, {"snapshot": "stale"}, None
        _, values = self.reader.view(buff, now=now, latest=path)
        evidence = dict(self.reader.display_evidence)
        if evidence.get("snapshot") != "fresh":
            self.reset()
            return result, evidence, None
        token = (path, session, scene.get("spaceHash"), timer.get("key"))
        stamp = buff["publishedAt"]
        start = BossMechanicLive._parse_ts(timer.get("startObservedAt"))
        if now - stamp > STALE_MS or (
            phase == "active"
            and (
                (start and stamp + 1 < 1000 * start)
                or (
                    scene.get("spaceHash")
                    and timer.get("spaceHash")
                    and scene["spaceHash"] != timer["spaceHash"]
                )
            )
        ):
            self.reset()
            return result, {"snapshot": "stale"}, None
        if self.previous and token == self.previous[0] and stamp < self.previous[1]:
            return result, {"snapshot": "stale"}, None
        self.previous = (token, stamp)
        roster = roster_of(latest)
        boss = buff.get("bossActor")
        me, status, _ = self.reader._resolve_own(buff)
        if me and (
            latest.get("localActor") not in (None, "", me)
            or (latest.get("actors") and me not in roster)
            or me == boss
        ):
            me, status = None, "conflict"
        evidence["own_identity"] = status
        if boss in roster:
            evidence["boss_target"] = "missing"
        if "team" in enabled and boss not in roster:
            team = team_rows(buff, self.profile, roster, now, me)
            for r in self.profile["team"]:
                if r["id"] in team:
                    result["team"].append(enrich(r, team[r["id"]]))
        if "boss" in enabled and boss not in roster:
            for r in self.profile["boss"]:
                hits = [
                    values[boss_slot(n)] for n in ids_for("boss", r["id"]) if boss_slot(n) in values
                ]
                if hits:
                    result["boss"].append(enrich(r, choose_one(hits)))
        if "own" in enabled and me:
            for r in self.profile["own"]:
                v = values.get(slot(r["id"]))
                if v:
                    result["own"].append(enrich(r, v))
        if "cd" in enabled and me:
            if self.casts is None:
                self.casts = PersonalCasts()
            try:
                cds = self.casts.read(path, latest, session, me, self.profile, now) if read_casts else {}
            except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
                # A rotating or incomplete journal must not hide valid timed Buffs.
                self.casts.clear_all()
                cds = {}
            for r in self.profile["cd"]:
                n = r["id"]
                v = values.get("sishi") if n == SISHI else cds.get(n)
                if v and v.get("expires"):
                    result["cd"].append(enrich(r, v))
        elif self.casts and self.casts.identity:
            self.casts.clear_all()
        return result, evidence, (path, session, stamp)
