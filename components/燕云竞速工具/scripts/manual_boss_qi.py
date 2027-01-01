"""Optional Qi channel inside an explicitly user-started Boss observation.

Uses the existing handle with independent read limits. Qi failures never change
the HP boundary or stop the damage/Buff channels. Importing starts no work.
"""
from datetime import datetime
from pathlib import Path
import time

from probe_process_readonly import ProbeFailure
import watch_readonly_boss_health as health
from watch_readonly_boss_qi import QiCandidateJournal, READ_RACES
from yylogs.manual_recording import atomic_json

MAX_POLLS = 1450
SAMPLE_CALLS = 4096
SAMPLE_BYTES = 512 * 1024
QI_READ_RETRY_DELAY_SECONDS = .05


class QiReadSession(health.c.PveSession):
    def __init__(self, api, handle, report):
        super().__init__(api, handle, report, max_calls=SAMPLE_CALLS, max_bytes=SAMPLE_BYTES)
        self.deadline = time.monotonic() + .75

    def read(self, address, size):
        if time.monotonic() >= self.deadline:
            raise ProbeFailure("boss_qi_poll_deadline")
        return super().read(address, size)


class ManualBossQiJournal:
    def __init__(self, folder, initial, *, game_pid, creation_ticks, own_entity_id):
        self.folder = Path(folder)
        self.initial = initial
        self.own_entity_id = own_entity_id
        self.journal = QiCandidateJournal(folder, initial, game_pid=game_pid,
                                          creation_ticks=creation_ticks, max_samples=MAX_POLLS)
        self.polls = 0
        self.gaps = []
        self.disabled = False
        self.retry_attempts = 0
        self.retry_recovered = 0
        self._poll_retry_attempts = 0

    def _read_sample_with_retry(self, session, base, pe):
        for attempt in range(2):
            try:
                current = health.w.inspect_current(session, base, pe, self.own_entity_id)
                sample = health.read_live_boss_sample(
                    session, current, base, selected_id=self.initial["target_id"],
                    expected_scene=self.initial["space_id"],
                    expected_sid=self.initial["dungeon_sid"],
                    inspect_death_contract=False, inspect_qi_candidates=True)
                if attempt:
                    self.retry_recovered += 1
                    sample = {**sample, "same_poll_retry_recovered": True}
                return sample
            except ProbeFailure as exc:
                if attempt or exc.operation not in READ_RACES:
                    raise
                self.retry_attempts += 1
                self._poll_retry_attempts = 1
                time.sleep(QI_READ_RETRY_DELAY_SECONDS)
        raise AssertionError("bounded Boss qi sample retry exhausted")

    def observe(self, api, handle, base, pe):
        if self.disabled:
            return
        self._poll_retry_attempts = 0
        local = {"read_calls_attempted": 0, "requested_bytes": 0, "bytes_transferred": 0}
        try:
            if self.polls >= MAX_POLLS:
                raise ValueError("boss_qi_poll_budget")
            self.polls += 1
            session = QiReadSession(api, handle, local)
            sample = self._read_sample_with_retry(session, base, pe)
            self.journal.feed(sample)
        except (ProbeFailure, ValueError, OSError, KeyError, TypeError) as exc:
            reason = getattr(exc, "operation", str(exc))
            self.gaps.append({"timestamp": datetime.now().astimezone().isoformat(),
                              "operation": reason, "values_filled": False,
                              "same_poll_retry_attempted": bool(self._poll_retry_attempts),
                              "same_poll_retry_attempts": self._poll_retry_attempts})
            atomic_json(self.folder / "boss_qi_read_gaps.json", {"gaps": self.gaps})
            # A torn value/group is not a scope failure. Discard this poll and
            # revalidate the complete identity and property path on the next.
            if reason not in READ_RACES and reason != "boss_qi_poll_deadline":
                self.disabled = True
                self.close("qi_channel_disabled:" + reason)

    def close(self, reason="manual_capture_stopped"):
        self.journal.close(reason, same_poll_retry_attempts=self.retry_attempts,
                           same_poll_retry_recovered=self.retry_recovered)
