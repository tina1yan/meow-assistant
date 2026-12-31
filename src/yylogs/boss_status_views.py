"""Boss status observation page: HP/Qi curves and prioritized debuffs.

This module only reads saved report data. It never starts collection and never
turns missing samples into zeroes or interpolated values.
"""
from datetime import datetime
import json
import math
from pathlib import Path

from PySide6.QtCore import Qt, QPointF, QRectF, QSize, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QBrush, QPixmap
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QScrollArea, QFrame,
    QPushButton, QToolButton, QLayout, QDialog, QDialogButtonBox, QLineEdit,
    QListWidget, QListWidgetItem, QToolTip, QComboBox, QMessageBox,
)

from yylogs.boss_debuff_timeline import presence_tracks, provider_tracks
from yylogs.game_names import display_name, refresh_timeline
from yylogs.icons import icon
from yylogs.self_buff_views import (SelfBuffChart, source_text, title, observed_coverage,
                                    provider_segment_label)
from yylogs.encounter_timeline import slice_encounter
from yylogs.actor_names import source_name_map
from yylogs.chart_paint import (
    SeriesPath, cursor_damage_rect, cursor_pen, curve_pen, grid_pen, paint_cursor_marker,
    paint_series, tick_text, ticks,
)
from yylogs.chart_tooltip import chart_tooltip_html
from yylogs.member_status import boss_sample_at
from yylogs.observation_preferences import preferences, save_preferences
from yylogs.ui_theme import LIGHT, section_rule
from yylogs.boss_debuff_timeline_colors import (
    BossDebuffTimelineColorsDialog, PREFERENCE_KEY, effective_colors, load_custom_colors,
)


PRIORITY_NAMES = (
    "幻鸣",
    "青衣魅",
    "易伤",
    "气竭层数标记",
    "真气失衡",
    "惧刃",
    "胆寒",
    "离猎",
    "步乱",
    "烁鼓",
    "暗灼",
)
SHUOGU_BUFF_IDS = frozenset((200216, 200228, 200229, 200230, 240000094))
PRIORITY_SHUOGU_BUFF_ID = 200228
PRIORITY_BUFF_IDS = {200176: "惧刃", PRIORITY_SHUOGU_BUFF_ID: "烁鼓", 230003203: "暗灼"}
PINNED_IDS_PREFERENCE = 'boss_pinned_buff_ids'
UNPINNED_DEFAULTS_PREFERENCE = 'boss_unpinned_default_buff_ids'
LIN_BUFF_IDS = frozenset((1058032,))
QI_MISSING = "本场未保存真气观测"
MAX_JSONL_ROWS = 100000
MAX_JSONL_BYTES = 64 * 1024 * 1024
MAX_CURVE_GAP_MS = 2500
CURVE_POINTS_PER_PIXEL = 8


def _saved_buff_ids(value):
    return {n for n in value if type(n) is int and n > 0} if isinstance(value, list) else set()


def _display_curve_rows(rows, duration, plot_width):
    """Reduce only the rendered vertices; retain original samples for inspection."""
    budget = max(256, int(max(1, plot_width) * CURVE_POINTS_PER_PIXEL))
    if len(rows) <= budget:
        return rows
    buckets = {}
    gap_buckets = {}
    for index, row in enumerate(rows):
        elapsed = row.get('elapsed_ms')
        if not _number(elapsed):
            continue
        pixel = max(0, min(max(0, int(plot_width)-1),
                           int(float(elapsed) / max(1.0, duration) * plot_width)))
        if row.get('gap'):
            edge = gap_buckets.get(pixel)
            if edge is None:
                gap_buckets[pixel] = [index, index]
            else:
                edge[1] = index
            continue
        value = float(row.get('ratio', 0))
        bucket = buckets.get(pixel)
        if bucket is None:
            # first, minimum, maximum, last row indices
            buckets[pixel] = [index, index, index, index]
        else:
            if value < float(rows[bucket[1]].get('ratio', 0)):
                bucket[1] = index
            if value > float(rows[bucket[2]].get('ratio', 0)):
                bucket[2] = index
            bucket[3] = index
    selected = set()
    for indexes in buckets.values():
        selected.update(indexes)
    for indexes in gap_buckets.values():
        selected.update(indexes)
    # A sample without a usable coordinate is a hard break; keep it rather
    # than joining the curve across unknown time.
    selected.update(index for index, row in enumerate(rows)
                    if not _number(row.get('elapsed_ms')))
    return [rows[index] for index in sorted(selected)]


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.timestamp() * 1000


def _row_elapsed(row, base_ms):
    for key in ("elapsed_ms", "time_ms", "relative_ms"):
        value = row.get(key)
        if _number(value):
            return float(value)
    if _number(row.get("timestamp_ms")) and base_ms is not None:
        return float(row["timestamp_ms"]) - base_ms
    stamp = _timestamp(row.get("timestamp") or row.get("observed_at") or row.get("observed_at_local"))
    return None if stamp is None or base_ms is None else stamp - base_ms


def _read_jsonl(path):
    if not path.is_file() or path.stat().st_size > MAX_JSONL_BYTES:
        return []
    rows = []
    with path.open(encoding="utf-8-sig") as stream:
        for index, line in enumerate(stream):
            if index >= MAX_JSONL_ROWS:
                break
            if line.strip():
                try:
                    value = json.loads(line)
                except (TypeError, ValueError):
                    continue
                if isinstance(value, dict):
                    rows.append(value)
    return rows


def _resource_values(row):
    resource = row.get("resource") if isinstance(row.get("resource"), dict) else row
    current = None
    maximum = None
    for key in ("current", "qi", "value", "amount"):
        if _number(resource.get(key)):
            current = float(resource[key])
            break
    for key in ("maximum", "max", "qi_max", "max_value"):
        if _number(resource.get(key)):
            maximum = float(resource[key])
            break
    return current, maximum


def _load_hp_rows(record, curve_key="hp"):
    def parse_rows(source):
        result = []
        for row in source if isinstance(source, list) else []:
            if not isinstance(row, dict):
                continue
            if row.get("gap"):
                result.append({"timestamp_ms": _timestamp(row.get("timestamp")), "gap": True})
                continue
            hp, maximum = row.get("hp"), row.get("hp_max")
            if _number(hp) and _number(maximum) and maximum > 0 and 0 <= hp <= maximum:
                result.append({"timestamp_ms": _timestamp(row.get("timestamp")),
                               "hp": float(hp), "maximum": float(maximum),
                               "gap": False, "state": row.get('state') is True})
        return result

    rows = []
    timeline = record.get("buff_timeline") or record.get("timeline") or {}
    embedded = (timeline.get("boss_curves", {}).get(curve_key, [])
                if isinstance(timeline, dict) else [])
    rows.extend(parse_rows(embedded))
    snapshot = record.get("packet_snapshot")
    # Imported or in-memory records written by an older build can carry the
    # authoritative virtual samples in packet_snapshot but an older, derived
    # buff_timeline without virtual_hp. Recover only when the derived curve has
    # no valid sample; raw evidence remains unchanged.
    if curve_key == "virtual_hp" and not any(not row.get("gap") for row in rows):
        sources = [record.get(curve_key)]
        if isinstance(snapshot, dict):
            sources.append(snapshot.get(curve_key))
            if not any(isinstance(source, list) and source for source in sources):
                from yylogs.packet_entities import pair_boss_health_entities
                sources.append(pair_boss_health_entities(snapshot).get(curve_key))
        for source in sources:
            recovered = parse_rows(source)
            if any(not row.get("gap") for row in recovered):
                rows.extend(recovered)
                break
    if curve_key != "hp":
        return rows
    folder = Path(record.get("capture_folder", "")) if record.get("capture_folder") else None
    for folder in ([] if rows else [folder]):
        if not folder or not (folder / "samples.jsonl").is_file():
            continue
        for row in _read_jsonl(folder / "samples.jsonl"):
            health = row.get("boss_health") if isinstance(row.get("boss_health"), dict) else row
            if row.get("status") == "gap" or health.get("gap"):
                rows.append({"timestamp_ms": _timestamp(row.get("timestamp")), "gap": True})
                continue
            hp, maximum = health.get("hp"), health.get("hp_max")
            if not (_number(hp) and _number(maximum) and maximum > 0 and 0 <= hp <= maximum):
                continue
            rows.append({
                "timestamp_ms": _timestamp(row.get("timestamp")),
                "hp": float(hp),
                "maximum": float(maximum),
                "gap": row.get("status") == "gap",
            })
        for row in _read_jsonl(folder / "boss_health_sample_gaps.jsonl"):
            rows.append({"timestamp_ms": _timestamp(row.get("timestamp")), "gap": True})
    for row in timeline.get("samples", []) if isinstance(timeline.get("samples"), list) else []:
        hp, maximum = row.get("hp"), row.get("hp_max")
        if _number(hp) and _number(maximum) and maximum > 0:
            rows.append({
                "timestamp_ms": _timestamp(row.get("timestamp")),
                "elapsed_ms": row.get("elapsed_ms", row.get("elapsed")),
                "hp": float(hp),
                "maximum": float(maximum),
                "gap": bool(row.get("gap")),
            })
    return rows


def _has_raw_virtual_sample(record):
    """Check in-memory evidence without reading disk on the GUI thread."""
    timeline = record.get("buff_timeline") or record.get("timeline") or {}
    snapshots = [record.get("packet_snapshot")]
    if isinstance(timeline, dict):
        snapshots.append(timeline.get("packet_snapshot"))
    sources = [record.get("virtual_hp")]
    if isinstance(timeline, dict):
        sources.append((timeline.get("boss_curves") or {}).get("virtual_hp"))
    for snapshot in snapshots:
        if not isinstance(snapshot, dict):
            continue
        sources.append(snapshot.get("virtual_hp"))
        sources.extend(entity.get("virtual_hp") for entity in snapshot.get("entities") or []
                       if isinstance(entity, dict))
    for source in sources:
        for row in source if isinstance(source, list) else []:
            if not isinstance(row, dict) or row.get("gap"):
                continue
            hp, maximum = row.get("hp"), row.get("hp_max")
            if _number(hp) and _number(maximum) and maximum > 0 and 0 <= hp <= maximum:
                return True
    return False


def _load_qi_rows(record):
    boss_qi = record.get("boss_qi")
    rows = list(boss_qi.get("samples", [])) if isinstance(boss_qi, dict) else []
    timeline = record.get("buff_timeline") or record.get("timeline") or {}
    embedded = timeline.get("boss_curves", {}).get("qi", []) if isinstance(timeline, dict) else []
    if not rows:
        rows = embedded
    folder = Path(record.get("capture_folder", "")) if record.get("capture_folder") else None
    if not rows:
        for folder in [folder]:
            if not folder:
                continue
            for name in ("boss_qi.jsonl", "boss_qi_observations.jsonl",
                         "boss_resource_observations.jsonl", "boss_qi_candidates.jsonl"):
                rows = _read_jsonl(folder / name)
                if rows:
                    break
            if rows:
                break
    if folder:
        gap_report = folder / "boss_qi_read_gaps.json"
        if gap_report.is_file() and gap_report.stat().st_size <= 1024 * 1024:
            try:
                gaps = json.loads(gap_report.read_text("utf-8-sig")).get("gaps", [])
            except (OSError, TypeError, ValueError):
                gaps = []
            rows.extend({"timestamp": gap.get("timestamp"), "gap": True}
                        for gap in gaps if isinstance(gap, dict) and _timestamp(gap.get("timestamp")) is not None)
    result = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if row.get("status") == "gap" or row.get("gap"):
            result.append({"gap": True, "timestamp_ms": _timestamp(row.get("timestamp")) if isinstance(row, dict) else None})
            continue
        if (row.get('scale')=='absolute' and _number(row.get('qi')) and row['qi']>=0
                and not (_number(row.get('qi_max')) and row['qi_max'] > 0)):
            result.append({'timestamp_ms':_timestamp(row.get('timestamp')),'qi':row['qi'],
                           'absolute':True,'gap':False,'state':row.get('state') is True})
            continue
        current, maximum = _resource_values(row)
        resource = row.get("resource") if isinstance(row.get("resource"), dict) else row
        if not (_number(current) and _number(maximum) and maximum > 0 and 0 <= current <= maximum
                and resource.get("numeric_range_consistent") is not False):
            result.append({"gap": True, "timestamp_ms": _timestamp(row.get("timestamp"))})
            continue
        result.append({
            "timestamp_ms": _timestamp(row.get("timestamp") or row.get("observed_at")),
            "elapsed_ms": row.get("elapsed_ms", row.get("time_ms")),
            "qi": current,
            "maximum": maximum,
            "gap": False,
            "state": row.get('state') is True,
        })
    return result


def load_boss_curves(record, *, origin_ms=None, duration_ms=None):
    """Return normalized real HP, virtual HP and Qi on the report time axis."""
    hp_rows = _load_hp_rows(record)
    virtual_hp_rows = _load_hp_rows(record, "virtual_hp")
    qi_rows = _load_qi_rows(record)
    timestamps = [
        row["timestamp_ms"] for row in hp_rows + virtual_hp_rows + qi_rows
        if _number(row.get("timestamp_ms"))
    ]
    base_ms = origin_ms if _number(origin_ms) else (min(timestamps) if timestamps else None)

    def normalize(rows, value_key):
        output = []
        absolute_max=max([row.get(value_key,0) for row in rows if row.get('absolute')] or [0])
        for row in rows:
            elapsed = row.get("elapsed_ms")
            if not _number(elapsed):
                elapsed = _row_elapsed(row, base_ms)
            if not _number(elapsed) or elapsed < 0 or (_number(duration_ms) and elapsed > duration_ms):
                continue
            if row.get("gap"):
                output.append({"elapsed_ms": float(elapsed), "gap": True})
                continue
            maximum = absolute_max if row.get('absolute') else row.get("maximum")
            if row.get('absolute') and not maximum:maximum=1
            value = row.get(value_key)
            if not (_number(value) and _number(maximum) and maximum > 0):
                continue
            output.append({
                "elapsed_ms": float(elapsed),
                "value": float(value),
                "maximum": float(maximum),
                "absolute":bool(row.get('absolute')),
                "state": row.get('state') is True,
                "ratio": min(1.0, max(0.0, float(value) / float(maximum))),
                "gap": bool(row.get("gap")),
            })
        output.sort(key=lambda item: (item["elapsed_ms"], 0 if item.get("gap") else 1))
        deduplicated = []
        for row in output:
            if (row.get("gap") and deduplicated and deduplicated[-1].get("gap")
                    and row["elapsed_ms"] == deduplicated[-1]["elapsed_ms"]):
                continue
            deduplicated.append(row)
        output = deduplicated
        connected = []
        previous = None
        for row in output:
            if (previous is not None and not previous.get('state') and not row.get("gap")
                    and row["elapsed_ms"] - previous["elapsed_ms"] > MAX_CURVE_GAP_MS):
                connected.append({"elapsed_ms": row["elapsed_ms"], "gap": True})
            connected.append(row)
            previous = None if row.get("gap") else row
        for index, row in enumerate(connected):
            if row.get('state') and not row.get('gap'):
                until = connected[index + 1]['elapsed_ms'] if index + 1 < len(connected) else duration_ms
                if _number(until):row['valid_until_ms'] = max(row['elapsed_ms'], float(until))
        return connected

    hp = normalize(hp_rows, "hp")
    virtual_hp = normalize(virtual_hp_rows, "hp")
    qi = normalize(qi_rows, "qi")
    duration = max([row["elapsed_ms"] for row in hp + virtual_hp + qi] or [0.0])
    boss_qi = record.get("boss_qi")
    reason = (boss_qi or {}).get("reason") if isinstance(boss_qi, dict) else None
    return {
        "hp": hp,
        "virtual_hp": virtual_hp,
        "qi": qi,
        "duration_ms": duration,
        "virtual_hp_available": any(not row.get("gap") for row in virtual_hp),
        "qi_available": any(not row.get("gap") for row in qi),
        "qi_absolute":any(row.get('absolute') for row in qi),
        "qi_state":any(row.get('state') for row in qi),
        "qi_axis_max":max([row.get('value',0) for row in qi if row.get('absolute')] or [0]),
        "qi_reason": reason or QI_MISSING,
    }


def _is_self_track(track):
    return track.get("channel") in ("gui_display_only", "replicated")


def _mirrored_self_buff_tracks(report):
    """Copy selected self damage buffs into Boss display without moving originals."""
    mirrored = []
    for track in report.get("tracks", []):
        name = track.get("name") or ""
        is_mirrored_buff = ("霖" in name or "烁鼓" in name or
                           track.get("buff_no") in SHUOGU_BUFF_IDS | LIN_BUFF_IDS)
        own = report.get('_display_own_entity_id') or report.get('own_entity_id')
        packet_self = (track.get('channel') == 'packet_self' and own is not None
                       and track.get('target_entity_id') == own)
        if not (_is_self_track(track) or packet_self) or not is_mirrored_buff:
            continue
        item = dict(track)
        item["key"] = "boss_mirror:" + str(track.get("key", track.get("buff_no")))
        item["channel"] = "boss_sampled"
        item["category"] = "boss_debuff"
        item["mirrored_from_self_buff"] = True
        item["name"] = name or ("烁鼓" if track.get("buff_no") in SHUOGU_BUFF_IDS else "增伤·霖")
        mirrored.append(item)
    return mirrored


def boss_display_tracks(report, *, refresh_names=True):
    """Build the Boss display set and return priority and collapsed tracks."""
    if refresh_names:
        report = refresh_timeline(report, metadata_only=True)
    source = [
        track for track in report.get("tracks", [])
        if track.get("channel") in ("boss_sampled", "boss_events", "packet_boss")
    ]
    source.extend(_mirrored_self_buff_tracks(report))
    grouped = provider_tracks(source)
    priority = {name: index for index, name in enumerate(PRIORITY_NAMES)}

    def rank(track):
        name = display_name(track, "")
        buff_no = track.get("buff_no")
        if (buff_no in SHUOGU_BUFF_IDS or "烁鼓" in name) and buff_no != PRIORITY_SHUOGU_BUFF_ID:
            return len(PRIORITY_NAMES) + 1, name, str(buff_no)
        priority_name = PRIORITY_BUFF_IDS.get(buff_no, name)
        if priority_name in priority:
            return priority[priority_name], name, str(track.get("buff_no"))
        if "霖" in name or "烁鼓" in name:
            return len(PRIORITY_NAMES), name, str(track.get("buff_no"))
        return len(PRIORITY_NAMES) + 1, name or "未命名 Buff", str(track.get("buff_no"))

    ordered = sorted(grouped, key=rank)
    fixed = [track for track in ordered if rank(track)[0] <= len(PRIORITY_NAMES)]
    other = [track for track in ordered if rank(track)[0] > len(PRIORITY_NAMES)]
    return fixed, other


class BossCurveChart(QWidget):
    cursorChanged=Signal(float)
    LEFT, TOP, RIGHT, BOTTOM = 170, 30, 26, 54
    HEIGHT = 232
    HOVER_TOOLTIP_MS = 40
    TOOLTIP_MIN_UPDATE_MS = 80
    HP_COLOR = LIGHT["hp"]
    VIRTUAL_HP_COLOR = LIGHT["hp"]
    QI_COLOR = LIGHT["qi"]

    def __init__(self, curves, palette):
        super().__init__()
        self.curves, self.p = curves, palette
        self.HP_COLOR, self.VIRTUAL_HP_COLOR, self.QI_COLOR = (
            palette["hp"], palette["hp"], palette["qi"])
        self._geometry_cache = {}
        self._display_row_cache = {}
        self._base_cache=None;self.base_render_count=0
        self._resize_timer = QTimer(self, singleShot=True, interval=120)
        self._resize_timer.timeout.connect(self.update)
        self._has_samples=any(not row.get('gap') for key in ('hp','virtual_hp','qi')
                              for row in curves.get(key,[]))
        self.cursor=None
        self._pending_tip=None
        self._last_tip=None
        self._tip_last_shown_ms=0.0
        self._tip_timer=QTimer(self,singleShot=True,interval=self.HOVER_TOOLTIP_MS)
        self._tip_timer.timeout.connect(self._show_hover_tip)
        self.observation_tracks=[]
        self.all_tracks=[]
        self._source_names={}
        self.setMouseTracking(True)
        self.setMinimumSize(360, self.HEIGHT)
        self.setAccessibleName(
            "Boss 资源归一化曲线；红色实线为 Boss 血量，红色虚线为虚血，"
            "蓝色为真气，绿色为真气归零；空白表示没有连续采样")

    def set_curves(self, curves):
        self.curves = curves
        self._base_cache=None
        self._has_samples=any(not row.get('gap') for key in ('hp','virtual_hp','qi')
                              for row in curves.get(key,[]))
        self._geometry_cache.clear()
        self._display_row_cache.clear()
        self.update()

    def _display_rows(self, rows, duration, right):
        key=(id(rows),duration,max(1,int(right-self.LEFT)))
        cached=self._display_row_cache.get(key)
        if cached is not None:
            return cached
        reduced=_display_curve_rows(rows,duration,key[2])
        if len(self._display_row_cache)>=4:
            self._display_row_cache.clear()
        self._display_row_cache[key]=reduced
        return reduced
    def set_observation_tracks(self, tracks, *, all_tracks=None):
        self.observation_tracks=list(tracks or [])
        self.all_tracks=list(all_tracks if all_tracks is not None else tracks or [])

    def observation_text_at(self,time):
        pinned=[]
        for track in self.observation_tracks:
            active=[segment for segment in track.get("segments",[])
                    if segment.get("start_ms",time+1)<=time<segment.get("end_ms",time)]
            if not active:
                continue
            name=display_name(track,"未命名 Buff")
            if name not in pinned:
                pinned.append(name)
        coverage=("、".join(pinned) if pinned else "未观测到活跃置顶 Buff")

        exhausted=next((track for track in self.all_tracks
                        if "气竭层数标记" in display_name(track,"")),None)
        gas_active=bool(exhausted and any(
            segment.get("start_ms",time+1)<=time<segment.get("end_ms",time)
            for segment in exhausted.get("segments",[])))
        qi=boss_sample_at(self.curves.get("qi",[]),time)
        if gas_active or (qi is not None and qi.get("ratio")==0):
            gas_marker="已气竭"
        elif exhausted or qi is not None:
            gas_marker="未气竭"
        else:
            gas_marker="气竭状态未观测"
        hp=boss_sample_at(self.curves.get("hp",[]),time)
        if hp is not None and _number(hp.get('value')):
            hp_text=f"Boss 血量 {hp['value']:,.0f}（{hp.get('ratio',0):.1%}）"
        elif hp is not None:
            hp_text=f"Boss 血量（{hp.get('ratio',0):.1%}）"
        else:
            hp_text="Boss 血量未观测"
        if qi is not None and _number(qi.get("value")) and _number(qi.get("maximum")):
            qi_text = (f"Boss 真气 {qi['value']:,.0f}/{qi['maximum']:,.0f}"
                       f"（{qi.get('ratio', 0):.1%}）")
        elif qi is not None:
            qi_text = f"Boss 真气（{qi.get('ratio', 0):.1%}）"
        else:
            qi_text = "Boss 真气未观测"
        lines = []
        if self.curves.get('virtual_hp_available'):
            virtual=boss_sample_at(self.curves.get('virtual_hp',[]),time)
            if virtual is not None and _number(virtual.get('value')):
                lines.append(f"Boss 虚血 {virtual['value']:,.0f}（{virtual.get('ratio',0):.1%}）")
            elif virtual is not None:
                lines.append(f"Boss 虚血（{virtual.get('ratio',0):.1%}）")
            else:
                lines.append("Boss 虚血未观测")
        return (f"当前时间 {time/1000:.3f} s\n\n"
                f"置顶 Buff 覆盖\n{coverage}\n\n"
                f"Boss 气竭状态\n{gas_marker}\n\n"
                + "\n".join([hp_text, qi_text, *lines]))
    def set_cursor(self,time):
        if self.cursor==time:return
        before = (self._x(self.cursor, max(1.0, float(self.curves.get("duration_ms") or 1000)),
                           self._plot_right(self.width()))
                   if self.cursor is not None else None)
        after = (self._x(time, max(1.0, float(self.curves.get("duration_ms") or 1000)),
                         self._plot_right(self.width()))
                 if time is not None else None)
        self.cursor=time
        for x in (before, after):
            if x is not None:
                self.update(cursor_damage_rect(
                    x, self.TOP - 2, self.height() - self.TOP - self.BOTTOM + 5))

    def _x(self, elapsed, duration, right):
        return self.LEFT + elapsed / max(duration, 1.0) * (right - self.LEFT)

    @staticmethod
    def _resource_pen(color, dashed=False):
        pen = curve_pen(color)
        if dashed:
            pen.setDashPattern([7, 4])
        return pen

    def _draw_curve(self, painter, rows, color, duration, right, top, bottom, *, dashed=False):
        if not rows:
            return
        key = (id(rows), duration, right, top, bottom, dashed)
        cached = self._geometry_cache.get(key)
        if cached is not None:
            if dashed:
                painter.setPen(self._resource_pen(color, dashed=True))
                painter.setBrush(Qt.NoBrush)
                painter.drawPath(cached[0].stroke)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(color))
                for point in cached[1]:
                    painter.drawEllipse(point, 1.8, 1.8)
                painter.setBrush(Qt.NoBrush)
            else:
                paint_series(painter, cached[0], color, top, bottom, cached[1])
            return
        rows=self._display_rows(rows,duration,right)
        series = SeriesPath(bottom)
        markers = []
        sparse = len(rows) <= 80
        previous = None
        last_marker = None
        for row in rows:
            if row.get("gap"):
                if previous is not None:
                    markers.append(previous[1])
                series.split()
                previous = None
                last_marker = None
                continue
            point = QPointF(self._x(row["elapsed_ms"], duration, right),
                            bottom - row["ratio"] * (bottom - top))
            if previous is None or not (previous[2] or 0 <= row["elapsed_ms"] - previous[0] <= MAX_CURVE_GAP_MS):
                if previous is not None:
                    markers.append(previous[1])
                series.add(point, connect=False)
                markers.append(point)
                last_marker = point
            else:
                if row.get('state'):
                    series.add(QPointF(point.x(), previous[1].y()))
                series.add(point, smooth=not (row.get('state') or previous[2]))
                # Retain every observed vertex; limit only marker density.
                if sparse and (abs(point.x() - last_marker.x()) >= 6
                               or abs(point.y() - last_marker.y()) >= 6):
                    markers.append(point)
                    last_marker = point
            if row.get('state') and row.get('valid_until_ms', row['elapsed_ms']) > row['elapsed_ms']:
                series.add(QPointF(self._x(row['valid_until_ms'], duration, right), point.y()))
            previous = (row["elapsed_ms"], point, row.get('state') is True)
        if previous is not None:
            markers.append(previous[1])
        series.split()
        if len(self._geometry_cache)>=4:self._geometry_cache.clear()
        self._geometry_cache[key]=(series,markers)
        if dashed:
            painter.setPen(self._resource_pen(color, dashed=True))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(series.stroke)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(color))
            for point in markers:
                painter.drawEllipse(point, 1.8, 1.8)
            painter.setBrush(Qt.NoBrush)
        else:
            paint_series(painter, series, color, top, bottom, markers)

    def _draw_zero_qi(self, painter, rows, duration, right, top, bottom):
        """Recolor observed zero Qi only; leave recovery edges and gaps intact."""
        key = ('qi-zero', id(rows), duration, right, top, bottom)
        cached = self._geometry_cache.get(key)
        if cached is None:
            rows=self._display_rows(rows,duration,right)
            path, markers = QPainterPath(), []
            previous = last_marker = None
            sparse = len(rows) <= 80
            for row in rows:
                if row.get('gap'):
                    previous = last_marker = None
                    continue
                elapsed, zero = row['elapsed_ms'], row['ratio'] == 0
                point = QPointF(self._x(elapsed, duration, right),
                                bottom - row['ratio'] * (bottom - top))
                connected = previous is not None and (previous[2] or 0 <= elapsed - previous[0] <= MAX_CURVE_GAP_MS)
                if connected and previous[3] and (row.get('state') or zero):
                    path.moveTo(previous[1])
                    path.lineTo(QPointF(point.x(), bottom))
                if zero:
                    if not connected or last_marker is None or sparse and abs(point.x() - last_marker.x()) >= 6:
                        markers.append(point)
                        last_marker = point
                    until = row.get('valid_until_ms', elapsed)
                    if row.get('state') and until > elapsed:
                        path.moveTo(point)
                        path.lineTo(QPointF(self._x(until, duration, right), bottom))
                else:
                    last_marker = None
                previous = (elapsed, point, row.get('state') is True, zero)
            if previous is not None and previous[3]:
                markers.append(previous[1])
            if len(self._geometry_cache) >= 4:
                self._geometry_cache.clear()
            self._geometry_cache[key] = cached = (path, markers)
        color = QColor(self.p['good'])
        painter.setPen(curve_pen(color))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(cached[0])
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        for point in cached[1]:
            painter.drawEllipse(point, 2.0, 2.0)
        painter.setBrush(Qt.NoBrush)

    def _draw_cursor(self,painter,duration,right,top,bottom):
        if self.cursor is None:return
        x=self._x(self.cursor,duration,right)
        locator = QColor(self.p["muted"])
        locator.setAlpha(175)
        painter.setPen(cursor_pen(locator))
        painter.drawLine(QPointF(x,top),QPointF(x,bottom))
        background = self.p["panel"]
        for key, color in (
            ("hp", self.HP_COLOR),
            ("virtual_hp", self.VIRTUAL_HP_COLOR),
            ("qi", self.QI_COLOR),
        ):
            if key == "virtual_hp" and not self.curves.get("virtual_hp_available"):
                continue
            sample = boss_sample_at(self.curves.get(key, []), self.cursor)
            if sample is None or sample.get("gap"):
                continue
            point = QPointF(
                x,
                bottom - float(sample.get("ratio", 0)) * (bottom - top),
            )
            paint_cursor_marker(painter, point, color, background)
        qi_sample = boss_sample_at(self.curves.get("qi", []), self.cursor)
        if qi_sample is not None and qi_sample.get("ratio") == 0:
            point = QPointF(x, bottom)
            paint_cursor_marker(painter, point, self.p["good"], background)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._base_cache is not None:
            self._resize_timer.start()

    def _plot_right(self, width):
        return float(max(self.LEFT + 120, width - self.RIGHT))

    def _paint_resize_preview(self, painter, image, old_width):
        # Keep both margins anchored: the live cursor and Debuff timeline
        # still use the current width while the exact curve redraw waits.
        dpr = image.devicePixelRatio()
        old_right, right = self._plot_right(old_width), self._plot_right(self.width())
        for left, end, old_left, old_end in (
            (0, self.LEFT, 0, self.LEFT),
            (self.LEFT, right, self.LEFT, old_right),
            (right, self.width(), old_right, old_width),
        ):
            if end > left and old_end > old_left:
                target = QRectF(left, 0, end - left, self.height())
                source = QRectF(old_left * dpr, 0, (old_end - old_left) * dpr, image.height())
                painter.drawPixmap(target, image, source)

    def paintEvent(self, event):
        visual_key = (self.devicePixelRatioF(), self.font().toString(), tuple(self.p.items()),
                      self.LEFT, self.RIGHT, self.TOP, self.BOTTOM)
        key = (self.width(), self.height(), visual_key)
        cache = self._base_cache
        painter = QPainter(self)
        if cache is not None and cache[0] == key:
            painter.drawPixmap(0, 0, cache[1])
        elif cache is not None and cache[0][2] == visual_key and self._resize_timer.isActive():
            self._paint_resize_preview(painter, cache[1], cache[0][0])
        else:
            dpr=self.devicePixelRatioF();image=QPixmap(round(self.width()*dpr),round(self.height()*dpr))
            image.setDevicePixelRatio(dpr);image.fill(Qt.transparent)
            base=QPainter(image);base.setFont(self.font())
            try:self._paint_base(base)
            finally:base.end()
            self._base_cache=(key,image);self.base_render_count+=1
            painter.drawPixmap(0, 0, image)
        self._draw_cursor(painter,max(1.0,float(self.curves.get('duration_ms') or 1000)),
                          self._plot_right(self.width()),float(self.TOP),
                          float(max(self.TOP+100,self.height()-self.BOTTOM)))

    def _paint_base(self,painter):
        painter.setRenderHint(QPainter.Antialiasing)
        right = self._plot_right(self.width())
        top = float(self.TOP)
        bottom = float(max(top + 100, self.height() - self.BOTTOM))
        has_samples = self._has_samples
        duration = max(1.0, float(self.curves.get("duration_ms") or 1000))
        grid = grid_pen(self.p)
        for fraction in (0.0, 0.5, 1.0):
            y = bottom - fraction * (bottom - top)
            painter.setPen(grid)
            painter.drawLine(QPointF(self.LEFT, y), QPointF(right, y))
            painter.setPen(QColor(self.p["subtle"]))
            painter.drawText(4, int(y + 5), f"{fraction * 100:.0f}%")
        for fraction in ticks(right-self.LEFT):
            elapsed = duration * fraction
            x = self._x(elapsed, duration, right)
            painter.setPen(grid)
            painter.drawLine(QPointF(x, top), QPointF(x, bottom))
            painter.setPen(QColor(self.p["subtle"]))
            tick_text(painter, x, bottom+9, f"{elapsed / 1000:.1f}s" if duration<6000 else f"{elapsed / 1000:.0f}s",self.width())

        painter.setPen(QColor(self.p["text"]))
        has_virtual = self.curves.get('virtual_hp_available') is True
        title = ("Boss 血量 / 虚血 / 真气 · 归一化观测" if has_virtual
                 else "Boss 血量 / 真气 · 归一化观测")
        painter.drawText(8, 18, title if self.width()>=720 else "Boss 血量 / 真气")
        compact_legend = self.width() < 720
        legend_items = [
            (self.HP_COLOR, "血量" if compact_legend else "Boss 血量", False),
            (self.QI_COLOR, "真气", False),
            (self.p['good'], "归零" if compact_legend else "真气归零", False),
        ]
        if has_virtual:
            legend_items.insert(1, (self.VIRTUAL_HP_COLOR, "虚血", True))
        legend_widths = [28 + painter.fontMetrics().horizontalAdvance(name) + 10
                         for _, name, _ in legend_items]
        legend_x = max(8, self.width() - sum(legend_widths))
        legend_index = 0
        for color, name, dashed in legend_items:
            painter.setPen(self._resource_pen(color, dashed=dashed))
            painter.drawLine(legend_x, 14, legend_x+13, 14)
            painter.setPen(QColor(self.p["muted"]))
            painter.drawText(legend_x+18, 18, name)
            legend_x += legend_widths[legend_index]
            legend_index += 1

        if not has_samples:
            painter.setPen(QColor(self.p["muted"]))
            painter.drawText(QRectF(self.LEFT, top, right - self.LEFT, bottom - top),
                             Qt.AlignCenter | Qt.TextWordWrap,
                             "本场没有可绘制的 Boss 血量 / 真气观测")
            painter.setPen(QColor(self.p["subtle"]))
            painter.drawText(8, self.height() - 10, "没有保存采样，不以 0 代替缺失数据")
            return

        self._draw_curve(painter, self.curves.get("hp", []), self.HP_COLOR,
                         duration, right, top, bottom)
        if self.curves.get('virtual_hp_available'):
            self._draw_curve(painter, self.curves.get("virtual_hp", []),
                             self.VIRTUAL_HP_COLOR, duration, right, top, bottom,
                             dashed=True)
        self._draw_curve(painter, self.curves.get("qi", []), self.QI_COLOR,
                         duration, right, top, bottom)
        self._draw_zero_qi(painter, self.curves.get('qi', []),
                           duration, right, top, bottom)
        if not self.curves.get("qi_available"):
            painter.setPen(QColor(self.p["muted"]))
            painter.drawText(QRectF(self.LEFT, bottom + 28, right - self.LEFT, 18),
                             Qt.AlignRight, self.curves.get("qi_reason", QI_MISSING))
        elif self.curves.get("qi"):
            latest = next((row for row in reversed(self.curves["qi"])
                           if not row.get("gap") and _number(row.get("value"))
                           and _number(row.get("maximum"))), None)
            if latest is not None:
                painter.setPen(QColor(self.p["muted"]))
                painter.drawText(
                    QRectF(self.LEFT, bottom + 28, right - self.LEFT, 18),
                    Qt.AlignRight,
                    f"当前真气 {latest['value']:,.0f}/{latest['maximum']:,.0f}"
                    f"（{latest['ratio']:.1%}）")
        painter.setPen(QColor(self.p["subtle"]))
        virtual_note = '；虚血为红色虚线' if self.curves.get('virtual_hp_available') else ''
        note=('真气以本场观测峰值为 100%（上限未知）；空白表示采样缺口'+virtual_note
              if self.curves.get('qi_absolute') else '真气按收到的状态保持；空白表示观测缺口' if self.curves.get('qi_state')
              else '空白表示采样缺口；曲线不补点、不代表服务器精确时间'+virtual_note)
        painter.drawText(8, self.height() - 10, note)

    def mouseMoveEvent(self,event):
        right=self._plot_right(self.width())
        duration=max(1000.0,float(self.curves.get("duration_ms") or 0.0))
        if self.LEFT<=event.position().x()<=right and self.curves.get('duration_ms',0)>0:
            time=min(duration,max(0.0,(event.position().x()-self.LEFT)/max(1.0,right-self.LEFT)*duration))
            self.set_cursor(time)
            self.cursorChanged.emit(time)
            self._pending_tip=(time,event.globalPosition().toPoint())
            if not self._tip_timer.isActive():
                self._tip_timer.start()
        else:
            self._hide_hover_tip()

    def _show_hover_tip(self):
        pending,self._pending_tip=self._pending_tip,None
        if pending is None:
            return
        time,point=pending
        text=self.observation_text_at(time)
        if text==self._last_tip and QToolTip.isVisible():
            return
        import time as _time
        now=_time.monotonic()*1000
        wait=self.TOOLTIP_MIN_UPDATE_MS-(now-self._tip_last_shown_ms)
        if wait>0:
            self._pending_tip=pending
            self._tip_timer.start(max(1,int(wait)))
            return
        QToolTip.showText(point,chart_tooltip_html(text,self.p),self,QRectF().toAlignedRect(),10000)
        self._tip_last_shown_ms=now
        self._last_tip=text

    def _hide_hover_tip(self):
        self._tip_timer.stop()
        self._pending_tip=self._last_tip=None
        self._tip_last_shown_ms=0.0
        QToolTip.hideText()

    def leaveEvent(self,event):
        self._hide_hover_tip()
        super().leaveEvent(event)


def prepare_boss_status(record,cancelled=lambda:False):
    from yylogs.observation_preferences import own_actor
    report=refresh_timeline(record.get("buff_timeline") or {}, metadata_only=True)
    report['_display_own_entity_id']=own_actor(record)
    if cancelled():raise InterruptedError()
    if report.get("encounter_windows"):
        # Boss curves are loaded separately below, so copying every raw sample
        # into the encounter's display-only report just duplicates a potentially
        # large (minutes-long) history on the worker thread.
        slice_source={key:value for key,value in report.items() if key!="boss_curves"}
        report=slice_encounter(slice_source,report["encounter_windows"][0])
    if cancelled():raise InterruptedError()
    report["coverage_duration_ms"]=report.get("duration_ms",0)
    curves=load_boss_curves(record,origin_ms=_timestamp(report.get("origin")),
        duration_ms=report.get("duration_ms"))
    duration=max(float(report.get("duration_ms") or 0),float(curves.get("duration_ms") or 0))
    report["duration_ms"]=curves["duration_ms"]=duration
    fixed,other=boss_display_tracks(report,refresh_names=False)
    if cancelled():raise InterruptedError()
    return {"report":report,"curves":curves,"duration":duration,"fixed":fixed,"other":other,
        "coverages":{id(track):observed_coverage(track,report) for track in fixed+other},
        "source_names":{**report.get("actor_names",{}), **(source_name_map(record["capture_folder"]) if record.get("capture_folder") else {})}}


class BossStatusPage(QWidget):
    targetRequested = Signal(object)

    def __init__(self, record, palette, *, prepared=None):
        super().__init__()
        self.record = record
        self.p = palette
        data=prepared if prepared is not None else prepare_boss_status(record)
        prepared_curves = data.get("curves") or {}
        prepared_virtual = prepared_curves.get("virtual_hp") or []
        has_prepared_virtual = any(
            isinstance(row, dict) and not row.get("gap") for row in prepared_virtual)
        availability_contradicts_rows = (
            (prepared_curves.get("virtual_hp_available") is True)
            != has_prepared_virtual)
        if prepared is not None and (
                availability_contradicts_rows
                or (not has_prepared_virtual and _has_raw_virtual_sample(record))):
            # A prepared tab can outlive the raw record object that populated
            # it. Recover the second HP curve from the current packet snapshot
            # before drawing instead of preserving a stale or contradictory
            # cache entry.
            report = data.get("report") or {}
            recovered = load_boss_curves(
                record, origin_ms=_timestamp(report.get("origin")),
                duration_ms=report.get("duration_ms"))
            if recovered.get("virtual_hp_available"):
                duration = max(float(data.get("duration") or 0),
                               float(recovered.get("duration_ms") or 0))
                recovered["duration_ms"] = duration
                report = {**report, "duration_ms": duration}
                data = {**data, "report": report, "curves": recovered,
                        "duration": duration}
        self.report,self.curves=data["report"],data["curves"]
        self._coverages=data["coverages"]
        # Both charts use this same capture-relative axis. If an imported
        # resource journal extends beyond the Buff report, retain that tail
        # instead of clipping it or silently compressing the Debuff timeline.
        self.axis_duration_ms=data["duration"]
        self.fixed_tracks,self.other_tracks=data["fixed"],data["other"]
        self.debuff_custom_colors=load_custom_colors(record)
        saved = preferences(record)
        self.pinned_ids = _saved_buff_ids(saved.get(PINNED_IDS_PREFERENCE))
        self.unpinned_defaults = _saved_buff_ids(saved.get(UNPINNED_DEFAULTS_PREFERENCE))
        self.expanded = not self.fixed_tracks and 0 < len(self.other_tracks) <= 6
        self.setObjectName("bossStatusObservation")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0,0,0,0)
        self.page_scroll = QScrollArea()
        self.page_scroll.setFrameShape(QFrame.NoFrame)
        self.page_scroll.setWidgetResizable(True)
        self.page_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content = QWidget()
        self.page_scroll.setWidget(content)
        outer.addWidget(self.page_scroll)
        box = QVBoxLayout(content)
        box.setSizeConstraint(QLayout.SetMinimumSize)
        box.setContentsMargins(0, 10, 0, 12)
        box.setSpacing(8)

        header = QHBoxLayout()
        self.count = QLabel()
        self.count.setProperty("kind", "small")
        header.addWidget(self.count)
        box.addLayout(header)

        options = record.get('boss_entity_options', [])
        self.inferred_entity = False
        if options:
            caption = QLabel('观测实体')
            self.entity_selector = QComboBox()
            self.entity_selector.setObjectName('bossEntitySelector')
            self.entity_selector.setAccessibleName('选择 Boss 血量、虚血、真气、Debuff 和 RD 的观测实体')
            self.entity_selector.setMaxVisibleItems(12)
            self.entity_selector.setStyleSheet('QComboBox { combobox-popup: 0; }')
            self.entity_selector.setMinimumContentsLength(24)
            self.entity_selector.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            self.entity_selector.addItem('自动选择', None)
            for entity in options:
                name = entity.get('name') or f"实体 {entity.get('template_no') or entity['id'][:8]}"
                mark = ' · Boss' if entity.get('is_boss') else ''
                resource_counts = [f"血量 {entity['hp_count']} 点"]
                if entity.get('virtual_hp_count'):
                    resource_counts.append(f"虚血 {entity['virtual_hp_count']} 点")
                resource_counts.append(f"真气 {entity['qi_count']} 点")
                self.entity_selector.addItem(
                    f"{name}{mark} · {' · '.join(resource_counts)} · {entity['id'][-6:]}",
                    entity['id'])
            if record.get('boss_entity_mode') == 'manual':
                self.entity_selector.setCurrentIndex(self.entity_selector.findData(record.get('boss_entity_id')))
            caption.setBuddy(self.entity_selector)
            header.insertWidget(0,caption)
            header.insertWidget(1,self.entity_selector,1)
            active = next((row for row in options if row['id'] == record.get('boss_entity_id')), {})
            self.inferred_entity = active.get('is_inferred', False)
            name = active.get('name') or f"实体 {active.get('template_no') or active.get('id', '')[:8]}"
            current = QLabel(f'当前实体：{name}')
            current.setTextFormat(Qt.PlainText)
            current.setProperty('kind', 'small')
            current.setWordWrap(True)
            box.addWidget(current)
            self.entity_selector.currentIndexChanged.connect(
                lambda _: self.targetRequested.emit(self.entity_selector.currentData()))

        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setProperty("kind", "small")
        box.addWidget(self.note)
        self.curve_scroll = QScrollArea()
        self.curve_scroll.setFrameShape(QFrame.NoFrame)
        self.curve_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.curve_scroll.verticalScrollBar().setStyleSheet("QScrollBar::handle { background:transparent; }")
        self.curve_scroll.setWidgetResizable(True)
        self.chart = BossCurveChart(self.curves, palette)
        self.chart._source_names=data["source_names"]
        self.curve_scroll.setWidget(self.chart)
        self.curve_scroll.setFixedHeight(BossCurveChart.HEIGHT)
        box.addWidget(self.curve_scroll)

        box.addWidget(section_rule())
        debuff_header = QHBoxLayout()
        debuff_title = QLabel("Boss Debuff")
        debuff_title.setProperty("kind", "heading")
        debuff_header.addWidget(debuff_title)
        debuff_header.addStretch()
        self.debuff_colors_button = QPushButton('轨道配色')
        self.debuff_colors_button.setMinimumHeight(30)
        self.debuff_colors_button.setToolTip('设置主界面 Boss Debuff 时间轴颜色；与 Buff 悬浮窗配色分开')
        self.debuff_colors_button.clicked.connect(self.choose_debuff_colors)
        debuff_header.addWidget(self.debuff_colors_button)
        self.pin_button = QPushButton('置顶 Buff')
        self.pin_button.setMinimumHeight(30)
        self.pin_button.setToolTip('勾选要置顶的 Buff，取消勾选的效果可在「展开其余」查看')
        self.pin_button.clicked.connect(self.choose_pins)
        debuff_header.addWidget(self.pin_button)
        self.expand = QPushButton()
        self.expand.setCheckable(True)
        self.expand.setMinimumHeight(30)
        self.expand.setAccessibleName("展开或收起其余 Boss Debuff")
        self.expand.toggled.connect(self.toggle_other_tracks)
        debuff_header.addWidget(self.expand)
        box.addLayout(debuff_header)

        self.debuff_note = QLabel()
        self.debuff_note.setWordWrap(True)
        self.debuff_note.setProperty("kind", "small")
        box.addWidget(self.debuff_note)
        self.debuff_scroll = QScrollArea()
        self.debuff_scroll.setFrameShape(QFrame.NoFrame)
        self.debuff_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.debuff_scroll.setWidgetResizable(True)
        self.debuff_chart = SelfBuffChart(self.report, palette, show_coverage=True,
            source_names=data["source_names"], show_cursor_time=True, base_width=360,
            track_colors=effective_colors(self.fixed_tracks+self.other_tracks,self.debuff_custom_colors))
        self.debuff_chart.LEFT = self.chart.LEFT
        self.debuff_scroll.setWidget(self.debuff_chart)
        self.debuff_scroll.setMinimumHeight(150)
        box.addWidget(self.debuff_scroll, 1)
        self.curve_scroll.horizontalScrollBar().valueChanged.connect(
            self.debuff_scroll.horizontalScrollBar().setValue
        )
        self.debuff_scroll.horizontalScrollBar().valueChanged.connect(
            self.curve_scroll.horizontalScrollBar().setValue
        )
        self.chart.cursorChanged.connect(self.sync_cursor)
        self.debuff_chart.cursorChanged.connect(self.sync_cursor)
        self.refresh()
        self.sync_own_selection()

    def sync_own_selection(self):
        from yylogs.observation_preferences import own_actor
        own = own_actor(self.record)
        if self.report.get('_display_own_entity_id') == own:return
        self.report = {**self.report, '_display_own_entity_id': own}
        self.fixed_tracks,self.other_tracks=boss_display_tracks(self.report,refresh_names=False)
        self._coverages={id(track):observed_coverage(track,self.report)
                         for track in self.fixed_tracks+self.other_tracks}
        self.refresh()

    def sync_cursor(self,time):
        self.chart.set_cursor(time)
        self.debuff_chart.set_cursor(time)

    def _track_groups(self):
        pinned, rest = [], []
        for track in self.fixed_tracks:
            group = rest if track.get('buff_no') in self.unpinned_defaults else pinned
            group.append(track)
        for track in self.other_tracks:
            group = pinned if track.get('buff_no') in self.pinned_ids else rest
            group.append(track)
        return pinned, rest

    def choose_pins(self):
        dialog = QDialog(self)
        dialog.setWindowTitle('置顶 Boss Buff')
        dialog.resize(440, 480)
        layout = QVBoxLayout(dialog)
        search = QLineEdit()
        search.setPlaceholderText('搜索名称或 Buff ID')
        search.setAccessibleName('搜索可置顶的 Boss Buff')
        layout.addWidget(search)
        choices = QListWidget()
        choices.setAccessibleName('勾选需要置顶的 Buff')
        layout.addWidget(choices, 1)
        defaults = {t.get('buff_no') for t in self.fixed_tracks}
        pinned = (defaults - self.unpinned_defaults) | (self.pinned_ids - defaults)
        seen = set()
        for track in self.fixed_tracks + self.other_tracks:
            buff = track.get('buff_no')
            if type(buff) is not int or buff <= 0 or buff in seen:
                continue
            seen.add(buff)
            item = QListWidgetItem(f'{display_name(track, "未命名 Buff")} · {buff}', choices)
            item.setData(Qt.UserRole, buff)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if buff in pinned else Qt.Unchecked)
        def filter_items(text):
            for index in range(choices.count()):
                item = choices.item(index)
                item.setHidden(text.casefold() not in item.text().casefold())
        search.textChanged.connect(filter_items)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText('保存')
        buttons.button(QDialogButtonBox.Cancel).setText('取消')
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.Accepted:return
        checked = {choices.item(i).data(Qt.UserRole) for i in range(choices.count())
                   if choices.item(i).checkState() == Qt.Checked}
        pins = (self.pinned_ids - seen) | (checked - defaults)
        unpinned_defaults = (self.unpinned_defaults | (defaults & seen)) - checked
        try:
            save_preferences(self.record, {
                PINNED_IDS_PREFERENCE: sorted(pins),
                UNPINNED_DEFAULTS_PREFERENCE: sorted(unpinned_defaults),
            })
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, 'Boss Buff 置顶设置无法保存', str(exc))
            return
        self.pinned_ids = pins
        self.unpinned_defaults = unpinned_defaults
        self.refresh()

    def choose_debuff_colors(self):
        tracks=self.fixed_tracks+self.other_tracks
        dialog=BossDebuffTimelineColorsDialog(tracks,self.debuff_custom_colors,self,
                                              default_color=self.p['good'])
        if dialog.exec()!=QDialog.Accepted:
            return
        colors=dialog.selected_colors()
        from yylogs.observation_preferences import save_preference
        try:
            save_preference(self.record,PREFERENCE_KEY,colors)
        except (OSError,ValueError) as exc:
            QMessageBox.warning(self,'Boss Debuff 配色无法保存',str(exc))
            return
        self.debuff_custom_colors=colors
        self.refresh()

    def refresh(self):
        hp_count = sum(not row.get("gap") for row in self.curves.get("hp", []))
        virtual_hp_count = sum(not row.get("gap") for row in self.curves.get("virtual_hp", []))
        qi_count = sum(not row.get("gap") for row in self.curves.get("qi", []))
        counters = [f"Boss 血量 {hp_count} 点"]
        if virtual_hp_count:
            counters.append(f"虚血 {virtual_hp_count} 点")
        counters.append(f"真气 {qi_count} 点")
        self.count.setText(" · ".join(counters))
        self.note.setToolTip('')
        missing=[]
        if not hp_count:
            missing.append('缺少该目标的完整血量快照' if self.inferred_entity else '未采集到 Boss 血量')
        if not qi_count:missing.append(str(self.curves.get('qi_reason', QI_MISSING)))
        self.note.setText('；'.join(missing))
        self.note.setVisible(bool(missing))
        self.curve_scroll.setToolTip('')
        self.count.setToolTip('')
        all_tracks = self.fixed_tracks + self.other_tracks
        pinned, rest = self._track_groups()
        visible = pinned + rest if self.expanded else pinned
        self.chart.set_observation_tracks(pinned, all_tracks=all_tracks)
        self.debuff_chart.report = self.report
        self.debuff_chart.set_track_colors(effective_colors(all_tracks, self.debuff_custom_colors))
        self.debuff_chart.set_tracks(visible,coverages=[self._coverages[id(track)] for track in visible])
        self.debuff_chart.setMinimumWidth(360)
        self.debuff_note.setToolTip(
            f"本场置顶 {len(pinned)} 项。默认置顶可取消：{'、'.join(PRIORITY_NAMES)}。"
            + " 本人增伤霖、烁鼓同步显示在这里。覆盖率为本场已观测去重时长占比，缺口不补齐。"
            + (" 当前没有可用的 Boss Debuff 采样。" if not all_tracks else "")
        )
        self.debuff_note.setText('按提供者与刷新分段' if visible else '其余效果已收起' if rest else '未采集到 Boss Debuff')
        self.debuff_note.setVisible(True)
        self.expand.setToolTip(self.debuff_note.toolTip())
        remaining = len(rest)
        self.expand.setVisible(bool(remaining))
        self.expand.setText(
            f"收起其余 {remaining} 项" if self.expanded
            else f"展开其余 {remaining} 项"
        )
        self.expand.setIcon(icon("chevron-up" if self.expanded else "chevron-down",
                                 self.p["text"], 16, self.expand.devicePixelRatioF()))
        self.expand.setIconSize(QSize(16, 16))

    def toggle_other_tracks(self, expanded):
        self.expanded = bool(expanded)
        self.refresh()
