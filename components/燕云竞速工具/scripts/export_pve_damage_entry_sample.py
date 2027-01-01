"""Export entry observations without treating candidates as verified hits.
No deduplication, summing, DPS or automatic teammate assignment.
"""
from pathlib import Path
import argparse,csv,json,math,sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from yylogs.damage_candidates import COLUMNS, FIELDS, BINDING_COLUMNS, extract, iter_candidates, source_name_map

def export(folder):
    folder=Path(folder)
    names=source_name_map(folder)
    counts=dict(verified_receiver_identity_records=0,candidate_records=0,event_identity_bound_candidate_records=0,own_candidate_records=0,other_unverified_candidate_records=0)
    sources=set()
    with (folder/'entry_events.jsonl').open(encoding='utf-8-sig') as source, (folder/'damage_candidates.csv').open('x',encoding='utf-8-sig',newline='') as output:
        writer=csv.DictWriter(output,fieldnames=COLUMNS);writer.writeheader()
        for row in iter_candidates(source):
            row['source_name']=names.get(row['fromer_id']);writer.writerow(row)
            counts['candidate_records']+=1
            counts['verified_receiver_identity_records']+=bool(row['receiver_identity_verified'])
            counts['event_identity_bound_candidate_records']+=bool(row['event_identity_bound'])
            counts['own_candidate_records']+=row['source_role']=='own'
            counts['other_unverified_candidate_records']+=row['source_role']!='own'
            sources.add(row['fromer_id'])
    summary=dict(**counts,candidate_source_ids=sorted(sources),team_damage_verified=False,
        complete_event_coverage_verified=False,damage_semantics_verified=False,
        collector_sequence_is_game_event_id=False,timestamps_are_game_event_time=False,
        deduplication_applied=False,total_damage_calculated=False,rdps_supported=False)
    (folder/'candidate_export_summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    return summary

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('folder',type=Path);args=ap.parse_args();print(json.dumps(export(args.folder),ensure_ascii=False))
if __name__=='__main__':main()
