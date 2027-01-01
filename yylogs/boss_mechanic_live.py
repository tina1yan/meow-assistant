"""Boss 机制实时识别（只读抓包事件，不改计时 / 结算 / 现有快照）。

数据来源：
  1. 战斗目录下的 events/encounter-events.jsonl：用 npc-health 里的
     actorHash + npcTemplateNo 认出 Boss 实体（如妙算 22800014）。
     对实战中未出现在 npc-health 的 Boss（妙算实战），再用 action 技能前缀兜底。
  2. events/action-events.jsonl：服务器 Skill 同步解出的 cast / end 事件里，
     sourceActorHash 是 Boss 实体、rawSkillId 是技能号。
  3. events/buff-events.jsonl：玩法 Buff（立契通货/备货/送货成功/算珠/雾锁镜台/
     招财进宝/元宝蓄币等）即时触发机制提示。

抓包内核按 500ms 批量落盘，因此这里的提示最多比服务器同步晚约 0.5 秒；
本模块只读文件，不碰采集、计时、快照解析。
"""
from __future__ import annotations

import json
import math
import struct
import time
import zlib
from datetime import datetime
from pathlib import Path

from .maoniang_route import build_route, shop_label_map

GUIDE_FILE = "boss_mechanics.json"
DEFAULT_GUIDE = Path(__file__).resolve().parent / "resources" / GUIDE_FILE
MAX_HISTORY = 5
# 技能结束后的保留时间 / 没有收到 end 时的兜底显示时长（秒）
LINGER_SECONDS = 2.2
MAX_ACTIVE_SECONDS = 9.0
# 同一 Boss 同一技能在短时间内的重复 cast 去重（秒）
DEDUPE_SECONDS = 1.8
# 玩法 Buff 默认去重（秒）
BUFF_DEDUPE_SECONDS = 3.0
# 立契通货：四个掌柜喵的货物标记 Buff -> 掌柜名（游戏内显示名）
MAONIANG_GOODS = {
    "2050070": "元宝龟",
    "2050071": "金丝绣球",
    "2050072": "金箱子",
    "2050073": "铃铛香炉",
}
# 立契通货·阶段开始时游戏会在四家掌柜之一挂“指定掌柜”标记 Buff（标记，zhuizongbiao_id 139~142），
# 游戏中央横幅“立契通货 · 金丝绣球”的名字就来自它（按目标 actor 记录）。
# 注意：2050125 是「余财生威」（投满60枚后的全队增伤），不是掌柜标记，不能收进来。
MAONIANG_PICK_MARKS = {"2050122", "2050123", "2050124", "2050126"}


class BossMechanicLive:
    """跟随当前采集会话读取 Boss 技能/玩法 Buff，输出给 Boss 机制悬浮窗。"""

    def __init__(self, guide_path: Path | str | None = None) -> None:
        self._guide_path = Path(guide_path) if guide_path else DEFAULT_GUIDE
        self._bosses: dict[str, dict] = {}
        self._load_guide()

        self._session: Path | None = None
        self._capture_dir: Path | None = None
        self._battle_dir: Path | None = None
        self._encounter_off = 0
        self._action_off = 0
        self._buff_off = 0
        self._ledger_kind: dict[str, str] = {}
        self._boss_actors: dict[str, str] = {}   # actorHash -> boss_no
        self._buff_boss: str | None = None       # 仅由 buff 反推的 boss_no（补偿识别）
        self._pending: list[dict] = []           # Boss 身份确认前读到的 cast
        self._active: dict | None = None
        self._history: list[dict] = []
        self._seen: dict[tuple, float] = {}      # key -> monotonic
        self._milestone_max: dict[str, int] = {}  # buff_no -> 已触发到的层数
        self._milestone_hit: dict[str, set[int]] = {}
        self._status = "no_capture"
        # 立契通货·铜镜路线（只读 maoniang-mirror.json + 玩法 Buff 状态）
        self._phase_start: str | None = None
        self._phase_running = False
        self._active_shops: dict[str, dict] = {}   # shop actor -> {"state": ..., "since": mono}
        self._shop_goods: dict[str, str] = {}      # 掌柜 actor -> 货物名（元宝龟/金箱子等）
        self._shop_goods_at: dict[str, float] = {}
        self._designated_shop: str | None = None   # 游戏横幅指定的首位投币掌柜
        self._designated_shop_at: float | None = None
        self._liqi_boss: str | None = None
        self._mirror_path: Path | None = None
        self._mirror_sig: tuple[int, int] | None = None
        self._mirror_state: dict | None = None
        self._mirror_route: dict | None = None
        self._mirror_route_key: tuple | None = None
        self._cat_trails: dict[str, list[list[float]]] = {}  # 送货喵实时轨迹（相对场地中心）

    # ── 资源 ──
    def _load_guide(self) -> None:
        try:
            doc = json.loads(self._guide_path.read_text(encoding="utf-8"))
        except Exception:
            return
        bosses = doc.get("bosses") if isinstance(doc, dict) else None
        if isinstance(bosses, dict):
            self._bosses = {str(k): v for k, v in bosses.items() if isinstance(v, dict)}

    @property
    def bosses(self) -> dict[str, dict]:
        return self._bosses

    # ── 对外 ──
    def reset(self) -> None:
        self._capture_dir = None
        self._battle_dir = None
        self._encounter_off = 0
        self._action_off = 0
        self._buff_off = 0
        self._ledger_kind.clear()
        self._boss_actors.clear()
        self._buff_boss = None
        self._pending.clear()
        self._active = None
        self._history.clear()
        self._seen.clear()
        self._milestone_max.clear()
        self._milestone_hit.clear()
        self._phase_start = None
        self._phase_running = False
        self._active_shops.clear()
        self._shop_goods.clear()
        self._shop_goods_at.clear()
        self._designated_shop = None
        self._designated_shop_at = None
        self._liqi_boss = None
        self._mirror_path = None
        self._mirror_sig = None
        self._mirror_state = None
        self._mirror_route = None
        self._mirror_route_key = None
        self._cat_trails.clear()
        self._status = "no_capture"

    def _reset_battle(self) -> None:
        self._encounter_off = 0
        self._action_off = 0
        self._buff_off = 0
        self._ledger_kind.clear()
        self._boss_actors.clear()
        self._buff_boss = None
        self._pending.clear()
        self._active = None
        self._history.clear()
        self._seen.clear()
        self._milestone_max.clear()
        self._milestone_hit.clear()
        self._phase_start = None
        self._phase_running = False
        self._active_shops.clear()
        self._shop_goods.clear()
        self._shop_goods_at.clear()
        self._designated_shop = None
        self._designated_shop_at = None
        self._liqi_boss = None
        self._mirror_path = None
        self._mirror_sig = None
        self._mirror_state = None
        self._mirror_route = None
        self._mirror_route_key = None
        self._cat_trails.clear()

    def poll(self, session: Path | str | None) -> dict:
        """读一轮新事件，返回给悬浮窗的只读状态。"""
        session_path = Path(session) if session else None
        if session_path != self._session:
            # 换会话时只重置解析游标；旧场的历史与提示也一起清掉。
            self._session = session_path
            self._capture_dir = None
            self._battle_dir = None
            self._reset_battle()
            self._status = "no_capture" if session_path is None else "waiting_capture"

        if session_path is None:
            return self._snapshot()

        capture = self._find_capture_dir(session_path)
        if capture is None:
            self._status = "waiting_capture"
            return self._snapshot()
        self._capture_dir = capture

        battle = self._find_battle_dir(capture)
        if battle is None:
            self._status = "waiting_battle"
            return self._snapshot()
        if battle != self._battle_dir:
            self._battle_dir = battle
            self._reset_battle()

        self._read_lines(battle / "events" / "encounter-events.jsonl", self._on_encounter, "encounter")
        self._read_lines(battle / "events" / "action-events.jsonl", self._on_action, "action")
        self._read_lines(battle / "events" / "buff-events.jsonl", self._on_buff, "buff")
        self._flush_pending()
        self._expire_active()
        self._refresh_mirror_route(capture)
        return self._snapshot()

    # ── 目录与增量读 ──
    @staticmethod
    def _find_capture_dir(session: Path) -> Path | None:
        root = session / "packet" / "sessions"
        try:
            candidates = sorted(
                (p for p in root.glob("*/capture") if p.is_dir()),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
        except OSError:
            return None
        return candidates[0] if candidates else None

    @staticmethod
    def _find_battle_dir(capture: Path) -> Path | None:
        root = capture / "battles"
        try:
            dirs = [p for p in root.iterdir() if p.is_dir()]
        except OSError:
            return None
        if not dirs:
            return None

        def stamp(p: Path) -> float:
            events = p / "events"
            try:
                names = [
                    p,
                    events,
                ]
                for stem in ("action-events", "buff-events", "encounter-events"):
                    names.extend((events / f"{stem}.jsonl", events / f"{stem}.jsonl.ylz"))
                return max(q.stat().st_mtime for q in names if q.exists())
            except OSError:
                return 0.0

        return max(dirs, key=stamp)

    @staticmethod
    def _decode_ylz_frames(chunk: bytes, pos: int, total: int):
        """Yield (new_pos, payload) for complete YLZ1 frames in chunk.

        Live packet pipeline appends YLZ1 frames (12-byte header + zlib block)
        while a battle is active; a partially written trailing frame is left
        unread until the next poll.
        """
        while pos + 12 <= total:
            header = chunk[pos:pos + 12]
            if header[:4] != b"YLZ1":
                break
            try:
                encoded, decoded = struct.unpack("<II", header[4:12])
            except struct.error:
                break
            if not (0 < encoded <= 8 * 1024 * 1024 and 0 < decoded <= 8 * 1024 * 1024):
                break
            end = pos + 12 + encoded
            if end > total:
                break
            try:
                payload = zlib.decompress(chunk[pos + 12:end])
            except zlib.error:
                break
            if len(payload) != decoded:
                break
            yield end, payload
            pos = end

    def _read_lines(self, path: Path, handler, which: str) -> None:
        off_attr = {
            "encounter": "_encounter_off",
            "action": "_action_off",
            "buff": "_buff_off",
            "damage": "_damage_off",
        }[which]
        plain = path
        packed = Path(str(path) + ".ylz")
        if plain.is_file():
            kind, source = "plain", plain
        elif packed.is_file():
            kind, source = "ylz", packed
        else:
            return
        offset = getattr(self, off_attr)
        if self._ledger_kind.get(which) != kind:
            # 旧记录可能是明文，新抓包默认 YLZ1；切换格式时游标不能沿用
            self._ledger_kind[which] = kind
            offset = 0
        try:
            size = source.stat().st_size
        except OSError:
            return
        if size < offset:  # 文件被截断/重建
            offset = 0
        if size == offset:
            setattr(self, off_attr, offset)
            return
        try:
            with source.open("rb") as fh:
                fh.seek(offset)
                chunk = fh.read(size - offset)
        except OSError:
            return
        if not chunk:
            return

        if kind == "ylz":
            consumed = offset
            for end, payload in self._decode_ylz_frames(chunk, 0, len(chunk)):
                consumed = offset + end
                for raw in payload.splitlines():
                    raw = raw.strip()
                    if not raw:
                        continue
                    try:
                        row = json.loads(raw.decode("utf-8"))
                    except Exception:
                        continue
                    if isinstance(row, dict):
                        handler(row)
            setattr(self, off_attr, consumed)
            return

        # 明文 JSONL：只处理到最后一个完整换行，半行留到下一轮
        end = chunk.rfind(b"\n")
        if end < 0:
            return
        complete = chunk[: end + 1]
        consumed = offset + len(complete)
        setattr(self, off_attr, consumed)
        for raw in complete.splitlines():
            raw = raw.strip()
            if not raw:
                continue
            try:
                row = json.loads(raw.decode("utf-8"))
            except Exception:
                continue
            if isinstance(row, dict):
                handler(row)

    # ── 通用去重 / 推送 ──
    def _is_dup(self, key: tuple, seconds: float, now: float) -> bool:
        last = self._seen.get(key)
        if last is not None and now - last < seconds:
            return True
        self._seen[key] = now
        if len(self._seen) > 300:
            cutoff = now - 120.0
            self._seen = {k: v for k, v in self._seen.items() if v >= cutoff}
        return False

    def _push_event(self, boss_no: str, key: tuple, name: str, response: str,
                    desc: str, official: bool, observed_at, kind: str,
                    ttl: float, dedupe: float, skill_id: str,
                    actor: str = "", now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        if self._is_dup(key, max(0.0, dedupe), now):
            return False
        boss = self._bosses.get(boss_no) or {}
        boss_name = str(boss.get("name") or "Boss")
        response = str(response or "").strip()
        desc = str(desc or "").strip()
        if not response:
            response = "该技能暂无官方应对说明"
        official = bool(official) and bool(response)
        try:
            stamp_text = datetime.now().strftime("%H:%M:%S")
        except Exception:
            stamp_text = ""
        expiry = max(float(ttl or MAX_ACTIVE_SECONDS), 0.2)
        event = {
            "boss": boss_name,
            "skill_id": str(skill_id),
            "name": name,
            "response": response,
            "desc": desc,
            "official": official,
            "observedAt": observed_at,
            "kind": kind,
            "started_mono": now,
            "ended": False,
            "ended_mono": 0.0,
            "expires_mono": now + expiry,
            "time": stamp_text,
            "actor": actor,
        }
        self._active = event
        self._history.insert(0, {
            "time": stamp_text, "name": name, "response": response,
            "official": official, "skill_id": str(skill_id),
        })
        del self._history[MAX_HISTORY:]
        return True

    # ── 事件处理 ──
    def _on_encounter(self, row: dict) -> None:
        if row.get("kind") != "npc-health":
            return
        actor = str(row.get("actorHash") or "")
        if not actor or row.get("available") is False:
            return
        try:
            template = str(int(row.get("npcTemplateNo")))
        except (TypeError, ValueError):
            return
        if template in self._bosses:
            self._boss_actors[actor] = template

    @staticmethod
    def _skill_key(skill_id) -> str:
        try:
            return str(int(skill_id))
        except (TypeError, ValueError):
            return str(skill_id)

    def _infer_boss_from_skill(self, skill_key: str) -> str | None:
        """妙算实战中 npc-health 没有 22800014 模板，用 Boss 专属技能兜底识别。"""
        for boss_no, boss in self._bosses.items():
            detect_skills = boss.get("action_detect_skills")
            if isinstance(detect_skills, (list, tuple, set)) and detect_skills:
                if skill_key in {str(x) for x in detect_skills}:
                    return boss_no
                continue
            prefix = str(boss.get("action_detect_prefix") or "")
            if not prefix or not skill_key.startswith(prefix):
                continue
            exclude = {str(x) for x in (boss.get("action_detect_exclude") or [])}
            if skill_key in exclude:
                continue
            return boss_no
        return None

    def _on_action(self, row: dict) -> None:
        kind = str(row.get("actionKind") or "")
        actor = str(row.get("sourceActorHash") or "")
        skill_id = row.get("rawSkillId")
        if not actor or skill_id is None:
            return
        skill_key = self._skill_key(skill_id)

        if kind in ("cast", "snapshot"):
            # snapshot 只认队列技能：战斗中途开采时，正在放的技能也能提示
            if kind == "snapshot" and str(row.get("queue") or "") != "skill":
                return
            boss_no = self._boss_actors.get(actor)
            if boss_no is None:
                boss_no = self._infer_boss_from_skill(skill_key)
                if boss_no is not None:
                    self._boss_actors[actor] = boss_no
            if boss_no is None:
                # 还没认出谁是 Boss（或不是 Boss）：先存着，等 encounter 确认
                self._pending.append({
                    "actor": actor, "skill_id": skill_key,
                    "observedAt": row.get("observedAt"),
                    "kind": kind,
                })
                if len(self._pending) > 40:
                    self._pending = self._pending[-40:]
                return
            self._accept_cast(boss_no, actor, skill_key, row.get("observedAt"), kind)
        elif kind == "end":
            active = self._active
            if active and active.get("actor") == actor and active.get("skill_id") == skill_key:
                active["ended"] = True
                active["ended_mono"] = time.monotonic()

    def _flush_pending(self) -> None:
        if not self._pending or not self._boss_actors:
            return
        pending, self._pending = self._pending, []
        for item in pending:
            boss_no = self._boss_actors.get(item["actor"])
            if boss_no is None:
                continue
            self._accept_cast(boss_no, item["actor"], item["skill_id"],
                              item.get("observedAt"), item.get("kind") or "cast")

    def _accept_cast(self, boss_no: str, actor: str, skill_key: str,
                     observed_at, kind: str = "cast") -> None:
        boss = self._bosses.get(boss_no) or {}
        skills = boss.get("skills") if isinstance(boss.get("skills"), dict) else {}
        skill = skills.get(skill_key) if skills else None
        if skill is None and boss.get("suppress_unknown"):
            return
        if isinstance(skill, dict) and skill.get("hidden"):
            return

        now = time.monotonic()
        if isinstance(skill, dict):
            dedupe = float(skill.get("dedupe_seconds")
                           or boss.get("default_dedupe_seconds")
                           or DEDUPE_SECONDS)
            event_key = skill.get("event_key")
            ttl = float(skill.get("ttl") or MAX_ACTIVE_SECONDS)
            name = str(skill.get("name") or f"技能 #{skill_key}")
            response = str(skill.get("response") or "").strip()
            desc = str(skill.get("desc") or "").strip()
            official = bool(skill.get("official"))
            if not response:
                response = "该技能暂无官方应对说明"
        else:
            dedupe = float(boss.get("default_dedupe_seconds") or DEDUPE_SECONDS)
            event_key = None
            ttl = MAX_ACTIVE_SECONDS
            name = f"未知技能 #{skill_key}"
            response = "该技能暂未收录名称与应对方法"
            desc = ""
            official = False

        key = ("mech", str(event_key)) if event_key else (actor, skill_key)
        self._push_event(
            boss_no, key, name, response, desc, official,
            observed_at, kind, ttl, dedupe, skill_key, actor=actor, now=now,
        )

    def _find_buff(self, buff_no: str) -> tuple[str | None, dict | None]:
        for boss_no, boss in self._bosses.items():
            buffs = boss.get("buffs")
            if not isinstance(buffs, dict):
                continue
            cfg = buffs.get(buff_no)
            if isinstance(cfg, dict):
                return boss_no, cfg
        return None, None

    def _on_buff(self, row: dict) -> None:
        raw_no = row.get("buffNo")
        if raw_no is None:
            return
        buff_no = self._skill_key(raw_no)
        self._on_maoniang_buff(buff_no, row)
        boss_no, cfg = self._find_buff(buff_no)
        if boss_no is None or cfg is None:
            return
        if self._buff_boss is None:
            self._buff_boss = boss_no
        kind = str(row.get("kind") or "")
        if kind == "remove_candidate":
            self._milestone_max.pop(buff_no, None)
            self._milestone_hit.pop(buff_no, None)
            return
        if kind == "field_patch":
            return

        charge = None
        for source in (row.get("charge_level"), (row.get("changes") or {}).get("charge_level")
                       if isinstance(row.get("changes"), dict) else None):
            if source is None:
                continue
            try:
                charge = int(float(source))
                break
            except (TypeError, ValueError):
                continue

        observed_at = row.get("observedAt")
        boss = self._bosses.get(boss_no) or {}
        desc = str(cfg.get("desc") or "").strip()
        official = bool(cfg.get("official"))

        # 里程碑型 Buff（招财进宝 20/40/60 枚）：只在跨过阈值时提示一次
        milestones = cfg.get("milestones")
        if isinstance(milestones, dict) and milestones:
            if kind not in ("apply_candidate", "snapshot", "update") or charge is None:
                return
            try:
                thresholds = sorted(int(k) for k in milestones if int(k) > 0)
            except (TypeError, ValueError):
                return
            hit = self._milestone_hit.setdefault(buff_no, set())
            crossed = [t for t in thresholds if charge >= t]
            if not crossed:
                return
            highest = crossed[-1]
            prev = self._milestone_max.get(buff_no, 0)
            for t in crossed:
                hit.add(t)
            if highest <= prev:
                return
            self._milestone_max[buff_no] = highest
            node = milestones.get(str(highest)) or milestones.get(highest)
            if not isinstance(node, dict):
                return
            ttl = float(cfg.get("ttl") or 4.5)
            dedupe = float(cfg.get("dedupe_seconds") or BUFF_DEDUPE_SECONDS)
            self._push_event(
                boss_no, ("mech", f"buff:{buff_no}:{highest}"),
                str(node.get("name") or f"{cfg.get('name') or buff_no}·{highest}"),
                str(node.get("response") or ""),
                desc, official, observed_at, kind,
                ttl, dedupe, f"buff:{buff_no}", actor="buff",
            )
            return

        trigger_kinds = cfg.get("trigger_kinds") or ["apply_candidate", "snapshot"]
        if kind not in trigger_kinds:
            return
        event_key = str(cfg.get("event_key") or f"buff_{buff_no}")
        name = str(cfg.get("name") or f"Buff #{buff_no}")
        response = str(cfg.get("response") or "").strip()
        if not response:
            response = "暂无应对说明"
        ttl = float(cfg.get("ttl") or MAX_ACTIVE_SECONDS)
        dedupe = float(cfg.get("dedupe_seconds")
                       or boss.get("default_dedupe_seconds")
                       or BUFF_DEDUPE_SECONDS)
        self._push_event(
            boss_no, ("mech", event_key), name, response, desc, official,
            observed_at, kind, ttl, dedupe, f"buff:{buff_no}", actor="buff",
        )

    def _expire_active(self) -> None:
        # 机制提示不按时间/技能结束自动消失，持续显示到下一个机制替换；
        # 仅在换场（_reset_battle/reset）时清空。
        return

    # ── 给界面的快照 ──
    def _snapshot(self) -> dict:
        boss_name = ""
        for boss_no in self._boss_actors.values():
            boss = self._bosses.get(boss_no)
            if boss:
                boss_name = str(boss.get("name") or "")
                break
        if not boss_name and self._buff_boss:
            boss = self._bosses.get(self._buff_boss) or {}
            boss_name = str(boss.get("name") or "")
        status = self._status
        if self._session is None:
            status = "no_capture"
        elif self._capture_dir is None:
            status = "waiting_capture"
        elif self._battle_dir is None:
            status = "waiting_battle"
        elif boss_name:
            status = "ready"
        else:
            status = "waiting_boss"
        active = None
        if self._active:
            active = {k: v for k, v in self._active.items()
                      if k not in ("actor", "started_mono", "ended_mono", "expires_mono")}
            active["age"] = max(0.0, time.monotonic() - float(self._active.get("started_mono") or 0.0))
            snapshot_skill = str(active.get("skill_id") or "")
            snapshot_name = str(active.get("name") or "")
            if (snapshot_skill in ("buff:2050068", "buff:2050047")
                    or "立契通货" in snapshot_name):
                labels = self._active_shop_display_names()
                if labels:
                    base_name = "立契通货" if "立契通货" in snapshot_name else snapshot_name
                    label_text = "、".join(labels)
                    if base_name == "立契通货":
                        # 不显示“推荐掌柜”，直接提示要把金币丢给哪个掌柜。
                        active["name"] = f"{base_name} · 丢{label_text}的金币"
                    else:
                        active["name"] = f"{base_name} · {label_text}"
        return {
            "status": status,
            "boss": boss_name,
            "active": active,
            "history": list(self._history),
            "mirror_route": self._mirror_route_snapshot(),
            "ts": time.monotonic(),
        }

    # ── 立契通货·铜镜路线 ──
    def _on_maoniang_buff(self, buff_no: str, row: dict) -> None:
        target = str(row.get("targetActorHash") or "")
        kind = str(row.get("kind") or "")
        observed = row.get("observedAt")
        if buff_no in MAONIANG_PICK_MARKS:
            if kind in ("apply_candidate", "snapshot", "update") and target:
                self._designated_shop = target
                ts = self._parse_ts(observed)
                if ts is not None:
                    self._designated_shop_at = ts
            elif kind in ("remove_candidate", "remove") and target == self._designated_shop:
                self._designated_shop = None
                self._designated_shop_at = None
            return
        if buff_no in MAONIANG_GOODS:
            if target and kind in ("apply_candidate", "snapshot", "update"):
                self._shop_goods[target] = MAONIANG_GOODS[buff_no]
                ts = self._parse_ts(observed)
                if ts is not None:
                    self._shop_goods_at[target] = ts
            elif target and kind in ("remove_candidate", "remove"):
                # 货物标记会在备货完成、送货猫出发时被游戏移除；本阶段内仍保留
                # 掌柜->货物名映射，避免提示标题在出发后突然退回“左上掌柜”。
                # 下一阶段开始时会按 _shop_goods_at 清理旧阶段残留。
                pass
            return
        if buff_no == "2050068":
            if kind in ("remove_candidate", "remove"):
                self._phase_running = False
                self._active_shops.clear()
                self._designated_shop = None
                self._designated_shop_at = None
                self._mirror_route = None
                self._mirror_route_key = None
                return
            if kind in ("apply_candidate", "snapshot", "update"):
                # 每次阶段开始会给 8 个 AIAvatar 批量挂 2050068，同批时间相同只认第一次
                prev = self._parse_ts(self._phase_start)
                now_ts = self._parse_ts(observed)
                if prev is None or now_ts is None or abs(now_ts - prev) > 1.0:
                    self._phase_start = observed
                    self._phase_running = True
                    self._active_shops.clear()
                    self._mirror_route = None
                    self._mirror_route_key = None
                    self._cat_trails.clear()
                    # 同批先到的货物/指定掌柜标记保留，只清掉上一阶段残留的旧标记
                    if now_ts is not None:
                        cutoff = now_ts - 1.5
                        for actor in list(self._shop_goods_at):
                            if self._shop_goods_at.get(actor, 0.0) < cutoff:
                                self._shop_goods.pop(actor, None)
                                self._shop_goods_at.pop(actor, None)
                        if (self._designated_shop_at is None
                                or self._designated_shop_at < cutoff):
                            self._designated_shop = None
                            self._designated_shop_at = None
            return
        if not target:
            return
        if buff_no == "2050084":
            if kind in ("apply_candidate", "snapshot", "update"):
                try:
                    charge = int(float(row.get("charge_level") or 0))
                except (TypeError, ValueError):
                    charge = 0
                now = time.monotonic()
                ev_ts = self._parse_ts(observed)
                rec = self._active_shops.get(target)
                if rec is None:
                    rec = {"state": "投币中", "since": now, "updated": now,
                           "coin_ts": ev_ts if ev_ts is not None else now,
                           "charge": 0, "selected": False}
                    self._active_shops[target] = rec
                rec["charge"] = max(int(rec.get("charge") or 0), charge) if rec.get("selected") else charge
                if not rec.get("selected"):
                    rec["state"] = "投币中"
                rec["updated"] = now
                rec["coin_ts"] = ev_ts if ev_ts is not None else now
                self._liqi_boss = self._liqi_boss or "22800014"
                return
        if buff_no == "2050047":
            now = time.monotonic()
            if kind in ("apply_candidate", "snapshot"):
                rec = self._active_shops.setdefault(
                    target, {"state": "备货中·可转镜", "since": now, "updated": now,
                             "coin_ts": 0.0, "charge": 0, "selected": False})
                rec["state"] = "备货中·可转镜"
                rec["selected"] = True
                rec["since"] = now
                rec["updated"] = now
            elif kind in ("remove_candidate", "remove"):
                rec = self._active_shops.setdefault(
                    target, {"state": "已出发", "since": now, "updated": now,
                             "coin_ts": 0.0, "charge": 0, "selected": False})
                rec["state"] = "已出发"
                rec["selected"] = True
                rec["since"] = now
                rec["updated"] = now
            return
        if buff_no in ("2050094", "2050107") and kind in ("apply_candidate", "snapshot"):
            self._liqi_boss = self._liqi_boss or "22800014"
            if buff_no == "2050107":
                self._active_shops.clear()
                self._phase_running = False
            else:
                order = self._active_maoniang_actors()
                launched = [a for a in order
                            if (self._active_shops.get(a) or {}).get("selected")
                            and (self._active_shops.get(a) or {}).get("state") == "已出发"]
                pool = launched or [a for a in order
                                    if (self._active_shops.get(a) or {}).get("selected")
                                    or int((self._active_shops.get(a) or {}).get("charge") or 0) >= 3]
                if pool:
                    self._active_shops.pop(pool[0], None)
                if not self._active_shops:
                    self._phase_running = False
            self._mirror_route = None
            self._mirror_route_key = None
            return
        if buff_no == "2050051" and kind in ("apply_candidate", "snapshot"):
            self._liqi_boss = self._liqi_boss or "22800014"

    @staticmethod
    def _parse_ts(text) -> float | None:
        if not text:
            return None
        try:
            s = str(text).strip().replace("Z", "+00:00")
            dt = datetime.fromisoformat(s)
            return dt.timestamp()
        except Exception:
            return None

    def _refresh_mirror_route(self, capture: Path) -> None:
        path = capture / "maoniang-mirror.json"
        try:
            stat = path.stat()
            sig = (int(stat.st_mtime_ns), int(stat.st_size))
        except OSError:
            if self._mirror_state is not None or self._mirror_route is not None:
                self._mirror_path = None
                self._mirror_sig = None
                self._mirror_state = None
                self._mirror_route = None
                self._mirror_route_key = None
                self._cat_trails.clear()
            return
        if path != self._mirror_path or sig != self._mirror_sig:
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                return
            self._mirror_path = path
            self._mirror_sig = sig
            self._mirror_state = doc if isinstance(doc, dict) else None
            if isinstance(self._mirror_state, dict):
                self._update_cat_trails()
        if not isinstance(self._mirror_state, dict):
            return
        active = self._active_maoniang_actors()
        key = (
            self._mirror_state.get("revision"),
            self._mirror_state.get("updatedAt"),
            tuple(active),
            self._phase_start,
            self._phase_running,
            self._designated_shop,
            tuple((a, v.get("state")) for a, v in (
                (a, self._active_shops.get(a, {})) for a in active)),
        )
        if key == self._mirror_route_key:
            return
        self._mirror_route_key = key
        if not active:
            # 立契通货阶段一开始（还没投第一枚币）就先给出最优掌柜的铜镜路线，
            # 玩家开始投币后立刻切换成实际投币掌柜的路线。
            self._mirror_route = self._preview_phase_route() if self._phase_running else None
            return
        # 投币一开始（2050084 第 1 枚）就立即给出该掌柜的路线；同时投多个
        # 掌柜时先尝试双路同送，目标点不足或冲突时退回优先级最高的一路。
        # 双路无解时只回退到“最近投币的掌柜”单路；不能再遍历其他掌柜，
        # 否则最近投币那家无解时会错误显示成另一家的线路。
        groups = []
        if len(active) >= 2:
            groups.append(active[:2])
        groups.append([active[0]])
        route = None
        no_solution = None
        for group in groups:
            try:
                candidate = build_route(
                    self._mirror_state,
                    group,
                    phase_start=self._phase_start,
                    shop_states={a: self._active_shops.get(a, {}).get("state") for a in group},
                )
            except Exception:
                candidate = None
            if not isinstance(candidate, dict):
                continue
            if candidate.get("status") == "ok":
                route = candidate
                break
            if no_solution is None or len(group) == 1:
                # 双路无解后，单路候选（即使是 no_solution）代表最近投币掌柜，
                # 用它替换双路的 no_solution，避免标题同时列两家或显示别家。
                no_solution = candidate
        self._mirror_route = route if route is not None else no_solution

    def _preview_phase_route(self) -> dict | None:
        """立契通货刚出现、还没人投币时：优先按游戏横幅指定掌柜展示路线。"""
        state = self._mirror_state
        if not isinstance(state, dict):
            return None
        designated = str(self._designated_shop or "")
        if designated:
            known = {str(s.get("actor") or "") for s in (state.get("shops") or [])
                     if isinstance(s, dict)}
            if designated in known:
                try:
                    cand = build_route(
                        state, [designated], phase_start=self._phase_start,
                        shop_states={designated: "待投币"},
                    )
                except Exception:
                    cand = None
                # 已指定掌柜时只展示它的路线（无解也返回它自己的 no_solution），
                # 不能退回成其他货物掌柜的路线，否则横幅是元宝龟、线路却成金箱子。
                return cand if isinstance(cand, dict) else None
        candidates = []
        for shop in state.get("shops") or []:
            if not isinstance(shop, dict):
                continue
            actor = str(shop.get("actor") or "")
            if not actor:
                continue
            try:
                cand = build_route(
                    state, [actor], phase_start=self._phase_start,
                    shop_states={actor: "待投币"},
                )
            except Exception:
                cand = None
            if not isinstance(cand, dict) or cand.get("status") != "ok":
                continue
            routes = [rt for rt in (cand.get("routes") or []) if isinstance(rt, dict)]
            if not routes:
                continue
            turns = [t for t in (cand.get("turns") or []) if isinstance(t, dict)]
            blocked_changes = sum(1 for t in turns if t.get("blocked"))
            turns_total = sum(int(t.get("turns") or 1) for t in turns)
            events = 0
            center_hits = 0
            for rt in routes:
                for ev in rt.get("events") or []:
                    if not isinstance(ev, dict):
                        continue
                    events += 1
                    if ev.get("type") == "mirror" and ev.get("role") == "C":
                        center_hits += 1
            cost = turns_total * 2.0 + blocked_changes * 1.5 + events
            score = (round(cost, 3), blocked_changes, turns_total, events, center_hits)
            candidates.append((score, cand))
        if not candidates:
            return None
        candidates.sort(key=lambda item: item[0])
        return candidates[0][1]

    def _active_maoniang_actors(self) -> list[str]:
        """按投币进展排序当前立契阶段已开始投币/备货的掌柜。"""
        rows = list(self._active_shops.items())
        rows.sort(key=lambda item: (
            # 以最近一次“实际投币”事件时间为第一优先级：刚丢金币的掌柜立刻排到第一；
            # 其他掌柜后来的“备货/出发”状态更新不能把它挤到后面，否则单路回退会
            # 显示成别人的线路。没有投币时间的旧记录才退回 updated。
            float(item[1].get("coin_ts") or item[1].get("updated") or item[1].get("since") or 0.0),
            float(item[1].get("updated") or item[1].get("since") or 0.0),
            bool(item[1].get("selected")),
            int(item[1].get("charge") or 0),
        ), reverse=True)
        return [actor for actor, _ in rows]

    def _active_shop_display_names(self) -> list[str]:
        """当前提示要显示的掌柜名（元宝龟/金箱子等，缺标记时退回方位名）。"""
        actors: list[str] = []
        route = self._mirror_route if isinstance(self._mirror_route, dict) else {}
        routes = route.get("routes") if isinstance(route.get("routes"), list) else []
        for rt in routes:
            if not isinstance(rt, dict):
                continue
            actor = str(rt.get("shop_actor") or "")
            if actor and actor not in actors:
                actors.append(actor)
        if not actors:
            actors = self._active_maoniang_actors()
        mapping = shop_label_map(self._mirror_state or {})
        names: list[str] = []
        for actor in actors:
            name = str(self._shop_goods.get(actor) or "").strip()
            if not name:
                corner = (mapping.get(actor) or "").strip()
                name = f"{corner}掌柜" if corner else ""
            if name and name not in names:
                names.append(name)
        return names[:2]

    def _mirror_center(self) -> tuple[float, float] | None:
        state = self._mirror_state
        if not isinstance(state, dict):
            return None
        for key in ("mirrors", "shops"):
            rows = [r for r in (state.get(key) or [])
                    if isinstance(r, dict) and isinstance(r.get("pos"), list) and len(r["pos"]) >= 2]
            if key == "mirrors" and len(rows) < 5:
                continue
            if rows:
                return (sum(float(r["pos"][0]) for r in rows) / len(rows),
                        sum(float(r["pos"][1]) for r in rows) / len(rows))
        return None

    def _update_cat_trails(self) -> None:
        """记录送货喵实时轨迹（相对场地中心）；跨飞天镜传送时断开旧轨迹。"""
        center = self._mirror_center()
        if center is None or not isinstance(self._mirror_state, dict):
            return
        cx, cz = center
        cats = [c for c in (self._mirror_state.get("cats") or [])
                if isinstance(c, dict) and c.get("actor")]
        live_actors = set()
        for cat in cats:
            actor = str(cat.get("actor"))
            live_actors.add(actor)
            trail = self._cat_trails.setdefault(actor, [])
            points = []
            spawn = cat.get("spawn_pos")
            if not trail and isinstance(spawn, list) and len(spawn) >= 2:
                try:
                    points.append([round(float(spawn[0]) - cx, 3), round(float(spawn[1]) - cz, 3)])
                except (TypeError, ValueError):
                    pass
            pos = cat.get("pos")
            if isinstance(pos, list) and len(pos) >= 2:
                try:
                    points.append([round(float(pos[0]) - cx, 3), round(float(pos[1]) - cz, 3)])
                except (TypeError, ValueError):
                    pass
            for pt in points:
                if trail:
                    dist = math.hypot(pt[0] - trail[-1][0], pt[1] - trail[-1][1])
                    if dist > 6.0:
                        trail.clear()
                    elif dist < 0.12:
                        continue
                trail.append(pt)
            if len(trail) > 36:
                del trail[:-36]
        for actor in list(self._cat_trails):
            if actor not in live_actors:
                self._cat_trails.pop(actor, None)

    def _live_cat_rows(self, route_out: dict) -> list[dict]:
        """把当前路线对应的送货喵实时位置/朝向交给小地图画箭头。"""
        state = self._mirror_state
        center = self._mirror_center()
        if not isinstance(state, dict) or center is None:
            return []
        routes = [rt for rt in (route_out.get("routes") or []) if isinstance(rt, dict)]
        if not routes:
            return []
        cx, cz = center
        shops = {str(s.get("actor") or ""): s for s in (route_out.get("shops") or [])
                 if isinstance(s, dict)}
        route_by_corner: dict[str, int] = {}
        for idx, rt in enumerate(routes[:2]):
            shop_actor = str(rt.get("shop_actor") or "")
            corner = str((shops.get(shop_actor) or {}).get("corner") or "")
            if corner:
                route_by_corner[corner] = idx
        live: list[dict] = []
        for cat in state.get("cats") or []:
            if not isinstance(cat, dict) or not cat.get("actor"):
                continue
            pos = cat.get("pos")
            if not isinstance(pos, list) or len(pos) < 2:
                continue
            try:
                dx = round(float(pos[0]) - cx, 3)
                dz = round(float(pos[1]) - cz, 3)
            except (TypeError, ValueError):
                continue
            idx = None
            gb_raw = cat.get("good_buff")
            try:
                good_name = MAONIANG_GOODS.get(str(int(gb_raw))) if gb_raw is not None else None
            except (TypeError, ValueError):
                good_name = None
            if good_name:
                for i, rt in enumerate(routes[:2]):
                    if str(rt.get("shop_name") or "") == good_name:
                        idx = i
                        break
            if idx is None:
                spawn = cat.get("spawn_pos") if isinstance(cat.get("spawn_pos"), list) else pos
                try:
                    sdx = float(spawn[0]) - cx
                    sdz = float(spawn[1]) - cz
                except (TypeError, ValueError, IndexError):
                    continue
                corner = ("R" if sdx >= 0 else "L") + ("U" if sdz >= 0 else "D")
                idx = route_by_corner.get(corner)
            if idx is None:
                continue
            yaw = cat.get("yaw")
            try:
                yaw = float(yaw)
            except (TypeError, ValueError):
                yaw = None
            trail = self._cat_trails.get(str(cat["actor"])) or []
            live.append({
                "actor": str(cat["actor"]),
                "route_index": idx,
                "shop_name": str(routes[idx].get("shop_name") or ""),
                "good_name": str(good_name or ""),
                "pos": [dx, dz],
                "yaw": yaw,
                "speed": cat.get("speed"),
                "trail": [list(p) for p in trail[-28:]],
            })
        return live

    def _mirror_route_snapshot(self) -> dict | None:
        route = self._mirror_route
        if not isinstance(route, dict):
            return route
        out = dict(route)
        goods = self._shop_goods
        if isinstance(route.get("routes"), list):
            routes = []
            for rt in route["routes"]:
                if not isinstance(rt, dict):
                    routes.append(rt)
                    continue
                item = dict(rt)
                actor = str(rt.get("shop_actor") or "")
                name = goods.get(actor)
                if name:
                    item["shop_name"] = name
                routes.append(item)
            out["routes"] = routes
        if isinstance(route.get("shops"), list):
            shops = []
            for shop in route["shops"]:
                if not isinstance(shop, dict):
                    shops.append(shop)
                    continue
                item = dict(shop)
                name = goods.get(str(shop.get("actor") or ""))
                if name:
                    item["name"] = name
                shops.append(item)
            out["shops"] = shops
        # 用四角掌柜货物名做方位锚点：玩家在 3D 场景里对照「某货物侧」比记左上/右下直观
        corner_goods = {}
        for shop in out.get("shops") or []:
            if isinstance(shop, dict):
                corner = str(shop.get("corner") or "")
                name = str(shop.get("name") or "").strip()
                if corner and name:
                    corner_goods[corner] = name
        if corner_goods:
            if isinstance(out.get("mirrors"), list):
                mirrors = []
                for mirror in out["mirrors"]:
                    if not isinstance(mirror, dict):
                        mirrors.append(mirror)
                        continue
                    item = dict(mirror)
                    anchor = corner_goods.get(str(mirror.get("role") or ""))
                    if anchor:
                        item["anchor"] = anchor
                    mirrors.append(item)
                out["mirrors"] = mirrors
            if isinstance(out.get("turns"), list) and out["turns"]:
                new_turns = []
                parts = []
                for turn in out["turns"]:
                    if not isinstance(turn, dict):
                        new_turns.append(turn)
                        continue
                    item = dict(turn)
                    anchor = corner_goods.get(str(turn.get("role") or ""))
                    if anchor:
                        item["anchor"] = anchor
                    new_turns.append(item)
                    extra = "（黑雾，先投3币驱散）" if item.get("blocked") else ""
                    n_turns = int(item.get("turns") or 1)
                    if anchor:
                        parts.append(f"{anchor}侧铜镜{extra}（{n_turns}下）")
                    else:
                        parts.append(f"{item.get('label') or ''}铜镜{extra}（{n_turns}下）")
                out["turns"] = new_turns
                out["turns_text"] = "转：" + "、".join(parts)
        out["live_cats"] = self._live_cat_rows(out)
        return out
