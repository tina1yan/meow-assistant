"""One hash-pinned, screenshot-correlated postcombat sample. No process access.
This does not validate realtime lifecycle or upgrade live collector gates.
"""
from pathlib import Path
from datetime import datetime
import hashlib,json,math
from yylogs.live import plain

POSTCOMBAT = "pve_menu_detail_0356083817_20261024_once"
RAW_SHA256 = "449b1bef373261d49c6334fdb62c6cf2a9bd29ecd3112c413727fdaa79432ed6"
REFERENCE_SHA256 = "1042e29a10e01cb73c884ca8db7f469dcf5636308695864143cf558c0f22ea3b"
SCOPE = "screenshot_correlated_postcombat_only"
ENTITY = "Z9Xg31HEorF1MrYP"
TEAMMATE = "Z24lMi43i90KVx4h"
TARGET = "atviJil+79lNIWoM"
SOURCE = "matching_server_player._engine_space_data.dungeon_combat_stat_detail"

def number(value):
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value<0:
        raise ValueError("Invalid postcombat numeric field")
    return value

def close(a,b):
    return math.isclose(number(a),number(b),rel_tol=1e-10,abs_tol=1e-6)

def normalize_postcombat(raw,reference,source_path=None):
    """Validate exact screenshot totals, grouping, counters and damage composition."""
    if (raw.get("user_reported_account_id")!="0356083817" or raw.get("own_entity_id")!=ENTITY
        or raw.get("dungeon_sid")!=25 or raw.get("space_id")!="atviJjHLV/A8gaoq"):
        raise ValueError("Postcombat account/entity/PVE space mismatch")
    if reference.get("candidate_sha256")!=RAW_SHA256 or reference.get("account")!="0356083817" or reference.get("dungeon_sid")!=25:
        raise ValueError("Screenshot reference scope mismatch")
    selected=raw["space_detail"]["selected"]
    if selected["source"]!=SOURCE:raise ValueError("Unexpected skill source")
    fields=selected["fields"]; duration=number(fields["time_cost"]["snapshot"])
    if duration<=0 or math.floor(duration)!=reference["personal_detail_display_seconds"]:
        raise ValueError("Personal-detail duration disagrees with screenshot")
    settlement=number(reference["settlement_duration_seconds"])
    if settlement<=0:raise ValueError("Invalid settlement duration")
    players=plain(fields["combat_stat"]["snapshot"])
    if set(players)!={ENTITY,TEAMMATE}:raise ValueError("Unexpected participant set")
    refs=reference["participants"]
    if len(refs)!=2 or {p["entity"] for p in refs}!=set(players):raise ValueError("Screenshot participant mismatch")
    members=[]; skills={}; checks=[]
    for ref in refs:
        entity=ref["entity"]; player=players[entity]; stats=player["combat_stat"]
        if player.get("visible",0)<1:raise ValueError("Detail not visible in captured PVE fields")
        for key,reference_key in [("damage","damage"),("absorb_dmg","taken"),("heal","healing")]:
            if not close(stats[key],ref[reference_key]):raise ValueError("Screenshot personal totals mismatch")
        if set(player["combat_stat_detail"])!={TARGET} or set(player["own_skill_detail"])!={TARGET}:
            raise ValueError("Unexpected damage target")
        damage=player["combat_stat_detail"][TARGET]["damage"]
        ext=player["own_skill_detail"][TARGET]["damage"]; counter=player["own_skill_counter"]
        numeric={k:number(v) for k,v in damage.items() if k.isdigit() and int(k)>0}
        categories={k:number(v) for k,v in damage.items() if k in ("CRI_DMG","BASH_DMG","ORD_DMG","ABR_DMG")}
        if set(damage)!=set(numeric)|set(categories):raise ValueError("Unrecognized damage bucket")
        if not numeric or not close(sum(numeric.values()),stats["damage"]) or not close(sum(categories.values()),stats["damage"]):
            raise ValueError("Numeric skills or composition do not sum to total")
        if set(ext)!=set(numeric) or set(counter)!=set(numeric):raise ValueError("Skill counter/detail IDs mismatch")
        rows=[]
        for sid,value in numeric.items():
            detail=ext[sid]; count=number(detail["count"]); uses=number(counter[sid]); low=number(detail["min"]); high=number(detail["max"])
            if count<=0 or int(count)!=count or int(uses)!=uses or uses!=count or low>high or high>value or not low*count-1e-6<=value<=high*count+1e-6:
                raise ValueError("Invalid observed skill count or damage bounds")
            rows.append({"skill_id":int(sid),"name":None,"damage":value,"uses":uses,"hits":count,"average":value/count,"maximum":high,"minimum":low,"critical_percent":None,"insight_percent":None,"graze_percent":None})
        grouped_ids=[]
        for group in ref["display_rows"]:
            ids=[str(s) for s in group["ids"]]; grouped_ids.extend(ids)
            amount=sum(numeric[s] for s in ids); count=sum(ext[s]["count"] for s in ids)
            if count!=group["count"]:raise ValueError("Screenshot group count mismatch")
            if group.get("rounded_display"):
                if f"{amount/10000:.1f}万"!=group["rounded_display"]:raise ValueError("Rounded screenshot damage mismatch")
            elif group.get("rounded_to_integer"):
                if int(amount)!=group["damage"]:raise ValueError("Integer screenshot damage mismatch")
            elif not close(amount,group["damage"]):raise ValueError("Screenshot skill group damage mismatch")
            if abs(amount/stats["damage"]*100-group["share_percent"])>0.051:raise ValueError("Screenshot group share mismatch")
        if len(grouped_ids)!=len(set(grouped_ids)) or set(grouped_ids)!=set(numeric):raise ValueError("Screenshot groups incomplete or duplicate")
        members.append({"id":entity,"name":ref["name"],"level":ref["level"],"local":entity==ENTITY,"damage":stats["damage"],"taken":stats["absorb_dmg"],"healing":stats["heal"],"dps":stats["damage"]/duration,"rdps":None})
        skills[entity]={"status":"verified","validation_scope":SCOPE,"source":SOURCE,"fight_link_verified":False,"runtime_schema_verified":False,"rows":sorted(rows,key=lambda r:r["damage"],reverse=True),"total":sum(numeric.values()),"unattributed":0,"complete":True,"damage_composition":categories,"counter_semantics":"observed_game_counter_not_verified_cast_count"}
        checks.append({"entity":entity,"totals_and_skill_groups_match":True,"numeric_skill_sum_matches":True,"composition_separate_from_skills":True})
    members.sort(key=lambda m:m["damage"],reverse=True); total=sum(m["damage"] for m in members)
    for m in members:m["damage_share"]=m["damage"]/total
    datetime.fromisoformat(raw["timestamp"])
    return {"id":POSTCOMBAT,"account":"0356083817","timestamp":raw["timestamp"],"timestamp_kind":"saved_postcombat_snapshot_not_fight_start","dungeon_sid":25,"dungeon_name":None,"boss_display_name":reference["boss_display_name"],"boss_name_source":"user_screenshot","duration":duration,"duration_kind":"personal_detail_cache","duration_label":"个人详情用时","settlement_duration":settlement,"dps_basis":"personal_detail_cache_arithmetic_not_calibrated_game_dps","members":members,"team_damage":total,"team_taken":sum(m["taken"] for m in members),"team_healing":sum(m["healing"] for m in members),"team_dps":total/duration,"rdps":None,"rdps_supported":False,"buffs":[],"skill_details":skills,"checks_passed":len(checks),"checks_total":len(checks),"verified":True,"validation_scope":SCOPE,"validation_checks":checks,"source_path":str(source_path) if source_path else None,"source_sha256":RAW_SHA256,"screenshot_reference_sha256":REFERENCE_SHA256,"numeric_account_verified":False,"cache_stat_type":1,"sampled_presence_only":True,"exact_damage_events":False,"record_kind":"saved_postcombat_skill_snapshot","fight_link_verified":False,"runtime_skill_schema_verified":False,"full_encounter_recording":False,"first_sample_already_populated":True,"evidence_limits":reference["limits"]}

def load_postcombat(workspace):
    root=Path(workspace)/"logs_research"/POSTCOMBAT
    raw_path=root/"detail_candidate.json"; ref_path=root/"screenshot_reference.json"
    if hashlib.sha256(raw_path.read_bytes()).hexdigest()!=RAW_SHA256:raise ValueError("Raw postcombat evidence hash mismatch")
    if hashlib.sha256(ref_path.read_bytes()).hexdigest()!=REFERENCE_SHA256:raise ValueError("Screenshot reference hash mismatch")
    report=normalize_postcombat(json.loads(raw_path.read_text(encoding="utf-8-sig")),json.loads(ref_path.read_text(encoding="utf-8")),raw_path)
    validation={"schema":1,"status":"passed","validation_scope":SCOPE,"raw_evidence_unchanged":True,"candidate_sha256":RAW_SHA256,"screenshot_reference_sha256":REFERENCE_SHA256,"checks":report["validation_checks"],"personal_detail_cache_seconds":report["duration"],"personal_detail_display_seconds":19,"settlement_display_seconds":report["settlement_duration"],"supersedes":"skill_arithmetic_assessment.json unresolved timing interpretation only","fight_link_verified":False,"realtime_start_or_kill_verified":False,"rdps_supported":False,"limits":report["evidence_limits"]}
    return report,validation
