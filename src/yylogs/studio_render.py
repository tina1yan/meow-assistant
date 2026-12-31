"""The shared resource bar painter and isolated layout preview samples."""

import time

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QTransform,
)


def font(px, weight=QFont.Medium):
    f = QFont("Microsoft YaHei UI")
    f.setPixelSize(max(10, round(px)))
    f.setWeight(weight)
    f.setHintingPreference(QFont.PreferFullHinting)
    f.setStyleStrategy(QFont.NoSubpixelAntialias)
    return f


def box(q, r, c, corner=7, outline=None):
    q.setBrush(QColor(c))
    q.setPen(QPen(QColor(outline), 1) if outline else Qt.NoPen)
    q.drawRoundedRect(QRectF(r), corner, corner)


def words(q, r, s, px, col="#ffffff", weight=QFont.Medium, align=Qt.AlignCenter):
    q.setPen(QColor(col))
    q.setFont(font(px, weight))
    q.drawText(QRectF(r), align, s)


def shield_stripe(q, rect, ratio):
    """A bright, pixel-aligned meter with a distinct end even on a full red bar."""
    if ratio is None:
        return
    x, y, w, h = rect.getRect()
    fill = min(w, max(1, round(w * ratio)))
    q.fillRect(rect, QColor("#332615"))
    gold = QLinearGradient(x, y, x, y + h)
    gold.setColorAt(0, QColor("#ffe977"))
    gold.setColorAt(1, QColor("#ffb316"))
    q.fillRect(QRectF(x, y, fill, h), gold)
    q.fillRect(QRectF(x, y, fill, 1), QColor("#fff4ad"))
    if fill < w:
        cap = min(2, fill)
        q.fillRect(QRectF(x + fill - cap, y, cap, h), QColor("#fffce1"))


def shield_icon(q, x, y, size):
    """Draw directly at the overlay's pixel size, with no external icon font."""
    transform = QTransform(size, 0, 0, size, x, y)
    path = QPainterPath()
    path.moveTo(0.5, 0)
    path.lineTo(0.94, 0.15)
    path.cubicTo(0.94, 0.58, 0.88, 0.8, 0.5, 1)
    path.cubicTo(0.12, 0.8, 0.06, 0.58, 0.06, 0.15)
    path.closeSubpath()
    q.fillPath(transform.map(path), QColor("#342008"))
    glint = QPainterPath()
    glint.moveTo(0.5, 0.17)
    glint.lineTo(0.21, 0.27)
    glint.cubicTo(0.21, 0.55, 0.25, 0.69, 0.5, 0.82)
    glint.closeSubpath()
    q.fillPath(transform.map(glint), QColor("#ffdb58"))


def shield_badge(q, area, label, *, centered=False):
    """Reserve the widest reading so individual digits never move the badge."""
    limit = min(27, round(area.height() * 0.83), int((area.width() - 5) / 5))
    size = max(10, limit)
    while True:
        fm = QFontMetrics(font(size, QFont.Bold))
        width = fm.horizontalAdvance("盾 约99.9%") + 6
        if width <= area.width() or size == 10:
            break
        size -= 1
    prefix = "盾 "
    mark = 0
    if area.width() >= width + size + 8 and size >= 12:
        mark = size + 4
        width += mark + 4
        if area.width() >= width + size + 4:
            prefix = "护盾 "
            width += size + 4
    # A strip of the underlying HP fill remains visible over the badge.
    inset = min(1.5, max(0, area.height() - size - 2))
    area = area.adjusted(0, inset, 0, 0)
    height = min(area.height(), size + 7)
    badge = QRectF(0, 0, width, height)
    badge.moveCenter(area.center())
    if not centered:
        badge.moveRight(area.right())
    q.save()
    q.setRenderHint(QPainter.Antialiasing)
    grad = QLinearGradient(badge.topLeft(), badge.bottomLeft())
    grad.setColorAt(0, QColor("#ffeb88"))
    grad.setColorAt(1, QColor("#ffc22c"))
    q.setBrush(grad)
    q.setPen(QPen(QColor("#49300c"), 1))
    radius = min(5, height * 0.21)
    q.drawRoundedRect(badge.adjusted(0.5, 0, -0.5, 0), radius, radius)
    # Fixed label and numeric columns prevent a moving icon at 100%, 10% and 1%.
    if mark:
        padding = (width - mark - fm.horizontalAdvance(prefix + "约99.9%")) / 2
        x = badge.left() + padding
        shield_icon(q, x, badge.center().y() - size / 2, size)
        title = badge.adjusted(padding + mark, 0, 0, 0)
        words(q, title, prefix, size, "#271906", QFont.Bold, Qt.AlignVCenter | Qt.AlignLeft)
        value = title.adjusted(fm.horizontalAdvance(prefix), 0, -padding + 1, 0)
        cut = QRectF(round(value.x() - 1), badge.center().y() - size * 0.37, 1, size * 0.74)
        q.fillRect(cut, QColor("#76513505"))
        words(q, value, label, size, "#271906", QFont.Bold)
    else:
        words(q, badge, prefix + label, size, "#271906", QFont.Bold)
    q.restore()
    return badge


def shield_text(bar):
    if bar.shield_ratio is None:return "生效中"
    if getattr(bar,'shield_estimate',False):
        return '约'+str(max(1,round(100*bar.shield_ratio)))+'%'
    return bar.format_ratio(bar.shield_ratio).replace(".0%", "%")


def shield_labels(bar, q, rect, *, compact=False):
    """Annotate the existing upper track without changing either track's bounds."""
    if not (bar.shield_ratio or getattr(bar,'shield_active',False)):
        return False
    w = rect.width()
    if not compact:
        # Use the bottom border and the HP half of the classic gutter.
        y = int(rect.bottom() + 0.5)
        height = min(9, int(bar._base_layout_height() // 2) - y)
        if height > 0:
            shield_stripe(q, QRectF(rect.x(), y, w, height), bar.shield_ratio)
    pad = max(4, min(10, round(w * 0.015)))
    text_rect = rect.adjusted(pad, 0, -pad, 0)
    shield = shield_text(bar)
    hp = bar.format_ratio(bar.hp_ratio)
    if getattr(bar,'hp_estimate',False):hp='约'+hp
    virtual = bar.format_ratio(bar.virtual_ratio)
    px = min(23, max(10, round(text_rect.height() * 0.64)))
    for trial in range(px, 9, -1):
        small = w < 380 or trial < px
        title = ("真" if small else "真血") if bar.split else ("血" if small else "血量")
        left = title + " " + hp
        right = ("虚" if small else "虚血") + " " + virtual if bar.split else ""
        fm = QFontMetrics(font(trial, QFont.Bold))
        text_width = fm.horizontalAdvance(title + " >99.9%")
        side = text_width + (2 if trial == 10 else trial // 2)
        area = text_rect.adjusted(side, 0, -side if bar.split else 0, 0)
        if area.width() >= fm.horizontalAdvance("盾 约99.9%") + 6:
            break
    px = trial
    q.save()
    q.setClipRect(rect)
    q.setRenderHint(QPainter.Antialiasing)
    pill = shield_badge(q, area, shield, centered=bar.split)
    words(q, text_rect, left, px, "#ffffff", QFont.Bold, Qt.AlignLeft | Qt.AlignVCenter)
    if bar.split:
        words(
            q,
            text_rect,
            right,
            px,
            "#f4ecff",
            QFont.Bold,
            Qt.AlignRight | Qt.AlignVCenter,
        )
    elif bar.hp_numbers:
        for formatter in (bar.format_hp_numbers, bar.format_hp_numbers_compact):
            full = formatter(bar.hp_numbers)
            if (
                full
                and fm.horizontalAdvance(full) + 2 * max(pill.width(), text_width) + 26
                < text_rect.width()
            ):
                words(q, text_rect, full, px, "#ffffff", QFont.DemiBold)
                break
    q.restore()
    return True


def compact_bar(bar, q):
    """Keep both rows in place, including when HP is split or qi is recovering."""
    if getattr(bar, "meow_style", 0) == 1:
        return False
    w = bar.paint_width()
    h = bar._base_layout_height()
    if w < 12 or h < 10:
        return True
    pad = max(2, min(6, round(0.06 * h)))
    line = (h - pad * 3) / 2
    length = w - 2 * pad
    tight_split = bar.split and (length - pad) / 2 < 240
    shield_visible = bool(bar.shield_ratio or getattr(bar,'shield_active',False))
    if shield_visible:
        # Borrow the divider between the two tracks, preserving both positions.
        depth = max(4, min(10, round(line * 0.24)))
        rail = QRectF(pad, h // 2 - depth, length, depth)
    q.setRenderHint(QPainter.Antialiasing)
    box(q, QRectF(0, 0, w, h), "#e8141823", min(pad + 3, 10))

    def track(
        x,
        y,
        width,
        title,
        value,
        colors,
        *,
        numbers=None,
        countdown=None,
        reverse=False,
    ):
        rect = QRectF(x, y, width, line)
        radius = min(5, line * 0.18)
        box(q, rect, "#343947", radius)
        q.save()
        mask = QPainterPath()
        mask.addRoundedRect(rect, radius, radius)
        q.setClipPath(mask)
        if value is not None and value > 0:
            gradient = QLinearGradient(x, y, x + width, y)
            gradient.setColorAt(0, QColor(colors[0]))
            gradient.setColorAt(1, QColor(colors[1]))
            fill = width * bar._clamp_ratio(value)
            q.fillRect(QRectF(x + width - fill if reverse else x, y, fill, line), gradient)
        for k in range(1, 10):
            q.fillRect(QRectF(x + width * k / 10, y, 1, line), "#2120293c")
        q.restore()
        if y == pad and shield_visible and tight_split:
            return
        waiting = value is None and not countdown
        fg = "#c4cad7" if waiting else ("#ffdc8f" if countdown else "#ffffff")
        pct = countdown or ("等待数据" if waiting else bar.format_ratio(value))
        if not waiting and not countdown and getattr(bar,'hp_estimate' if y==pad else 'qi_estimate',False):
            pct='约'+pct
        inset = 6 if width < 180 else 10
        bounds = rect.adjusted(inset, 0, -inset, 0)
        px = max(11, min(23, round(line * 0.6), int(width / 10)))
        while True:
            fm = QFontMetrics(font(px, QFont.DemiBold))
            room = bounds.width() - fm.horizontalAdvance(title) - fm.horizontalAdvance(pct)
            if room > 8 or px <= 10:
                break
            px -= 1
        reserve_right = fm.horizontalAdvance(pct)
        number_bounds = bounds
        if x == pad and y == pad and shield_visible:
            # Keep HP in its regular column, directly above qi. Keep the badge
            # steady even when the number of digits in the HP label changes.
            hp_font = QFontMetrics(font(px, QFont.Bold))
            hp_space = max(hp_font.horizontalAdvance(pct), hp_font.horizontalAdvance(">99.9%"))
            gap = min(16, max(7, round(width * 0.024)))
            label = shield_text(bar)
            if width < 330 and not bar.split:
                title = "血量"
            area = bounds.adjusted(fm.horizontalAdvance(title) + gap, 0, -hp_space - gap, 0)
            area.setBottom(rail.top() - 1)
            pill = shield_badge(q, area, label)
            reserve_right = bounds.right() - pill.left()
            number_bounds = bounds.adjusted(
                fm.horizontalAdvance(title) + gap, 0, -reserve_right - gap, 0
            )
        if numbers and value is not None:
            reserved = 2 * max(fm.horizontalAdvance(title), reserve_right) + 34
            for formatted in (bar.format_hp_numbers, bar.format_hp_numbers_compact):
                full = formatted(numbers)
                if full and fm.horizontalAdvance(full) + reserved < bounds.width():
                    words(q, bounds, full, px, "#fff9fb", QFont.DemiBold)
                    break
                if (
                    full
                    and number_bounds != bounds
                    and fm.horizontalAdvance(full) + 4 < number_bounds.width()
                ):
                    words(q, number_bounds, full, px, "#fff9fb", QFont.DemiBold)
                    break
        words(q, bounds, title, px, fg, QFont.DemiBold, Qt.AlignLeft | Qt.AlignVCenter)
        words(q, bounds, pct, px, fg, QFont.Bold, Qt.AlignRight | Qt.AlignVCenter)

    red = ("#b93863", "#e85f78")
    if bar.split:
        half = (length - pad) / 2
        track(
            pad,
            pad,
            half,
            "真血",
            bar.hp_ratio,
            red,
            numbers=bar.hp_numbers,
            reverse=True,
        )
        track(
            2 * pad + half,
            pad,
            half,
            "虚血",
            bar.virtual_ratio,
            ("#7854b4", "#916acb"),
            numbers=bar.virtual_numbers,
        )
    else:
        track(pad, pad, length, "首领血量", bar.hp_ratio, red, numbers=bar.hp_numbers)
    if shield_visible:
        if tight_split:
            shield_labels(bar, q, QRectF(pad, pad, length, rail.top() - pad - 1), compact=True)
        shield_stripe(q, rail, bar.shield_ratio)
    qi, weak = bar.qi_display()
    track(
        pad,
        2 * pad + line,
        length,
        "气竭" if weak else "真气",
        bar.qi_ratio,
        ("#ad6719", "#df9534") if weak else ("#3068ae", "#468dc0"),
        countdown=qi.removeprefix("气竭 ") if weak else None,
    )
    if bar._debuffs:
        bar._paint_debuffs(q)
    return True


def sample_bar(width, height, style, scene=0):
    from yylogs.boss_resource_floating import (
        BossResourceBar,
        BossResourceFloatingWindow,
    )

    widget = BossResourceBar()
    widget.setAttribute(Qt.WA_TranslucentBackground)
    widget.setAttribute(Qt.WA_DontShowOnScreen)
    widget.meow_style = style
    widget.resize(width, height)
    widget.apply_scale(BossResourceFloatingWindow._scale_for_height(height))
    widget.set_base_height(height)
    # Only one static frame. No capture, polling or animation in the settings page.
    if scene == 1:
        widget.set_ratios((0.725, 0.56, 0.424), numbers=((7250000, 10000000), (2800000, 5000000)))
    elif scene == 2:
        widget.set_ratios(
            (0.725, None, 0),
            sample=(time.time(), 5.2),
            numbers=((7250000, 10000000), None),
        )
    elif scene == 3:
        widget.set_ratios((None, None, None))
    else:
        widget.set_ratios((0.725, None, 0.424), numbers=((7250000, 10000000), None))
    if scene == 4:
        widget.set_shield(0.38)
    pix = QPixmap(width, height)
    pix.fill(Qt.transparent)
    with QPainter(pix) as painter:
        widget.paint_layers(painter)
    widget.deleteLater()
    return pix


def draw_cue_text(q, area, text, font, quiet=False):
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QPainterPath, QPen
    rows = text.splitlines()
    if not rows:
        return
    q.save()
    q.setRenderHint(QPainter.Antialiasing)
    q.setRenderHint(QPainter.TextAntialiasing)
    fm = QFontMetrics(font)
    dy = fm.lineSpacing() + 2
    x = area.x() + area.width() / 2
    y = area.y() + area.height() / 2 - (len(rows) - 1) * dy / 2
    pen = QPen(QColor(26, 16, 33, 225))
    pen.setWidthF(max(2., min(4., fm.height() * .125)))
    pen.setJoinStyle(Qt.RoundJoin)
    q.setPen(pen)
    for i, line in enumerate(rows):
        path = QPainterPath()
        path.addText(QPointF(0., 0.), font, line)
        center = path.boundingRect().center()
        path.translate(x - center.x(), y + i * dy - center.y())
        q.strokePath(path, pen)
        q.fillPath(path, QColor("#ffe4ef" if quiet else "#fff8fa"))
    q.restore()


def tip_size(point):
    f = QFont("Microsoft YaHei UI", point, QFont.Bold)
    m = QFontMetrics(f)
    return max(226,m.horizontalAdvance("多圈约 5 秒 · 留好二段跳")+24),m.lineSpacing()+12


def sample_panel(key, state, scene=0, profile=None):
    width, height = state["width"], state["height"]
    if key in ("team", "own", "boss", "cd"):
        from yylogs.tracking_paint import sample
        from yylogs.tracking_profile import preset

        return sample(key, profile or preset(), width, height, state["scale"])
    if key == "hp":
        return sample_bar(width, height, state["style"], scene)
    if key == "calls":
        f = QFont("Microsoft YaHei UI", state["font"], QFont.Bold)
        text = "首圈约 4 秒 · 准备二段跳"
        width, height = tip_size(state["font"])
    pix = QPixmap(width, height)
    pix.fill(Qt.transparent)
    with QPainter(pix) as q:
        q.setRenderHint(QPainter.Antialiasing)
        area = QRectF(0.5, 0.5, width - 1, height - 1)
        if key == "calls":
            draw_cue_text(q, area, text, f)
        elif key == "mirror":
            box(q, area, "#352131", 12, "#be658c")
            q.scale(width / 316, height / 42)
            words(q, QRectF(8, 0, 52, 42), "蓝猫", 17, "#95dbff", QFont.Bold)
            for k, s in enumerate(["5 转 3 次", "4 转 2 次"]):
                words(q, QRectF(61 + 96 * k, 0, 94, 42), s, 17, "#ffdfed", QFont.Bold)
            words(q, QRectF(255, 0, 54, 42), "＋   ×", 15, "#ffd4e6")
        elif key == "meter":
            box(q, area, "#f4f6f7fb", 10)
            q.scale(width / 386, height / 190)
            words(
                q,
                QRectF(14, 6, 140, 29),
                "团队排行",
                15,
                "#262c40",
                QFont.Bold,
                Qt.AlignLeft | Qt.AlignVCenter,
            )
            words(
                q,
                QRectF(242, 6, 128, 29),
                "DPS    02:35",
                13,
                "#6b7385",
                QFont.Normal,
                Qt.AlignRight | Qt.AlignVCenter,
            )
            for n, (name, value) in enumerate(
                [
                    ("队员 1", 97350),
                    ("队员 2", 84650),
                    ("队员 3", 75430),
                    ("队员 4", 62800),
                ]
            ):
                y = 41 + n * 36
                box(q, QRectF(12, y, 362, 29), "#e8ebf0", 5)
                box(q, QRectF(12, y, 362 * value / 100000, 29), "#f8d5e0", 5)
                words(
                    q,
                    QRectF(22, y, 100, 29),
                    name,
                    14,
                    "#282c3d",
                    QFont.DemiBold,
                    Qt.AlignLeft | Qt.AlignVCenter,
                )
                words(
                    q,
                    QRectF(240, y, 120, 29),
                    f"{value:,}",
                    14,
                    "#282c3d",
                    QFont.DemiBold,
                    Qt.AlignRight | Qt.AlignVCenter,
                )
    return pix
