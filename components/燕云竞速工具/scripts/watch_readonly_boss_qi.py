"""Explicit finite Boss resource diagnostic. Imports never access the game.

Preserves raw DynamicAttr candidates, including rises, with no chart inference.
The launcher must supply a fresh process/scope configuration after user readiness.
"""
from datetime import datetime
from pathlib import Path
import argparse
import hashlib
import json
import math
import os
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT)]
import watch_readonly_boss_health as health
from pve_npc_attribute_semantics import read_live_boss_sample
from yylogs.manual_recording import atomic_json
from yylogs.runtime_scope import require_pve_sid

MAX_SECONDS = 90
INTERVAL = .5
MAX_SAMPLES = 181
READ_RACES = frozenset({
    "native_named_property_value_changed",
    "native_named_property_key_changed", "native_named_property_group_changed",
    "live_boss_path_changed", "qi_fallback_group_changed",
})


def validate_config(config, now=None):
    if config.get("collect_boss_qi_candidates") is not True:
        raise ValueError("explicit Boss qi diagnostic configuration required")
    seconds = config.get("watch_seconds")
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or not 1 <= seconds <= MAX_SECONDS:
        raise ValueError("finite Boss qi duration required")
    for key in ("game_pid", "game_creation_native_utc_ticks"):
        value = config.get(key)
        if type(value) not in (int, str) or not str(value).isdigit() or int(value) <= 0:
            raise ValueError("fresh Boss qi process identity required")
    if type(config["game_pid"]) is not int:
        raise ValueError("invalid Boss qi process ID")
    if type(config["game_creation_native_utc_ticks"]) is not str:
        raise ValueError("Boss qi creation ticks must retain exact decimal representation")
    stamp = datetime.fromisoformat(config["prepared_at"])
    now = now or datetime.now().astimezone()
    if stamp.utcoffset() is None or not 0 <= (now-stamp).total_seconds() <= 120:
        raise ValueError("Boss qi configuration is stale")
    require_pve_sid(config.get("pve_sid"))
    if (config.get("require_unique_scene_boss") is not True
            or config.get("inspect_live_boss_sample") is not True
            or not isinstance(config.get("expected_entity_id"), str)
            or not config["expected_entity_id"].strip()):
        raise ValueError("same-session Boss qi scope required")
    return seconds


class QiCandidateJournal:
    """Append-only diagnostic; unknown values remain null, never zero-filled."""
    def __init__(self, directory, initial, *, game_pid, creation_ticks, max_samples=MAX_SAMPLES):
        health_sample_identity(initial)
        if type(max_samples) is not int or not 1 <= max_samples <= 1500:
            raise ValueError("finite Boss qi sample limit required")
        self.max_samples = max_samples
        self.directory = Path(directory)
        self.scope = {key: initial[key] for key in ("target_id", "space_id", "dungeon_sid")}
        self.scope.update(game_pid=game_pid, process_creation_ticks=int(creation_ticks))
        self.last_time = None
        self.count = 0
        self.valid_count = 0
        self.closed = False
        self.digest = hashlib.sha256()
        self.stream = (self.directory / "boss_qi_candidates.jsonl").open("x", encoding="utf-8", newline="\n")

    def feed(self, sample):
        health_sample_identity(sample)
        if self.closed or self.count >= self.max_samples:
            raise ValueError("Boss qi journal closed or sample limit reached")
        if any(sample[key] != self.scope[key] for key in ("target_id", "space_id", "dungeon_sid")):
            raise ValueError("Boss qi observation identity changed")
        stamp = datetime.fromisoformat(sample["timestamp"])
        if stamp.utcoffset() is None or (self.last_time and stamp <= self.last_time):
            raise ValueError("invalid Boss qi sample time")
        candidate = sample.get("qi_resource_candidate")
        if not isinstance(candidate, dict):
            raise ValueError("missing Boss qi diagnostic fields")
        row = {"schema": 1, "kind": "boss_qi_raw_candidate_not_validated",
               "scope": self.scope, "timestamp": sample["timestamp"], "hp": sample["hp"],
               "hp_max": sample["hp_max"], "resource": candidate,
               "read_started_at": sample.get("qi_read_started_at"),
               "game_function_called": False, "poll_interval_seconds": INTERVAL}
        if sample.get("same_poll_retry_recovered") is True:
            row["same_poll_retry_recovered"] = True
        text = json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n"
        self.stream.write(text)
        self.stream.flush()
        self.digest.update(text.encode("utf-8"))
        self.count += 1
        self.valid_count += candidate.get("numeric_range_consistent") is True
        self.last_time = stamp

    def close(self, reason, *, same_poll_retry_attempts=0, same_poll_retry_recovered=0):
        if self.closed:
            return
        self.closed = True
        try:
            self.stream.flush()
            os.fsync(self.stream.fileno())
        finally:
            self.stream.close()
        atomic_json(self.directory / "boss_qi_candidate_status.json", {
            "schema": 1, "scope": self.scope, "samples": self.count,
            "range_consistent_samples": self.valid_count, "reason": reason,
            "journal_sha256": self.digest.hexdigest(), "semantics_verified": False,
            "complete_curve_verified": False, "live_validated": False,
            "missing_samples_filled": False, "game_function_called": False,
            "same_poll_retry_attempts": same_poll_retry_attempts,
            "same_poll_retry_recovered": same_poll_retry_recovered,
        })


def health_sample_identity(sample):
    from yylogs.boss_health import validate_sample
    validate_sample(sample)


def watch(api, handle, base, pe, ctx, report, config, directory, seconds):
    initial = report["live_boss_sample"]
    journal = QiCandidateJournal(directory, initial, game_pid=config["game_pid"],
                                 creation_ticks=config["game_creation_native_utc_ticks"])
    total = {"read_calls_attempted": 0, "requested_bytes": 0, "bytes_transferred": 0}
    began = time.monotonic()
    reason = "finite_qi_diagnostic_expired"
    gaps = []
    try:
        while time.monotonic()-began < seconds:
            if (directory / "STOP").exists():
                reason = "operator_stop_file"
                break
            if health.preflight.identity.creation_ticks(api, handle) != config["game_creation_native_utc_ticks"]:
                raise ValueError("Boss qi process identity changed")
            local = {"read_calls_attempted": 0, "requested_bytes": 0, "bytes_transferred": 0}
            try:
                session = health.Session(api, handle, local, total)
                current = health.w.inspect_current(session, base, pe, config["expected_entity_id"])
                sample = read_live_boss_sample(
                    session, current, base, selected_id=initial["target_id"],
                    expected_scene=initial["space_id"], expected_sid=initial["dungeon_sid"],
                    inspect_qi_candidates=True)
                targets = local.pop("qi_fallback_type_targets", None)
                if targets is not None:
                    report["qi_fallback_type_targets"] = targets
                journal.feed(sample)
                atomic_json(directory / "boss_qi_live_status.json", {
                    "state": "reading", "scope": journal.scope, "samples": journal.count,
                    "range_consistent_samples": journal.valid_count,
                    "timestamp": sample["timestamp"],
                    "current": sample["qi_resource_candidate"].get("current"),
                    "maximum": sample["qi_resource_candidate"].get("maximum"),
                    "hp": sample["hp"], "hp_max": sample["hp_max"],
                    "watch_seconds": seconds, "joint_capture_started": False,
                    "read_gap_count": len(gaps),
                })
            except health.c.ProbeFailure as exc:
                if not journal.count or exc.operation not in READ_RACES:
                    raise
                gaps.append({"timestamp": datetime.now().astimezone().isoformat(),
                             "operation": exc.operation, "values_filled": False})
                atomic_json(directory / "boss_qi_read_gaps.json", {"gaps": gaps})
            finally:
                for key in total:
                    total[key] += local[key]
            time.sleep(INTERVAL)
        return {"status": reason, "samples": journal.count, "read_gaps": gaps, **total}
    except Exception as exc:
        reason = "qi_diagnostic_failed:" + getattr(exc, "operation", type(exc).__name__)
        raise
    finally:
        journal.close(reason)
        atomic_json(directory / "boss_qi_live_status.json", {
            "state": "stopped", "scope": journal.scope, "samples": journal.count,
            "reason": reason, "joint_capture_started": False,
            "read_gap_count": len(gaps),
        })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    config = json.loads(args.config.read_text("utf-8-sig"))
    seconds = validate_config(config)
    # No reuse of capture directories or previously saved process/actor IDs.
    args.out.mkdir(parents=True, exist_ok=False)
    pe = health.c.common.PE(Path(config["game_root"]) / "Engine/Binaries/Win64r/yysls.exe")
    plan = health.preflight.identity.load_plan()
    if hashlib.sha256(pe.data).hexdigest() != plan["selected_image_sha256"]:
        raise ValueError("Boss qi diagnostic image changed")
    result = health.execute_once(config["game_pid"], config["game_root"],
        probe_fn=lambda pid, root: health.preflight.collect(pid, root, pe, config, plan,
            on_verified=lambda api, handle, base, pe, ctx, report:
                watch(api, handle, base, pe, ctx, report, config, args.out, seconds)))
    atomic_json(args.out / "probe_result.json", result)
    print(json.dumps({"status": result["status"], "output": str(args.out),
                      "qi_semantics_verified": False}, ensure_ascii=False))
    return 0 if result["status"] == health.preflight.SUCCESS else 2


if __name__ == "__main__":
    raise SystemExit(main())
