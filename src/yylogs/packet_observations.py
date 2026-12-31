"""Packet lifecycle display with explicit character selection and provenance."""
from yylogs.game_names import apply_label
from yylogs.packet_records import number, timestamp

BLOOD_SACRIFICE_ID = 1870156


def _blood_progress(state, row, at):
    """Confirm an in-lifetime heal for this exact recipient and application."""
    remaining = row.get('resourceChangeRemaining')
    qualified = row.get('resourceChangeSuccess')
    if (not state.get('buffInstanceHash')
            or state.get('rawStartTimestamp') != row.get('rawStartTimestamp')
            or state.get('sourceActorHash') != row.get('sourceActorHash')
            or row.get('resourceChangeResource') != -2
            or not number(remaining) or qualified is not (remaining == 0)
            or not state.get('_blood_started', at) <= at < state.get('_blood_expires', at)):
        return False
    if qualified:
        state.setdefault('_blood_qualified', at)
        state.setdefault('_blood_qualified_record', row.get('transportRecordOrdinal'))
    else:
        state.setdefault('_blood_pending', at)
    return True


def buff_tracks(snapshot, selected=None, *, include_members=False, apply_names=True):
    origin, end = timestamp(snapshot['start']), timestamp(snapshot['end'])
    opened, tracks = {}, {}
    def close(key, stop, censored=False):
        state=opened.pop(key, None)
        if not state:return
        row,start=state
        if row.get('_blood_expires') is not None and row['_blood_expires'] < stop:
            stop, censored = row['_blood_expires'], True
        boss=row['targetActorHash'] in snapshot['boss_ids']
        channel='packet_boss' if boss else 'packet_self'
        buff=row['buffNo'];identity=(row['targetActorHash'],buff)
        track=tracks.setdefault(identity,{'key':':'.join(map(str,identity)), 'buff_no':buff,
            'channel':channel,'category':'boss_debuff' if boss else 'self_buff',
            'target_entity_id':row['targetActorHash'],'segments':[], 'name':None,
            'provenance':'LQ decoded packet lifecycle; attribution unverified'})
        segment={'start_ms':start-origin,'end_ms':max(start,stop)-origin,
            'observed_span_ms':max(0,stop-start),'mode':'packet_state','channel':channel,
            'source_entity_id':row.get('sourceActorHash'),'source_status':'reported',
            'left_censored':bool(row.get('initial')),'right_censored':censored,
            'close_reason':'capture_end_unverified' if censored else 'packet_lifecycle_change',
            'fields':{'level':row.get('level'),'charge_level':row.get('charge_level')},
            'instance_id':row.get('buffInstanceHash'),
            'change_kind':row.get('_display_change','applied'),
            'previous_source_entity_id':row.get('_previous_source'),
            'transport_record_ordinal':row.get('transportRecordOrdinal'),
            'raw_start_timestamp':row.get('rawStartTimestamp')}
        for source, dest in (('_blood_pending', 'healing_pending_ms'), ('_blood_qualified', 'healing_qualified_ms')):
            when = row.get(source)
            # A success can precede a removal/refresh at the same timestamp.
            # Retain the evidence for treatment details even without a green span.
            if when is not None and (when < stop or (source == '_blood_qualified' and start < stop == when)):
                segment[dest] = when - origin
        if '_blood_application' in row:
            segment.update(blood_application=row['_blood_application'],
                           blood_start_ms=row['_blood_started'] - origin,
                           blood_start_observed=row['_blood_start_observed'],
                           blood_start_record=row['_blood_start_record'])
            if 'healing_qualified_ms' in segment:
                segment['healing_qualified_record'] = row.get('_blood_qualified_record')
        track['segments'].append(segment)
    ordered = sorted(snapshot['buffs'],key=lambda item:(timestamp(item['observedAt']),item.get('transportRecordOrdinal') or 0))
    for sequence, row in enumerate(ordered):
        target=row['targetActorHash']
        at=timestamp(row['observedAt'])
        if not origin<=at<end:continue
        if row.get('kind') == 'invalidation':
            for opened_key in list(opened):
                if target is None or opened_key[0] == target:close(opened_key,at)
            continue
        if target not in snapshot['boss_ids'] and target!=selected and not include_members:continue
        key=(target,row.get('buffInstanceHash') or row['buffNo'])
        kind=row.get('kind')
        if kind in ('remove_candidate','remove','scope_lost','unavailable'):
            close(key,at);continue
        if kind not in ('snapshot','apply_candidate','update','field_patch'):continue
        change='applied';previous=None
        blood = row.get('buffNo') == BLOOD_SACRIFICE_ID
        before, begun = opened.get(key, (None, at))
        resource = blood and kind == 'field_patch' and (
            row.get('resourceChangeObserved') is True
            or ('resourceChangeObserved' not in row and type(row.get('resourceChangeSuccess')) is bool))
        if resource and not row.get('initial'):
            # Old records lack the explicit origin flag but did retain strict
            # resource evidence. Its timing cannot create or refresh a Buff.
            if before and before['buffNo'] == BLOOD_SACRIFICE_ID:
                _blood_progress(before, row, at)
            continue
        if (blood and kind == 'field_patch' and not row.get('initial')
                and (not before or before['buffNo'] != BLOOD_SACRIFICE_ID
                     or (at >= before.get('_blood_expires', end)
                         and row.get('rawStartTimestamp') == before.get('rawStartTimestamp')))):
            continue
        if key in opened:
            previous=before.get('sourceActorHash')
            if (kind != 'apply_candidate' and not row.get('sourceChanged')
                    and (before['buffNo'],before.get('sourceActorHash'),before.get('charge_level'),before.get('level'),before.get('rawStartTimestamp')) == (row['buffNo'],row.get('sourceActorHash'),row.get('charge_level'),row.get('level'),row.get('rawStartTimestamp'))):
                if blood and number(row.get('durationSeconds')):
                    before['_blood_expires'] = before['_blood_started'] + row['durationSeconds'] * 1000
                continue
            change='handoff' if previous != row.get('sourceActorHash') else 'refresh' if kind=='apply_candidate' or before.get('rawStartTimestamp')!=row.get('rawStartTimestamp') else 'state-update'
            close(key,at)
        state={**row,'_display_change':change,'_previous_source':previous}
        if blood:
            same_generation = (before and before['buffNo'] == BLOOD_SACRIFICE_ID and
                change == 'state-update' and at < before.get('_blood_expires', end))
            started = before.get('_blood_started', begun) if same_generation else at
            state['_blood_started'] = started
            state['_blood_application'] = sequence
            previous_clock = (before.get('rawStartTimestamp')
                              if before and before['buffNo'] == BLOOD_SACRIFICE_ID else None)
            clock = row.get('rawStartTimestamp')
            state['_blood_start_observed'] = (not row.get('initial') and
                (kind == 'apply_candidate' or
                 (kind in ('update', 'field_patch') and
                  number(previous_clock) and number(clock) and previous_clock != clock)))
            state['_blood_start_record'] = row.get('transportRecordOrdinal')
            if number(row.get('durationSeconds')):
                state['_blood_expires'] = started + row['durationSeconds'] * 1000
            if same_generation:
                for name in ('_blood_application', '_blood_start_observed', '_blood_start_record',
                             '_blood_pending', '_blood_qualified', '_blood_qualified_record'):
                    if name in before:
                        state[name] = before[name]
                if '_blood_expires' in before:
                    state.setdefault('_blood_expires', before['_blood_expires'])
            if row.get('initial'):
                # The saved record can seed an already-observed pre-pull Buff.
                _blood_progress(state, row, at)
        opened[key]=(state,at)
    for key in list(opened):close(key,end,True)
    result=[]
    for track in tracks.values():
        if apply_names:
            apply_label(track,'buff',track['buff_no'])
        result.append(track)
    return result


def umbrella_relay(report):
    """Per-recipient observed 霖 windows; a change of source never stacks time."""
    from collections import defaultdict
    from bisect import bisect_left, bisect_right
    timeline = report.get('buff_timeline') or {}
    if report.get('capture_backend') != 'packet':
        return {}
    tracks = [tr for tr in timeline.get('tracks') or () if tr.get('buff_no') == 1058032]
    if not tracks:
        return {}
    members = {m['id'] for m in report.get('members', ())}
    duration = timeline.get('duration_ms')
    if not number(duration) or duration <= 0:
        return {}
    snapshot = timeline.get('packet_snapshot') or {}
    nominal, removed = {}, set()
    origin = timestamp(snapshot['start']) if snapshot.get('start') else None
    for event in snapshot.get('buffs') or ():
        if event.get('buffNo') != 1058032:
            continue
        target = event.get('targetActorHash')
        key = target, event.get('buffInstanceHash')
        if event.get('kind') in ('remove', 'remove_candidate') and origin is not None:
            removed.add((*key, timestamp(event['observedAt']) - origin))
        elif number(event.get('durationSeconds')) and event['durationSeconds'] > 0:
            nominal[(*key, event.get('transportRecordOrdinal'))] = event['durationSeconds'] * 1000
    by_target, by_source = defaultdict(list), defaultdict(list)
    for track in tracks:
        target = track.get('target_entity_id')
        if target not in members:
            continue
        rows = by_target[target]
        for seg in sorted(track['segments'], key=lambda s: (s['start_ms'], s.get('transport_record_ordinal') or 0)):
            begin, stop = max(0, seg['start_ms']), min(duration, seg['end_ms'])
            if stop <= begin:
                continue
            source = seg.get('source_entity_id')
            if source not in members:
                source = None
            instance = seg.get('instance_id')
            if (rows and seg.get('change_kind') == 'state-update' and rows[-1]['source'] == source
                    and rows[-1]['instance'] == instance and rows[-1]['end'] == begin):
                rows[-1].update(end=stop, right=seg.get('right_censored'))
                continue
            observed = not seg.get('left_censored')
            row = dict(start=begin, end=stop, source=source, instance=instance,
                       left=not observed, right=seg.get('right_censored'),
                       kind=seg.get('change_kind'), previous=seg.get('previous_source_entity_id'),
                       nominal=nominal.get((target, instance, seg.get('transport_record_ordinal'))))
            rows.append(row)
            if observed and source:
                by_source[source].append((begin, target))
    # Group only applications of the same source in the same short reception
    # window. This number is observed recipients, never a raid-wide uptime.
    starts = {}
    for source, values in by_source.items():
        values.sort(key=lambda v: v[0])
        starts[source] = [v[0] for v in values]
    result = {}
    for target, rows in by_target.items():
        if not rows:
            continue
        covered, until, switches, early = 0, 0, 0, 0
        previous = None
        for row in rows:
            begin, stop, source = row['start'], row['end'], row['source']
            covered += max(0, stop - max(until, begin))
            until = max(until, stop)
            if source and not row['left']:
                times = starts[source]
                group = by_source[source][bisect_left(times, begin-350):bisect_right(times, begin+350)]
                row['received'] = len({actor for _, actor in group})
            state = '开场已在' if row['left'] else '首次观测' if not previous else '重新生效'
            if previous and not row['left'] and not previous['right']:
                gap = begin - previous['end']
                if (row['kind'] == 'handoff' and source and previous['source'] and
                        previous['source'] == row['previous'] and previous['source'] != source and
                        gap == 0 and previous['instance'] == row['instance']):
                    switches += 1
                    state = '换人接上'
                    if previous['nominal'] and not previous['left']:
                        left = previous['nominal'] - (begin - previous['start'])
                        # Suppress tiny differences due to delivery jitter.
                        if left > 250:
                            early += 1
                            row['early_ms'] = left
                            state = f'提前 {left/1000:.1f} 秒接替'
                elif row['kind'] == 'refresh' and source and previous['source'] == source:
                    state = '同人刷新'
                elif gap > 250 and (target, previous['instance'], previous['end']) in removed:
                    row['gap_ms'] = gap
                    state = f'空档 {gap/1000:.1f} 秒'
                elif 0 <= gap <= 250:
                    state = '连续生效'
            row['note'] = state
            previous = row
        result[target] = dict(rows=rows, coverage=covered/duration, covered_ms=covered,
                              switches=switches, early=early,
                              providers=len({r['source'] for r in rows if r['source']}))
    return result


def member_buff_display_tracks(tracks):
    """Coalesce unchanged same-caster refreshes for the teammate Buff tab only."""
    displayed=[]
    for track in tracks:
        if track.get('channel')!='packet_self':
            displayed.append(track);continue
        item={**track,'segments':[]}
        ordered=sorted(track.get('segments',[]),key=lambda seg:(
            seg.get('start_ms',0),seg.get('transport_record_ordinal') or 0))
        for raw in ordered:
            if not isinstance(raw,dict):continue
            segment={**raw}
            fields=segment.get('fields') or {}
            # `level` is the Buff rank, not the live layer count. Only the
            # observed charge_level can create a visible stack boundary.
            stack=fields.get('charge_level')
            if type(stack) not in (int,float) or stack<0:
                stack=None
            segment['_display_stack_signature']=stack
            previous=item['segments'][-1] if item['segments'] else None
            if previous and segment.get('start_ms',0)<previous.get('end_ms',0):
                # The later provider/state supersedes the old one; do not let
                # an overlapping stale instance reappear after it ends.
                previous['end_ms']=segment['start_ms']
                previous['observed_span_ms']=max(0,previous['end_ms']-previous['start_ms'])
                if previous['end_ms']<=previous['start_ms']:
                    item['segments'].pop();previous=item['segments'][-1] if item['segments'] else None
            if (previous and previous.get('end_ms')==segment.get('start_ms') and
                    previous.get('source_entity_id')==segment.get('source_entity_id') and
                    previous.get('_display_stack_signature')==stack):
                previous['end_ms']=max(previous['end_ms'],segment.get('end_ms',previous['end_ms']))
                previous['observed_span_ms']=previous['end_ms']-previous['start_ms']
                previous['right_censored']=segment.get('right_censored',previous.get('right_censored'))
                previous['close_reason']=segment.get('close_reason',previous.get('close_reason'))
            else:
                item['segments'].append(segment)
        for segment in item['segments']:
            segment.pop('_display_stack_signature',None)
        displayed.append(item)
    return displayed


def prepare_packet_self(record,cancelled=lambda:False):
    from yylogs.observation_views import prepare_self_status
    timeline=record['buff_timeline'];snapshot=timeline['packet_snapshot']
    grouped={}
    for track in member_buff_display_tracks(buff_tracks(snapshot,include_members=True)):
        grouped.setdefault(track['target_entity_id'],[]).append(track)
    prepared={}
    for actor in [None]+[member['id'] for member in record['members']]:
        if cancelled():raise InterruptedError()
        view={**timeline,'own_entity_id':actor,'tracks':grouped.get(actor,[])}
        prepared[actor]=prepare_self_status({**record,'buff_timeline':view},cancelled)
    return {'actors':prepared}


def packet_self_page(record,palette,*,prepared=None):
    from yylogs.observation_preferences import own_actor, observation_members
    from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QComboBox
    from yylogs.observation_views import ObservationPage
    prepared=prepared if prepared is not None else prepare_packet_self(record)
    host=QWidget();box=QVBoxLayout(host);box.setContentsMargins(0,10,0,0);box.setSpacing(8)
    row=QHBoxLayout();row.addWidget(QLabel('观测角色'))
    selector=QComboBox();selector.setAccessibleName('选择需要查看 Buff 的角色')
    selector.addItem('请选择观测角色',None)
    own = own_actor(record)
    for member in observation_members(record):
        selector.addItem(member['name'] + (' · 本人' if member['id'] == own else ''),member['id'])
    selector.setCurrentIndex(max(0, selector.findData(own)))
    row.addWidget(selector,1)
    box.addLayout(row)
    host.observation=None
    def change():
        filters = None
        if host.observation:
            filters = host.observation.filters_state()
            box.removeWidget(host.observation)
            host.observation.hide()
            host.observation.deleteLater()
        selected=selector.currentData();data=prepared['actors'][selected]
        copy={**record,'buff_timeline':data['report']}
        host.observation=ObservationPage(copy,palette,'self',prepared=data,
                                         preference_record=record,filters_state=filters)
        box.addWidget(host.observation,1)
    selector.currentIndexChanged.connect(change);change()
    host.actor_selector=selector
    return host


def packet_skill_dialog(report,member_id,metric,parent):
    from yylogs.event_details import EventDialog,event_lines,needs_event_view
    person=next(m for m in report['members'] if m['id']==member_id)
    if needs_event_view(report,person,metric):
        return EventDialog(report,person,metric,event_lines(report,member_id,metric),parent)
    from yylogs.detail_views import SkillDialog
    from PySide6.QtWidgets import QLabel,QFileDialog,QMessageBox
    from yylogs.packet_records import materialize_packet_labels
    materialize_packet_labels(report)
    if metric!='healing':
        dialog=SkillDialog(report,member_id,parent)
        for label in dialog.findChildren(QLabel):label.setText(label.text().replace('Lv.None · ',''))
        return dialog
    import csv
    adapted={**report,'members':[{**member,'damage':member['healing'],'dps':member['hps']} for member in report['members']],
             'skill_details':report['healing_skill_details']}
    class HealingDialog(SkillDialog):
        def export(self):
            file,_=QFileDialog.getSaveFileName(self,'导出治疗技能 CSV','healing_skills.csv','CSV (*.csv)')
            if not file:return
            try:
                with open(file,'w',encoding='utf-8-sig',newline='') as stream:
                    writer=csv.writer(stream);writer.writerow(['技能ID','名称','已归因治疗量','命中次数','HPS','统计口径'])
                    for row in self.detail['rows']:
                        writer.writerow([row['skill_id'],row.get('name'),row['damage'],row.get('hits'),
                            row['damage']/report['duration'],'已分类的采集记录；有效治疗/过量未知'])
            except OSError as exc:QMessageBox.warning(self,'导出失败',str(exc))
    dialog=HealingDialog(adapted,member_id,parent,metric='healing')
    dialog.setWindowTitle(dialog.windowTitle().replace('伤害','治疗'))
    for label in dialog.findChildren(QLabel):
        label.setText(label.text().replace('伤害','治疗').replace('DPS','HPS').replace('Lv.None · ',''))
    for index in range(dialog.table.columnCount()):
        item=dialog.table.horizontalHeaderItem(index)
        if item:item.setText(item.text().replace('伤害','治疗').replace('DPS','HPS'))
    return dialog
