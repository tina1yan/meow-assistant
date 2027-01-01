"""Offline, hash-pinned PVE training damage journal. Never accesses a process.

Raw decimals and repeated/zero candidates are evidence, not rounded display values.
No fight duration, missing events, critical rates, buff intervals or rDPS inferred.
"""
from pathlib import Path
from decimal import Decimal
from datetime import datetime
from collections import defaultdict
import csv
import hashlib
import json
from yylogs.dungeon_identity import resolve_dungeon_identity

SCHEMA = "yylogs.damage-journal.v1"
REPORT_ID = "training_peer_20261025_094118"
RESEARCH = "pve_realtime_skill_source_0356083817_20261025"
CAPTURE = "passive_observer_manual_20261025_094118_068864_once"
RAW_SHA256 = "7798feae136482d50d904a82e7f5e7a9216e5acd0b36f56a8b3d9f44405b4593"
OWN = "Z9Xg31HEorF1MrYP"
PEER = "Z24lMi43i90KVx4h"
TARGET = "at1cot6jgkLLQ94A"
SCENE = "at1WCN1uNnRKfRvL"
EVENT_KEYS = ["sequence", "observed_at", "observed_offset_seconds_exact", "source_entity_id", "receiver_entity_id", "event_name", "route", "skill_id", "calcpoint_id", "damage_exact", "hurt_exact", "absorbed_heal_exact", "flag"]
SKILL_KEYS = ["source_entity_id", "skill_id", "name", "name_source", "calcpoint_id", "damage_exact", "records", "positive_records", "zero_records", "average_exact", "maximum_exact"]


def exact_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        raise ValueError("Invalid journal numeric field")
    n = Decimal(value)
    if not n.is_finite() or n < 0:
        raise ValueError("Invalid damage value")
    return n


def parse_journal(raw):
    if hashlib.sha256(raw).hexdigest() != RAW_SHA256:
        raise ValueError("Unsupported journal or evidence hash mismatch; original file unchanged")
    events = []
    first = None
    sequences = set()
    for line in raw.decode("utf-8").splitlines():
        if not line.strip():
            continue
        record = json.loads(line, parse_float=Decimal)
        payload = record.get("message", {}).get("payload", {})
        if payload.get("kind") != "damage_candidate":
            continue
        f = payload["fields"]
        receiver = payload["receiver_context"]
        scene = payload["scene"]
        if (f["fromer_id"] not in (OWN, PEER) or receiver["receiver_entity_id"] != TARGET
                or scene != {"dungeon_sid": -1, "scene_id": SCENE}
                or receiver["event_name"] != "BehitWithoutAnim"
                or receiver["payload_kind"] != "args"
                or receiver.get("receiver_identity_verified") is not True):
            raise ValueError("Journal source/receiver/PVE-training scope mismatch")
        seq = payload["sequence"]
        if type(seq) is not int or seq in sequences:
            raise ValueError("Invalid or duplicate sequence; repeated damage values remain valid")
        sequences.add(seq)
        observed = datetime.fromisoformat(record["received_at"])
        if first is None:
            first = observed
        delta = observed - first
        offset = Decimal(delta.days * 86400 + delta.seconds) + Decimal(delta.microseconds) / 1000000
        event = dict(sequence=seq, observed_at=record["received_at"], observed_offset_seconds_exact=str(offset),
                     source_entity_id=f["fromer_id"], receiver_entity_id=receiver["receiver_entity_id"],
                     event_name=receiver["event_name"], route=receiver["method"],
                     skill_id=f["skill_id"], calcpoint_id=f["calcpoint_id"], flag=f.get("flag"))
        for key in ("damage", "hurt", "absorbed_heal"):
            event[key + "_exact"] = str(exact_number(f[key])) if key in f else None
        events.append(event)
    if len(events) != 353:
        raise ValueError("Pinned sample record count mismatch")
    return events


def build_report(raw, source_path=None):
    events = parse_journal(raw)
    total = sum((Decimal(e["damage_exact"]) for e in events), Decimal(0))
    members, details = [], {}
    for entity, name, level in [(PEER, "梁子涵", 100), (OWN, "怎么玩无名", 50)]:
        subset = [e for e in events if e["source_entity_id"] == entity]
        amount = sum((Decimal(e["damage_exact"]) for e in subset), Decimal(0))
        members.append(dict(id=entity, name=name, level=level, local=entity == OWN, damage=float(amount),
                            damage_exact=str(amount), taken=None, healing=None, dps=None, rdps=None,
                            damage_share=float(amount / total) if total else 0, event_count=len(subset),
                            zero_observed_events=not subset, identity_label_source="user_screenshot_sample_only"))
        groups = defaultdict(list)
        for e in subset:
            groups[(e["skill_id"], e["calcpoint_id"])].append(e)
        rows = []
        for (skill, calc), group in groups.items():
            values = [Decimal(e["damage_exact"]) for e in group]
            subtotal = sum(values, Decimal(0))
            rows.append(dict(source_entity_id=entity, skill_id=skill, calcpoint_id=calc, name=None,
                             damage=float(subtotal), damage_exact=str(subtotal), records=len(group),
                             positive_records=sum(v > 0 for v in values), zero_records=sum(v == 0 for v in values),
                             average=float(subtotal / len(values)), average_exact=str(subtotal / len(values)),
                             maximum=float(max(values)), maximum_exact=str(max(values)), uses=None, hits=None,
                             critical_percent=None, insight_percent=None, graze_percent=None))
        from yylogs.game_names import apply_label
        for row in rows:apply_label(row,"skill",row["skill_id"])
        rows.sort(key=lambda row: Decimal(row["damage_exact"]), reverse=True)
        assert sum((Decimal(x["damage_exact"]) for x in rows), Decimal(0)) == amount
        details[entity] = dict(status="journal_verified", rows=rows, total=float(amount), total_exact=str(amount))
    positive = sum(Decimal(e["damage_exact"]) > 0 for e in events)
    return dict(id=REPORT_ID, account="0356083817", timestamp=events[0]["observed_at"],
                timestamp_kind="first_observed_candidate_not_pull", dungeon_sid=-1, dungeon_name="木桩训练 · 双人样本",
                record_kind="saved_damage_journal", duration=None, duration_label="战斗时长未验证",
                duration_kind="unknown_no_dps_inferred", observed_span_seconds_exact=events[-1]["observed_offset_seconds_exact"],
                members=members, team_damage=float(total), team_damage_exact=str(total), team_taken=None,
                team_healing=None, team_dps=None, rdps=None, rdps_supported=False, buffs=[],
                checks_passed=4, checks_total=4, verified=True, validation_scope="hash_pinned_sample_internal_reconciliation",
                source_path=str(source_path) if source_path else None, source_sha256=RAW_SHA256,
                numeric_account_verified=False, cache_stat_type=None, sampled_presence_only=False,
                exact_damage_events=False, event_candidate_records=True, full_event_coverage_verified=False,
                party_membership_verified=False, encounter_start_verified=False, encounter_end_verified=False,
                skill_details=details, damage_events=events, event_count=len(events), positive_event_count=positive,
                zero_event_count=len(events)-positive, capture_active=False,
                ui_reference=dict(total_display="978.5万", duration_display="01:00", dps_display=163084,
                                  precision="截图显示口径，仅供对照；不作为已验证战斗时长"))


def load_journal(path):
    path = Path(path)
    if path.is_dir():
        path = path / "entry_events.jsonl"
    if path.suffix.lower() == ".jsonl":
        raw = path.read_bytes()
    else:
        bundle = json.loads(path.read_text(encoding="utf-8-sig"))
        if bundle.get("schema") != SCHEMA or bundle.get("raw_journal_sha256") != RAW_SHA256:
            raise ValueError("Unsupported damage-journal report")
        raw = bundle["raw_journal_utf8"].encode("utf-8")
    return build_report(raw, path), raw


def save_journal(raw, destination, *, encounter=None):
    report = build_report(raw)
    destination = Path(destination)
    if destination.suffix.lower() != ".json":
        raise ValueError("Damage report must use .json")
    envelope = dict(schema=SCHEMA, raw_journal_sha256=RAW_SHA256, raw_journal_utf8=raw.decode("utf-8"),
                    audit=dict(event_count=report["event_count"], positive=report["positive_event_count"],
                               zero=report["zero_event_count"], damage_exact=report["team_damage_exact"]))
    if isinstance(encounter, dict):
        envelope["encounter"] = encounter
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(envelope, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    load_journal(temporary)
    temporary.replace(destination)
    return destination


def import_journal(path, store):
    report, raw = load_journal(path)
    destination = Path(store) / (REPORT_ID + ".json")
    if destination.exists():
        existing, previous_raw = load_journal(destination)
        if previous_raw != raw:
            raise ValueError("Conflicting saved journal")
    else:
        save_journal(raw, destination)
    return load_journal(destination)[0]


def write_event_csv(report, destination, member_id=None):
    rows = report["damage_events"]
    if member_id is not None:
        rows = [x for x in rows if x["source_entity_id"] == member_id]
    encounter = report.get("encounter") or resolve_dungeon_identity(report.get("dungeon_sid"))
    fields = ["副本名称", "Boss序号", "Boss名称", "遭遇标签", "副本SID", *EVENT_KEYS]
    with Path(destination).open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({**row, "副本名称": encounter.get("dungeon_name") or encounter.get("catalog_name") or "",
                             "Boss序号": encounter.get("boss_order") or "",
                             "Boss名称": encounter.get("boss_name") or "",
                             "遭遇标签": encounter.get("label") or "",
                             "副本SID": encounter.get("dungeon_sid", report.get("dungeon_sid", ""))})
    return len(rows)


def write_skill_csv(report, member_id, destination):
    rows = report["skill_details"][member_id]["rows"]
    encounter = report.get("encounter") or resolve_dungeon_identity(report.get("dungeon_sid"))
    fields = [*SKILL_KEYS, "副本名称", "Boss序号", "Boss名称", "遭遇标签", "副本SID"]
    with Path(destination).open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows({**row,
            "副本名称": encounter.get("dungeon_name") or encounter.get("catalog_name") or "",
            "Boss序号": encounter.get("boss_order") or "",
            "Boss名称": encounter.get("boss_name") or "",
            "遭遇标签": encounter.get("label") or report.get("encounter_label", ""),
            "副本SID": encounter.get("dungeon_sid", report.get("dungeon_sid", ""))}
            for row in rows)
    return len(rows)
