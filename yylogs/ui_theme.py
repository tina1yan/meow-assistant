"""Shared native theme for the analysis workbench and its floating meter."""
from PySide6.QtCore import QRect, QRectF, QEvent, Qt
from PySide6.QtGui import QColor, QPainter, QPalette
from PySide6.QtWidgets import (
    QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTableView,
    QTableWidget, QVBoxLayout, QWidget,
)


LIGHT = dict(
    bg="#f7efe4", side="#fff8f1", panel="#fffdf9", raised="#f4e8db",
    hover="#f8efe6", tint="#ffe3ee", line="#e4d0c0", grid="#efe2d4",
    divider="#ead8c8", text="#3d2432", muted="#6b4656", subtle="#7d5666",
    faint="#a48490", accent="#ff4f8b", accent_text="#c2185b", accent_label="#b01252",
    primary="#ff4f8b", primary_hover="#e63d78", primary_text="#ffffff",
    good="#2c8a70", good_bg="#e4f6ef", warn="#9a6a12", warn_bg="#fff4d8",
    danger="#c43b55", danger_bg="#fdecef", track="#eadfd3", white="#3d2432",
    hp="#e24b78", qi="#4f86d6", hps="#2c8a70", favorite="#b8860b",
    boss_meter_hp="#d03b42", boss_meter_virtual="#9a7380",
    brand="#6b2a45", jade="#2c8a70", gold="#c4922e", gold_bg="#fff6df",
)
DARK = dict(
    bg="#1a1216", side="#22181d", panel="#2a1e24", raised="#34262d",
    hover="#3c2c34", tint="#4a2a38", line="#5a404c", grid="#46343c",
    divider="#3d2c34", text="#fff6f8", muted="#f0d5de", subtle="#d7b4c0",
    faint="#b08a98", accent="#ff7eab", accent_text="#ffd0e0", accent_label="#ffd0e0",
    primary="#ff6b9d", primary_hover="#ff8fb4", primary_text="#3a1224",
    good="#7dceb0", good_bg="#1e3a32", warn="#f0c36a", warn_bg="#3d3120",
    danger="#ffb0c0", danger_bg="#432830", track="#3a2a32", white="#fff6f8",
    hp="#ff8eae", qi="#8eb6f0", hps="#7dceb0", favorite="#f0c36a",
    boss_meter_hp="#ff656c", boss_meter_virtual="#d6a0aa",
    brand="#ffd0e0", jade="#7dceb0", gold="#f0c36a", gold_bg="#3d3120",
)
OVERLAY = dict(DARK)

MIN_UI_FONT_POINT_SIZE = 11.0
CUSTOM_THEME_COLOR_PREFERENCE = 'custom_theme_color'


def base_theme_palette(palette):
    return DARK if QColor(palette['bg']).lightness() < 128 else LIGHT


def overlay_palette():
    """Combat overlays stay dark and high-contrast, with pink and gold accents."""
    palette = dict(OVERLAY)
    palette['accent'] = '#ff7eab'
    palette['gold'] = '#f0c36a'
    palette['gold_hi'] = '#ffe2a0'
    return palette


def party_meter_text(palette):
    return '#000000' if palette['bg'] == LIGHT['bg'] else palette['text']


def normalize_theme_color(value):
    color = QColor(value) if isinstance(value, str) else QColor()
    return color.name(QColor.HexRgb).upper() if color.isValid() else None


def _blend_color(background, foreground, amount):
    return QColor.fromRgbF(
        background.redF() * (1 - amount) + foreground.redF() * amount,
        background.greenF() * (1 - amount) + foreground.greenF() * amount,
        background.blueF() * (1 - amount) + foreground.blueF() * amount,
    )


def _relative_luminance(color):
    channels = [color.redF(), color.greenF(), color.blueF()]
    linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in channels]
    return .2126 * linear[0] + .7152 * linear[1] + .0722 * linear[2]


def _contrast_ratio(foreground, background_luminance):
    luminance = _relative_luminance(foreground)
    darker, lighter = sorted((luminance, background_luminance))
    return (lighter + .05) / (darker + .05)


def _contrasting_text(background):
    luminance = _relative_luminance(QColor(background))
    dark, light = QColor('#111827'), QColor('#ffffff')
    return max((dark, light), key=lambda color: _contrast_ratio(color, luminance)).name().upper()


def _readable_accent(accent, surface, dark):
    luminance = _relative_luminance(QColor(surface))
    if _contrast_ratio(accent, luminance) >= 4.5:
        return accent.name().upper()
    neutral = QColor(Qt.white if dark else Qt.black)
    low, high = 0., 1.
    for _ in range(8):
        amount = (low + high) / 2
        candidate = QColor(_blend_color(accent, neutral, amount).name())
        if _contrast_ratio(candidate, luminance) >= 4.5:
            high = amount
        else:
            low = amount
    return _blend_color(accent, neutral, high).name().upper()


def palette_with_custom_color(palette, value):
    """Apply one user-selected accent while preserving semantic status colors."""
    color_value = normalize_theme_color(value)
    if color_value is None:
        return palette
    result = dict(palette)
    accent = QColor(color_value)
    background = QColor(palette['panel'])
    dark = palette['bg'] == DARK['bg']
    lightness = accent.lightnessF()
    # Add just enough lightness difference to keep pale fills visible. Blending
    # with a neutral avoids amplifying the chroma of a nearly white or black accent.
    tint_source = accent
    if dark and lightness < .49:
        tint_source = _blend_color(accent, QColor(Qt.white), (.49 - lightness) / (1 - lightness))
    elif not dark and lightness > .74:
        tint_source = _blend_color(accent, QColor(Qt.black), 1 - .74 / lightness)
    tint = _blend_color(background, tint_source, .24 if dark else .22)
    result['accent'] = color_value
    result['tint'] = tint.name().upper()
    result['tint_source'] = tint_source.name().upper()
    result['accent_text'] = _contrasting_text(result['tint'])
    result['accent_label'] = _readable_accent(accent, palette['panel'], dark)
    result['primary'] = color_value
    result['primary_text'] = _contrasting_text(color_value)
    result['primary_hover'] = (accent.lighter(112) if dark else accent.darker(112)).name().upper()
    return result


def apply_readable_default_font(app):
    font = app.font()
    font.setFamilies(["Microsoft YaHei UI","Segoe UI"])
    app.setFont(font)
    if 0 < font.pointSizeF() < MIN_UI_FONT_POINT_SIZE:
        font.setPointSizeF(MIN_UI_FONT_POINT_SIZE)
        app.setFont(font)
    return font


def native_palette(base, p):
    result = QPalette(base)
    colors = {
        QPalette.Window: 'bg', QPalette.Base: 'panel', QPalette.AlternateBase: 'raised',
        QPalette.Text: 'text', QPalette.WindowText: 'text', QPalette.ButtonText: 'text',
        QPalette.Button: 'panel', QPalette.Highlight: 'tint', QPalette.HighlightedText: 'text',
        QPalette.Link: 'accent', QPalette.PlaceholderText: 'subtle',
        QPalette.Mid: 'line', QPalette.ToolTipBase: 'panel', QPalette.ToolTipText: 'text',
    }
    for role, token in colors.items():
        result.setColor(role, QColor(p[token]))
    for role in (QPalette.Text, QPalette.WindowText, QPalette.ButtonText):
        result.setColor(QPalette.Disabled, role, QColor(p['faint']))
    return result


def _scrollbars(p, size=9):
    return f"""
        QScrollBar {{ background:transparent; border:none; margin:0; }}
        QScrollBar:vertical {{ width:{size}px; }}
        QScrollBar:horizontal {{ height:{size}px; }}
        QScrollBar::handle {{ background:{p['line']}; border:1px solid transparent;
                             border-radius:{max(2, size // 2)}px; min-width:26px; min-height:26px; }}
        QScrollBar::handle:hover {{ background:{p['faint']}; }}
        QScrollBar::add-page, QScrollBar::sub-page {{ background:transparent; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height:0; }}
        QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width:0; }}
    """


def _status(p):
    return f"""
        QLabel[tone='neutral'] {{ color:{p['muted']}; background:{p['raised']}; }}
        QLabel[tone='info'] {{ color:{p['accent_text']}; background:{p['tint']}; }}
        QLabel[tone='success'] {{ color:{p['good']}; background:{p['good_bg']}; }}
        QLabel[tone='warn'] {{ color:{p['warn']}; background:{p['warn_bg']}; }}
        QLabel[tone='danger'] {{ color:{p['danger']}; background:{p['danger_bg']}; }}
    """


def _rgba(value, alpha):
    color = QColor(value)
    return f"rgba({color.red()}, {color.green()}, {color.blue()}, {alpha})"


def _icon_path(asset):
    from yylogs.icons import ROOT
    return (ROOT / asset).as_posix()


def _themed_svg(name, color, svg, fallback):
    """写出按当前主题着色的小图标（下拉箭头 / 勾选），按形状+颜色缓存到临时目录。

    内核自带的 chevron-dark.svg 写死了蓝灰色 #a0b2cb，跟暖金主题对不上；
    这里按调色板现写一份同形状的 SVG，主题换色时自然跟着换。
    """
    import hashlib
    import tempfile
    from pathlib import Path

    folder = Path(tempfile.gettempdir()) / "yylogs_theme_icons"
    key = hashlib.md5(f"{name}:{color}".encode()).hexdigest()[:12]
    path = folder / f"{name}-{key}.svg"
    try:
        if not path.exists():
            folder.mkdir(parents=True, exist_ok=True)
            path.write_text(svg, encoding="utf-8")
        return path.as_posix()
    except OSError:
        return _icon_path(fallback)


def _svg_markup(body, stroke, width=2):
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" '
            f'fill="none" stroke="{stroke}" stroke-width="{width}" stroke-linecap="round" '
            f'stroke-linejoin="round">{body}</svg>')


def _chevron(p, up=False):
    color = p.get('faint') or p['subtle']
    body = '<path d="m18 15-6-6-6 6"/>' if up else '<path d="m6 9 6 6 6-6"/>'
    asset = 'chevron-up-muted.svg' if up else 'chevron-dark.svg'
    name = 'chevron-up' if up else 'chevron-down'
    return _themed_svg(name, color, _svg_markup(body, color), asset)


def _checkbox_checkmark(p):
    color = p.get('primary_text') or p['text']
    body = '<path d="m5 12 4.2 4.2L19 6.8"/>'
    svg = _svg_markup(body, color, 3)
    return _themed_svg("check", color, svg, "checkbox-check-dark.svg")


def _button_fills(p):
    red, green, blue, _ = QColor(p.get('tint_source', p['accent'])).getRgb()
    alpha = 61 if p['bg'] == DARK['bg'] else 56
    return tuple(f'rgba({red}, {green}, {blue}, {alpha + offset})'
                 for offset in (0, 20, 34))


def workbench_styles(p):
    button_fill, button_hover, button_pressed = _button_fills(p)
    accent = p['accent']
    gold_line = _rgba(accent, 150)
    gold_line_soft = _rgba(accent, 110)
    gold_wash = _rgba(accent, 26)
    chevron_down, chevron_up = _chevron(p), _chevron(p, up=True)
    check_mark = _checkbox_checkmark(p)
    btn_top = p.get('btn_top') or p['primary']
    btn_bot = p.get('btn_bot') or p['primary_hover']
    btn_top_hover = QColor(btn_top).lighter(106).name()
    btn_bot_hover = QColor(btn_bot).lighter(106).name()
    btn_top_down = QColor(btn_top).darker(108).name()
    btn_bot_down = QColor(btn_bot).darker(108).name()
    return f"""
        QWidget {{ color:{p['text']}; }}
        QMainWindow, QDialog {{ background:{p['bg']}; }}
        #sidebar {{ background:{p['side']}; border:none; }}
        #workspaceToolbar {{ background:{p['side']}; border-bottom:1px solid {p['divider']}; }}
        #recordList {{
            background:{p['panel']}; border:1px solid {p['divider']}; border-radius:16px;
        }}
        #archiveWorkspace {{
            background:{p['panel']}; border:1px solid {p['divider']}; border-radius:16px;
        }}
        #metricBand {{ background:{p['raised']}; border:none; border-radius:14px; }}
        #sectionRule {{ background:{p['divider']}; }}
        #settingsWorkspace {{
            background:{p['panel']}; border:1px solid {p['divider']}; border-radius:16px;
        }}
        QLabel[kind='brand'], QLabel[kind='title'] {{ color:{p.get('brand', p['text'])}; }}
        QFrame#brandBanner {{ background:{p['panel']}; border:1px solid {p['divider']}; border-radius:16px; }}
        QFrame#mechanicAlert {{
            background:{p.get('gold_bg', p['warn_bg'])}; border:1px solid {p.get('gold', p['warn'])};
            border-radius:16px;
        }}
        QFrame#mechanicAlert[alertLive='true'] {{
            background:{p['tint']}; border:1px solid {p['accent']};
        }}
        QLabel#mechanicAlertText {{
            color:{p.get('brand', p['text'])}; font-size:28px; font-weight:700;
        }}
        QFrame#combatMetric {{
            background:{p['panel']}; border:1px solid {p['divider']}; border-radius:14px;
        }}
        QLabel#combatMetricValue {{ color:{p.get('brand', p['text'])}; font-size:22px; font-weight:700; }}
        QFrame#secondaryTools {{
            background:{p['raised']}; border:1px solid {p['divider']}; border-radius:14px;
        }}
        QLabel {{ background:transparent; }}
        QLabel[kind='brand'], QLabel[kind='title'], QLabel[kind='heading'],
        QLabel[kind='recordTitle'] {{ font-weight:700; }}
        QLabel[kind='recordTitle'] {{ font-size:10.6pt; color:{p['text']}; }}
        QLabel[kind='metric'] {{ font-weight:700; }}
        QLabel[kind='muted'] {{ color:{p['muted']}; }}
        QLabel[kind='emptyState'] {{ color:{p['accent_label']}; }}
        QLabel[kind='small'], QLabel[kind='metricLabel'] {{ color:{p['subtle']}; }}
        QLabel#sidebarCaptureStatus {{
            color:{p['muted']}; background:{p['raised']};
            border:1px solid {p['divider']}; border-radius:8px; padding:5px 8px;
        }}
        QLabel[kind='pill'], QLabel[kind='verified'] {{
            color:{p['muted']}; padding:2px 0;
        }}
        QLabel[kind='verified'] {{ color:{p['good']}; }}
        QLabel[kind='status'] {{ padding:7px 10px; border-radius:8px; }}
        QPushButton {{
            background:{p['raised']}; border:1px solid {p['line']}; border-radius:8px;
            padding:5px 11px; color:{p['text']};
        }}
        QPushButton:hover {{
            background:{p['hover']}; border-color:{gold_line}; color:{p['text']};
        }}
        QPushButton:pressed, QPushButton:checked {{
            background:{p['tint']}; border-color:{gold_line}; color:{p['accent_label']};
        }}
        QPushButton:focus, QLineEdit:focus, QComboBox:focus, QAbstractSpinBox:focus {{
            border-color:{p['accent']};
        }}
        QSlider:focus, QTableView:focus, QListWidget:focus, QListView#globalBuffChoices:focus {{
            border:1px solid {p['accent']};
        }}
        QCheckBox {{ border:none; min-width:18px; min-height:18px; }}
        QCheckBox::indicator {{
            width:14px; height:14px; border:1px solid {p['line']};
            border-radius:5px; background:{p['raised']};
        }}
        QCheckBox::indicator:hover {{ border-color:{p['accent']}; background:{p['hover']}; }}
        QCheckBox::indicator:checked {{
            background:{p['accent']}; border-color:{p['accent']};
            image:url("{check_mark}");
        }}
        QCheckBox::indicator:focus {{ border:2px solid {p['accent']}; }}
        QCheckBox::indicator:checked:focus {{ border-color:{p['text']}; }}
        QCheckBox::indicator:disabled {{
            background:{p['raised']}; border-color:{p['divider']};
        }}
        QSlider {{ border:1px solid transparent; border-radius:4px; }}
        QPushButton:disabled {{
            color:{p['faint']}; background:{p['raised']}; border-color:{p['divider']};
        }}
        QPushButton#iconButton {{ padding:4px; }}
        QPushButton[quiet='true'] {{ border-color:transparent; background:transparent; }}
        QPushButton[quiet='true']:hover:enabled {{ background:{gold_wash}; }}
        QPushButton[quiet='true']:checked {{
            background:{p['tint']}; color:{p['accent_label']}; border-color:{gold_line_soft};
        }}
        QPushButton[quiet='true']:focus:enabled {{ border-color:{p['accent']}; }}
        QPushButton[windowControl='true'] {{ padding:0; }}
        QPushButton[windowControl='true']:pressed {{ background:{p['tint']}; }}
        QPushButton#windowClose:hover, QPushButton#windowClose:pressed {{
            background:{p['danger_bg']};
        }}
        QPushButton#primary {{
            color:{p['primary_text']}; border:1px solid {btn_bot}; font-weight:700;
            background:qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {btn_top}, stop:1 {btn_bot});
        }}
        QPushButton#primary:hover {{
            background:qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {btn_top_hover}, stop:1 {btn_bot_hover});
        }}
        QPushButton#primary:pressed {{
            background:qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {btn_top_down}, stop:1 {btn_bot_down});
        }}
        QPushButton#primary:focus {{ border-color:{p['text']}; }}
        QPushButton#primary:disabled {{
            color:{p['faint']}; background:{p['raised']}; border:1px solid {p['divider']};
        }}
        QPushButton#softPrimary:enabled, QPushButton[overlayToggle='true']:checked:enabled {{
            background:{button_fill}; border-color:{gold_line_soft}; color:{p['accent_label']};
        }}
        QPushButton#softPrimary:hover:enabled, QPushButton[overlayToggle='true']:checked:hover:enabled {{
            background:{button_hover};
        }}
        QPushButton#softPrimary:pressed:enabled, QPushButton[overlayToggle='true']:pressed:enabled {{
            background:{button_pressed};
        }}
        QPushButton#softPrimary:focus:enabled, QPushButton[overlayToggle='true']:checked:focus:enabled {{
            border-color:{p['accent']};
        }}
        QPushButton#softPrimary:disabled {{ background:{p['raised']}; color:{p['faint']}; }}
        QPushButton[variant='danger']:enabled {{ color:{p['danger']}; }}
        QPushButton[variant='danger']:enabled:hover {{
            background:{p['danger_bg']}; border-color:{_rgba(p['danger'], 150)};
        }}
        QPushButton[sectionNav='true'] {{
            text-align:left; border:1px solid transparent; padding:8px 11px;
            color:{p['muted']}; background:transparent; border-radius:8px;
        }}
        QPushButton[sectionNav='true']:hover {{ background:{p['hover']}; }}
        QPushButton[sectionNav='true']:checked {{
            background:{p['tint']}; color:{p['accent_label']};
        }}
        QPushButton[sectionNav='true']:focus {{ border-color:{p['accent']}; }}
        QPushButton[history='true'] {{
            background:{p['raised']}; border:1px solid {p['divider']};
            border-radius:9px; padding:0;
        }}
        QPushButton[history='true']:hover:!checked {{ background:{p['hover']}; border-color:{p['line']}; }}
        QPushButton[history='true']:checked {{
            background:{p['tint']}; border-color:{gold_line}; color:{p['accent_label']};
        }}
        QPushButton[history='true']:focus {{ border-color:{p['accent']}; }}
        QLineEdit, QComboBox, QAbstractSpinBox {{
            background:{p['raised']}; border:1px solid {p['line']};
            border-radius:8px; padding:6px 10px; color:{p['text']};
            selection-background-color:{p['accent']}; selection-color:{p['primary_text']};
        }}
        QLineEdit:hover, QComboBox:hover, QAbstractSpinBox:hover {{ border-color:{gold_line_soft}; }}
        QLineEdit[searchBox="true"] {{ padding-left:30px; }}
        QAbstractSpinBox {{ padding-right:24px; }}
        QAbstractSpinBox QLineEdit {{ padding:0; border:none; background:transparent; }}
        QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{
            subcontrol-origin:border; width:18px; border:none; background:{p['raised']};
        }}
        QAbstractSpinBox::up-button {{ subcontrol-position:top right; margin:2px 2px 0 0; border-top-right-radius:6px; }}
        QAbstractSpinBox::down-button {{ subcontrol-position:bottom right; margin:0 2px 2px 0; border-bottom-right-radius:6px; }}
        QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{ background:{p['tint']}; }}
        QAbstractSpinBox::up-arrow {{ image:url("{chevron_up}"); width:12px; height:12px; }}
        QAbstractSpinBox::down-arrow {{ image:url("{chevron_down}"); width:12px; height:12px; }}
        QComboBox {{ combobox-popup:0; padding-right:26px; }}
        QComboBox::drop-down {{ subcontrol-origin:padding; width:24px; border:none; }}
        QComboBox::down-arrow {{ image:url("{chevron_down}"); width:12px; height:12px; }}
        QComboBox QAbstractItemView, QListWidget, QListView#globalBuffChoices {{
            background:{p['raised']}; selection-background-color:{p['tint']};
            selection-color:{p['accent_label']}; border:1px solid {p['line']};
            border-radius:8px; outline:0; padding:4px;
        }}
        QComboBox QAbstractItemView::item {{ padding:6px 8px; border-radius:6px; }}
        QListWidget::item, QListView#globalBuffChoices::item {{ padding:6px 8px; border-radius:6px; }}
        QListWidget::item:hover:!selected, QListView#globalBuffChoices::item:hover:!selected {{ background:{p['hover']}; }}
        QComboBox QAbstractItemView::item:hover:!selected {{ background:{p['hover']}; }}
        QSlider::groove:horizontal {{ height:4px; background:{p['track']}; border-radius:2px; }}
        QSlider::handle:horizontal {{ width:14px; margin:-5px 0; background:{p['accent']}; border-radius:7px; }}
        QToolTip {{ background:{p['raised']}; color:{p['text']}; border:1px solid {p['line']};
                   border-radius:8px; padding:6px 10px; }}
        QFrame[card='true'] {{ background:{p['panel']}; border:1px solid {p['divider']}; border-radius:10px; }}
        QTabWidget::pane {{ border:none; }}
        QTabBar {{ background:transparent; border:none; }}
        QTabBar::tab {{
            color:{p['muted']}; background:transparent; border:1px solid transparent;
            border-radius:8px; margin:2px 4px 2px 0; padding:6px 12px;
        }}
        QTabBar::tab:selected {{
            background:{p['tint']}; color:{p['accent_label']};
            border-color:{_rgba(accent, 130)}; font-weight:700;
        }}
        QTabBar::tab:hover:!selected {{ color:{p['text']}; background:{p['hover']}; }}
        QTabBar#recordViewTabs {{
            background:{p['raised']}; border:1px solid {p['divider']}; border-radius:9px;
        }}
        QTabBar#recordViewTabs::tab {{
            color:{p['muted']}; background:transparent; border:1px solid transparent;
            border-radius:7px; margin:3px; padding:5px 10px;
        }}
        QTabBar#recordViewTabs::tab:selected {{
            background:{p['tint']}; color:{p['accent_label']};
            border-color:{gold_line_soft}; font-weight:700;
        }}
        QTabBar#recordViewTabs::tab:hover:!selected {{ color:{p['text']}; background:{p['hover']}; }}
        QScrollArea, QScrollArea > QWidget > QWidget {{ background:transparent; border:none; }}
        QTableView {{
            background:{p['panel']}; alternate-background-color:{p['raised']};
            border:1px solid transparent; border-radius:8px; gridline-color:{p['divider']};
            selection-background-color:{p['tint']}; selection-color:{p['accent_label']}; outline:0;
        }}
        QTableView#membersTable {{ border-radius:0; }}
        QTableView::item {{ padding:4px 8px; border-bottom:1px solid {p['divider']}; }}
        QTableView::item:hover:!selected {{ background:{p['hover']}; }}
        QHeaderView {{ background:{p['raised']}; font-weight:700; }}
        QHeaderView::section, QTableCornerButton::section {{
            background:{p['raised']}; color:{p['muted']};
            border:none; border-bottom:1px solid {p['divider']}; padding:7px 8px;
        }}
        QTableView#membersTable::item {{ padding:4px 4px; }}
        #membersTable QHeaderView::section {{ padding:6px 4px; }}
        QMenu {{ background:{p['raised']}; border:1px solid {p['line']}; border-radius:8px; padding:4px; }}
        QMenu::item {{ padding:7px 18px; border-radius:6px; }}
        QMenu::item:selected {{ background:{p['tint']}; color:{p['accent_label']}; }}
        QMenu::item:disabled {{ color:{p['faint']}; }}
        {_scrollbars(p)}
        {_status(p)}
    """


def floating_styles(p, px, font_size=''):
    button_fill, button_hover, button_pressed = _button_fills(p)
    return f"""
        QWidget {{ color:{p['text']}; {font_size} }}
        QLabel {{ background:transparent; }}
        QLabel#meterTitle, QLabel#meterValue {{ font-weight:600; }}
        QLabel#captureHint, QLabel#meterLabel {{ color:{p['subtle']}; }}
        QLabel#meterResourceText {{ color:{party_meter_text(p)}; }}
        QLabel#captureStatus {{ border-radius:{px(4)}px; padding:{px(4)}px {px(6)}px; }}
        QFrame#meterStats {{ background:{p['raised']}; border-radius:{px(5)}px; }}
        #meterRule {{ background:{p['divider']}; }}
        QTableView {{ background:{p['panel']}; border:none; }}
        QHeaderView::section {{
            background:{p['panel']}; color:{p['subtle']};
            border:none; border-bottom:1px solid {p['divider']}; padding:{px(3)}px {px(6)}px;
        }}
        QComboBox, QPushButton {{
            background:{p['panel']}; border:1px solid {p['line']}; border-radius:{px(6)}px;
            padding:{px(4)}px {px(8)}px;
        }}
        QComboBox {{ padding-right:{px(22)}px; }}
        QComboBox::drop-down {{ subcontrol-origin:padding; width:{px(20)}px; border:none; }}
        QComboBox::down-arrow {{ image:url("{_chevron(p)}"); width:{px(13)}px; height:{px(13)}px; }}
        QComboBox QAbstractItemView {{ background:{p['panel']}; selection-background-color:{p['tint']}; }}
        QPushButton#iconButton {{ padding:0; border-color:transparent; }}
        QPushButton:hover {{ background:{p['hover']}; }}
        QPushButton:pressed, QPushButton:checked {{ background:{p['tint']}; color:{p['accent_text']}; }}
        QPushButton:focus, QComboBox:focus, QSlider:focus {{ border:1px solid {p['accent']}; }}
        QPushButton:disabled {{ color:{p['faint']}; }}
        QPushButton[variant='danger']:enabled {{ color:{p['danger']}; }}
        QPushButton[variant='danger']:enabled:hover {{ background:{p['danger_bg']}; }}
        QPushButton#captureToggle {{
            color:{p['text']}; background:{button_fill}; border-color:{p['line']};
        }}
        QPushButton#captureToggle:focus {{ border-color:{p['accent']}; }}
        QPushButton#captureToggle:hover {{ background:{button_hover}; }}
        QPushButton#captureToggle:pressed {{ background:{button_pressed}; }}
        QPushButton#captureToggle:disabled {{
            color:{p['faint']}; background:{p['raised']}; border-color:{p['divider']};
        }}
        QSlider {{ border:1px solid transparent; border-radius:{px(4)}px; }}
        QSlider::groove:horizontal {{ height:{px(4)}px; background:{p['track']}; border-radius:{px(2)}px; }}
        QSlider::handle:horizontal {{
            width:{px(12)}px; margin:-{px(4)}px 0; background:{p['accent']}; border-radius:{px(6)}px;
        }}
        QToolTip {{ background:{p['panel']}; color:{p['text']}; border:1px solid {p['line']}; padding:5px; }}
        {_scrollbars(p, px(8))}
        {_status(p)}
    """


def set_visual_property(widget, key, value):
    if widget.property(key) != value:
        widget.setProperty(key, value)
        style = widget.style()
        style.unpolish(widget)
        style.polish(widget)
        widget.update()


def capture_tone(state):
    kind = state.get("state")
    if kind in ("cleanup_unverified", "worker_lost", "failed") or state.get("round_save_error"):
        return "danger"
    if kind == "saved":
        return "success"
    if kind in ("preparing", "recording", "stopping"):
        return "info"
    return "neutral"


def widget_theme(widget):
    # QScrollArea and item views can reset inherited native palette roles.
    # Custom painting follows the same explicit theme as the stylesheet.
    while widget is not None:
        p = getattr(widget, 'p', None)
        if isinstance(p, dict) and 'accent_text' in p:
            return p
        widget = widget.parentWidget()
    return LIGHT


def section_rule():
    rule = QWidget()
    rule.setObjectName("sectionRule")
    rule.setAttribute(Qt.WA_StyledBackground)
    rule.setFixedHeight(1)
    return rule


class Surface(QWidget):
    """Paint the shadow behind the widget, not over an offscreen copy of its children."""
    def __init__(self, parent=None, *, padding=20, spacing=12):
        super().__init__(parent)
        self.radius = 10
        self.insets = (3, 2, 3, 6)
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(*(edge + padding for edge in self.insets))
        self.box.setSpacing(spacing)

    def paintEvent(self, event):
        q = QPainter(self)
        q.setRenderHint(QPainter.Antialiasing)
        q.setPen(Qt.NoPen)
        left, top, right, bottom = self.insets
        bounds = QRectF(self.rect()).adjusted(left, top, -right, -bottom)
        for spread, offset, alpha in ((3, 2, 3), (2, 2, 4), (1, 1.5, 6)):
            q.setBrush(QColor(0, 0, 0, alpha))
            q.drawRoundedRect(bounds.translated(0, offset).adjusted(-spread, -spread, spread, spread),
                              self.radius + spread, self.radius + spread)
        q.setBrush(QColor(widget_theme(self)['panel']))
        q.drawRoundedRect(bounds, self.radius, self.radius)


class RowDelegate(QStyledItemDelegate):
    def __init__(self, view, *, share=False, share_max=100):
        super().__init__(view)
        self.view, self.share, self.share_max = view, share, share_max

    def paint(self, painter, option, index):
        item = QStyleOptionViewItem(option)
        self.initStyleOption(item, index)
        if index.row() == self.view.hover_row:
            item.state |= QStyle.State_MouseOver
        else:
            item.state &= ~QStyle.State_MouseOver
        style = self.view.style()
        if not self.share or index.data(Qt.UserRole) is None:
            style.drawControl(QStyle.CE_ItemViewItem, item, painter, self.view)
            return
        text, item.text = item.text, ""
        style.drawControl(QStyle.CE_ItemViewItem, item, painter, self.view)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        bar = QRectF(item.rect).adjusted(6, 5, -6, -5)
        ratio = min(1, max(0, index.data(Qt.UserRole)) / self.share_max)
        bar.setWidth(bar.width() * ratio)
        theme = widget_theme(self.view)
        # Make the fill readable on the table surface and on an already tinted selection.
        strength = .16 if item.state & QStyle.State_Selected else .09
        color = _blend_color(QColor(theme['tint']), QColor(theme['text']), strength)
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(bar, 4, 4)
        painter.setPen(item.palette.color(QPalette.Text))
        painter.setFont(item.font)
        painter.drawText(item.rect.adjusted(7, 0, -7, 0), int(item.displayAlignment), text)
        painter.restore()


class _TableAppearance:
    def _init_appearance(self):
        self.hover_row = -1
        self.viewport().setMouseTracking(True)
        self.setShowGrid(False)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(max(28, self.fontMetrics().height() + 10))
        self.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.setItemDelegate(RowDelegate(self))
        self.verticalScrollBar().valueChanged.connect(lambda _: self._set_hover_row(-1))

    def _set_hover_row(self, row):
        if row == self.hover_row:
            return
        for changed in (self.hover_row, row):
            if 0 <= changed < self.verticalHeader().count():
                self.viewport().update(QRect(0, self.rowViewportPosition(changed), self.viewport().width(),
                                             self.rowHeight(changed)))
        self.hover_row = row

    def viewportEvent(self, event):
        if hasattr(self, 'hover_row'):
            if event.type() == QEvent.MouseMove:
                self._set_hover_row(self.rowAt(int(event.position().y())))
            elif event.type() == QEvent.Leave:
                self._set_hover_row(-1)
        return super().viewportEvent(event)


class DataTable(_TableAppearance, QTableWidget):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._init_appearance()

    def align_columns(self, *, numbers=(), centered=()):
        for columns, alignment in ((numbers, Qt.AlignRight), (centered, Qt.AlignHCenter)):
            for column in columns:
                self.horizontalHeaderItem(column).setTextAlignment(alignment | Qt.AlignVCenter)


class DataView(_TableAppearance, QTableView):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._init_appearance()
