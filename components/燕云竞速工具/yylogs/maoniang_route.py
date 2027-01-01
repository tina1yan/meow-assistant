"""立契通货·铜镜路线求解（只读计算，不碰计时/结算/快照）。

规则来自 2026-12-27 妙算实战抓包验证：
  5 面铜镜：中心 1 面 + 四个斜角各 1 面。
  铜镜是单面反光镜，有 4 个朝向（yaw = 0 / -π/2 / π / +π/2，每次转动 -90°）：
    yaw 0 法线朝 +z，yaw -π/2 朝 -x，yaw π 朝 -z，yaw +π/2 朝 +x。
    猫必须从正面撞上铜镜才会反射；撞到背面视为路线无效（铜镜会挡住猫）。
    反射轴：法线沿 z（0/π）翻 z 分量；法线沿 x（±π/2）翻 x 分量。
  每次转动 90°（-π/2），所以每面镜可能需要 0~3 次转动调整到要求的正面朝向。
  送猫咪从被标记的掌柜位置出发，沿对角线撞向同象限的斜角铜镜；
  撞镜后方向吸附为 45° 对角线继续走；经过中心铜镜同样反射；
  撞到边缘飞天镜会被传送到对侧出口，速度分量翻转一次并朝对侧斜角镜行进；
  碰到当前阶段的 22800030 目标点即送达。

本模块是纯函数求解器：给定 maoniang-mirror.json 状态 + 当前被标记掌柜
（2050084 / 2050047 的 targetActorHash），输出需要转动的铜镜和各路路线。
"""
from __future__ import annotations

import math
from datetime import datetime, timezone


ROLE_ORDER = ("C", "LU", "RU", "LD", "RD")
# 内部方位键沿用世界坐标（+z 为 U），展示给玩家的方位按游戏画面方向：
# 游戏画面里世界 +z 朝下，因此 U/D 需要垂直翻转（实测 f518：提示“左上”，
# 玩家在屏幕上转的是世界 (−x, −z) 的铜镜）。展示名统一在这里翻转。
ROLE_LABEL = {
    "C": "中",
    "LU": "左下",
    "RU": "右下",
    "LD": "左上",
    "RD": "右上",
}
MIRROR_HIT_RADIUS = 1.0
PORTAL_HIT_RADIUS = 1.6
TARGET_HIT_RADIUS = 2.6
MAX_COLLISIONS = 60


def _parse_iso(text) -> float | None:
    if not text:
        return None
    try:
        s = str(text).strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return None


def _rel(pos, center):
    return (float(pos[0]) - center[0], float(pos[1]) - center[1])


def _mirror_ori(yaw) -> int:
    """把 AoiProp yaw 量化成 0..3 四个朝向（每转一下 -π/2，序号 +1）。

    k=0: yaw 0（镜面朝 +z）  k=1: yaw -π/2（朝 -x）
    k=2: yaw π（朝 -z）      k=3: yaw +π/2（朝 +x）
    铜镜是单面反光镜，朝向的正反（相差 2 次转动）会影响猫能否从正面撞上。
    """
    try:
        y = float(yaw)
    except (TypeError, ValueError):
        return 0
    return int(round((-y) / (math.pi / 2.0))) % 4


def _ori_mode(k: int) -> str:
    """该朝向的反射轴：法线沿 z（0/π）翻 z，法线沿 x（±π/2）翻 x。"""
    return "z" if int(k) % 2 == 0 else "x"


def _ori_front(k: int) -> tuple[int, int]:
    """该朝向镜面正面法线 (nx, nz)：k0(0,+1) k1(-1,0) k2(0,-1) k3(+1,0)。"""
    yaw = -int(k) * math.pi / 2.0
    return (int(round(math.sin(yaw))), int(round(math.cos(yaw))))


def _mirror_mode(yaw) -> str:
    """铜镜反射轴：yaw 是镜面法线方向，不是切向。

    实测轨迹（battle_7bc7 元宝龟送货猫 AoiInfo 坐标 + 铜镜 AoiProp 朝向）：
      yaw≈0 或 π（|cos|≈1，法线沿 z）→ 反射 z 分量（vz=-vz）
      yaw≈±π/2（|cos|≈0，法线沿 x）→ 反射 x 分量（vx=-vx）
    """
    return _ori_mode(_mirror_ori(yaw))


def _side_role(dx, dz):
    return ("R" if dx >= 0 else "L") + ("U" if dz >= 0 else "D")


def _role_key(dx, dz, center_eps=4.0):
    if math.hypot(dx, dz) <= center_eps:
        return "C"
    return _side_role(dx, dz)


def _simulate(start_pos, start_corner, orients, mirrors, portals, targets,
              mirror_radius=MIRROR_HIT_RADIUS):
    """Run one delivery cat through the arena.

    mirrors: role -> {"pos": (dx,dz), "serial": int}
    orients: role -> 0..3 当前/目标朝向（单面镜，必须从正面撞上才反射）
    portals: list of {"axis": "x"/"z", "side": int, "pos": (dx,dz),
                      "exit": (dx,dz), "flip": "x"/"z"}
    targets: list of {"actor", "pos": (dx,dz), "label"}
    """
    p = (float(start_pos[0]), float(start_pos[1]))
    corner = mirrors.get(start_corner)
    if corner is None:
        return None
    mx, mz = corner["pos"]
    vx, vz = mx - p[0], mz - p[1]
    length = math.hypot(vx, vz)
    if length < 1e-6:
        return None
    vx, vz = vx / length, vz / length

    segments = [[[round(p[0], 3), round(p[1], 3)]]]
    events = []
    bounce_count = 0
    center_hits = 0
    hit_target = None
    hit_mirror = None  # (role, serial)
    origin_center = (0.0, 0.0)

    def corner_pos(role):
        m = mirrors.get(role)
        return m["pos"] if m else None

    corner_abs = None
    for role in ("LU", "RU", "LD", "RD"):
        m = mirrors.get(role)
        if m:
            corner_abs = max(abs(m["pos"][0]), abs(m["pos"][1]))
            break
    if corner_abs is None:
        return None

    for _step in range(MAX_COLLISIONS):
        best_t = None
        best_obj = None
        # mirrors:
        for role, m in mirrors.items():
            cx, cz = m["pos"]
            rx, rz = cx - p[0], cz - p[1]
            proj = rx * vx + rz * vz
            if proj <= 0.05:
                continue
            perp2 = rx * rx + rz * rz - proj * proj
            r = mirror_radius
            if perp2 > r * r:
                continue
            t = proj - math.sqrt(max(0.0, r * r - perp2))
            if t < 0.05:
                t = proj + math.sqrt(max(0.0, r * r - perp2))
            if t <= 0.05:
                continue
            if best_t is None or t < best_t - 1e-9:
                best_t, best_obj = t, ("mirror", role, m)
        # portals:
        for portal in portals:
            cx, cz = portal["pos"]
            rx, rz = cx - p[0], cz - p[1]
            proj = rx * vx + rz * vz
            if proj <= 0.05:
                continue
            perp2 = rx * rx + rz * rz - proj * proj
            r = PORTAL_HIT_RADIUS
            if perp2 > r * r:
                continue
            t = proj - math.sqrt(max(0.0, r * r - perp2))
            if t < 0.05:
                t = proj + math.sqrt(max(0.0, r * r - perp2))
            if t <= 0.05:
                continue
            if best_t is None or t < best_t - 1e-9:
                best_t, best_obj = t, ("portal", portal)
        # targets:
        for target in targets:
            cx, cz = target["pos"]
            rx, rz = cx - p[0], cz - p[1]
            proj = rx * vx + rz * vz
            if proj <= 0.05:
                continue
            perp2 = rx * rx + rz * rz - proj * proj
            r = TARGET_HIT_RADIUS
            if perp2 > r * r:
                continue
            t = proj - math.sqrt(max(0.0, r * r - perp2))
            if t < 0.05:
                t = proj + math.sqrt(max(0.0, r * r - perp2))
            if t <= 0.05:
                continue
            if best_t is None or t < best_t - 1e-9:
                best_t, best_obj = t, ("target", target)

        if best_obj is None or best_t is None:
            return None
        hx, hz = p[0] + vx * best_t, p[1] + vz * best_t
        if best_obj[0] == "target":
            target = best_obj[1]
            segments[-1].append([round(hx, 3), round(hz, 3)])
            events.append({"type": "target", "actor": target["actor"], "label": target.get("label") or "目标点"})
            hit_target = target
            break
        if best_obj[0] == "mirror":
            bounce_count += 1
            if bounce_count > 9:  # boss_game_play_data 1405 max_bounce
                return None
            role, m = best_obj[1], best_obj[2]
            # 单面铜镜：必须从正面撞上；从背面撞到视为无效路线（铜镜本身会挡住猫）
            nx, nz = _ori_front(orients.get(role, 0))
            if (p[0] - m["pos"][0]) * nx + (p[1] - m["pos"][1]) * nz <= 0.02:
                return None
            if role == "C":
                center_hits += 1
            segments[-1].append([round(m["pos"][0], 3), round(m["pos"][1], 3)])
            events.append({
                "type": "mirror", "role": role, "serial": m.get("serial"),
                "label": (ROLE_LABEL.get(role, role) + "铜镜"),
            })
            mode = _ori_mode(orients.get(role, 0))
            if mode == "x":
                vx = -vx
            else:
                vz = -vz
            # 吸附到 45 度对角线（x/z 符号保留）
            vx = 1.0 if vx >= 0 else -1.0
            vz = 1.0 if vz >= 0 else -1.0
            inv = 1.0 / math.hypot(vx, vz)
            vx *= inv
            vz *= inv
            # 从镜面外侧继续，避免同一面镜重复命中
            p = (m["pos"][0] + vx * (mirror_radius + 0.15),
                 m["pos"][1] + vz * (mirror_radius + 0.15))
            if not segments[-1] or segments[-1][-1] != [round(p[0], 3), round(p[1], 3)]:
                segments[-1].append([round(p[0], 3), round(p[1], 3)])
            continue

        # portal
        bounce_count += 1
        if bounce_count > 9:
            return None
        portal = best_obj[1]
        segments[-1].append([round(portal["pos"][0], 3), round(portal["pos"][1], 3)])
        events.append({"type": "portal", **portal["step"]})
        flip = portal.get("flip")
        if flip == "x":
            vx = -vx
        else:
            vz = -vz
        ex, ez = portal["exit"]
        # 离开出口后朝对侧象限的斜角铜镜直线行进
        if abs(ex) > abs(ez):
            target_role = ("R" if ex >= 0 else "L") + ("U" if vz >= 0 else "D")
        else:
            target_role = ("R" if vx >= 0 else "L") + ("U" if ez >= 0 else "D")
        tp = corner_pos(target_role)
        if tp is None:
            return None
        p = (ex, ez)
        dx, dz = tp[0] - p[0], tp[1] - p[1]
        length = math.hypot(dx, dz)
        if length < 1e-6:
            return None
        vx, vz = dx / length, dz / length
        segments.append([[round(p[0], 3), round(p[1], 3)]])

    if hit_target is None:
        return None
    return {
        "target": hit_target,
        "events": events,
        "segments": segments,
        "event_count": len(events),
        "center_hits": center_hits,
    }


def _make_target_label(dx, dz):
    # 展示方位以游戏画面为准：世界 +z 在画面里是“下”
    if abs(dx) < 1.0 and abs(dz) < 1.0:
        return "中心"
    if abs(dx) < 3.0:
        return ("上方" if dz < 0 else "下方") + "目标点"
    if abs(dz) < 3.0:
        return ("左侧" if dx < 0 else "右侧") + "目标点"
    quad = ("左" if dx < 0 else "右") + ("上" if dz < 0 else "下")
    return quad + "目标点"


def _steps_text(shop_label, events):
    tokens = [shop_label + "掌柜"]
    for ev in events:
        if ev["type"] == "mirror":
            tokens.append(ev.get("label") or "铜镜")
        elif ev["type"] == "portal":
            tokens.append(ev.get("label") or "飞天镜")
        else:
            tokens.append(ev.get("label") or "目标点")
    return "→".join(tokens)


def shop_label_map(state: dict) -> dict[str, str]:
    """返回当前场景 掌柜 actor -> 方位名（中/左上/右上/左下/右下）。"""
    if not isinstance(state, dict):
        return {}
    raw_mirrors = [m for m in (state.get("mirrors") or [])
                   if isinstance(m, dict) and isinstance(m.get("pos"), list) and len(m["pos"]) >= 2]
    raw_shops = [s for s in (state.get("shops") or [])
                 if isinstance(s, dict) and isinstance(s.get("pos"), list) and len(s["pos"]) >= 2]
    if len(raw_mirrors) >= 5:
        cx = sum(float(m["pos"][0]) for m in raw_mirrors) / len(raw_mirrors)
        cz = sum(float(m["pos"][1]) for m in raw_mirrors) / len(raw_mirrors)
    elif raw_shops:
        cx = sum(float(s["pos"][0]) for s in raw_shops) / len(raw_shops)
        cz = sum(float(s["pos"][1]) for s in raw_shops) / len(raw_shops)
    else:
        return {}
    out = {}
    for shop in raw_shops:
        actor = shop.get("actor")
        if not actor:
            continue
        dx, dz = _rel(shop["pos"], (cx, cz))
        out[str(actor)] = ROLE_LABEL.get(_side_role(dx, dz), _side_role(dx, dz))
    return out


def build_route(state: dict, active_shops, phase_start: str | None = None,
                shop_states: dict | None = None) -> dict | None:
    """计算当前铜镜状态下的最优路线。

    active_shops: 正在投币/备货/已出发的掌柜 actor 列表。
    phase_start: 本轮立契开始 buff (2050068) 的 observedAt；用于过滤旧阶段残留目标。
    """
    if not isinstance(state, dict):
        return None
    raw_mirrors = state.get("mirrors") if isinstance(state.get("mirrors"), list) else []
    raw_shops = state.get("shops") if isinstance(state.get("shops"), list) else []
    raw_portals = state.get("portals") if isinstance(state.get("portals"), list) else []
    raw_targets = state.get("targets") if isinstance(state.get("targets"), list) else []
    if len(raw_mirrors) < 5 or len(raw_shops) < 1:
        return None

    centers = [m for m in raw_mirrors if isinstance(m.get("pos"), list) and len(m["pos"]) >= 2]
    if len(centers) < 5:
        return None
    cx = sum(float(m["pos"][0]) for m in centers) / len(centers)
    cz = sum(float(m["pos"][1]) for m in centers) / len(centers)
    center = (cx, cz)

    mirrors = {}
    mirror_rows = []
    for m in centers:
        dx, dz = _rel(m["pos"], center)
        role = _role_key(dx, dz)
        ori = _mirror_ori(m.get("yaw"))
        mode = _ori_mode(ori)
        front = _ori_front(ori)
        blocked = bool(m.get("blocked_by_buff"))
        info = {
            "role": role,
            "label": ROLE_LABEL.get(role, role),
            "serial": m.get("serial_id"),
            "actor": m.get("actor"),
            "pos": [round(dx, 3), round(dz, 3)],
            "mode": mode,
            "ori": ori,
            "front": list(front),
            "yaw": m.get("yaw"),
            "blocked": blocked,
            "rotating": bool(m.get("rotating")),
        }
        mirrors[role] = {"pos": (dx, dz), "serial": m.get("serial_id"),
                         "actor": m.get("actor"), "mode": mode, "ori": ori}
        mirror_rows.append(info)
    if len(mirrors) < 5:
        return None
    mirror_rows.sort(key=lambda r: ROLE_ORDER.index(r["role"]) if r["role"] in ROLE_ORDER else 99)

    # portals（位置相对中心；出口在对面一侧，距中心 = 本体距中心 - 3）
    portals = []
    portal_rows = []
    for port in raw_portals:
        if not isinstance(port.get("pos"), list) or len(port["pos"]) < 2:
            continue
        dx, dz = _rel(port["pos"], center)
        if abs(dx) >= abs(dz):
            axis = "x"
            side = 1 if dx >= 0 else -1
            mag = abs(dx)
            exit_mag = max(8.0, mag - 3.0)
            exit_pos = (-side * exit_mag, 0.0)
            flip = "z"
            side_label = "右" if side > 0 else "左"
            exit_label = "左" if side > 0 else "右"
        else:
            axis = "z"
            side = 1 if dz >= 0 else -1
            mag = abs(dz)
            exit_mag = max(8.0, mag - 3.0)
            exit_pos = (0.0, -side * exit_mag)
            flip = "x"
            # 展示方位以游戏画面为准：世界 +z 在画面里是“下”
            side_label = "下" if side > 0 else "上"
            exit_label = "上" if side > 0 else "下"
        step_label = f"{side_label}飞天镜→{exit_label}出口"
        portal = {
            "axis": axis, "side": side, "pos": (dx, dz), "exit": exit_pos,
            "flip": flip,
            "step": {"label": step_label, "side": side_label, "axis": axis},
        }
        portals.append(portal)
        portal_rows.append({
            "axis": axis, "side": side, "pos": [round(dx, 3), round(dz, 3)],
            "exit": [round(exit_pos[0], 3), round(exit_pos[1], 3)],
            "label": step_label,
        })

    # shops
    shops = {}
    shop_rows = []
    for shop in raw_shops:
        if not isinstance(shop.get("pos"), list) or len(shop["pos"]) < 2:
            continue
        actor = shop.get("actor")
        if not actor:
            continue
        dx, dz = _rel(shop["pos"], center)
        corner = _side_role(dx, dz)
        label = ROLE_LABEL.get(corner, corner)
        row = {
            "actor": actor, "label": label, "corner": corner,
            "pos": [round(dx, 3), round(dz, 3)], "serial": shop.get("serial_id"),
        }
        shops[actor] = row
        shop_rows.append(row)

    # targets: 过滤旧阶段残留（按创建/更新时间），22700030 C 点不可达会自动被模拟排除
    phase_ts = _parse_iso(phase_start) if phase_start else None
    targets_all = []
    for t in raw_targets:
        if not isinstance(t.get("pos"), list) or len(t["pos"]) < 2:
            continue
        actor = t.get("actor")
        if not actor:
            continue
        dx, dz = _rel(t["pos"], center)
        if math.hypot(dx, dz) > 35:
            continue
        created_ts = _parse_iso(t.get("createdAt") or t.get("observedAt"))
        label = _make_target_label(dx, dz)
        targets_all.append({
            "actor": actor, "pos": (dx, dz), "label": label,
            "_ts": created_ts,
            "_row": {"actor": actor, "pos": [round(dx, 3), round(dz, 3)], "label": label},
        })
    targets = targets_all
    if phase_ts is not None and targets_all:
        fresh = [t for t in targets_all if t["_ts"] is not None and t["_ts"] >= phase_ts - 1.5]
        if fresh:
            targets = fresh
    if not targets:
        return None

    active = []
    seen = set()
    for actor in active_shops or []:
        if actor in seen:
            continue
        seen.add(actor)
        row = shops.get(actor)
        if row is not None:
            active.append(row)
    if not active:
        return None

    current_orients = {role: info["ori"] for role, info in mirrors.items()}
    roles = list(ROLE_ORDER)
    blocked_by_role = {r["role"]: bool(r.get("blocked")) for r in mirror_rows}
    n_active = len(active)
    best = None
    # 每面镜有 4 个朝向（0/1/2/3 = 顺次转 0/1/2/3 下），5 面共 1024 种组合。
    # 不能只枚举 x/z 两种反射轴：单面镜相差 180° 时反射轴相同，但正面/背面相反。
    for combo in range(4 ** len(roles)):
        x = combo
        orients = {}
        for role in roles:
            orients[role] = x % 4
            x //= 4
        turns_changed = []
        turns_total = 0
        blocked_changes = 0
        for role in roles:
            want = orients[role]
            cur = current_orients.get(role, 0)
            n_turns = (want - cur) % 4
            if n_turns:
                turns_changed.append((role, n_turns))
                turns_total += n_turns
                if blocked_by_role.get(role):
                    blocked_changes += 1
        sims = []
        ok = True
        for shop in active:
            sim = _simulate(shop["pos"], shop["corner"], orients, mirrors, portals, targets)
            if sim is None:
                ok = False
                break
            sims.append(sim)
        if not ok:
            continue
        # 多路送货：需分别到达不同的目标点
        target_ids = [sim["target"]["actor"] for sim in sims]
        if n_active > 1 and len(set(target_ids)) < n_active:
            continue
        total_events = sum(sim["event_count"] for sim in sims)
        total_center_hits = sum(sim.get("center_hits", 0) for sim in sims)
        # 转镜耗时按实际转动下数计（可能 0~3 下）；猫的路线长度也计入。
        cost = turns_total * 2.0 + blocked_changes * 1.5 + total_events
        # 中间铜镜与其他镜一起参与搜索：不强行绕开中心，
        # 由总成本决定是否走中心镜；中心命中数仅作同成本时的兜底排序。
        score = (
            round(cost, 3),
            blocked_changes,
            turns_total,
            total_events,
            total_center_hits,
            tuple(orients[r] for r in roles),
        )
        if best is None or score < best[0]:
            best = (score, orients, turns_changed, sims)

    if best is None:
        return {
            "available": True,
            "status": "no_solution",
            "turns": [],
            "turns_text": "当前铜镜方向无可用路线，请转动铜镜",
            "routes": [],
            "mirrors": mirror_rows,
            "shops": shop_rows,
            "portals": portal_rows,
            "targets": [t["_row"] for t in targets],
            "active_shops": [s["actor"] for s in active],
            "shop_states": shop_states or {},
        }

    _score, orients, turns_changed, sims = best
    turns = []
    for row in mirror_rows:
        role = row["role"]
        want = orients[role]
        cur = row["ori"]
        n_turns = (want - cur) % 4
        if n_turns:
            turns.append({
                "role": role, "label": row["label"], "serial": row["serial"],
                "actor": row["actor"], "blocked": bool(row["blocked"]),
                "from": row["mode"], "to": _ori_mode(want),
                "from_ori": cur, "to_ori": want,
                "from_yaw": row.get("yaw"), "to_yaw": -want * math.pi / 2.0,
                "turns": n_turns,
            })
    if turns:
        parts = []
        for t in turns:
            extra = "（黑雾，先投3币驱散）" if t.get("blocked") else ""
            n_turns = int(t.get("turns") or 1)
            parts.append(f"{t['label']}铜镜{extra}（{n_turns}下）")
        turns_text = "转：" + "、".join(parts)
    else:
        turns_text = "铜镜方向已正确，不用转"

    routes = []
    for shop, sim in zip(active, sims):
        events = sim["events"]
        routes.append({
            "shop_actor": shop["actor"],
            "shop_label": shop["label"],
            "shop_pos": shop["pos"],
            "target_actor": sim["target"]["actor"],
            "target_label": sim["target"]["label"],
            "steps_text": _steps_text(shop["label"], events),
            "events": events,
            "segments": sim["segments"],
            "event_count": sim["event_count"],
        })

    for row in mirror_rows:
        role = row["role"]
        want = orients[role]
        n_turns = (want - row["ori"]) % 4
        row["turn"] = n_turns > 0
        row["turn_count"] = n_turns
        row["ori"] = row["ori"]
        row["desired_ori"] = want
        row["desired_mode"] = _ori_mode(want)

    return {
        "available": True,
        "status": "ok",
        "turns": turns,
        "turns_text": turns_text,
        "routes": routes,
        "mirrors": mirror_rows,
        "shops": shop_rows,
        "portals": portal_rows,
        "targets": [t["_row"] for t in targets],
        "active_shops": [s["actor"] for s in active],
        "shop_states": shop_states or {},
    }