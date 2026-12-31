"""Meow-only watch lists. Only display IDs are passed to the existing collector."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

from yylogs.status_catalog import BOSS, FAMILIES, PRIMARY, SCOPES, TEAM
from yylogs.live_buff_monitor import (
    BOSS_DEBUFF_PRESETS,
    BOSS_NAME_HINTS,
    BUFF_SLOTS,
    MAX_BOSS_DEBUFFS,
    MAX_BUFF_ID,
    MAX_CUSTOM_BUFFS,
    PRESET_BY_ID,
    BuffSelection,
    custom_slot,
)

PANELS = ("team", "boss", "own", "cd")
TITLES = {"team": "团队共享", "boss": "首领减益", "own": "我的 Buff", "cd": "我的 CD"}
VISIBLE = {
    "team": "team_buff_visible",
    "boss": "boss_debuff_visible",
    "own": "own_buff_visible",
    "cd": "own_cd_visible",
}
NOTES = {
    "team": "所有流派共用。只显示生效的增益、覆盖人数和最早到期时间。开启固定栏位可保留空位。",
    "boss": "所有流派共用。只看当前首领身上的减益。开启固定栏位可保留空位。",
    "own": "只看你身上的状态，显示剩余时间或层数。身份不明确时自动隐藏。",
    "cd": "「约」按本人施放和预设秒数倒计时。「秒前」只记录舞绫鼓与扇的最近施放，不代表冷却或就绪。",
}
DEFAULTS = {
    "team": tuple(TEAM)[:12],
    "boss": tuple(BOSS)[:22],
    "own": (10208119, 200243, 1058041, 400091, 21000272, 1055004, 10245311, 1870156),
    "cd": (10208233, 20602101, 20301101, 20602103),
}
EXTRA = {
    "team": (*tuple(TEAM)[12:], 98752),
    "boss": tuple(BOSS)[22:],
    "own": (
        1058032,
        200216,
        1002149,
        1002148,
        98752,
        1058031,
        431000,
        120012,
        200096,
        1058100,
        109812,
        400095,
        10208228,
        10208229,
        10208232,
        10208230,
        10208231,
        10204415,
        21000279,
        10024,
        70141,
        70214,
    ),
    "cd": (21001101, 21001105, 20303102, 20301130),
}
GROUPS = {min(ids): tuple(sorted(ids)) for _, ids, _ in BUFF_SLOTS.values()}
BOSS_GROUPS = {ids[0]: ids for _, ids in BOSS_DEBUFF_PRESETS.values()}
BOSS_GROUPS[200173] = (200173, 200172)
PREVIOUS = {
    "team": (1058032, 200216, 1002149, 1058031, 200096),
    "boss": (200100, 109619, 10210424, 200173, 10204212, 200200),
}
# Player-side slots are always merged by the installed live publisher.
PLAYER_KEY = {n: min(ids) for _, ids, _ in BUFF_SLOTS.values() for n in ids}
BOSS_KEY = {n: primary for primary, ids in BOSS_GROUPS.items() for n in ids}
BASE_CD = {20602101: 30, 20301101: 20, 20602103: 30, 20301130: 3}
SISHI = 10208233
LABELS = {
    **{min(ids): title for title, ids, _ in BUFF_SLOTS.values()},
    **BOSS_NAME_HINTS,
    200173: "气竭层数",
    10208119: "易水",
    1058041: "千莳余响",
    400091: "开物·火",
    21000272: "天工·润泽水",
    109619: "流血",
    10210424: "剑气增伤",
    1058032: "伞增·霖 24%",
    1058031: "增伤 10%",
    200096: "朝雨轻尘·回血",
    200225: "扶风",
    200223: "墨韵",
    200243: "完美打鼓",
    1058100: "朝雨",
    10235115: "医者仁心",
    431005: "震慑",
    200107: "嘲讽",
    431307: "滞骨",
    431309: "减速",
    400101: "燃烧·一级",
    109812: "浣花",
    400095: "叠焰",
    10208228: "四时之春",
    10208229: "四时之夏",
    10208230: "四时之秋",
    10208231: "四时之冬",
    10208232: "四时之夏·盈",
    10204415: "回马",
    21000279: "无斗",
    10024: "气竭",
    70141: "无敌",
    70214: "无敌",
    20602101: "一念浮生",
    20301101: "坐看云起",
    20602103: "千莳余响",
    20301130: "扇·易武",
    21001101: "鸾鹤舞翅",
    21001105: "凌波滴露",
    20303102: "不尽春生",
    SISHI: "四时无常调息",
}
HINTS = {
    200243: "凌波滴露的完美打鼓增伤。只计本人收到的效果，按 YYLOGS 记录刷新剩余时间。",
    1058041: "悬伞会自动治疗，施放者治疗效果提高 15%。倒计时只看本人状态。",
    10208119: "跟踪自身易水状态",
    10245311: "有层数时显示叠层",
    1870156: "仅在有明确观测时标记治疗是否达标",
    SISHI: "优先读调息状态，缺失时显示采集器的 30 秒估算",
}
for catalog in SCOPES.values():
    for effect, (name, _, detail) in catalog.items():
        LABELS[effect] = name
        HINTS[effect] = detail

PALETTE = ("#ffbd67", "#ff8298", "#61dfc7", "#87bdff", "#bc9cff", "#ed94cb")
THEMES = {"team": "#ffbd67", "boss": "#ff8298", "own": "#61dfc7", "cd": "#87bdff"}
SIZE_LIMIT = 24
PROFILE_NAME = "status-watch.json"


def ids_for(panel, n):
    if n in FAMILIES.get(panel, {}):
        return FAMILIES[panel][n]
    if panel == "boss":
        return BOSS_GROUPS.get(n, (n,))
    if panel == "cd":
        return (n,)
    return GROUPS.get(n, (n,))


def family(panel, n):
    if n in PRIMARY.get(panel, {}):
        return PRIMARY[panel][n]
    if panel == "boss":
        return BOSS_KEY.get(n, n)
    if panel == "cd":
        return n
    return PLAYER_KEY.get(n, n)


def slot(n):
    return PRESET_BY_ID.get(n, custom_slot(n))


def valid_id(n):
    return type(n) is int and 0 < n <= MAX_BUFF_ID


def valid_name(label):
    return (
        isinstance(label, str)
        and 1 <= len(label.strip()) <= 64
        and all(ord(c) >= 32 and not 0xD800 <= ord(c) <= 0xDFFF for c in label)
    )


def rec(panel, n, name=None):
    row = {"id": n, "name": (name or LABELS.get(n) or f"#{n}")[:64]}
    if panel == "cd" and n != SISHI:
        row["seconds"] = BASE_CD.get(n, 0)
    return row


def recommended(panel):
    return [rec(panel, n) for n in DEFAULTS[panel]]


def preset():
    return {k: recommended(k) for k in PANELS}


def check(profile):
    if not isinstance(profile, dict) or set(profile) != set(PANELS):
        raise ValueError("监控分区不完整")
    for key, rows in profile.items():
        if not isinstance(rows, list) or len(rows) > SIZE_LIMIT:
            raise ValueError("每个分区最多显示 24 项")
        used = set()
        for row in rows:
            if not isinstance(row, dict):
                raise TypeError("监控项无效")
            n = row.get("id")
            if not valid_id(n) or family(key, n) != n or n in used:
                raise ValueError("编号重复或无效")
            if not valid_name(row.get("name")):
                raise ValueError("请填写 1 至 64 个字符的名称")
            if key != "cd" and n == SISHI:
                raise ValueError("四时无常调息在「我的 CD」里设置")
            if key == "cd" and n != SISHI:
                s = row.get("seconds")
                if type(s) not in (float, int) or not 0.1 <= s <= 1800:
                    raise ValueError("请先填写技能调息时间，范围为 0.1 至 1800 秒")
            if "color" in row and not re.fullmatch(r"#[0-9a-fA-F]{6}", str(row["color"])):
                raise ValueError("颜色无效")
            used.add(n)
    return profile


def watch_selection(profile):
    players = [n for k in ("team", "own") for r in profile[k] for n in ids_for(k, r["id"])]
    if any(r["id"] == SISHI for r in profile["cd"]):
        players.append(SISHI)
    presets = tuple(dict.fromkeys(PRESET_BY_ID[n] for n in players if n in PRESET_BY_ID))
    custom = tuple(dict.fromkeys(n for n in players if n not in PRESET_BY_ID))
    bosses = tuple(dict.fromkeys(n for r in profile["boss"] for n in ids_for("boss", r["id"])))
    # The snapshot has independent raw ID budgets. The event journal and
    # replay read the complete list of families for each panel.
    return BuffSelection(presets, custom[:MAX_CUSTOM_BUFFS], bosses[:MAX_BOSS_DEBUFFS])


def upgrade_catalog(panels, aliases):
    # In-memory only until Save. Keep custom order, labels, colours, disabled
    # panels and explicitly removed legacy entries.
    for panel in ("team", "boss", "own"):
        old = panels[panel]
        if not isinstance(old, list) or len(old) > SIZE_LIMIT:
            raise ValueError("监控项无效")
        if not old:
            continue
        items = {}
        for entry in old:
            n = entry["id"]
            if not valid_id(n):
                raise ValueError("编号无效")
            key = PRIMARY.get(panel, {}).get(n, n)
            if key not in items or n == key:
                items[key] = dict(entry, id=key)
        built_in = panel in PREVIOUS and tuple(items) == PREVIOUS[panel]
        additions = ([200243] if panel == "own" else
                     [n for n in DEFAULTS[panel] if n not in PREVIOUS[panel]])
        for n in additions:
            if len(items) == SIZE_LIMIT:
                break
            if n not in items:
                alias = aliases.get(label_key(panel, n)) if isinstance(aliases, dict) else None
                items[n] = rec(panel, n, alias if valid_name(alias) else None)
        panels[panel] = [items[n] for n in DEFAULTS[panel]] if built_in else list(items.values())
        if panel == "own" and 200243 in items and all(r["id"] != 200243 for r in old):
            panels[panel].insert(1, panels[panel].pop())


def load(home):
    p = Path(home) / PROFILE_NAME
    if p.is_file() and p.stat().st_size <= 128 * 1024:
        try:
            raw = json.loads(p.read_text("utf-8-sig"))
            if raw.get("version") == 1:
                if raw.get("catalog") != 2:
                    upgrade_catalog(raw["panels"], raw.get("labels"))
                panels = check(raw["panels"])
                # Only upgrade old built-in captions. Preserve custom aliases,
                # colours, order and selection without writing to the profile.
                previous = {1058032: "增伤·霖", 1058031: "增伤", 200096: "朝雨轻尘"}
                aliases = raw.get("labels")
                for panel in ("team", "own"):
                    for row in panels[panel]:
                        n = row["id"]
                        if (row["name"] == previous.get(n) and
                                not (isinstance(aliases, dict) and aliases.get(label_key(panel, n)))):
                            row["name"] = LABELS[n]
                return panels
        except (OSError, KeyError, TypeError, ValueError, AttributeError, RecursionError):
            pass
    return preset()


def label_key(panel, n):
    namespace = "skill" if panel == "cd" and n != SISHI else "buff"
    return f"{namespace}:{n}"


def aliases_at(home):
    p = Path(home) / PROFILE_NAME
    try:
        if p.is_file() and p.stat().st_size <= 128 * 1024:
            raw = json.loads(p.read_text("utf-8-sig")).get("labels", {})
            return {
                k: v
                for k, v in raw.items()
                if re.fullmatch(r"(?:buff|skill):[1-9]\d{0,15}", k)
                and valid_name(v)
                and len(v) <= 16
            }
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        pass
    return {}


def store(home, profile, labels=None):
    from yylogs.manual_recording import atomic_json

    check(profile)
    value = {"version": 1, "catalog": 2, "panels": copy.deepcopy(profile), "labels": labels or {}}
    if len(json.dumps(value, ensure_ascii=False, indent=2).encode("utf-8")) > 124 * 1024:
        raise ValueError("监控标注较多，请先精简部分自定义名称。")
    atomic_json(Path(home) / PROFILE_NAME, value)
