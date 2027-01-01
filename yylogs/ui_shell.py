"""Task-based desktop shell. Presentation only; never starts game collection."""
from pathlib import Path
from datetime import datetime
import json
from PySide6.QtCore import Qt,QUrl,QSize,QSignalBlocker
from PySide6.QtGui import QDesktopServices,QPixmap
from PySide6.QtWidgets import (QWidget,QFrame,QLabel,QPushButton,QVBoxLayout,QHBoxLayout,QGridLayout,QScrollArea,QTableWidgetItem,QHeaderView,QAbstractItemView,QTabBar,QTabWidget,QLineEdit,QMenu,QButtonGroup,QStackedWidget,QSizePolicy,QFileDialog,QComboBox)
from yylogs import APP_DISPLAY_NAME, BRAND_TAG
from yylogs.recording_controls import RecordingControls
from yylogs.icons import AppMark, decorate
from yylogs.ui_theme import DataTable, Surface, section_rule
from yylogs.ui_safe import defer_ui_call, open_url_later
from yylogs.window_chrome import WindowToolbar, toggle_maximized

SECTIONS={'observation':'战斗分析','records':'战斗记录','capture':'战斗助手','archive':'数据来源','ranking':'竞速榜单',
          'layout':'浮窗布局','tracking':'Buff 与冷却','alerts':'机制提醒','skills':'流派图鉴','settings':'通用设置'}


class FeedbackLabel(QLabel):
    def __init__(self,parent=None):
        super().__init__(parent)
        self.setTextFormat(Qt.PlainText)

    def setText(self,value):
        super().setText(value)
        self.setVisible(bool(value.strip()))


class RecordActionButton(QPushButton):
    """Record commands keep Tab focus without leaving a ring after mouse use."""
    def __init__(self, value):
        super().__init__(value)
        self.setFocusPolicy(Qt.TabFocus)

    def mousePressEvent(self, event):
        focused = self.window().focusWidget()
        if event.button() == Qt.LeftButton and isinstance(focused, RecordActionButton):
            focused.clearFocus()
        super().mousePressEvent(event)


def text(value,kind=None):
    widget=QLabel(value);widget.setTextFormat(Qt.PlainText);widget.setWordWrap(True)
    if kind:widget.setProperty('kind',kind)
    return widget


def button(value,slot,*,button_type=QPushButton):
    item=button_type(value);item.setMinimumHeight(30);item.setCursor(Qt.PointingHandCursor);item.clicked.connect(slot);return item


def scroll_page():
    scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setFrameShape(QFrame.NoFrame)
    content=QWidget();box=QVBoxLayout(content);box.setContentsMargins(0,0,0,4);box.setSpacing(10);scroll.setWidget(content)
    return scroll,box


def panel(title,description):
    widget=QFrame();box=QVBoxLayout(widget);box.setContentsMargins(22,20,22,20);box.setSpacing(14)
    if title:box.addWidget(text(title,'heading'))
    if description:box.addWidget(text(description,'muted'))
    return widget,box


def open_with_feedback(w, url, error):
    def run():
        try:
            w.footer.setText('' if QDesktopServices.openUrl(url) else error)
        except RuntimeError:
            pass
    defer_ui_call(w, run)


def brand_banner(height=108):
    frame=QFrame();frame.setObjectName('brandBanner')
    box=QHBoxLayout(frame);box.setContentsMargins(10,8,14,8);box.setSpacing(12)
    art=QLabel();art.setFixedSize(max(280, height*3), height)
    pix=QPixmap(str(Path(__file__).resolve().parent/'resources'/'brand-banner.jpg'))
    if not pix.isNull():
        scaled=pix.scaled(art.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        x=max(0, (scaled.width()-art.width())//2)
        y=max(0, (scaled.height()-art.height())//2)
        art.setPixmap(scaled.copy(x, y, art.width(), art.height()))
    art.setAlignment(Qt.AlignCenter)
    copy=QVBoxLayout();copy.setSpacing(2)
    copy.addStretch()
    copy.addWidget(text(APP_DISPLAY_NAME,'brand'))
    copy.addWidget(text('双猫转镜 · 实时浮窗 · 战斗复盘','caption'))
    copy.addStretch()
    box.addWidget(art,1);box.addLayout(copy)
    return frame


def capture_guide():
    page,box=panel('数据怎么进来',None)
    for value in ('在右上角「检查更新」查看 YYLOGS 的本机版本、官方正式版和实时状态。版本号相同也可能暂时不支持刚更新的游戏。','「开始采集」控制本机采集。暂停连接只暂停喵喵读取。已在外部采集时，请勿同时启动第二份采集。','兼容数据到达后，统计、Buff 和转镜将分别显示。没有实时数据时可先导入战报复盘。'):
        line=text(value,'small');line.setWordWrap(True);box.addWidget(line)
    return page


def build_shell(w,account):
    central=QWidget();w.setCentralWidget(central);root=QHBoxLayout(central);root.setContentsMargins(0,0,0,0);root.setSpacing(0)
    w.sidebar=QFrame();w.sidebar.setObjectName('sidebar');root.addWidget(w.sidebar)
    w.sidebar.setFixedWidth(208)
    side=QVBoxLayout(w.sidebar);side.setContentsMargins(14,18,14,16);side.setSpacing(6)
    brand=QHBoxLayout();brand.setContentsMargins(4,0,0,10);brand.setSpacing(10)
    brand.addWidget(AppMark(36));brand.addWidget(text(APP_DISPLAY_NAME,'brand'),1);side.addLayout(brand)
    w.section_group=QButtonGroup(w);w.section_group.setExclusive(True);w.section_buttons={}
    def add_item(key,icon_name):
        title=SECTIONS[key]
        item=button(title,lambda checked=False,k=key:w.navigate(k));item.setProperty('sectionNav',True)
        item.setCheckable(True);item.setMinimumHeight(37);item.setAccessibleName(title)
        w.section_group.addButton(item);w.section_buttons[key]=item;side.addWidget(item);decorate(item,icon_name,label=title)
        item.setIconSize(QSize(19,19));item.setToolTip('')
    for group,links in [
      ('实战',[('capture','circle-dot'),('layout','panels'),('tracking','spark'),('alerts','bell')]),
      ('复盘',[('observation','chart-no-axes-combined'),('records','archive'),('ranking','star')]),
      ('备战',[('skills','book')])]:
        side.addSpacing(8 if group == '实战' else 22)
        label=text(group,'navGroup');side.addWidget(label)
        side.addSpacing(2)
        for key,glyph in links:add_item(key,glyph)
    side.addStretch()
    w.side_status=text('','small');w.side_status.setObjectName('sidebarCaptureStatus')
    side.addWidget(w.side_status);w.side_status.hide()
    side.addSpacing(10)
    side.addWidget(section_rule());side.addSpacing(10)
    add_item('archive','folder-open');add_item('settings','settings-2')
    w.meow_button=w.section_buttons['layout']
    w.nav=w.section_buttons['observation'];w.self_buff_nav=w.section_buttons['archive']
    body=QWidget();root.addWidget(body,1);layout=QVBoxLayout(body);layout.setContentsMargins(0,0,0,0);layout.setSpacing(0)
    toolbar=WindowToolbar(body);toolbar.setObjectName('workspaceToolbar');layout.addWidget(toolbar)
    top=QHBoxLayout(toolbar);top.setContentsMargins(24,11,14,11);top.setSpacing(8)
    w.section_title=text(SECTIONS['observation'],'title');w.section_title.setAttribute(Qt.WA_TransparentForMouseEvents);top.addWidget(w.section_title,1)
    w.announcements_button=QPushButton(w);w.announcements_button.hide()
    w.mode_badge=QLabel('');w.mode_badge.setProperty('kind','draft');top.addWidget(w.mode_badge)
    w.cancel_edit=button('撤销更改',lambda:w.editor_pages[w.active_section].revert())
    w.apply_edit=button('应用布局',lambda:w.editor_pages[w.active_section].commit())
    w.apply_edit.setObjectName('studioPrimary')
    top.addWidget(w.cancel_edit);top.addWidget(w.apply_edit)
    for item in (w.cancel_edit,w.apply_edit,w.mode_badge):item.hide()
    from yylogs.release_ui import ReleaseCheck
    w.yylogs_updates=ReleaseCheck(w)
    top.addWidget(w.yylogs_updates.toolbar)
    w.help_toggle=decorate(button('使用帮助',lambda:w.capture_guide.setVisible(w.help_toggle.isChecked())),'info')
    w.help_toggle.setCheckable(True);w.help_toggle.hide();top.addWidget(w.help_toggle)
    w.refresh_button=button('刷新战报',w.refresh_active);w.refresh_button.setToolTip('重新读取本机战报列表（Ctrl+R），YYLOGS 连接保持不变');decorate(w.refresh_button,'refresh-cw',label='刷新战报');w.refresh_button.setProperty('quiet',True);w.refresh_button.setFixedHeight(32);top.addWidget(w.refresh_button)
    w.export_button=button('导出报告',lambda:None);menu=QMenu(w.export_button);menu.addAction('战斗记录包 · ZIP',lambda:w.export('battle'));menu.addAction('当前报告 · JSON',lambda:w.export('json'));menu.addAction('队伍统计 · CSV',lambda:w.export('csv'));menu.addAction('逐条伤害事件 · CSV',lambda:w.export('events'));w.export_button.setMenu(menu);decorate(w.export_button,'file-output');top.addWidget(w.export_button)
    w.import_button=button('导入战报',w.import_damage);w.import_button.setObjectName('softPrimary');w.import_button.setToolTip('选择战报包或兼容的 JSON');decorate(w.import_button,'file-input');top.addWidget(w.import_button)
    controls=QHBoxLayout();controls.setSpacing(2)
    for name,title,glyph,action in (
        ('minimize','最小化','minus',w.showMinimized),
        ('maximize','最大化','square',lambda:toggle_maximized(w)),
        ('close','关闭','x',w.close),
    ):
        control=decorate(button(title,action),glyph,icon_only=True)
        control.setObjectName('window'+name.capitalize())
        control.setProperty('windowControl',True)
        control.setProperty('quiet',True)
        control.setFocusPolicy(Qt.TabFocus)
        control.setFixedSize(36,36)
        control.setIconSize(QSize(16,16))
        setattr(w,name+'_button',control)
        controls.addWidget(control)
    top.addSpacing(4)
    top.addLayout(controls)
    workspace=QWidget();layout.addWidget(workspace,1)
    workspace_box=QVBoxLayout(workspace);workspace_box.setContentsMargins(22,16,22,18);workspace_box.setSpacing(10)
    w.sections=QStackedWidget();workspace_box.addWidget(w.sections,1);w.section_indices={}
    # History gets its own page so the observation workspace can use the full width.
    records=QWidget();record_layout=QHBoxLayout(records);record_layout.setContentsMargins(0,0,0,0);record_layout.setSpacing(8)
    w.record_list_panel=QFrame();w.record_list_panel.setObjectName('recordList');left=QVBoxLayout(w.record_list_panel);left.setContentsMargins(12,12,12,12);left.setSpacing(8)
    w.record_view_tabs=QTabBar();w.record_view_tabs.setObjectName('recordViewTabs');w.record_view_tabs.setAccessibleName('战斗记录分类')
    w.record_view_tabs.setExpanding(True);w.record_view_tabs.setDrawBase(False);w.record_view_tabs.setUsesScrollButtons(False)
    w.record_view_tabs.addTab('全部战斗');w.record_view_tabs.addTab('收藏夹');left.addWidget(w.record_view_tabs)
    w.search=QLineEdit();w.search.setProperty('searchBox',True);w.search.setPlaceholderText('搜索副本、成员或记录（支持模糊搜索）');w.search.setClearButtonEnabled(True);w.search.setAccessibleName('搜索本地战斗记录');w.search.setFixedHeight(34);w.search.textChanged.connect(w.filter_reports);left.addWidget(w.search)
    w.record_filter=QComboBox();w.record_filter.setAccessibleName('筛选战斗记录');w.record_filter.setFixedHeight(34)
    for label, outcome in (('全部记录','all'), ('只看击败 Boss','boss_kill'),
                           ('只看副本重开','instance_reset'), ('只看中途离场','scene_exit')):
        w.record_filter.addItem(label, outcome)
    w.record_filter.currentIndexChanged.connect(lambda *_:w.filter_reports(w.search.text()));left.addWidget(w.record_filter)
    record_actions=QHBoxLayout();record_actions.setContentsMargins(4,0,0,0);record_actions.setSpacing(2)
    w.record_count=text('','small');record_actions.addWidget(w.record_count,1)
    w.record_manage_button=button('多选',lambda:w.set_record_manage_mode(not w.record_manage_mode),button_type=RecordActionButton)
    decorate(w.record_manage_button,'list-checks',icon_only=True,label='多选战斗记录')
    w.record_manage_button.setCheckable(True)
    record_actions.addWidget(w.record_manage_button)
    w.record_favorite_button=button('收藏',w.toggle_record_favorite,button_type=RecordActionButton)
    decorate(w.record_favorite_button,'star',icon_only=True,label='收藏当前记录')
    record_actions.addWidget(w.record_favorite_button)
    w.record_rename_button=button('重命名',w.rename_selected_record,button_type=RecordActionButton)
    decorate(w.record_rename_button,'settings-2',icon_only=True,label='重命名当前记录')
    record_actions.addWidget(w.record_rename_button)
    w.record_delete_button=button('删除',w.delete_selected_records,button_type=RecordActionButton)
    decorate(w.record_delete_button,'trash-2',icon_only=True,label='删除当前记录')
    w.record_delete_button.setProperty('variant','danger')
    record_actions.addWidget(w.record_delete_button)
    for tool in (w.record_manage_button,w.record_favorite_button,w.record_rename_button,w.record_delete_button):
        tool.setFixedSize(30,30);tool.setProperty('quiet',True)
    left.addLayout(record_actions)
    w.record_sort_button=button('按时长排序',w.cycle_record_sort,button_type=RecordActionButton)
    w.record_sort_button.setFixedHeight(32)
    w.record_sort_button.setCheckable(True)
    w.sync_record_sort_button()
    left.addWidget(w.record_sort_button)
    w.record_bulk_host=QWidget();w.record_bulk_actions=QVBoxLayout(w.record_bulk_host);w.record_bulk_actions.setContentsMargins(0,0,0,0);w.record_bulk_actions.setSpacing(6)
    bulk_row=QHBoxLayout()
    w.record_select_all_button=button('全选',w.select_all_records,button_type=RecordActionButton);bulk_row.addWidget(w.record_select_all_button)
    w.record_clear_button=button('清除',lambda:w.select_all_records(True),button_type=RecordActionButton);bulk_row.addWidget(w.record_clear_button)
    w.record_bulk_actions.addLayout(bulk_row)
    bulk_row=QHBoxLayout()
    w.record_selection_count=text('','small');bulk_row.addWidget(w.record_selection_count,1)
    w.record_bulk_delete_button=button('删除选中',w.delete_selected_records,button_type=RecordActionButton);bulk_row.addWidget(w.record_bulk_delete_button)
    w.record_bulk_delete_button.setProperty('variant','danger')
    w.record_bulk_actions.addLayout(bulk_row)
    left.addWidget(w.record_bulk_host)
    history_content=QWidget();w.history=QVBoxLayout(history_content);w.history.setContentsMargins(0,0,0,0);w.history.setSpacing(5);w.history.setAlignment(Qt.AlignTop)
    w.history_scroll=QScrollArea();w.history_scroll.setWidgetResizable(True);w.history_scroll.setFrameShape(QFrame.NoFrame);w.history_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff);w.history_scroll.setWidget(history_content);left.addWidget(w.history_scroll,1);record_layout.addWidget(w.record_list_panel,1)
    w.record_view_tabs.currentChanged.connect(w.switch_record_view)
    w.main=Surface(spacing=10);w.main.setObjectName('recordWorkspace')
    analysis=w.main.box;analysis.setContentsMargins(12,12,12,6)
    record_header=QVBoxLayout();record_header.setSpacing(3)
    w.record_title=text('战斗概览','recordTitle');w.record_title.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred);record_header.addWidget(w.record_title)
    w.caption=FeedbackLabel();w.caption.setProperty('kind','small');w.caption.setWordWrap(True);record_header.addWidget(w.caption)
    analysis.addLayout(record_header)
    w.metric_container=QFrame(w.main);w.metric_container.setObjectName('metricBand');w.metric_container.hide()
    w.metrics=QGridLayout(w.metric_container);w.metrics.setContentsMargins(16,14,16,14);w.metrics.setHorizontalSpacing(12);w.metrics.setVerticalSpacing(12);w.metric_cards=[]
    w.tabs=QTabWidget();w.tabs.setDocumentMode(True);w.tabs.setIconSize(QSize(18,18));w.tabs.tabBar().setDrawBase(False)
    w.tabs.tabBar().setExpanding(False);w.tabs.tabBar().setUsesScrollButtons(True);w.tabs.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Expanding)
    from yylogs.observation_views import TAB_NAMES
    for name in TAB_NAMES:w.tabs.addTab(QWidget(),name)
    analysis.addWidget(w.tabs,1)
    w.section_indices['records']=w.sections.addWidget(records)
    observation=QWidget();observation_layout=QVBoxLayout(observation);observation_layout.setContentsMargins(0,0,0,0);observation_layout.addWidget(w.main,1)
    w.section_indices['observation']=w.sections.addWidget(observation)
    # Capture: one persistent controller, independent from report render/theme/reload.
    capture,capture_box=scroll_page()
    w.game_folder_button=None
    capture_box.addWidget(brand_banner())
    w.recording_controls=RecordingControls(w.repo.workspace,w,backend=w.capture_backend,game_folder_button=w.game_folder_button)
    w.recording_controls.state_changed.connect(w.update_recording_status);capture_box.addWidget(w.recording_controls)
    if w.capture_backend=='packet':
        from yylogs.studio_shell import capture_home
        capture_home(w,capture_box)
        w.capture_guide=capture_guide();w.capture_guide.setObjectName('helpSheet');capture_box.insertWidget(1,w.capture_guide);w.capture_guide.hide()
    capture_box.addStretch();w.section_indices['capture']=w.sections.addWidget(capture)
    settings,settings_box=scroll_page()
    settings_sheet=QFrame();settings_sheet.setObjectName('settingsWorkspace');settings_box.addWidget(settings_sheet)
    settings_inner=QVBoxLayout(settings_sheet);settings_inner.setContentsMargins(0,0,0,0);settings_inner.setSpacing(0)
    appearance,appearance_box=panel('外观',None)
    row=QHBoxLayout();row.addWidget(text('界面主题','muted'),1);w.theme=decorate(button('切换深色',w.toggle_theme),'moon');row.addWidget(w.theme);appearance_box.addLayout(row)
    color_row=QHBoxLayout();color_row.addWidget(text('自定义主题颜色','muted'),1)
    w.theme_color_button=button('',w.choose_theme_color);w.theme_color_button.setObjectName('themeColorButton');w.theme_color_button.setAccessibleName('选择自定义主题颜色');color_row.addWidget(w.theme_color_button)
    w.theme_color_reset_button=button('恢复默认',w.reset_theme_color);color_row.addWidget(w.theme_color_reset_button)
    appearance_box.addLayout(color_row)
    storage,storage_box=panel('战斗记录保存位置',None);path=str(w.repo.workspace) if w.repo.workspace else '当前使用内置离线样本';path_label=text(path,'small');path_label.setTextInteractionFlags(Qt.TextSelectableByMouse);storage_box.addWidget(path_label)
    path_label.setWordWrap(True)
    if w.repo.workspace:storage_box.addWidget(button('打开数据目录',lambda:open_url_later(w,QUrl.fromLocalFile(str(Path(w.repo.workspace)/'logs_research')))),0,Qt.AlignLeft)
    storage_actions=QHBoxLayout()
    w.storage_choose_button=button('选择保存文件夹',w.choose_storage_folder);decorate(w.storage_choose_button,'folder-open');storage_actions.addWidget(w.storage_choose_button)
    w.storage_reset_button=button('恢复默认目录',w.reset_storage_folder);storage_actions.addWidget(w.storage_reset_button);storage_actions.addStretch();storage_box.addLayout(storage_actions)
    from yylogs import __version__
    storage_box.addWidget(text(f'喵喵小助手  {__version__}    ·    本机版    /    本地保存    /    不上传战报','small'))
    exit_row=QHBoxLayout()
    exit_row.addWidget(text('关闭主窗口后留在托盘。按 Ctrl+Q 可完全退出。','small'),1)
    exit_row.addWidget(button('退出喵喵小助手',w.request_quit))
    storage_box.addLayout(exit_row)
    w.storage_pending_label=text('','small');w.storage_pending_label.setWordWrap(True);w.storage_pending_label.setTextInteractionFlags(Qt.TextSelectableByMouse);w.storage_pending_label.hide();storage_box.addWidget(w.storage_pending_label)
    from yylogs.runtime_paths import configured_workspace
    pending=configured_workspace(w.capture_backend)
    if pending is not None and (not w.repo.workspace or pending!=Path(w.repo.workspace).resolve()):
        w.storage_pending_label.setText('重启后保存到：'+str(pending));w.storage_pending_label.show()
    settings_inner.addWidget(brand_banner(88))
    settings_inner.addWidget(appearance)
    versions,version_box=panel('YYLOGS 采集更新',None)
    version_row=QHBoxLayout()
    version_row.addWidget(w.yylogs_updates.auto,1)
    version_row.addWidget(button('采集目录',w.yylogs_updates.open_folder))
    version_row.addWidget(w.yylogs_updates.settings_button)
    version_box.addLayout(version_row)
    version_box.addWidget(w.yylogs_updates.caption)
    settings_inner.addWidget(section_rule());settings_inner.addWidget(versions)
    settings_inner.addWidget(section_rule());settings_inner.addWidget(storage)
    settings_box.addStretch();w.section_indices['settings']=w.sections.addWidget(settings)
    w.aux_pages={}
    w.editor_pages={}
    for key in ('layout','tracking','alerts','skills','ranking','archive'):
        host=QWidget();inner=QVBoxLayout(host);inner.setContentsMargins(0,0,0,0);inner.setSpacing(0)
        w.section_indices[key]=w.sections.addWidget(host)
    w.footer=FeedbackLabel();w.footer.setProperty('kind','small');w.footer.setWordWrap(True);workspace_box.addWidget(w.footer);w.footer.hide();w.active_section='observation';w.section_buttons['observation'].setChecked(True)


def navigate(w,key):
    if key not in SECTIONS:raise ValueError('Unknown navigation section')
    w.active_section=key;w.sections.setCurrentIndex(w.section_indices[key]);w.section_buttons[key].setChecked(True)
    w.section_title.setText(SECTIONS[key])
    analysis=key=='observation'
    w.import_button.setVisible(key=='records');w.export_button.setVisible(analysis)
    w.help_toggle.setVisible(key=='capture')
    w.yylogs_updates.on_page(key)
    w.refresh_button.setVisible(key=='records')
    if key in ('layout','tracking','alerts','skills'):
        if key not in w.editor_pages:
            from yylogs.studio_shell import new_page
            page=new_page(w,key);w.editor_pages[key]=page;w.sections.currentWidget().layout().addWidget(page)
            from yylogs.icons import refresh_icons
            refresh_icons(page,w.p)
        w.editor_pages[key].activate()
    from yylogs.studio_shell import toolbar_state
    toolbar_state(w)
    if key=='capture':
        from yylogs.studio_shell import refresh_recent
        refresh_recent(w)
    if key in ('ranking','archive'):
        if key not in w.aux_pages:
            if key=='ranking':from yylogs.rank_view import RankPage as Page
            else:from yylogs.source_view import SourcePage as Page
            w.aux_pages[key]=Page(w)
            w.sections.currentWidget().layout().addWidget(w.aux_pages[key])
        w.aux_pages[key].activate()
    w.update_tab_layout()


