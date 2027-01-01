"""Read-only, allowlisted own-account PVE presentation model. No process access."""
from pathlib import Path
from datetime import datetime
import json,math,hashlib,os
from yylogs.damage_journal import load_journal
from yylogs.timeline import build_timeline
from yylogs.postcombat import POSTCOMBAT,load_postcombat
ACCOUNT_ID="0356083817"
CURRENT="pve_debuff_capture_0356083817_20261024"
PREVIOUS="pve_settlement_0356083817_repeat_20261024"

def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))

def finite(value,label):
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value<0:
        raise ValueError(f"Invalid {label}")
    return value

def normalize(raw,report_id,source_path=None):
    if report_id not in (CURRENT,PREVIOUS):raise ValueError("Unapproved report ID")
    current=report_id==CURRENT
    if current and raw.get("dungeon_sid")!=25:raise ValueError("Unapproved PVE dungeon")
    account=raw.get("account_id",raw.get("user_reported_account_id"))
    if account!=ACCOUNT_ID:raise ValueError("Only the selected account's PVE records are allowed")
    passed=raw.get("all_checks_passed") if current else raw.get("settlement_totals_validated")
    if passed is not True:raise ValueError("Report has not passed settlement validation")
    duration=finite(raw["duration_seconds_cache"],"duration")
    if duration<=0:raise ValueError("Duration must be positive")
    members=[]
    for p in raw["participants"]:
        damage=finite(p["damage"],"damage")
        members.append({"id":p["entity_id"],"name":str(p["nickname"]),"level":int(p["level"]),"local":bool(p["is_current_runtime_entity"]),"damage":damage,"taken":finite(p["damage_taken"],"taken"),"healing":finite(p["healing"],"healing"),"dps":damage/duration,"rdps":None})
    if not members:raise ValueError("No validated participants")
    members.sort(key=lambda p:p["damage"],reverse=True)
    team_damage=sum(p["damage"] for p in members)
    for p in members:p["damage_share"]=p["damage"]/team_damage if team_damage else 0
    buffs=[]
    for b in raw.get("debuffs",[]):
        observations=b.get("observations",[])
        buffs.append({"id":b["buff_no"],"name":b.get("name"),"description":(b.get("detail") or "").replace("#Y","").replace("#E",""),"source":b["fromer_id"],"target":b["owner_id"],"local":bool(b["source_is_local_runtime_entity"]),"count":len(observations),"observations":observations,"first":b.get("first_observed"),"last":b.get("last_observed"),"exact_duration":None})
    buffs.sort(key=lambda b:(not bool(b["name"]),not b["local"],b["id"]))
    timestamp=min((b["first"] for b in buffs if b["first"]),default=raw.get("source_timestamp","2026-10-24T03:59:35+08:00"))
    datetime.fromisoformat(timestamp)
    checks=raw.get("checks",[])
    if any(c.get("passed") is not True for c in checks):raise ValueError("A validation check failed")
    source_hash=None
    if source_path:source_hash=hashlib.sha256(Path(source_path).read_bytes()).hexdigest()
    return {"id":report_id,"account":account,"timestamp":timestamp,"timestamp_kind":"first_npc_observation" if current else "saved_snapshot","dungeon_sid":25,"dungeon_name":None,"duration":duration,"members":members,"team_damage":team_damage,"team_taken":sum(p["taken"] for p in members),"team_healing":sum(p["healing"] for p in members),"team_dps":team_damage/duration,"rdps":None,"rdps_supported":False,"buffs":buffs,"npc_samples":raw.get("npc_samples"),"poll_seconds":raw.get("poll_interval_seconds"),"checks_passed":sum(c.get("passed") is True for c in checks),"checks_total":len(checks),"verified":True,"source_path":str(source_path) if source_path else None,"source_sha256":source_hash,"numeric_account_verified":False,"cache_stat_type":raw.get("cache_stat_type"),"sampled_presence_only":True,"exact_damage_events":False,"record_kind":"saved_pve"}

def enrich_report(report,workspace=None):
    if workspace:
        report['_ui_preferences_path'] = str(Path(workspace) / 'logs_research/ui_preferences.json')
    from yylogs.dungeon_identity import resolve_dungeon_identity
    encounter=resolve_dungeon_identity(report.get('dungeon_sid'),report.get('boss_display_name'),
                                       boss_group_id=report.get('boss_group_id'))
    report['encounter']=encounter
    report['encounter_label']=encounter['label']
    report['dungeon_name']=encounter['dungeon_name']
    report['boss_name']=encounter['boss_name']
    report['boss_order']=encounter['boss_order']
    report.setdefault('timeline',{'available':False,'origin':None,'duration':None,'fight_start_verified':False,'samples':[],'targets':[],'reason':'本场未保存逐次 Boss 观测'})
    report.setdefault('skill_details',{})
    from yylogs.game_names import apply_label
    if report.get('capture_backend') != 'packet':
        for detail in report['skill_details'].values():
            for row in detail.get('rows',[]):apply_label(row,'skill',row.get('skill_id'))
    for buff in report.get('buffs',[]):apply_label(buff,'buff',buff.get('id'))
    report.setdefault('boss_qi',{'available':False,'samples':[],'exhausted_intervals':[],'reason':'预留面板，尚未采集 Boss 真气与气竭状态'})
    members={m['id']:m for m in report['members']}
    for b in report['buffs']:
        source=members.get(b['source']);b['source_label']=source['name'] if source else ('Boss 自身' if b['source']==b['target'] else '未解析实体')
        b['source_is_party_member']=source is not None;b['applications']=None;b['max_stacks']=None;b['coverage']=None
    if workspace and report['id']==CURRENT:
        path=Path(workspace)/'logs_research'/'readonly_pve_target_buffs_0356083817_20261024'/'npc_buff_samples.jsonl'
        if path.exists():
            expected=load_json(Path(report['source_path'])).get('source_files',{}).get('samples',{}).get('sha256')
            if not expected or hashlib.sha256(path.read_bytes()).hexdigest()!=expected:raise ValueError('Sample evidence hash mismatch')
            records=[json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
            report['timeline']=build_timeline(report,records)
    return report

def apply_record_preferences(reports, preferences):
    """Apply saved display names and favorite flags in chronological display order."""
    for report in reports:
        if not isinstance(preferences, dict):
            preferences = {}
        pref = preferences.get(report.get("id"))
        pref = pref if isinstance(pref, dict) else {}
        name = pref.get("name")
        if isinstance(name, str) and name.strip():
            report["display_name"] = name
            report["display_name_is_custom"] = True
        report["favorite"] = pref.get("favorite") is True
    reports.sort(key=lambda r: r.get("timestamp") or "", reverse=True)
    return reports


class Repository:
    def __init__(self,workspace=None,bundle=None):
        self.workspace=Path(workspace) if workspace else None
        self.bundle=Path(bundle) if bundle else Path(__file__).parent/"resources"/"verified_reports.json"
        self._record_detail_cache={}
    @property
    def journal_store(self):
        return self.workspace/"logs_research"/"yylogs_imported"/"damage_reports" if self.workspace else Path(os.environ.get("LOCALAPPDATA",Path.home()))/"战鉴"/"damage_reports"
    @property
    def battle_store(self):
        from yylogs.battle_records import store_path
        return store_path(self.workspace)
    @property
    def record_preferences(self):
        return self.battle_store.parent / "record_preferences.json"
    def _preferences(self):
        if not self.record_preferences.exists():
            return {}
        data=load_json(self.record_preferences)
        if not isinstance(data,dict):
            raise ValueError("战斗记录设置无效")
        return data
    def _save_preference(self,report_id,**values):
        from yylogs.manual_recording import atomic_json
        data=self._preferences()
        data[report_id]={**data.get(report_id,{}),**values}
        self.record_preferences.parent.mkdir(parents=True,exist_ok=True)
        atomic_json(self.record_preferences,data)
    def rename_record(self,report,name):
        from yylogs.battle_records import rename_record
        if report.get("record_folder"):
            return rename_record(report["record_folder"],name,self.battle_store)
        if not isinstance(name,str) or not name.strip() or len(name.strip())>80:
            raise ValueError("名称需为 1 到 80 个字符")
        self._save_preference(report["id"],name=name.strip())
        return name.strip()
    def set_favorite(self,report,favorite):
        """Persistent per-record favorite flag; display only, never touches capture data."""
        self._save_preference(report["id"],favorite=bool(favorite))
        return bool(favorite)
    def cache_confirmed_outcome(self, report):
        """Keep positive result confirmations beside their immutable record identity."""
        from yylogs.battle_records import cache_confirmed_outcome
        outcome = report.get("record_outcome")
        if outcome not in ("boss_kill", "instance_reset"):
            return False
        folder = report.get("record_folder")
        if not folder:
            return False
        return cache_confirmed_outcome(folder, self.battle_store, outcome)
    def delete_record(self,report):
        from yylogs.battle_records import delete_record
        if report.get("record_folder"):
            delete_record(report["record_folder"],self.battle_store)
            preferences=self._preferences()
            if report['id'] in preferences:
                from yylogs.manual_recording import atomic_json
                preferences.pop(report['id'])
                atomic_json(self.record_preferences,preferences)
        else:
            self._save_preference(report["id"],deleted=True)
    def load(self,*,lazy_battles=False):
        reports=[];warnings=[];local_found=False
        if self.workspace and (self.workspace/"logs_research").is_dir():
            local_found=True
            for name in (CURRENT,PREVIOUS):
                p=self.workspace/"logs_research"/name/"validation_result.json"
                if not p.exists():continue
                try:reports.append(enrich_report(normalize(load_json(p),name,p),self.workspace))
                except (OSError,ValueError,KeyError,TypeError) as e:warnings.append(f"{name}: {type(e).__name__}: {e}")
            postcombat=self.workspace/"logs_research"/POSTCOMBAT/"detail_candidate.json"
            if postcombat.exists():
                try:
                    report,_=load_postcombat(self.workspace);reports.append(enrich_report(report,self.workspace))
                except (OSError,ValueError,KeyError,TypeError,AttributeError) as e:warnings.append(f"{POSTCOMBAT}: {type(e).__name__}: {e}")
        if not local_found and self.bundle.exists():
            data=load_json(self.bundle)
            for item in data.get("reports",[]):
                if item.get("id") not in (CURRENT,PREVIOUS,POSTCOMBAT) or item.get("dungeon_sid")!=25 or item.get("account")!=ACCOUNT_ID or item.get("verified") is not True:raise ValueError("Invalid bundled report")
                item=dict(item);item["source_path"]=None;reports.append(enrich_report(item))
        journal_paths=list(self.journal_store.glob("*.json")) if self.journal_store.is_dir() else []
        # Retain the developer fixture for source-tree tests, but never expose
        # it from an installed application even if an old package contains it.
        from yylogs.runtime_paths import install_root
        if install_root() is None:
            bundled_journal_path=Path(__file__).parent/"resources"/"training_damage_journal.json"
            if bundled_journal_path.exists():journal_paths.append(bundled_journal_path)
        seen={r['id'] for r in reports}
        for path in journal_paths:
            try:
                report,_=load_journal(path)
                if report['id'] not in seen:
                    reports.append(enrich_report(report));seen.add(report['id'])
            except (OSError,ValueError,KeyError,TypeError) as e:warnings.append(f"{path.name}: {e}")
        from yylogs.battle_records import load_record,load_record_index
        if self.battle_store.is_dir():
            for folder in sorted(self.battle_store.glob("battle_*")):
                try:
                    report=load_record_index(folder) if lazy_battles else load_record(folder)
                    if report["id"] not in seen:
                        reports.append(report if report.get("_lazy_record") else enrich_report(report));seen.add(report["id"])
                except (OSError,ValueError,KeyError,TypeError,AttributeError) as e:
                    warnings.append(f"{folder.name}: {e}")
        preferences=self._preferences()
        reports=[r for r in reports
                 if not (preferences.get(r["id"]) or {}).get("deleted")]
        apply_record_preferences(reports,preferences)
        return reports,warnings

    def load_record_detail(self,record_id):
        from yylogs.battle_records import load_record
        if not isinstance(record_id,str) or not record_id.startswith("battle_"):
            raise ValueError("战斗记录标识无效")
        folder=self.battle_store/record_id
        manifest = folder / "manifest.json"
        meta = folder / "record_meta.json"
        packet_logs_manifest = folder / "packet_logs" / "manifest.json"
        prefs = self.record_preferences
        try:
            stamp = tuple(
                (path.stat().st_mtime_ns, path.stat().st_size) if path.is_file() else None
                for path in (manifest, meta, packet_logs_manifest, prefs)
            )
        except OSError:
            stamp = None
        cached = self._record_detail_cache.get(record_id)
        if cached is not None and cached[0] == stamp:
            self._record_detail_cache.pop(record_id,None)
            self._record_detail_cache[record_id]=cached
            return cached[1]
        report=enrich_report(load_record(folder, defer_labels=True),self.workspace)
        apply_record_preferences([report],self._preferences())
        self._record_detail_cache.pop(record_id,None)
        self._record_detail_cache[record_id] = (stamp, report)
        while len(self._record_detail_cache)>2:
            self._record_detail_cache.pop(next(iter(self._record_detail_cache)))
        return report

def write_bundle(workspace,destination):
    reports,warnings=Repository(workspace).load()
    reports=[r for r in reports if r.get("record_kind") not in ("saved_damage_journal","saved_manual_capture")]
    if warnings or {r["id"] for r in reports}!={CURRENT,PREVIOUS,POSTCOMBAT}:raise ValueError(f"Cannot build verified snapshot: {warnings}")
    Path(destination).write_text(json.dumps({"schema":2,"account":ACCOUNT_ID,"reports":reports},ensure_ascii=False,indent=2),encoding="utf-8")
    return len(reports)
