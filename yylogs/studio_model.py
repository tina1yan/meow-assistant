"""Snapshot and apply only the edited properties. No preview touches the desktop."""

from PySide6.QtCore import QPoint, QSettings, QSize
from PySide6.QtGui import QGuiApplication

from yylogs.bar_geometry import (
    DEFAULT_HEIGHT,
    DEFAULT_WIDTH,
    WorkArea,
    anchor,
    place,
    screen_for,
)
from yylogs.meow import HOME
from yylogs.tracking_profile import PANELS, TITLES
from yylogs.tracking_profile import VISIBLE as STATUS_FLAGS
from yylogs.tracking_runtime import initial_box

NAMES = {
    "hp": "血量与真气",
    **TITLES,
    "meter": "团队排行",
    "mirror": "转镜指引",
    "calls": "机制提示",
}
GLYPHS = {
    "hp": "heart",
    "team": "users",
    "boss": "shield-alert",
    "own": "spark",
    "cd": "refresh-cw",
    "meter": "chart-no-axes-combined",
    "mirror": "paw",
    "calls": "bell",
}
VISIBLE = dict(
    hp="boss_resource_visible",
    meter="capture_floating_visible",
    **STATUS_FLAGS,
)
MIRROR = HOME / "lens" / "Zhaoying-position.txt"


def area_for(name):
    for screen in QGuiApplication.screens():
        if screen.name() == name:
            return screen.availableGeometry()
    return QGuiApplication.primaryScreen().availableGeometry()


def bounds_for(state):
    screen = screen_for(state["screen"])
    if state.get("pixels"):
        return WorkArea.of(screen).pixels
    return screen.availableGeometry().size()


def relocate_hp(s, old_bounds, name):
    relative = anchor(s["x"], s["y"], s["width"], s["height"], old_bounds)
    s["screen"] = name
    bounds = bounds_for(s)
    s["x"], s["y"] = place(relative, s["width"], s["height"], bounds)


def from_native(x, y):
    for s in QGuiApplication.screens():
        g = s.geometry()
        dpr = s.devicePixelRatio()
        p = QPoint(round((x - g.x()) / dpr) + g.x(), round((y - g.y()) / dpr) + g.y())
        if g.contains(p):
            return p
    return None


def to_native(s, x, y):
    g = s.geometry()
    dpr = s.devicePixelRatio()
    return round((x - g.x()) * dpr) + g.x(), round((y - g.y()) * dpr) + g.y()


def defaults():
    screen = QGuiApplication.primaryScreen()
    r = screen.availableGeometry()

    def state(on, x, y, width, height, **rest):
        return dict(
            on=on,
            x=x,
            y=y,
            width=width,
            height=height,
            opacity=100,
            screen=screen.name(),
            **rest,
        )

    return dict(
        hp=state(
            True,
            (WorkArea.of(screen).pixels.width() - DEFAULT_WIDTH) // 2,
            60,
            DEFAULT_WIDTH,
            DEFAULT_HEIGHT,
            style=0,
            pixels=True,
        ),
        meter=state(False, 24, 90, 464, 218, scale=100),
        **{k: state(True, *initial_box(k, r), scale=100) for k in PANELS},
        mirror=state(True, round(0.63 * r.width()), round(0.15 * r.height()), 316, 42, scale=100),
        calls=state(True, r.width() // 2 - 113, round(0.73 * r.height()) - 18, 226, 36, font=13),
        passthrough=False,
    )


def clamp(state):
    r = bounds_for(state)
    for field, span, dim in [("x", r.width(), "width"), ("y", r.height(), "height")]:
        state[field] = max(0, min(state[field], span - state[dim]))


def size_for(key, s):
    if key == "calls":
        from yylogs.studio_render import tip_size

        s["width"], s["height"] = tip_size(s["font"])
    if key in ("meter", "mirror"):
        w, h = (464, 218) if key == "meter" else (316, 42)
        s["width"] = round(w * s["scale"] / 100)
        s["height"] = round(h * s["scale"] / 100)


def assign_pos(s, p):
    if p is None:
        return
    screen = QGuiApplication.screenAt(p)
    if screen is None:
        return
    s["screen"] = screen.name()
    r = screen.availableGeometry()
    s["x"] = p.x() - r.left()
    s["y"] = p.y() - r.top()


def snapshot(w):
    m = w.meow
    a = defaults()
    meter = w.capture_floating
    a["passthrough"] = meter.click_through
    a["during"] = m.during
    windows = {
        "meter": meter,
        "hp": w.ensure_boss_resource(),
        **w.ensure_buff_monitors(),
    }
    for key, widget in windows.items():
        x = a[key]
        x["on"] = m.wanted[VISIBLE[key]]
        base = meter.opacity_slider.value()
        x["opacity"] = (
            base if key == "meter" else m.value(key + "/opacity", 100 if key in PANELS else base)
        )
        if key == "hp":
            area, (x["x"], x["y"], x["width"], x["height"]) = widget.pixel_geometry()
            x["style"] = 1 if widget.boss_resources.meow_style == 1 else 0
            x["screen"] = area.name
            continue
        elif key == "meter":
            point = widget.pos() if widget.isVisible() else widget.saved_position
            x["scale"] = widget.scale_percent
            size_for(key, x)
            if widget.manual_size:
                x["width"] = widget.manual_size.width()
                x["height"] = widget.manual_size.height()
            elif widget.isVisible():
                x["width"] = widget.width()
                x["height"] = widget.height()
            else:
                x["width"] = widget._natural_width
        else:
            x["scale"] = widget.content_percent
            if widget.manual_size:
                x["width"] = widget.manual_size.width()
                x["height"] = widget.manual_size.height()
            else:
                x["width"] = widget.width()
                x["height"] = widget.height()
            point = widget.manual_position
            if point is None and widget.isVisible():
                point = widget.pos()
        assign_pos(x, point)
    lens = a["mirror"]
    lens["on"] = m.value("mirror", True)
    lens["scale"] = m.value("mirror/scale", 100)
    lens["opacity"] = m.value("mirror/opacity", 100)
    size_for("mirror", lens)
    try:
        assign_pos(lens, from_native(*map(int, MIRROR.read_text("ascii").strip().split(","))))
    except (OSError, ValueError, TypeError):
        pass
    tip = a["calls"]
    tip["on"] = m.value("calls", True)
    tip["font"] = m.value("font", 13)
    tip["opacity"] = m.value("calls/opacity", 100)
    size_for("calls", tip)
    tip["screen"] = m.value("calls/screen", w.screen().name())
    rect = area_for(tip["screen"])
    tip["x"] = round(rect.width() * m.value("calls/cx", 0.5) - tip["width"] / 2)
    tip["y"] = round(
        rect.height() * m.value("calls/cy", m.value("y", 73) / 100) - tip["height"] / 2
    )
    for key in NAMES:
        clamp(a[key])
    return a


def differences(before, after):
    return {k for k in after if before.get(k) != after[k]}


def apply_layout(w, old, draft):
    m = w.meow
    meter = w.capture_floating
    pref = m.pref
    targets = {
        "hp": w.ensure_boss_resource(),
        "meter": meter,
        **w.ensure_buff_monitors(),
    }
    for key in NAMES:
        s = draft[key]
        changed = differences(old[key], s)
        if not changed:
            continue
        screen = next(
            (v for v in QGuiApplication.screens() if v.name() == s["screen"]),
            QGuiApplication.primaryScreen(),
        )
        r = screen.availableGeometry()
        anchor = r.topLeft() + QPoint(s["x"], s["y"])
        move = bool(changed & {"x", "y", "screen"})
        resize = bool(changed & {"width", "height", "scale"})
        if key == "mirror":
            if move:
                x, y = to_native(screen, anchor.x(), anchor.y())
                m.save_lens(MIRROR, f"{x},{y}")
            for prop in ("opacity", "scale"):
                pref.setValue("mirror/" + prop, s[prop])
            m.save_lens(
                MIRROR.with_name("Meow-view.txt"),
                str(s["scale"]) + "," + str(s["opacity"]),
            )
            if "on" in changed:
                pref.setValue("mirror", s["on"])
            continue
        if key == "calls":
            pref.setValue("font", s["font"])
            pref.setValue("calls/opacity", s["opacity"])
            pref.setValue("calls/screen", screen.name())
            pref.setValue("calls/cx", (s["x"] + s["width"] / 2) / r.width())
            pref.setValue("calls/cy", (s["y"] + s["height"] / 2) / r.height())
            pref.setValue("calls", s["on"])
            m.update_feed()
            continue
        item = targets[key]
        if "opacity" in changed:
            if key != "meter":
                pref.setValue(key + "/opacity", s["opacity"])
            item.set_opacity(s["opacity"])
        if key == "hp":
            if "style" in changed:
                pref.setValue("hp/style", s["style"])
                item.boss_resources.meow_style = s["style"]
                item.boss_resources.update()
            if move or resize:
                width, height = (s["width"], s["height"]) if resize else item._base_size()
                item.set_pixel_placement(screen, s["x"], s["y"], width, height)
        elif key == "meter":
            if "scale" in changed:
                item.manual_size = None
                item._manual_content_percent = None
                item.set_scale(s["scale"], fixed=False)
                item._apply_scale_metrics()
            if move or resize:
                item.saved_position = anchor
                item._apply_geometry(anchor=anchor, screen=screen)
            if move or resize or "opacity" in changed:
                item.save_opacity()
        else:
            if resize:
                item.manual_size = QSize(s["width"], s["height"])
                item._manual_content_percent = s["scale"]
                item._refresh_scale_layout()
                item._save_manual_size()
            if move or resize:
                item._position_overlay(point=anchor, screen=screen)
                item._save_manual_position()
        if "on" in changed:
            w.save_overlay_visibility(VISIBLE[key], s["on"])
    m.during = draft["during"]
    pref.setValue("during", m.during)
    if draft["passthrough"] != old["passthrough"]:
        meter.set_click_through(draft["passthrough"])
    m.sync_windows()
    pref.sync()
    if pref.status() != QSettings.NoError:
        raise OSError("无法写入本地设置，请检查应用目录权限。")
