"""Fail-closed offline schema proof. Compile handwritten Lua; never execute it.

This does not establish a live property route or authorize server-only access.
"""
from pathlib import Path
import argparse
import hashlib
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "logs_research/pve_realtime_skill_source_0356083817_20261025"
DEPS = ROOT / "logs_research/pve_capture_0498247675/20261024_002437/live_capture_assessment/activation_followup/analysis_python_deps"
sys.path[:0] = [str(ROOT / "scripts"), str(DEPS)]
from inspect_grey_lua import Reader, OPNAMES


def opcode_map():
    path = ROOT / "logs_research/npc_settlement_chain_20261024/chain_hypothesis_verification.json"
    result = json.loads(path.read_text(encoding="utf-8"))["verified_local_opcode_map"]
    # These additions are hypotheses checked against every operand below.
    result.update({"1": "LOADI", "29": "NEWTABLE", "96": "VARARGPREP", "97": "EXTRAARG"})
    return result


def compare_exact(stock, game, mapping):
    """Keep EXTRAARG. Typed constants and ALL non-opcode bits must match."""
    issues = []
    sk = [(type(x).__name__, x) for x in stock["constants"]]
    gk = [(type(x).__name__, x) for x in game["constants"]]
    if sk != gk:
        issues.append({"reason": "typed_constants"})
    for key in ("params", "vararg", "stack"):
        if stock.get(key) != game.get(key):
            issues.append({"reason": "prototype_" + key})
    if stock.get("upvalues") != game.get("upvalues"):
        issues.append({"reason": "upvalue_layout"})
    if stock.get("protos") or game.get("protos"):
        issues.append({"reason": "nested_prototypes_not_supported"})
    if len(stock["code"]) != len(game["code"]):
        issues.append({"reason": "instruction_count"})
        return issues
    for pc, (a, b) in enumerate(zip(stock["code"], game["code"])):
        op = OPNAMES[a & 127] if (a & 127) < len(OPNAMES) else None
        if op is None or mapping.get(str(b & 127)) != op:
            issues.append({"pc": pc, "reason": "unverified_or_mismatched_opcode"})
        elif a >> 7 != b >> 7:
            issues.append({"pc": pc, "reason": "operand_bits"})
    return issues


def compile_only(source):
    from lupa.lua54 import LuaRuntime
    lua = LuaRuntime(encoding=None, unpack_returned_tuples=False, register_eval=False, register_builtins=False)
    # load compiles; its returned game-module-shaped function is NEVER invoked.
    fn = lua.eval(b"load")(source)
    if isinstance(fn, tuple):
        raise ValueError("handwritten hypothesis did not compile: " + repr(fn[1]))
    return Reader(lua.eval(b"string.dump")(fn, False)).read()["chunk"]


def compare_parent_slice(stock, game, stock_start, game_start):
    """Compare 13 straight-line words; only constant-pool indices relocate.

    BXOR and its MMBIN event (15) are both checked. BOR superficially matches
    most words but fails these two. No global opcode map is extended here.
    """
    mapping = opcode_map()
    mapping.update({"56": "BXOR", "60": "MMBIN"})
    issues = []
    for offset in range(13):
        a = stock["code"][stock_start + offset]
        b = game["code"][game_start + offset]
        op = OPNAMES[a & 127]
        equal = (a >> 7) == (b >> 7)
        if op == "LOADK":
            x, y = stock["constants"][a >> 15], game["constants"][b >> 15]
            equal = ((a >> 7) & 255) == ((b >> 7) & 255) and type(x) is type(y) and x == y
        elif op == "GETFIELD":
            x, y = stock["constants"][a >> 24], game["constants"][b >> 24]
            equal = (a & 0x00ffff80) == (b & 0x00ffff80) and type(x) is type(y) and x == y
        if mapping.get(str(b & 127)) != op or not equal:
            issues.append({"offset": offset, "reason": "opcode_or_operand_or_constant"})
    return issues


def verify_parent():
    path = BASE / "static/root/hexm__common__property_define__avatar__properties.json"
    hypothesis = BASE / "combat_stat_parent_hypothesis.lua"
    game = json.loads(path.read_text(encoding="utf-8"))["chunk"]
    stock = compile_only(hypothesis.read_bytes())
    name = "hexm.common.property_define.common_prop.combat_statistic"
    def locate(proto, mapping):
        matches = [i - 1 for i, word in enumerate(proto["code"])
                   if mapping.get(str(word & 127)) == "LOADK"
                   and proto["constants"][word >> 15] == name]
        if len(matches) != 1 or matches[0] < 0:
            raise ValueError("parent require binding is not unique")
        return matches[0]
    start = locate(stock, {str(i): op for i, op in enumerate(OPNAMES)})
    game_start = locate(game, opcode_map())
    issues = compare_parent_slice(stock, game, start, game_start)
    # Flag table is already-extracted static evidence, not a runtime authority.
    flag_path = ROOT / "logs_research/pve_server_property_storage_0356083817_20261025/classutils/engine__common__classutils.json"
    flag_root = json.loads(flag_path.read_text(encoding="utf-8"))["chunk"]
    flags = {}
    for word in flag_root["code"]:
        if (word & 127) != 24 or ((word >> 7) & 255) != 7 or not ((word >> 15) & 1):
            continue
        key = flag_root["constants"][(word >> 16) & 255]
        value = flag_root["constants"][word >> 24]
        if key in ("SERVER_ONLY", "OWN_CLIENT", "ALL_CLIENTS", "SOUL_NEED"):
            if key in flags or type(value) is not int:
                raise ValueError("flag assignment ambiguous")
            flags[key] = value
    if flags != {"SERVER_ONLY": 1, "OWN_CLIENT": 2, "ALL_CLIENTS": 4, "SOUL_NEED": 4096}:
        issues.append({"reason": "flag_definitions"})
    return {
        "kind": "offline_avatar_parent_binding_proof", "passed": not issues,
        "issues": issues, "game_instruction_range_zero_based": [game_start, game_start + 12],
        "instruction_count": 13, "operator": "BXOR", "metamethod_event": 15,
        "expression": "Property.SERVER_ONLY ~ Property.SOUL_NEED",
        "static_flag_definitions": flags, "declared_parent_flags": 4097,
        "declared_parent_client_bits": 0,
        "source_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "hypothesis_sha256": hashlib.sha256(hypothesis.read_bytes()).hexdigest(),
        "flag_source_sha256": hashlib.sha256(flag_path.read_bytes()).hexdigest(),
        "game_process_access": False, "game_bytecode_executed": False,
        "runtime_metadata_verified": False,
        "client_absence_proven": False,
        "finding": "Static parent is SERVER_ONLY xor SOUL_NEED, with neither OWN_CLIENT nor ALL_CLIENTS. Nested own-client fields alone are insufficient. Runtime metadata and alternative published payloads remain unverified.",
    }


def verify(schema=None, hypothesis=None):
    schema = Path(schema or BASE / "static/hexm__common__property_define__common_prop__combat_statistic.json")
    hypothesis = Path(hypothesis or BASE / "combat_stat_schema_hypothesis.lua")
    game = json.loads(schema.read_text(encoding="utf-8"))["chunk"]
    source = hypothesis.read_bytes()
    stock = compile_only(source)
    issues = compare_exact(stock, game, opcode_map())
    return {
        "kind": "offline_combat_stat_schema_proof",
        "passed": not issues,
        "issues": issues,
        "instruction_count": len(game["code"]),
        "schema_sha256": hashlib.sha256(schema.read_bytes()).hexdigest(),
        "hypothesis_sha256": hashlib.sha256(source).hexdigest(),
        "extraarg_preserved": True,
        "game_bytecode_executed": False,
        "game_process_access": False,
        "runtime_verified": False,
        "parent_client_visibility_verified": False,
        "realtime_skill_collection_ready": False,
        "finding": "Nested OWN_CLIENT flags do not prove the parent exists on the client; SkillMapStatistics.VALUE_TYPE is Base, not SkillStatistics.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=BASE / "combat_stat_schema_proof.json")
    args = parser.parse_args()
    result = verify()
    result["parent_binding"] = verify_parent()
    result["passed"] = result["passed"] and result["parent_binding"]["passed"]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result["passed"] else 2)
