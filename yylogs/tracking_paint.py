"""Single painter for the live status strips and their configuration previews."""

from math import ceil
from time import time

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPixmap

from yylogs.studio_render import box, font, words
from yylogs.tracking_profile import SISHI, THEMES

SHORT = {"team": "团队", "boss": "首领", "own": "自身", "cd": "CD"}
INK = ("#fbfcff", "#cad2e0")
V = Qt.AlignVCenter
L, C, R = V | Qt.AlignLeft, Qt.AlignCenter, V | Qt.AlignRight
COMPACT_TITLES = {
    (1058032, "伞增·霖 24%"): "伞增24%",
    (1058031, "增伤 10%"): "增伤10%",
    (200096, "朝雨轻尘·回血"): "朝雨·回血",
}


def example(panel, profile):
    rows = []
    for i, r in enumerate(profile[panel]):
        n = r["id"]
        duration = r.get("seconds") or {
            1058032: 12,
            200225: 24,
            200223: 18,
            200243: 3,
            200096: 6.1,
            200100: 16,
            109619: 10,
            10210424: 8,
            10208119: 12,
            1058041: 60,
            400091: 40,
            21000272: 40,
            SISHI: 30,
        }.get(n, 10)
        rest = duration * (0.72, 0.39, 0.18, 0.85, 0.46)[i % 5]
        row = dict(r, key=n, id=n, duration=duration, expires=rest * 1000)
        if panel == "team":
            row.update(count=(8, 5, 10, 3, 2)[i % 5], total=10, self_in=i % 2 == 0)
        if panel == "cd":
            row["estimated"] = True
        if n in (1055004, 10245311):
            row["stacks"] = 3
        if n == 200173:
            row.update(expires=None, duration=None, stacks=2)
        if n == 1870156:
            row["healing_qualified"] = True
        rows.append(row)
    return rows


def seconds_text(ms, estimated):
    if ms is None:
        return ""
    t = max(1, ceil(ms / 100))
    if t >= 600:
        sec = ceil(t / 10)
        text = f"{sec // 60}:{sec % 60:02}"
    elif t >= 100:
        text = f"{ceil(t / 10)}s"
    else:
        text = f"{t / 10:.1f}s"
    return ("约" if estimated else "") + text


def describe(panel, row, now):
    if panel=="cd" and row.get("usedAt") is not None:
        age=max(0,int((now-row["usedAt"])/1000))
        return ("刚施放" if not age else f"{age}秒前"),"",None,False
    left = row.get("expires")
    ms = left - now if left is not None else None
    timer = seconds_text(ms, row.get("estimated"))
    extra = ""
    if panel == "team":
        extra = "已见" if row.get("observed") else f"{row['count']}人"
    elif row.get("healing_qualified") is not None:
        extra = "达标" if row["healing_qualified"] else "未满"
    elif row.get("stacks") and (row["stacks"] > 1 or not timer):
        extra = f"×{row['stacks']}"
    if not timer:
        timer, extra = extra or "生效", ""
    pct = (
        min(1.0, max(0.0, ms / (row["duration"] * 1000)))
        if ms is not None and row.get("duration")
        else None
    )
    return timer, extra, pct, (ms is not None and ms <= 3000)


def grid(w, h, scale):
    factor = max(0.68, min(2.0, scale / 100.0, h / 53.0, w / 111.0))
    gap = max(3, round(factor * 5))
    side = round(factor * 41) if w >= 147 * factor else 0
    available = w - side - (gap if side else 0)
    cols = max(1, int((available + gap) / (90 * factor + gap)))
    lines = max(1, int((h + gap) / (52 * factor + gap)))
    width = min(round(factor * 127), (available - gap * (cols - 1)) / cols)
    height = min(round(factor * 62), (h - gap * (lines - 1)) / lines)
    return factor, side, gap, cols, lines, width, height


def anchored_rows(profile,rows,capacity):
    """Inactive items never displace an observed effect on a narrow strip."""
    live={r.get('key',r['id']):r for r in rows}
    if capacity<len(profile):
        if len(live)>=capacity:return rows
        room=capacity-len(live)
        missing=[p['id'] for p in profile if p['id'] not in live][:room]
        profile=[p for p in profile if p['id'] in live or p['id'] in missing]
    return [live.get(p["id"]) or dict(p,id=p["id"],key=p["id"],idle=True) for p in profile]


def render(q, panel, rows, w, h, scale=100, now=None, *, pinned=None):
    if not rows and not pinned:
        return []
    now = time() * 1000 if now is None else now
    q.save()
    q.setRenderHint(QPainter.Antialiasing)
    f, side, gap, cols, lines, cw, ch = grid(w, h, scale)
    max_items = cols * lines
    if pinned and panel in ('team','boss'):
        rows=anchored_rows(pinned,rows,max_items)
    accent = THEMES[panel]
    displayed = []
    if side:
        strip = QRectF(0.5, 0.5, side - 1, ch - 1)
        box(q, strip, "#ee151d2b", 7 * f, "#554d6277")
        name = SHORT[panel]
        if panel == "cd":
            words(q, strip, name, 15 * f, accent, QFont.Bold)
        else:
            for i, character in enumerate(name):
                words(
                    q,
                    QRectF(0, ch * (0.11 + 0.39 * i), side, ch * 0.39),
                    character,
                    13 * f,
                    accent,
                    QFont.Bold,
                )
    for i, record in enumerate(rows[:max_items]):
        x = (side + gap if side else 0) + (i % cols) * (cw + gap)
        y = (i // cols) * (ch + gap)
        rect = QRectF(x + 0.5, y + 0.5, cw - 1, ch - 1)
        tint = record.get("color") or accent
        if record.get('idle'):
            # One thin, muted label. No dummy uptime or misleading zeroes.
            pill=QRectF(x+.5,y+ch*.26,cw-1,ch*.48)
            box(q,pill,"#93162030",6*f,"#55354759")
            title=COMPACT_TITLES.get((record["id"],record["name"]),record["name"])
            px=max(10,round(12*f))
            text=QFontMetrics(font(px,QFont.DemiBold)).elidedText(title,Qt.ElideRight,int(cw-10))
            words(q,pill,text,px,"#dbc2cbd8",QFont.DemiBold)
            continue
        box(q, rect, "#f0192232", 7 * f, "#7052647b")
        if i == max_items - 1 and len(rows) > max_items > 1:
            words(q, rect, f"+{len(rows) - i} 项", 14 * f, INK[1], QFont.Bold)
            break
        displayed.append(record)
        timer, mark, pct, urgent = describe(panel, record, now)
        pad = max(4, round(8 * f))
        tx, tw = x + pad, cw - 2 * pad
        title = record["name"]
        if record["id"] == SISHI and title == "四时无常调息":
            title = "四时无常"
        title_px = round(13 * f)
        fm = QFontMetrics(font(title_px, QFont.DemiBold))
        room = tw
        if max_items == 1 and len(rows) > 1:
            more = f"+{len(rows) - 1}"
            room -= fm.horizontalAdvance(more) + 4
            words(
                q, QRectF(tx, y + 2 * f, tw, ch * 0.42), more, title_px, INK[1], QFont.DemiBold, R
            )
        if fm.horizontalAdvance(title) > room:
            title = COMPACT_TITLES.get((record["id"], title), title)
        title = fm.elidedText(title, Qt.ElideRight, max(1, int(room)))
        words(q, QRectF(tx, y + 2 * f, tw, ch * 0.42), title, title_px, INK[0], QFont.DemiBold, L)
        right = QRectF(tx, y + ch * 0.40, tw, ch * 0.48)
        mark_px = round(12 * f)
        spare = (
            QFontMetrics(font(mark_px, QFont.DemiBold)).horizontalAdvance(mark) + 4 if mark else 0
        )
        value_px = round(18 * f)
        while (
            value_px > 10
            and QFontMetrics(font(value_px, QFont.Bold)).horizontalAdvance(timer) > tw - spare
        ):
            value_px -= 1
        if QFontMetrics(font(value_px, QFont.Bold)).horizontalAdvance(timer) > tw - spare:
            mark = ""
        if record.get("estimated") and value_px > 10:
            value_px -= 1
        words(q, right, timer, value_px, "#ffac8a" if urgent else tint, QFont.Bold, L)
        if mark:
            words(q, right, mark, mark_px, INK[1], QFont.DemiBold, R)
        if pct is not None:
            bar = QRectF(tx, y + ch - 5 * f, tw, max(2, 2.5 * f))
            box(q, bar, "#455064", 1.2 * f)
            bar.setWidth(max(1.0, tw * pct))
            box(q, bar, "#ff916f" if urgent else tint, 1.2 * f)
        if panel == "team" and record.get("self_in"):
            q.setPen(Qt.NoPen)
            q.setBrush(QColor("#83e6c5"))
            q.drawEllipse(QRectF(x + cw - 8 * f, y + 4 * f, 4 * f, 4 * f))
    q.restore()
    return displayed


def sample(panel, profile, width, height, scale=100):
    pix = QPixmap(width, height)
    pix.fill(Qt.transparent)
    with QPainter(pix) as q:
        render(q, panel, example(panel, profile), width, height, scale, now=0)
    return pix
