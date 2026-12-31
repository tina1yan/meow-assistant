"""Validated local import of health-only observations; never game/process access."""
from datetime import datetime
import hashlib
import json
from pathlib import Path
from .boss_health import validate_sample
from .encounter_end import BossEndObserver
from .live import ACCOUNT, ENTITY

POINTER = "logs_research/yylogs_imported/current_health_record.json"
MAX_BYTES = 16*1024*1024


def checked_bytes(path, limit=MAX_BYTES):
    if path.stat().st_size > limit:
        raise ValueError("import exceeds size limit")
    return path.read_bytes()


def load_health_import(workspace):
    root=Path(workspace).resolve()
    pointer=json.loads(checked_bytes(root/POINTER,65536).decode("utf-8-sig"))
    manifest_path=(root/pointer["manifest"]).resolve()
    if not manifest_path.is_relative_to((root/"logs_research/yylogs_imported").resolve()):
        raise ValueError("health import path outside import directory")
    raw=checked_bytes(manifest_path,65536)
    if hashlib.sha256(raw).hexdigest()!=pointer["manifest_sha256"]:
        raise ValueError("import manifest hash mismatch")
    manifest=json.loads(raw)
    if (manifest.get("schema")!=1 or manifest.get("record_kind")!="saved_boss_health_only"
            or manifest.get("account")!=ACCOUNT or manifest.get("entity")!=ENTITY
            or type(manifest.get("dungeon_sid")) is not int):
        raise ValueError("health import account/PVE scope mismatch")
    payload={}
    for name in ("health_samples.jsonl","encounter_status.json","verification.json"):
        data=checked_bytes(manifest_path.parent/name)
        if hashlib.sha256(data).hexdigest()!=manifest["files"][name]:
            raise ValueError("health import payload hash mismatch: "+name)
        payload[name]=data
    samples=[json.loads(line) for line in payload["health_samples.jsonl"].splitlines()]
    state=json.loads(payload["encounter_status.json"])
    verification=json.loads(payload["verification.json"])
    if not samples or len(samples)>10000 or len(samples)!=manifest["original_samples"]:
        raise ValueError("health import sample count mismatch")
    if any(state.get(k)!=manifest[k] for k in ("account","entity","dungeon_sid")):
        raise ValueError("health status scope mismatch")
    if (state.get("state")!="finished" or state.get("provenance")!="saved_health_replay"
            or state.get("recording_kind")!="boss_health_only_not_complete_combat_log"
            or state.get("boss_health_window_complete") is not True
            or state.get("complete") is not False or state.get("kill_verified") is not False
            or state.get("dungeon_complete_verified") is not False
            or state.get("members")!={} or state.get("skill_details")!={}):
        raise ValueError("not a completed health-only observation")
    if (verification.get("source_hashes",{}).get("boss_health_samples.jsonl")
            !=hashlib.sha256(payload["health_samples.jsonl"]).hexdigest()):
        raise ValueError("raw observations do not match replay evidence")
    scope=state["observation_scope"]
    observer=BossEndObserver(scope)
    start=None; prior=None; first_end=None; final=None; confirmed_index=None
    for i,sample in enumerate(samples):
        validate_sample(sample)
        if sample["dungeon_sid"]!=manifest["dungeon_sid"]:
            raise ValueError("mixed PVE SIDs")
        if (start is None and prior and prior["hp"]==sample["hp_max"]
                and sample["hp"]<sample["hp_max"]):
            gap=(datetime.fromisoformat(sample["timestamp"])-datetime.fromisoformat(prior["timestamp"])).total_seconds()
            if 0<gap<=2.5:
                start={"lower":prior["timestamp"],"upper":sample["timestamp"]}
        final=observer.observe(sample,recording_started=start is not None)
        if final.get("boss_end_observed") and first_end is None:
            first_end=final;confirmed_index=i+1
        prior=sample
    if not start or first_end is None or not final.get("boss_end_observed"):
        raise ValueError("saved observations do not independently close health window")
    for key in ("lower","upper"):
        if state["start"][key]!=start[key] or state["end"][key]!=first_end["candidate"][key]:
            raise ValueError("saved health boundaries do not match observed evidence")
    if state["end"]["confirmed_at"]!=first_end["confirmed_at"] or state["samples"]!=confirmed_index:
        raise ValueError("saved death confirmation mismatch")
    dt=lambda x:datetime.fromisoformat(x)
    origin=dt(start["lower"])
    points=[]
    for i,s in enumerate(samples):
        if dt(s["timestamp"])<origin:continue
        p={"sample":i+1,"elapsed":(dt(s["timestamp"])-origin).total_seconds(),
           "timestamp":s["timestamp"],"hp":s["hp"],"hp_max":s["hp_max"],
           "dead_state":(s.get("death_properties") or {}).get("dead_state")}
        points.append(p)
    end=state["end"]
    return {"state":state,"manifest":manifest,"points":points,
            "plot_points":[p for p in points if p["timestamp"]<=end["upper"]],
            "original_samples":len(samples),"dead_samples":final["confirmed_dead_samples"],
            "duration_lower":(dt(end["lower"])-dt(start["upper"])).total_seconds(),
            "duration_upper":(dt(end["upper"])-dt(start["lower"])).total_seconds(),
            "manifest_path":str(manifest_path)}
