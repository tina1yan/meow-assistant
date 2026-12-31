"""Bundled, versioned, read-only display catalogs. No remote rule sources."""
from pathlib import Path
import json
_SCHEMAS = {
    "yylogs/game_names.json": "yylogs.game-names/1",
    "yylogs/skill_display_names.json": "yylogs.game-names/1",
    "yylogs/entity_names.json": (
        "yylogs.entity-name-catalog/2", "yylogs.entity-name-catalog/1"),
    "yylogs/member_buff_catalog.json": "yylogs.member-buff-catalog/1",
    "yylogs/pve_dungeons.json": "yylogs.pve-dungeon-catalog/1",
    "yylogs/boss_observation_templates.json": "yylogs.boss-observation-templates/1",
    "yylogs/calcpoint_kinds.json": "yylogs.calcpoint-kinds/1",
    "yylogs/final_count_ownership.json": "yylogs.final-count-ownership/1",
    "yylogs/martial_styles.json": "yylogs.martial-styles/1",
    "yylogs/rd_policy.json": "yylogs.rd-classifiers/1",
    "yylogs/rd_user_policy.json": "yylogs.user-rd-policy/1",
    "vendor/buff_effects.json": "zhanjian.buff-effects/1",
}
def _validate_rule_file(file_key: str, raw: bytes) -> None:
    try:
        doc = json.loads(raw.decode("utf-8-sig"))
    except Exception as exc:
        raise ValueError(f"{file_key} 不是合法 JSON") from exc
    if not isinstance(doc, dict):
        raise ValueError(f"{file_key} 顶层不是对象")
    if file_key == "runtime/boss-entities.json":
        if not isinstance(doc.get("entities"), dict) or not isinstance(doc.get("groups"), dict):
            raise ValueError(f"{file_key} 缺少 entities/groups")
        return
    expected = _SCHEMAS.get(file_key)
    if expected:
        allowed = (expected,) if isinstance(expected, str) else expected
        if doc.get("schema") not in allowed:
            raise ValueError(f"{file_key} schema 不匹配")


def read_rule_bytes(owner,filename,bundled,*,validate=True):
    raw=Path(bundled).read_bytes()
    if validate:_validate_rule_file(f"{owner}/{filename}",raw)
    return raw
def read_rule_json(owner,filename,bundled,*,validate=True,validator=None):
    raw=read_rule_bytes(owner,filename,bundled,validate=validate)
    doc=json.loads(raw.decode('utf-8-sig'))
    return validator(doc) if validator is not None else doc
def register_cache_clearer(clearer):
    return clearer
