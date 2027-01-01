"""Task-based desktop shell. Presentation only; never starts game collection."""
from pathlib import Path
from datetime import datetime
import json
from PySide6.QtCore import Qt,QUrl,QSize,QSignalBlocker
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QWidget,QFrame,QLabel,QPushButton,QVBoxLayout,QHBoxLayout,QGridLayout,QScrollArea,QTableWidgetItem,QHeaderView,QAbstractItemView,QTabBar,QTabWidget,QLineEdit,QMenu,QButtonGroup,QStackedWidget,QSizePolicy,QFileDialog,QComboBox)
from yylogs import APP_DISPLAY_NAME, BRAND_TAG
from yylogs.archive_actions import archive_eligible
from yylogs.game_folders import GAME_FOLDERS,find_game_binaries,game_binaries,game_exe
from yylogs.recording_controls import RecordingControls
from yylogs.icons import AppMark, decorate
from yylogs.ui_theme import DataTable, Surface, section_rule
from yylogs.ui_safe import defer_ui_call, open_url_later
from yylogs.window_chrome import WindowToolbar, toggle_maximized

SECTIONS={'observation':'观测面板','records':'战斗记录','capture':'采集中心','archive':'采集档案','settings':'设置与说明'}
AUTHOR_DOUYIN_URL='https://www.douyin.com/user/MS4wLjABAAAAyDTqXxSQWWGXLgfAsSVjYMTMdprCLfgnKtdrigJzx9Ih15HtR5hrm4jlm5nstUV2?from_tab_name=main'
QQ_GROUP_URL='https://qm.qq.com/q/vEGPCK964o'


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
    widget=QFrame();box=QVBoxLayout(widget);box.setContentsMargins(16,12,16,12);box.setSpacing(8)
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


def create_game_folder_button(w):
    folder_button=decorate(button('打开游戏目录',lambda:None),'folder-open')
    menu=QMenu(folder_button)
    selected=None

    def choose_folder_now():
        nonlocal selected
        location=QFileDialog.getExistingDirectory(w,'选择燕云十六声安装目录',str(selected or ''))
        if not location:
            return False
        folder=game_binaries(location)
        if folder is None:
            w.footer.setText('所选目录中未找到含 yysls.exe 或 wwm.exe 的 Win64r / Win64rh 目录。')
            return False
        selected=folder
        w.footer.setText('游戏目录：'+str(folder))
        return True

    def open_folder_now(edition=None):
        nonlocal selected
        selected=game_binaries(selected) if selected is not None else find_game_binaries()
        if selected is None and not choose_folder_now():
            return
        folder=selected/edition if edition else selected
        if edition and game_exe(folder, edition) is None:
            w.footer.setText(f'当前安装目录没有 {edition} 客户端。')
            return
        open_with_feedback(w,QUrl.fromLocalFile(str(folder)),'无法打开游戏目录。')

    def choose_folder():
        defer_ui_call(w, choose_folder_now)

    def open_folder(edition=None):
        defer_ui_call(w, lambda: open_folder_now(edition))

    menu.addAction('打开 Binaries',lambda:open_folder())
    for edition in GAME_FOLDERS:
        menu.addAction(f'打开 {edition}',lambda checked=False,edition=edition:open_folder(edition))
    menu.addSeparator();menu.addAction('选择游戏安装目录…',choose_folder)
    folder_button.setMenu(menu)
    return folder_button


def capture_guide():
    guide,box=panel('使用方法',None)
    box.addWidget(text('开始采集','heading'))
    box.addWidget(text('1. 登录燕云十六声并进入角色。单开时保留「自动选择游戏」。\n'
                       '2. 确认 Npcap 已就绪，点击「开始采集」，允许 Windows 授权。等到状态显示「采集运行中」再开打。\n'
                       '3. 打完可点「停止并保存」；关闭自动保存时，也可在战斗结束后选「保存本场」。已保存的场次在「战斗记录」查看。'))
    box.addWidget(section_rule())
    box.addWidget(text('64r 提示版本未适配','heading'))
    box.addWidget(text('1. 停止采集并退出游戏。\n'
                       '2. 在「自动保存」同一行右侧选「打开游戏目录」→ 选择对应版本（Win64rh 或 Win64r），运行里面的 yysls.exe（国服）或 wwm.exe（国际服），重新进入角色后再采集。\n'
                       '3. 找不到目录时，先选「选择游戏安装目录」。国服客户端通常在 yysls_medium\\Engine\\Binaries，国际服通常在 Engine\\Binaries。'))
    box.addWidget(text('如果报的是 Npcap、管理员授权或网络查询错误，请先按采集中心提示处理。','muted'))
    return guide


def build_shell(w,account):
    central=QWidget();w.setCentralWidget(central);root=QHBoxLayout(central);root.setContentsMargins(0,0,0,0);root.setSpacing(0)
    w.sidebar=QFrame();w.sidebar.setObjectName('sidebar');root.addWidget(w.sidebar)
    side=QVBoxLayout(w.sidebar);side.setContentsMargins(8,12,8,12);side.setSpacing(4)
    brand=QHBoxLayout();brand.setContentsMargins(8,0,0,0);brand.setSpacing(8)
    brand.addWidget(AppMark(26));brand.addWidget(text(APP_DISPLAY_NAME,'brand'),1);side.addLayout(brand)
    side.addSpacing(12)
    w.section_group=QButtonGroup(w);w.section_group.setExclusive(True);w.section_buttons={}
    for key,title,icon_name in [('observation','观测面板','chart-no-axes-combined'),('records','战斗记录','swords'),('capture','采集中心','circle-dot'),('archive','采集档案','archive')]:
        item=button(title,lambda checked=False,k=key:w.navigate(k));item.setProperty('sectionNav',True);item.setMinimumHeight(40);item.setCheckable(True);item.setAccessibleName('导航：'+title);w.section_group.addButton(item);w.section_buttons[key]=item;side.addWidget(item);decorate(item,icon_name,label=title)
    side.addStretch();settings=button('设置与说明',lambda:w.navigate('settings'));settings.setProperty('sectionNav',True);settings.setMinimumHeight(40);settings.setCheckable(True);w.section_group.addButton(settings);w.section_buttons['settings']=settings;side.addWidget(settings);decorate(settings,'settings-2',label='设置与说明')
    w.side_status=text('','small')
    w.side_status.setObjectName('sidebarCaptureStatus')
    side.addWidget(w.side_status)
    w.side_status.hide()
    version=text(BRAND_TAG,'small')
    version.setContentsMargins(8,4,0,0);side.addWidget(version)
    w.nav=w.section_buttons['observation'];w.self_buff_nav=w.section_buttons['archive']
    body=QWidget();root.addWidget(body,1);layout=QVBoxLayout(body);layout.setContentsMargins(0,0,0,0);layout.setSpacing(0)
    toolbar=WindowToolbar(body);toolbar.setObjectName('workspaceToolbar');layout.addWidget(toolbar)
    top=QHBoxLayout(toolbar);top.setContentsMargins(16,6,10,6);top.setSpacing(8)
    w.section_title=text(SECTIONS['observation'],'title');w.section_title.setAttribute(Qt.WA_TransparentForMouseEvents);top.addWidget(w.section_title,1)
    w.announcements_button=button('公告',lambda:None);w.announcements_button.setToolTip('查看普通公告或版本更新');decorate(w.announcements_button,'info')
    announcement_menu=QMenu(w.announcements_button)
    announcement_menu.addAction('普通公告',w.show_announcement)
    announcement_menu.addAction('版本更新',w.show_release_announcement)
    w.announcements_button.setMenu(announcement_menu);top.addWidget(w.announcements_button)
    w.refresh_button=button('刷新',w.refresh_active);w.refresh_button.setToolTip('刷新（Ctrl+R）');decorate(w.refresh_button,'refresh-cw',icon_only=True);w.refresh_button.setProperty('quiet',True);w.refresh_button.setFixedSize(32,32);top.addWidget(w.refresh_button)
    w.export_button=button('导出报告',lambda:None);menu=QMenu(w.export_button);menu.addAction('战斗记录包 · ZIP',lambda:w.export('battle'));menu.addAction('当前报告 · JSON',lambda:w.export('json'));menu.addAction('队伍统计 · CSV',lambda:w.export('csv'));menu.addAction('逐条伤害事件 · CSV',lambda:w.export('events'));w.export_button.setMenu(menu);decorate(w.export_button,'file-output');top.addWidget(w.export_button)
    w.import_button=button('导入日志包',w.import_damage);w.import_button.setObjectName('softPrimary');w.import_button.setToolTip('一键导入已停止采集并生成战斗记录');decorate(w.import_button,'file-input');top.addWidget(w.import_button)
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
    workspace_box=QVBoxLayout(workspace);workspace_box.setContentsMargins(12,12,12,12);workspace_box.setSpacing(8)
    w.sections=QStackedWidget();workspace_box.addWidget(w.sections,1);w.section_indices={}
    # History gets its own page so the observation workspace can use the full width.
    records=QWidget();record_layout=QHBoxLayout(records);record_layout.setContentsMargins(0,0,0,0);record_layout.setSpacing(8)
    w.record_list_panel=QFrame();w.record_list_panel.setObjectName('recordList');left=QVBoxLayout(w.record_list_panel);left.setContentsMargins(12,12,12,12);left.setSpacing(8)
    w.record_view_tabs=QTabBar();w.record_view_tabs.setObjectName('recordViewTabs');w.record_view_tabs.setAccessibleName('战斗记录分类')
    w.record_view_tabs.setExpanding(True);w.record_view_tabs.setDrawBase(False);w.record_view_tabs.setUsesScrollButtons(False)
    w.record_view_tabs.addTab('战斗记录');w.record_view_tabs.addTab('收藏夹');left.addWidget(w.record_view_tabs)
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
    w.game_folder_button=create_game_folder_button(w) if w.capture_backend=='packet' else None
    w.recording_controls=RecordingControls(w.repo.workspace,w,backend=w.capture_backend,game_folder_button=w.game_folder_button)
    w.recording_controls.state_changed.connect(w.update_recording_status);w.recording_controls.open_capture.connect(w.show_manual_capture);capture_box.addWidget(w.recording_controls)
    if w.capture_backend=='packet':
        w.capture_guide=capture_guide();capture_box.addWidget(w.capture_guide)
    capture_box.addStretch();w.section_indices['capture']=w.sections.addWidget(capture)
    # Archive: real session metadata only. No inferred combat duration or fabricated DPS.
    archive,archive_box=panel(None,None);archive.setObjectName('archiveWorkspace');archive_box.setContentsMargins(14,12,14,12)
    actions=QHBoxLayout();w.archive_search=QLineEdit();w.archive_search.setProperty('searchBox',True);w.archive_search.setFixedHeight(34);w.archive_search.setClearButtonEnabled(True);w.archive_search.setPlaceholderText('搜索采集会话（支持模糊搜索）');w.archive_search.setAccessibleName('筛选采集档案');w.archive_search.textChanged.connect(w.filter_archives);actions.addWidget(w.archive_search,1);w.latest_timeline=button('最近时间轴',w.show_self_buff_timeline);w.latest_timeline.setFixedHeight(34);decorate(w.latest_timeline,'chart-no-axes-combined');actions.addWidget(w.latest_timeline);archive_box.addLayout(actions)
    w.archive_table=DataTable(0,6);w.archive_table.setAccessibleName('本地采集会话，双击打开时间轴');w.archive_table.setHorizontalHeaderLabels(['选择','采集时间','场景 / 范围','保存状态','时间轴','会话 ID']);w.archive_table.setEditTriggers(QAbstractItemView.NoEditTriggers);w.archive_table.setSelectionBehavior(QAbstractItemView.SelectRows);w.archive_table.setSelectionMode(QAbstractItemView.SingleSelection);w.archive_table.horizontalHeader().setSectionResizeMode(5,QHeaderView.Stretch);w.archive_table.setColumnHidden(0,True);w.archive_table.itemChanged.connect(lambda item:w.archive_item_changed(item));w.archive_table.itemSelectionChanged.connect(w.update_archive_selection);w.archive_table.activated.connect(lambda *_:w.open_selected_archive())
    for c in range(1,5):w.archive_table.horizontalHeader().setSectionResizeMode(c,QHeaderView.ResizeToContents)
    w.archive_results=QStackedWidget()
    w.archive_empty=text('暂无采集档案','muted');w.archive_empty.setAlignment(Qt.AlignCenter)
    w.archive_results.addWidget(w.archive_empty);w.archive_results.addWidget(w.archive_table)
    archive_box.addWidget(w.archive_results,1)
    w.archive_note=text('会话保存时间不是战斗时长。缺少开战 / 结束证据的记录仅供原始诊断，不计算覆盖率或 rDPS。','small');w.archive_note.hide()
    archive_actions=QHBoxLayout()
    w.archive_count=text('','muted');archive_actions.addWidget(w.archive_count,1)
    w.archive_select_mode=decorate(button('多选删除',lambda:w.set_archive_delete_mode(True)),'list-checks')
    archive_actions.addWidget(w.archive_select_mode)
    w.archive_import_button=decorate(button('导入战斗记录',w.import_selected_archive),'file-check-2')
    w.archive_folder_button=decorate(button('打开会话目录',w.open_archive_folder),'folder-open')
    w.archive_open_button=decorate(button('查看时间轴',w.open_selected_archive),'chart-no-axes-combined')
    for action in (w.archive_import_button,w.archive_folder_button,w.archive_open_button):archive_actions.addWidget(action)
    w.archive_delete_button=decorate(button('删除选中',w.delete_selected_archive),'trash-2')
    w.archive_delete_button.setToolTip('仅删除已停止并完成清理的会话；需要再次确认')
    archive_actions.addWidget(w.archive_delete_button);archive_box.addLayout(archive_actions)
    archive_bulk=QHBoxLayout()
    w.archive_selection_count=text('','muted');archive_bulk.addWidget(w.archive_selection_count,1)
    w.archive_select_all=button('全选',lambda:w.select_all_archives());archive_bulk.addWidget(w.archive_select_all)
    w.archive_clear_selection=button('清除选择',lambda:w.select_all_archives(True));archive_bulk.addWidget(w.archive_clear_selection)
    for control in (w.archive_selection_count,w.archive_select_all,w.archive_clear_selection):
        control.hide()
    archive_box.addLayout(archive_bulk);w.section_indices['archive']=w.sections.addWidget(archive)
    w.archive_delete_button.setProperty('variant','danger')
    settings,settings_box=scroll_page()
    settings_sheet=QFrame();settings_sheet.setObjectName('settingsWorkspace');settings_box.addWidget(settings_sheet)
    settings_inner=QVBoxLayout(settings_sheet);settings_inner.setContentsMargins(0,0,0,0);settings_inner.setSpacing(0)
    appearance,appearance_box=panel('外观',None)
    row=QHBoxLayout();row.addWidget(text('界面主题','muted'),1);w.theme=decorate(button('切换深色',w.toggle_theme),'moon');row.addWidget(w.theme);appearance_box.addLayout(row)
    color_row=QHBoxLayout();color_row.addWidget(text('自定义主题颜色','muted'),1)
    w.theme_color_button=button('',w.choose_theme_color);w.theme_color_button.setObjectName('themeColorButton');w.theme_color_button.setAccessibleName('选择自定义主题颜色');color_row.addWidget(w.theme_color_button)
    w.theme_color_reset_button=button('恢复默认',w.reset_theme_color);color_row.addWidget(w.theme_color_reset_button)
    appearance_box.addLayout(color_row)  # 外观块不挂进战鉴设置页，见下面的说明
    storage,storage_box=panel('数据与版本',None);storage_box.addWidget(text(f'{APP_DISPLAY_NAME} · {BRAND_TAG}','muted'));path=str(w.repo.workspace) if w.repo.workspace else '当前使用内置离线样本';path_label=text(path,'small');path_label.setTextInteractionFlags(Qt.TextSelectableByMouse);storage_box.addWidget(path_label)
    path_label.setWordWrap(True)
    if w.repo.workspace:storage_box.addWidget(button('打开数据目录',lambda:open_url_later(w,QUrl.fromLocalFile(str(Path(w.repo.workspace)/'logs_research')))),0,Qt.AlignLeft)
    storage_actions=QHBoxLayout()
    w.storage_choose_button=button('选择保存文件夹',w.choose_storage_folder);decorate(w.storage_choose_button,'folder-open');storage_actions.addWidget(w.storage_choose_button)
    w.storage_reset_button=button('恢复默认目录',w.reset_storage_folder);storage_actions.addWidget(w.storage_reset_button);storage_actions.addStretch();storage_box.addLayout(storage_actions)
    if w.update_executable is not None:
        storage_box.addWidget(button('检查软件更新',w.check_install_update),0,Qt.AlignLeft)
    w.storage_pending_label=text('','small');w.storage_pending_label.setWordWrap(True);w.storage_pending_label.setTextInteractionFlags(Qt.TextSelectableByMouse);w.storage_pending_label.hide();storage_box.addWidget(w.storage_pending_label)
    from yylogs.runtime_paths import configured_workspace
    pending=configured_workspace(w.capture_backend)
    if pending is not None and (not w.repo.workspace or pending!=Path(w.repo.workspace).resolve()):
        w.storage_pending_label.setText('重启后保存到：'+str(pending));w.storage_pending_label.show()
    author,author_box=panel('\u4f5c\u8005',None);w.author_douyin_button=button('\u8bbf\u95ee\u4f5c\u8005\u6296\u97f3',lambda:open_url_later(w,QUrl(AUTHOR_DOUYIN_URL)));w.author_douyin_button.setAccessibleName('\u6253\u5f00\u4f5c\u8005\u6296\u97f3\u4e3b\u9875');w.author_douyin_button.setToolTip('\u5728\u9ed8\u8ba4\u6d4f\u89c8\u5668\u4e2d\u6253\u5f00\u4f5c\u8005\u6296\u97f3\u4e3b\u9875');author_box.addWidget(w.author_douyin_button,0,Qt.AlignLeft)
    community,community_box=panel('社区',None)
    w.qq_group_button=decorate(button('加入 QQ 群 · 战鉴',lambda:open_with_feedback(
        w,QUrl(QQ_GROUP_URL),'无法打开 QQ 群邀请链接，请检查默认浏览器。')),'users')
    community_box.addWidget(w.qq_group_button,0,Qt.AlignLeft)
    settings_inner.addWidget(section_rule());settings_inner.addWidget(storage)
    # 外观 / 社区 / 作者 三块不再进战鉴页：外观（配色、强调色）归竞速工具的设置窗，
    # 社区与作者两栏撤掉。控件照旧建出来、挂在这个 sheet 上但不进版面——
    # 1.87 的 apply_theme 等地方还按 hasattr 回头改它们，删干净会掉进另一条分支。
    for extra in (appearance,community,author):
        extra.setParent(settings_sheet);extra.hide()
    settings_box.addStretch();w.section_indices['settings']=w.sections.addWidget(settings)
    w.footer=FeedbackLabel();w.footer.setProperty('kind','small');w.footer.setWordWrap(True);workspace_box.addWidget(w.footer);w.footer.hide();w.active_section='observation';w.section_buttons['observation'].setChecked(True)


def navigate(w,key):
    if key not in SECTIONS:raise ValueError('Unknown navigation section')
    w.active_section=key;w.sections.setCurrentIndex(w.section_indices[key]);w.section_buttons[key].setChecked(True)
    w.section_title.setText(SECTIONS[key])
    analysis=key=='observation'
    w.import_button.setVisible(key in ('observation','records'));w.export_button.setVisible(analysis)
    w.refresh_button.setVisible(key!='settings')
    if key=='archive':w.refresh_archives()
    w.update_tab_layout()


def read_object(path):
    if not path.is_file():return {}
    try:
        value=json.loads(path.read_text('utf-8-sig'));return value if isinstance(value,dict) else {}
    except (ValueError,OSError):return {}


def _existing_packet_records(w, folder, status):
    records = read_object(folder / 'packet_records.json')
    ids = records.get('record_ids')
    if not isinstance(ids, list):
        ids = status.get('record_ids')
    if not isinstance(ids, list):
        return []
    store = w.repo.battle_store
    existing = []
    for rid in ids:
        if (isinstance(rid, str) and len(rid) == 31 and rid.startswith('battle_')
                and all(c in '0123456789abcdef' for c in rid[7:])
                and (store / rid / 'manifest.json').is_file()):
            existing.append(rid)
    return existing


def refresh_archives(w):
    from yylogs.archive_status import active_ui_folders, reconcile_session
    from yylogs.manual_recording import state_from_files
    table=w.archive_table;selected=w.selected_archive();previous=selected['folder'] if selected else None;rows=[]
    if w.repo.workspace:
        base=Path(w.repo.workspace)/'logs_research/manual_captures'
        if base.is_dir():
            resolved_base=base.resolve()
            live_ui_folders=active_ui_folders(base)
            for folder in sorted(base.iterdir(),key=lambda p:p.name,reverse=True):
                if not folder.is_dir() or folder.is_symlink() or folder.resolve().parent!=resolved_base:continue
                if not any((folder/name).is_file() for name in ('capture_state.json','controller_status.json','capture_result.json','self_buff_timeline.json')):continue
                raw_status=read_object(folder/'controller_status.json')
                reconciled=reconcile_session(folder, live_ui_folders=live_ui_folders)
                if reconciled: raw_status=reconciled
                try: status=state_from_files(folder)
                except (OSError,ValueError,KeyError,TypeError): status=raw_status
                if not isinstance(status,dict) or not status: status=raw_status
                capture=read_object(folder/'capture_state.json'); result=read_object(folder/'capture_result.json')
                state=status.get('state');saved_records=[];ready=False;scope=capture.get('scope') or result.get('scope')
                if status.get('backend')=='packet' or raw_status.get('backend')=='packet':
                    saved_records=_existing_packet_records(w,folder,status)
                    ready=bool(saved_records) and state not in ('preparing','recording','stopping')
                    scope='副本 PVE'
                else:
                    ready=(folder/'self_buff_timeline.json').is_file()
                    if status.get('joint_manual_capture') or result.get('joint_manual_capture'):scope='副本 · 联合采集'
                    else:scope={'self_only':'自身 Buff','pve':'副本 PVE','training':'木桩训练'}.get(scope,'原始采集')
                title={'saved':'已保存','failed':'已中断','recording':'记录中','preparing':'准备中','stopping':'停止中','cleanup_unverified':'清理待核验','worker_lost':'异常待核验'}.get(state,'已结束' if capture.get('active') is False else '状态待核实')
                if state=='failed' and saved_records:title=f'已中断 · 已存 {len(saved_records)} 场'
                try:when=datetime.strptime(folder.name[:15],'%Y%m%d_%H%M%S').strftime('%m-%d  %H:%M:%S')
                except ValueError:when='时间未标记'
                rows.append({'folder':folder,'values':[when,scope,title,'可查看' if ready else '无可用时间轴',folder.name],
                             'ready':ready,'deletable':archive_eligible(w,folder)})
    w.archive_rows=rows
    w.archive_checked.intersection_update(row['folder'] for row in rows if row['deletable'])
    header=table.horizontalHeader()
    resize_modes=[(c,header.sectionResizeMode(c)) for c in range(1,5)]
    # 逐格填表时先关掉 ResizeToContents：隐藏/可见状态稳定后每 setItem 一次都会
    # 重算整列宽度，202 行实测能卡 3 秒以上；填完再恢复，一次算完只要十几毫秒。
    for c,_mode in resize_modes:header.setSectionResizeMode(c,QHeaderView.Interactive)
    table.setUpdatesEnabled(False)
    try:
        with QSignalBlocker(table):
            table.setRowCount(len(rows));pick=0
            for i,row in enumerate(rows):
                if row['folder']==previous:pick=i
                check=QTableWidgetItem()
                check.setFlags(Qt.ItemIsUserCheckable|Qt.ItemIsEnabled if row['deletable'] else Qt.NoItemFlags)
                check.setCheckState(Qt.Checked if row['folder'] in w.archive_checked else Qt.Unchecked)
                table.setItem(i,0,check)
                for j,value in enumerate(row['values']):
                    item=QTableWidgetItem(value);item.setToolTip(str(row['folder']));table.setItem(i,j+1,item)
            w.filter_archives(w.archive_search.text())
            if rows:table.selectRow(pick)
    finally:
        for c,mode in resize_modes:header.setSectionResizeMode(c,mode)
        table.setUpdatesEnabled(True)
    w.update_archive_selection()
