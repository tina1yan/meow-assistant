"""Pure-data bridge for externally verified Boss HP observations.

No process access. A local observation-window ID is NEVER a server fight ID,
a damage event, a skill attribution, or independent kill evidence.
"""
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from uuid import uuid4
from .live import ACCOUNT, ENTITY, SUPPORTED_PVE_SIDS, EncounterRecorder, finite
from .encounter_end import BossEndObserver

SOURCE = "external_readonly_boss_hp_salted_numeric_v1"


def validate_sample(sample):
    if not isinstance(sample, dict):
        raise ValueError("invalid boss health sample")
    if any(sample.get(k) is not True for k in ("boss_identity_verified", "attribute_representation_verified")):
        raise ValueError("unverified boss health")
    sid = sample.get("dungeon_sid")
    if type(sid) is not int or sid not in SUPPORTED_PVE_SIDS:
        raise ValueError("unsupported PVE SID")
    for key in ("space_id", "target_id"):
        if not isinstance(sample.get(key), str) or not sample[key]:
            raise ValueError("missing observation identity")
    if not isinstance(sample.get("timestamp"), str):
        raise ValueError("missing timestamp")
    if datetime.fromisoformat(sample["timestamp"]).utcoffset() is None:
        raise ValueError("timezone required")
    hp, maximum = sample.get("hp"), sample.get("hp_max")
    if not finite(hp) or not finite(maximum) or maximum <= 0 or hp < 0 or hp > maximum:
        raise ValueError("invalid Boss HP")
    if sample.get("game_function_called") is True:
        raise ValueError("not an external read-only observation")


class BossHealthRecorder:
    """One finite health-only window, using the production encounter journal.

    Constructor feeds the initial sample. Call feed only for subsequent samples.
    The caller must supply process identity from its freshly verified handle.
    Saved-journal replay is explicitly labelled and never overwrites live output.
    """
    def __init__(self, directory, initial, *, game_pid, process_creation_ticks,
                 provenance="live_external_readonly", own_entity_id=ENTITY, account=ACCOUNT):
        validate_sample(initial)
        for value in (game_pid, process_creation_ticks):
            if type(value) is not int or value <= 0:
                raise ValueError("invalid process observation identity")
        if provenance not in ("live_external_readonly", "saved_health_replay"):
            raise ValueError("invalid provenance")
        self.scope = {
            "kind": "local_boss_health_window", "session_id": "hp-window:" + uuid4().hex,
            "game_pid": game_pid, "process_creation_ticks": process_creation_ticks,
            **{k: initial[k] for k in ("dungeon_sid", "space_id", "target_id")},
        }
        self.end_observer = BossEndObserver(self.scope)
        self.provenance = provenance
        self.recorder = EncounterRecorder(Path(directory), dungeon_sid=initial["dungeon_sid"], account=account, entity=own_entity_id)
        self.last = None
        self.recorder.state.update(
            recording_kind="boss_health_only_not_complete_combat_log",
            provenance=provenance, observation_scope=deepcopy(self.scope),
            numeric_account_id_verified=False, server_fight_link_verified=False,
            damage_events_available=False, skill_events_available=False,
            buff_sources_available=False, independent_kill_adapter_available=False,
            death_observation="not_yet_verified", dungeon_complete_verified=False,
            boss_end_observed=False, boss_health_window_complete=False,
            end_observation=deepcopy(self.end_observer.status),
        )
        try:
            self.feed(initial)
        except Exception:
            self.recorder.close("initial_health_sample_failed")
            raise

    @property
    def state(self):
        return self.recorder.state

    def feed(self, sample):
        validate_sample(sample)
        if self.recorder.closed or self.recorder.terminal:
            raise ValueError("observation window closed or interrupted")
        if any(sample[k] != self.scope[k] for k in ("dungeon_sid", "space_id", "target_id")):
            self.recorder.interrupt("boss_scene_or_dungeon_changed_not_kill")
            raise ValueError("observation identity changed")
        if self.last and sample["hp_max"] != self.last["hp_max"]:
            self.recorder.interrupt("boss_phase_changed_not_kill")
            raise ValueError("boss phase changed")
        if (self.last and self.state["state"] == "recording"
                and self.last["hp"] < sample["hp_max"] and sample["hp"] == sample["hp_max"]):
            self.recorder.interrupt("boss_returned_to_full_health_requires_new_baseline_not_kill")
            raise ValueError("possible Boss reset requires a new observation window")
        # Never forward candidate combat/death fields or injected damage totals.
        # Only the verified HP path is certified by this adapter.
        health = {
            "schema_verified": True, "boss_identity_verified": True,
            "fight_link_verified": False, "observation_binding_verified": True,
            "observation_scope": deepcopy(self.scope),
            "encounter_id": self.scope["session_id"],
            "encounter_id_kind": "local_observation_window_not_server_fight",
            "source": SOURCE, "hp": sample["hp"], "hp_max": sample["hp_max"],
            "target_id": sample["target_id"], "space_id": sample["space_id"],
            "pre_pull_baseline_verified": sample["hp"] == sample["hp_max"],
        }
        frame = {
            "timestamp": sample["timestamp"], "account": self.recorder.account, "entity": self.recorder.entity,
            **{k: sample[k] for k in ("dungeon_sid", "space_id", "target_id")},
            "target_observed": True, "target_lock_required": False,
            "health_only": True, "provenance": self.provenance,
            "boss_health": health, "cache_link_verified": False,
            "combat_signal_verified": False, "boss_death_verified": False,
            "death_properties": deepcopy(sample.get("death_properties")),
        }
        self.recorder.feed(frame)
        if sample["hp"] == 0:
            self.state.update(death_observation="zero_hp_not_independent_kill_evidence")
            self.recorder.publish()
        self.state["end_observation"] = self.end_observer.observe(
            sample, recording_started=self.state["state"] == "recording")
        end = self.state["end_observation"]
        if end.get("boss_end_observed") is True:
            candidate = end["candidate"]
            # Close only the health observation. This is not a complete combat
            # event stream, server kill receipt, or whole-dungeon clear.
            self.state.update(
                state="finished", boss_end_observed=True,
                boss_health_window_complete=bool(self.state["start_observed"] and not self.state["gaps"]),
                kill_verified=False, complete=False, dungeon_complete_verified=False,
                death_observation="replicated_boss_dead_properties_persisted",
                end={"lower": candidate["lower"], "upper": candidate["upper"],
                     "confirmed_at": end["confirmed_at"], "kind": "boss_health_window_end_not_dungeon_clear",
                     "evidence": deepcopy(candidate)},
                reason="boss_dead_properties_persisted_health_window_closed_not_complete_combat_log",
            )
        self.recorder.publish()
        self.last = deepcopy(sample)

    def close(self, reason="health_observation_ended_without_independent_kill"):
        if not self.recorder.closed:
            self.state["end_observation"] = self.end_observer.stop(self.state["reason"] if self.recorder.terminal else reason)
        self.recorder.close(reason)
