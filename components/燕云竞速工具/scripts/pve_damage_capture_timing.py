"""Finite host-only timing for a separately allowlisted training diagnostic.
No process/game access. Does not synthesize, sum, or reinterpret damage events.
Ordinary capture duration remains <=30 seconds. Opt-in training may wait up to
30 seconds for the first candidate, then retain 15 seconds, <=45 seconds total.
"""
class TrainingFirstHitWindow:
    def __init__(self,wait_seconds,tail_seconds):
        if type(wait_seconds) is not int or not 1<=wait_seconds<=30:
            raise ValueError('training_first_hit_wait_bound')
        if type(tail_seconds) is not int or tail_seconds!=15:
            raise ValueError('training_first_hit_tail_bound')
        self.wait_seconds=wait_seconds
        self.tail_seconds=tail_seconds
        self.armed_at=None
        self.first_candidate_at=None
    def arm(self,now):
        if self.armed_at is not None:raise ValueError('training_window_already_armed')
        self.armed_at=now
    def deadline(self):
        if self.armed_at is None:raise ValueError('training_window_not_armed')
        if self.first_candidate_at is None:return self.armed_at+self.wait_seconds
        return min(self.armed_at+self.wait_seconds+self.tail_seconds,self.first_candidate_at+self.tail_seconds)
    def observe_candidate(self,now):
        if self.armed_at is None or now<self.armed_at or now>=self.deadline():return False
        if self.first_candidate_at is None:self.first_candidate_at=now
        return True
    def remaining(self,now):return max(0,self.deadline()-now)
    def snapshot(self):
        return dict(mode='training_first_candidate_then_fixed_tail',wait_for_first_candidate_seconds=self.wait_seconds,
            tail_after_first_candidate_seconds=self.tail_seconds,maximum_total_seconds=self.wait_seconds+self.tail_seconds,
            first_candidate_seen=self.first_candidate_at is not None,
            first_candidate_after_arm_seconds=None if self.first_candidate_at is None else self.first_candidate_at-self.armed_at,
            scheduled_stop_after_arm_seconds=None if self.armed_at is None else self.deadline()-self.armed_at,
            timer_trigger_is_candidate_not_verified_hit=True)

def validate_tail_config(config,armed,training_scope,bind_receiver):
    tail=config.get('training_first_hit_tail_seconds',0)
    if type(tail) is not int or tail not in (0,15):raise ValueError('training_first_hit_tail_config')
    if tail and (armed is not True or training_scope is None or bind_receiver is not True or config.get('preflight_only') is True):
        raise ValueError('training_first_hit_tail_requires_armed_training_receiver')
    return tail


class TrainingSustainedWindow(TrainingFirstHitWindow):
    """Opt-in fixed60s after first candidate; never an inferred boss-death signal."""
    def __init__(self,wait_seconds,record_seconds):
        if type(record_seconds) is not int or record_seconds!=60:
            raise ValueError('training_sustained_record_bound')
        super().__init__(wait_seconds,15)
        self.tail_seconds=record_seconds
    def snapshot(self):
        result=super().snapshot()
        result.update(mode='training_first_candidate_then_fixed_sustained_record',
            encounter_end_semantics_verified=False,inactivity_used_as_encounter_end=False)
        return result

def validate_sustained_config(config,armed,training_scope,bind_receiver):
    seconds=config.get('training_sustained_record_seconds',0)
    if type(seconds) is not int or seconds not in (0,60):
        raise ValueError('training_sustained_config')
    if seconds and (armed is not True or training_scope is None or bind_receiver is not True
        or config.get('preflight_only') is True or config.get('training_first_hit_tail_seconds',0)!=0
        or not isinstance(training_scope,dict) or training_scope.get('kind')!='training_dummy_probe'
        or not isinstance(training_scope.get('participant_scope'),dict)
        or training_scope['participant_scope'].get('kind')!='two_player_training_probe'):
        raise ValueError('training_sustained_requires_exact_two_source_training')
    return seconds


class TrainingManualWindow:
    """Operator-controlled finite training window. No30s first-hit timeout."""
    def __init__(self,max_seconds):
        if type(max_seconds) is not int or max_seconds!=600:
            raise ValueError('training_manual_max_bound')
        self.max_seconds=max_seconds
        self.armed_at=None
        self.first_candidate_at=None
    def arm(self,now):
        if self.armed_at is not None:raise ValueError('training_window_already_armed')
        self.armed_at=now
    def deadline(self):
        if self.armed_at is None:raise ValueError('training_window_not_armed')
        return self.armed_at+self.max_seconds
    def observe_candidate(self,now):
        if self.armed_at is None or now<self.armed_at or now>=self.deadline():return False
        if self.first_candidate_at is None:self.first_candidate_at=now
        return True
    def remaining(self,now):return max(0,self.deadline()-now)
    def snapshot(self):
        return dict(mode='training_operator_stop_with_fixed_safety_cap',maximum_total_seconds=self.max_seconds,
            waiting_for_operator_stop=True,first_candidate_seen=self.first_candidate_at is not None,
            first_candidate_after_arm_seconds=None if self.first_candidate_at is None else self.first_candidate_at-self.armed_at,
            scheduled_stop_after_arm_seconds=self.max_seconds,encounter_end_semantics_verified=False,
            inactivity_used_as_encounter_end=False,initial_first_candidate_timeout_seconds=None)

def validate_manual_config(config,armed,training_scope,bind_receiver):
    seconds=config.get('training_manual_stop_max_seconds',0)
    if type(seconds) is not int or seconds not in (0,600):raise ValueError('training_manual_config')
    if seconds and (armed is not True or bind_receiver is not True or config.get('preflight_only') is True
        or config.get('training_first_hit_tail_seconds',0)!=0 or config.get('training_sustained_record_seconds',0)!=0
        or not isinstance(training_scope,dict) or training_scope.get('kind')!='training_dummy_probe'
        or not isinstance(training_scope.get('participant_scope'),dict)
        or training_scope['participant_scope'].get('kind')!='two_player_training_probe'):
        raise ValueError('training_manual_requires_exact_two_source_training')
    return seconds

def manual_stop_requested(folder):
    from pathlib import Path
    p=Path(folder)/'stop.request'
    if not p.exists():return False
    if p.stat().st_size>32 or p.read_text(encoding='utf-8-sig').strip()!='stop':
        raise ValueError('invalid_manual_stop_request')
    return True
