"""Offline evidence for the saved postcombat UI provider, not a live reader.

Only handwritten Lua is compiled. Game bytecode, getters and providers are
never executed. Saved source can differ from the currently loaded patch.
"""
import hashlib
import json
from pathlib import Path

from verify_pve_behit_positional_contract import binding, compile_only, compare_proto, mapping

ROOT = Path(__file__).resolve().parents[1]
PINS = {
    "avatar": ("logs_research/pve_realtime_skill_source_0356083817_20261025/static/"
               "hexm__client__entities__local__player_avatar_members__imp_damage_statistuc.json",
               "20cd73291f463499d9c04007cf58f70a1e0a7a38438257d89e6d98e3054b4ab6"),
    "page": ("logs_research/pve_detail_request_0356083817_20261024/static/"
             "hexm__client__ui__windows__damage_statistic__damage_statistic_side_page.json",
             "2e5482ccf3b1ac59f03d29257f63db07bf9e39513f5e2ec2cbd978fd81a21a60"),
}
PROVIDER_SOURCE = b"local a,b,c,d,e,stat_data=...;return function() return stat_data end"
TYPE_EVIDENCE = ("logs_research/pve_ui_timeline_skill_schema_0356083817_20261024/static/"
                 "hexm__common__consts__damage_statistic_consts.json")
TYPE_SHA = "ffa06fb48699dff43f60cf2c2af7e03d8de166b054852d90363bfe0b88882226"


def panel_types():
    raw = (ROOT / TYPE_EVIDENCE).read_bytes()
    if hashlib.sha256(raw).hexdigest() != TYPE_SHA:
        raise ValueError('panel_type_evidence_hash')
    root = json.loads(raw)['chunk']
    if (root['constants'] != ['_reload_all', True, 'HEAL_TYPE', 1, 'DAMAGE_TYPE', 2]
            or root['code'] != [96, 29, 97, 16810008, 50495512, 84181016, 16908372, 16842964]):
        raise ValueError('panel_type_evidence_contract')
    return {'HEAL_TYPE': 1, 'DAMAGE_TYPE': 2}


def validate(avatar, page):
    """Check the exact provider capture and the narrowly documented UI spans."""
    def proto(root, path):
        return next(p for p in root["protos"] if p["path"] == path)

    def require(condition, reason):
        if not condition:
            raise ValueError(reason)

    def span(function, start, words):
        require(function["code"][start:start + len(words)] == words, "ui_route_instruction_span")

    mp = mapping()
    method = proto(avatar, "main.6")
    require(binding(avatar, "main.6", "open_player_damage_detail", mp), "detail_method_binding")
    require(method["constants"][0] == "gen_player_damage_statistic", "generator_name")
    # R5 holds the generator's return value. CLOSURE captures this same R5.
    span(method, 4, [33442, 66432, 197632, 263296, 33882834])
    require(method["constants"][37:43] == ["load_window_by_path",
        "damage_statistic.damage_statistic_side_page.DamageStatisticSidePage",
        "data_provider", "target_info", "use_static", "statistic_type"], "provider_window_fields")
    span(method, 119, [67110668, 621709090, 1247235, 264351, 2398,
                       304547992, 136841368, 355043480, 153749656])
    require(method['constants'][19] == 'pid', 'panel_target_pid_key')
    span(method, 69, [18023447])
    require(len(method["protos"]) == 1, "provider_child_count")
    handwritten = compile_only(PROVIDER_SOURCE)["protos"][0]
    require(not compare_proto(handwritten, method["protos"][0], mp), "provider_capture_or_body")
    setup = proto(page, "main.6")
    require(binding(page, "main.6", "setup_page", mp), "page_setup_binding")
    require(setup["constants"][:2] == ["data_provider", "get"], "page_provider_key")
    span(setup, 0, [16875810, 515, 33751378, 33554456])
    require(setup["constants"][21] == "page_data", "page_data_key")
    span(setup, 81, [24 | (21 << 16) | (1 << 24)])
    require(setup['constants'][10:12] == ['statistic_type', 'DAMAGE_TYPE'], 'panel_mode_keys')
    span(setup, 36, [16875810, 328195, 184615564, 33816914, 34209816])
    target_info = proto(page, 'main.8')
    require(binding(page, 'main.8', 'load_target_info', mp), 'panel_target_method')
    require(target_info['constants'][:5] == ['page_data', 'get', 'target_info', 'pid', 'hostnum'],
            'panel_target_keys')
    span(target_info, 0, [145, 16875682, 65923, 33751250, 16875810, 98819,
                        2147451521, 33816914, 16875938, 131715, 2147451649, 33817042])
    current = proto(page, "main.16")
    require(binding(page, "main.16", "get_cur_damage_statistic", mp), "page_current_binding")
    require(current["constants"][:10] == ["data_provider", "statistic_type", "DAMAGE_TYPE",
        "total_dmg", "get", "total_damage", "dmg_struct", "total_damage_struct",
        "show_skills", "skill_damages"], "page_damage_keys")
    span(current, 0, [145, 33620178])
    # Damage mode reads total_damage and skill_damages from the provider result.
    span(current, 10, [67207458, 164355, 2147451521, 33816914, 33751191])
    span(current, 20, [67207458, 295427, 670, 97, 33816914, 34078871])
    update = proto(page, "main.13")
    require(binding(page, "main.13", "update_cur_damage_statistic", mp),
            "page_update_binding")
    require(update["params"] == 1 and len(update["code"]) == 88,
            "page_update_shape")
    require(update["constants"][:2] == ["get_cur_damage_statistic", "get"]
            and update["constants"][18] == "show_skills"
            and update["constants"][23:28] == ["pairs", "set_content", "gui_dispatcher",
                "dispatch", "E_MUZHUANG_SIDE_DAMAGE_UPDATE"], "page_update_keys")
    span(update, 0, [32930, 33685714])
    require(update['constants'][2:4] == ['total_time', 'total_dmg'], 'panel_totals_keys')
    span(update, 2, [16875810, 66051, 2147451521, 33816914,
                     16875938, 98947, 2147451649, 33817042])
    # R5 fills visible skill rows and is then placed in the GUI payload.
    # This saved boundary is not a live binding or a reader.
    span(update, 39, [16876194, 590723, 1054, 97, 33817298])
    span(update, 64, [385876876, 394240, 100795346, 132057, 201656078,
        403539874, 919680, 16975826, 33555418, 197595, 964])
    span(update, 75, [419496844, 436700066, 453117068, 197919, 469829008,
        186385688, 486606224, 186451224, 85067032, 17040338])
    selector = proto(avatar, "main.3")
    generator = proto(avatar, 'main.4')
    require(binding(avatar, 'main.4', 'gen_player_damage_statistic', mp), 'panel_generator_binding')
    require(generator['constants'][28] == 'skill_name'
            and generator['constants'][38] == 'skill_id'
            and generator['constants'][42] == 'damage', 'panel_skill_row_keys')
    span(generator, 406, [4511, 554832398, 606474647, 555487639, 571478423])
    require(binding(avatar, "main.3", "_get_gameplay_mode_player_damage_statistic", mp),
            "detail_selector_binding")
    require(selector["params"] == 4, "detail_selector_parameters")
    require(selector["constants"][16] == "time_cost"
            and selector["constants"][20:23] == ["GAMEPLAY_MODE_DUNGEON",
                "dungeon_combat_stat_detail", "combat_stat"], "detail_selector_keys")
    # Explicit combat_data bypasses the local/engine fallback in this saved
    # dungeon branch. The open panel need not use our space candidate.
    span(selector, 109, [83952652, 336069649, 524615, 2147485638,
        464, 2147484358, 197504, 251888674, 525571, 33752146,
        134218263, 2147485510, 117802018, 689411, 33752146,
        557905, 2147484870, 1055, 525056, 2147484486])
    span(selector, 129, [117802018, 689411, 33752146,
        557905, 2147483846, 1055])
    span(selector, 135, [525056, 33744, 2147485126, 252085282,
        525571, 33752146, 134218263, 252085282, 722179,
        1439, 33817682, 252216354, 66816, 33752146, 525184])
    return {
        "passed": True,
        "verified_scope": "saved provider closure and exact UI instruction spans only",
        "provider_returns_captured_generated_statistics": True,
        "saved_dungeon_explicit_combat_data_override": True,
        "space_candidate_equivalent_to_open_panel": False,
        "ui_damage_fields": ["total_damage", "skill_damages"],
        "saved_panel_skill_list_dispatch_verified": True,
        "saved_panel_dispatch": {"method": "update_cur_damage_statistic",
            "prototype": "main.13", "pc": 84, "event": "E_MUZHUANG_SIDE_DAMAGE_UPDATE",
            "payload_field": "show_skills", "list_register": 5},
        "runtime_panel_dispatch_binding_verified": False,
        "saved_panel_actor_path": ['page_data', 'target_info', 'pid'],
        "saved_panel_mode_field": 'statistic_type',
        "game_process_access": False, "game_bytecode_executed": False,
        "runtime_provider_location_verified": False, "runtime_skill_schema_verified": False,
        "current_patch_verified": False, "fight_link_verified": False,
        "independent_settlement_amount_verified": False,
        "damage_accounting_fixed": False,
        "constraints": ["Never call the game provider or follow guessed closure offsets.",
                        "Cumulative statistics cannot become timestamped damage events.",
                        "Do not add cumulative totals on top of already collected hits.",
                        "Respect the game's per-player visibility; no server-only bypass."],
    }


def verify():
    roots = {}
    evidence = []
    for key, (relative, expected) in PINS.items():
        path = ROOT / relative
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError("statistic_route_evidence_hash_" + key)
        roots[key] = json.loads(raw)["chunk"]
        evidence.append({"path": str(path), "sha256": expected})
    return {**validate(roots["avatar"], roots["page"]), 'panel_types': panel_types(),
            "source_evidence": evidence + [{'path': str(ROOT / TYPE_EVIDENCE), 'sha256': TYPE_SHA}]}


if __name__ == "__main__":
    print(json.dumps(verify(), ensure_ascii=False, indent=2))
