"""Small local summaries of the eight most recent archived battles. Never write actor data."""

import itertools
import json
import zlib
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
from statistics import median

from yylogs.observation_preferences import (
    observed_character_name,
    observed_counter_actor,
)
from yylogs.tracking_profile import (
    DEFAULTS,
    EXTRA,
    LABELS,
    PANELS,
    SISHI,
    family,
    valid_id,
    valid_name,
)

# These are search and triage priorities, never a substitute for a game name.
PRIORITY = {
    "team": (3115012, 3115022, 3115024),
    "boss": (2050113, 2050127, 2050101, 2050071),
    "own": (1058043, 200122, 2060120691, 2060120692, 3115012, 3115022, 3115024),
    "cd": (),
}


def suggestion(panel, n, stats):
    if panel == "cd":
        return None
    if n == 3115012:
        return "气竭增伤"
    item = stats["panels"][panel].get(str(n), {})
    sources = {k for k, _ in item.get("skills", [])}
    if n in (3115022, 3115024) and sources == {20602101} and item.get("seconds") in (5, 59):
        return f"一念·{item['seconds']:g}秒"
    if n == 200122 and sources == {20301101}:
        return "坐看标记"
    if n in (1058043, 2060120691, 2060120692) and 20602103 in sources and item.get("seconds"):
        return f"伞关联·{item['seconds']:g}秒"
    return None


@lru_cache(maxsize=1)
def index():
    # Compact index derived from the bundled Chinese game_names catalog.
    src = Path(__file__).with_name("resources") / "watch-index.z"
    try:
        groups = json.loads(zlib.decompress(src.read_bytes()))
        return {
            k: {int(n): label for n, label in rows if valid_name(label)}
            for k, rows in groups.items()
        }
    except (OSError, ValueError, TypeError, AttributeError, zlib.error):
        return {"buff": {}, "skill": {}}


def title(panel, n):
    if n in (*DEFAULTS[panel], *EXTRA[panel]):
        return LABELS.get(n, f"#{n}")
    return index().get("skill" if panel == "cd" else "buff", {}).get(n, f"#{n}")


def local(d, players):
    role = d.get("local_character")
    actor = observed_counter_actor(role)
    if actor:
        return actor if actor in players else None
    name = observed_character_name(role)
    if not name:
        return None
    matched = [k for k, s in (d.get("names") or {}).items() if s == name and k in players]
    return matched[0] if len(matched) == 1 else None


def collect_one(d, journal=None):
    from yylogs.saved_events import SavedEvents as B

    roster = {a.get("id") for a in d["actors"] if isinstance(a, dict) and a.get("id")}
    if not roster:
        raise ValueError("缺少队伍")
    me = local(d, roster)
    bosses = set(d.get("boss_ids") or ()) - roster
    hits = {k: Counter() for k in PANELS}
    shown = {k: set() for k in PANELS}
    targets = defaultdict(list)
    for r in d.get("buffs", ()):
        if (
            not isinstance(r, dict)
            or r.get("kind") != "apply_candidate"
            or r.get("initial")
            or not valid_id(r.get("buffNo"))
        ):
            continue
        n, t, s = r["buffNo"], r.get("targetActorHash"), r.get("sourceActorHash")
        if t in bosses:
            hits["boss"][family("boss", n)] += 1
        if me and me == t and n != SISHI:
            hits["own"][family("own", n)] += 1
        if t in roster and s in roster and n != SISHI:
            ts = B._parse_ts(r.get("observedAt"))
            if ts:
                targets[family("team", n), s].append((ts, t))
    peaks = Counter()
    for (n, _), events in targets.items():
        active, start = Counter(), 0
        events.sort()
        for ts, target in events:
            active[target] += 1
            while events[start][0] < ts - 0.6:
                old = events[start][1]
                active[old] -= 1
                if active[old] == 0:
                    del active[old]
                start += 1
            peaks[n] = max(peaks[n], len(active))
        if peaks[n] >= 2:
            hits["team"][n] = peaks[n]
    casts = defaultdict(set)
    start, end = B._parse_ts(d.get("start")), B._parse_ts(d.get("end"))
    for r in d.get("actions", ()):
        if (
            me
            and r.get("sourceActorHash") == me
            and r.get("actionKind") == "cast"
            and not r.get("initial")
            and valid_id(r.get("rawSkillId"))
        ):
            hits["cd"][r["rawSkillId"]] += 1
            at = B._parse_ts(r.get("observedAt"))
            if at and start and end and start <= at <= end:
                casts[r["rawSkillId"]].add(at)
    gaps = {}
    for n, times in casts.items():
        stamps = sorted(times)
        if len(stamps) >= 2:
            gaps[n] = [round(b - a, 3) for a, b in itertools.pairwise(stamps) if b - a >= 0.001]
    for sample in (d.get("overlay_diagnostics") or {}).get("samples", ()):
        b = sample.get("buff") or {}
        for n in b.get("shown_self") or ():
            if valid_id(n):
                shown["cd" if n == SISHI else "own"].add(family("own", n))
        for n in b.get("shown_boss") or ():
            if valid_id(n):
                shown["boss"].add(family("boss", n))
    links = defaultdict(Counter)
    intervals = defaultdict(list)
    if journal is not None and journal.is_file() and not journal.is_symlink():
        # The compact record omits skill_id. For annotation hints, read only
        # apply rows in the associated, already exported battle archive.
        try:
            if journal.stat().st_size <= 12 * 1024 * 1024:
                data = journal.read_bytes()
                for _, block in B._decode_ylz_frames(data, 0, len(data)):
                    for line in block.splitlines():
                        if b"apply_candidate" not in line:
                            continue
                        event = json.loads(line)
                        if event.get("initial") or event.get("kind") != "apply_candidate":
                            continue
                        n, actor = event.get("buffNo"), event.get("targetActorHash")
                        skill = event.get("skill_id")
                        if not valid_id(n) or n == SISHI:
                            continue
                        for panel, valid in (
                            ("team", actor in roster),
                            ("own", me and me == actor),
                            ("boss", actor in bosses),
                        ):
                            key = family(panel, n)
                            if valid and key in hits[panel]:
                                if valid_id(skill):
                                    links[panel, key][skill] += 1
                                seconds = event.get("durationSeconds")
                                if type(seconds) in (int, float) and 0 < seconds <= 86400:
                                    intervals[panel, key].append(seconds)
        except (ValueError, TypeError, OSError, AttributeError):
            pass
    return hits, shown, bool(me), links, intervals, gaps


def summarize(base):
    root = Path(base)
    rows = {k: {} for k in PANELS}
    result = {"battles": 0, "identified": 0, "panels": rows}
    if not root.is_dir():
        return result
    candidates = []
    for p in root.rglob("packet_snapshot.json"):
        try:
            if p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(root.resolve()):
                stat = p.stat()
                if 0 < stat.st_size <= 48 * 1024 * 1024:
                    candidates.append((stat.st_mtime_ns, p))
        except OSError:
            continue
    sources, times = defaultdict(Counter), defaultdict(list)
    for _, path in reversed(sorted(candidates, reverse=True)[:8]):
        try:
            journal = path.parent / "packet_logs/events/buff-events.jsonl.ylz"
            if not journal.resolve().is_relative_to(path.parent.resolve()):
                journal = None
            with path.open("r", encoding="utf-8-sig") as file:
                hits, shown, identified, links, intervals, gaps = collect_one(
                    json.load(file), journal
                )
        except (OSError, TypeError, ValueError, KeyError, AttributeError, RecursionError):
            continue
        for slot, counts in links.items():
            sources[slot].update(counts)
        for slot, values in intervals.items():
            times[slot].extend(values)
        result["battles"] += 1
        result["identified"] += int(identified)
        for k in PANELS:
            for n in set(hits[k]) | shown[k]:
                entry = rows[k].setdefault(str(n), {"fights": 0, "shown": 0, "count": 0, "peak": 0})
                v = hits[k][n]
                entry["fights"] += int(v > 0)
                entry["shown"] += int(n in shown[k])
                entry.setdefault("rounds", []).append(result["battles"])
                if k == "team":
                    entry["peak"] = max(entry["peak"], v)
                else:
                    entry["count"] += v
                if k == "cd" and gaps.get(n):
                    entry["gaps"] = entry.get("gaps", 0) + len(gaps[n])
                    shortest = min(gaps[n])
                    entry["minGap"] = min(shortest, entry.get("minGap", shortest))
    for k in PANELS:
        for n, entry in rows[k].items():
            pair = (k, int(n))
            if pair in times:
                entry["seconds"] = round(median(times[pair]), 2)
            if pair in sources:
                entry["skills"] = [list(item) for item in sources[pair].most_common(3)]
    return result


def from_cache(home):
    try:
        path = Path(home) / "status-observed.json"
        if path.is_file() and path.stat().st_size <= 512 * 1024:
            data = json.loads(path.read_text("utf-8-sig"))
            if not (
                type(data["battles"]) is int
                and type(data["identified"]) is int
                and 0 <= data["identified"] <= data["battles"] <= 8
            ):
                raise ValueError()
            for k in PANELS:
                panel = data["panels"][k]
                if not isinstance(panel, dict):
                    raise TypeError()
                for key, entry in panel.items():
                    if not (
                        key.isascii()
                        and key.isdecimal()
                        and valid_id(int(key))
                        and isinstance(entry, dict)
                        and all(
                            type(entry[i]) is int and 0 <= entry[i] <= 10**7
                            for i in ("fights", "shown", "count", "peak")
                        )
                        and isinstance(entry.get("rounds"), list)
                        and all(
                            type(i) is int and 1 <= i <= data["battles"] for i in entry["rounds"]
                        )
                        and type(entry.get("seconds", 0)) in (int, float)
                        and 0 <= entry.get("seconds", 0) <= 86400
                        and type(entry.get("minGap", 0)) in (int, float)
                        and 0 <= entry.get("minGap", 0) <= 86400
                        and type(entry.get("gaps", 0)) is int
                        and isinstance(entry.get("skills", []), list)
                        and all(valid_id(i) and valid_id(c) for i, c in entry.get("skills", []))
                    ):
                        raise ValueError()
            replay = data.get("replay")
            if replay is not None:
                if (
                    replay["battles"] != data["battles"]
                    or replay["identified"] != data["identified"]
                ):
                    data.pop("replay")
                else:
                    for k in PANELS:
                        for entry in replay["panels"][k].values():
                            if not all(
                                type(entry[i]) is int and 0 <= entry[i] <= 10**7
                                for i in ("timed", "estimated", "peak", "samples", "stacks")
                            ):
                                raise ValueError()
                            if not isinstance(entry["rounds"], list):
                                raise TypeError()
            return data
    except (KeyError, ValueError, TypeError, OSError, RecursionError):
        pass
    return {"battles": 0, "identified": 0, "panels": {k: {} for k in PANELS}}


def replay_info(panel, n, stats):
    return stats.get("replay", {}).get("panels", {}).get(panel, {}).get(str(n), {})


def evidence(panel, n, stats):
    entry = stats["panels"][panel].get(str(n), {})
    replay = replay_info(panel, n, stats)
    if replay.get("samples"):
        if panel == "team":
            return f"回放 {len(replay['rounds'])} 场 · 最多 {replay['peak']} 人"
        if replay["estimated"] and replay["estimated"] == replay["timed"]:
            return f"回放估算 {replay['estimated']} 场"
        if replay["timed"]:
            return f"回放计时 {replay['timed']} 场"
        return f"回放层数 {len(replay['rounds'])} 场"
    if entry.get("shown"):
        return f"浮窗显示 {entry['shown']} 场"
    if panel == "team" and entry.get("peak", 0) >= 2:
        return f"多人 {entry['fights']} 场 · 最多 {entry['peak']} 人"
    if panel == "cd" and entry.get("count"):
        return f"本人施放 {entry['count']} 次"
    if entry.get("fights"):
        return f"战报记录 {entry['fights']} 场"
    return "预设 · 暂无样本" if n in (*DEFAULTS[panel], *EXTRA[panel]) else "本批未见"
