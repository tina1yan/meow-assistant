"""Short user-facing capture outcomes; raw diagnostics stay in session files."""
import re

from yylogs import APP_DISPLAY_NAME

_PACKET_BINDING_REASONS = {
    'binding_process_missing': '未找到所选游戏进程',
    'binding_process_unavailable': '无法核验所选游戏进程',
    'binding_start_time_changed': '游戏进程启动时间已变化',
    'binding_start_time_unavailable': '无法核验游戏进程启动时间',
    'binding_image_path_changed': '游戏程序路径与启动时不一致',
    'binding_image_path_unavailable': '无法核验游戏程序路径',
    'binding_transport_missing': '未找到此前已校验的游戏连接',
    'binding_transport_ambiguous': '无法唯一确认此前的游戏连接',
    'binding_transport_unavailable': '暂时无法核验游戏连接',
    'binding_transport_changed': '游戏网络连接已变化，正在重新识别',
    'binding_watcher_unavailable': '实时校验组件已中断',
    'binding_watcher_invalid_response': '实时校验返回异常',
    'binding_watcher_timeout': '实时校验超时',
}

_PACKET_FAILURE_CODES = {
    **_PACKET_BINDING_REASONS,
    'game_not_running': '未找到运行中的游戏，请启动游戏并进入角色后重试',
    'game_binding_changed': '游戏状态已变化，请重新选择游戏进程',
    'unsupported_property_resource': f'游戏补丁的战斗数据表无法识别，请更新 {APP_DISPLAY_NAME} 后再试',
    'process_lookup_failed': '无法查询游戏进程，请确认授权及游戏是否仍在运行',
    'process_start_time_unavailable': '无法读取游戏启动时间，请确认授权后重试',
    'process_start_time_mismatch': '所选游戏已重启，请重新选择进程',
    'process_module_unavailable': '无法读取所选游戏的程序信息，请确认授权后重新选择',
    'process_path_check_failed': '无法核验所选游戏的程序路径，请重新选择进程',
    'process_path_mismatch': '游戏程序路径已变化，请重新选择进程',
    'tcp_connection_query_failed': 'Windows 无法查询 TCP 连接，请检查系统网络管理组件',
    'tcp_connection_parse_failed': 'Windows 返回的 TCP 连接信息异常，请查看本地诊断',
    'udp_endpoint_query_failed': 'Windows 无法查询 UDP 端点，请检查系统网络管理组件',
    'network_adapter_query_failed': 'Windows 无法枚举网卡，请检查系统网络管理组件',
    'tcp_bootstrap_no_payload': '网卡已打开，但未收到足够的游戏数据，请保持角色在线',
    'tcp_bootstrap_unverified': '已收到 TCP 数据，但无法验证当前会话的解码状态，可重新登录游戏后重试',
    'tcp_bootstrap_changed': '初始化期间游戏连接变化，正在重新识别',
    'tcp_bootstrap_state': '游戏会话的解码状态尚未就绪，请进入角色后等待',
    'tcp_bootstrap_capture_ended': '初始化抓包进程提前退出，请检查 Npcap 和可用网卡',
    'tcp_bootstrap_limit': '初始化抓包达到安全大小上限，正在重新初始化',
    'service_status_unreadable': '持续无法读取采集状态，请检查会话文件是否被占用',
    'status_publication_unavailable': '持续无法写入采集状态，请检查记录目录权限或文件占用',
    'service_exited': '采集服务提前退出，请查看本地会话诊断',
    'ui_heartbeat_lost': '采集与主界面的连接中断，已停止采集',
    'packet_safety_cap': '已达到采集会话时长上限',
    'packet_storage_cap': '已达到采集日志大小上限',
}


def failure_reason(value):
    raw=str(value or '').strip()
    normalized=raw.casefold()
    if ('yylogs_imported' in normalized and any(token in normalized for token in
            ('permission denied','access denied','access is denied','拒绝访问','winerror 5','errno 13'))):
        return '战斗记录目录权限不足，无法读取已保存记录'
    if ('logs_research' in normalized
            and ('filenotfounderror' in normalized or 'no such file or directory' in normalized)):
        return f'采集规则文件缺失，请重新安装 {APP_DISPLAY_NAME}'
    rules=(
        (('1223','operation was canceled','operation was cancelled','uac_cancel','elevation_cancel','用户取消'),'管理员授权已取消'),
        (('开始前已取消',),'开始前已取消'),
        (('operator_cancelled_before_attach',),'开始前已取消'),
        (('管理员申请取消或启动未完成',),'管理员授权取消或采集进程未启动'),
        (('access denied','access is denied','拒绝访问','winerror 5','error 5:'),'无法读取游戏，请确认管理员权限'),
        (('boss_identity_not_loaded','live_boss_local_identity_missing','live_boss_server_identity_missing'),'未找到可校验的 Boss 身份，请确认 Boss 已加载并靠近目标后重试'),
        (('scene_boss_not_unique',),'未找到唯一 Boss，请确认副本和目标已加载'),
        (('buff_not_in_verified_pve','unsupported_pve_scene_no_attach'),'当前场景不是受支持的副本'),
        (('prototype_metadata_unmaterialized','lifecycle_not_ready_no_attach'),'采集入口尚未就绪'),
        (('bounded_buff_count','self_state_item_bound'),'自身 Buff 数量超出安全读取范围'),
        (('bounded_buff_map_limit','bounded_buff_dict_limit','self_state_node_bound'),'自身 Buff 数据超出安全读取范围'),
        (('unlocked_preflight_read_budget','read_budget','read_call','read_byte'),'Boss 校验读取超时或超出安全范围'),
        (('boss_boundary_preflight_failed',),'Boss 状态校验未通过'),
        (('process_not_found','未找到游戏','game_not_running'),'未找到游戏进程'),
        (('scene_changed','scene_mismatch'),'副本场景发生变化'),
        (('scope_mismatch',),'角色或采集目标校验失败'),
        (('identity',),'角色或采集目标校验失败'),
        (('game_version_mismatch','postpatch_live_code_changed','header_identity'),f'游戏版本与采集规则不匹配，请更新 {APP_DISPLAY_NAME}'),
        (('dispatch_code_changed','code_changed'),'采集入口校验失败'),
        (('缺少采集工作进程','Python 环境'),'采集组件缺失，请重新安装'),
        (('已有采集会话','禁止重复启动'),'已有采集或清理未完成，请勿重复采集'),
    )
    for tokens,message in rules:
        if any(token.casefold() in normalized for token in tokens):return message
    # Keep a concise, useful unknown error rather than a success or invented cause.
    line=next((line.strip() for line in raw.splitlines() if line.strip()),'原因未返回，请查看会话日志')
    return line if len(line)<=100 else line[:97]+'...'



def _packet_unsupported_build(value):
    match = re.search(r'当前\s*(?:win)?(64rh?)\s*(?:游戏|客户端)版本尚未适配', str(value or '').casefold())
    if match and match[1] == '64r':
        return '当前 64r 游戏版本尚未适配，可退出游戏后改用 Win64rh 客户端，重新进入角色再试'
    edition = f' {match[1]} ' if match else ''
    return f'当前{edition}游戏版本尚未适配，请更新 {APP_DISPLAY_NAME} 后再试'


def packet_failure_reason(value, *, code=None, discovery=None):
    """Map local diagnostics to actionable product text without transport data."""
    discovery = discovery if isinstance(discovery, dict) else {}
    raw = str(value or '').casefold()
    discovery_text = (str(discovery.get('message') or '') + ' ' + str(discovery.get('hresult') or '')).casefold()
    code = code.casefold() if isinstance(code, str) else ''
    if any(token in raw or token in discovery_text for token in ('invalid class', '无效类', '0x80041010')):
        return 'Windows 网络查询返回“无效类”（WMI/CIM），请检查系统网络管理组件；这不等于 Npcap 网卡冲突'
    if code == 'unsupported_client_edition' or '不支持 win64rh' in raw or 'unsupported_client_edition' in raw:
        return '不支持 Win64rh 客户端，请使用 Win64r 客户端'
    if code == 'unsupported_client_build' or any(word in raw for word in (
            'unsupported_client_build','尚未适配','unsupported or ambiguous client build',
            'game_version_mismatch','postpatch_live_code_changed','code validation failed')):
        return _packet_unsupported_build(raw)
    discovery_code = discovery.get('code')
    if isinstance(discovery_code, str) and discovery_code in _PACKET_FAILURE_CODES:
        return _PACKET_FAILURE_CODES[discovery_code]
    if code in _PACKET_FAILURE_CODES and code != 'service_exited':
        return _PACKET_FAILURE_CODES[code]
    if ('controller_status.json' in raw or '本地采集状态文件' in raw) and any(word in raw for word in ('拒绝访问','access denied','winerror 5','无法写入','permission')):
        return '本地状态文件无法写入，原始日志已保留，请检查记录目录权限或文件占用'
    if any(word in raw for word in ('抓包战斗区间无效','抓包战斗时间无效','抓包战斗时长无效')):
        return f'战斗时长校验失败，原始日志已保留，请更新 {APP_DISPLAY_NAME} 后重新导入'
    if any(word in raw for word in ('抓包组件校验失败','抓包组件路径无效','抓包组件版本清单无效')):
        return f'采集组件完整性校验失败，请重新安装最新版 {APP_DISPLAY_NAME}'
    if any(word in raw for word in ('账本超过行数','账本行过大','账本超过大小','独立战斗日志超过')):
        return '本场战斗日志超过保存限制，原始数据已保留'
    if 'npcap' in raw:
        for tokens, message in (
                (('回环', 'loopback'), '未找到 Npcap 回环接口，请检查 Npcap 安装及本地转发连接'),
                (('无可用抓包网卡', '没有可用抓包网卡', 'no interfaces'), '没有可用抓包网卡，请检查连接的网卡及 Npcap 驱动'),
                (('尚未安装', '未安装', 'not installed'), '尚未安装 Npcap，请安装后重新检测'),
                (('已禁用', 'disabled'), 'Npcap 驱动已禁用，请修复后重新检测'),
                (('不完整', '配置无效', 'wpcap.dll', 'packet.dll'), 'Npcap 安装不完整或服务配置异常，请修复后重新检测'),
                (('无法检测',), '无法检测 Npcap，请检查 Windows 访问权限后重试')):
            if any(token in raw for token in tokens):
                return message
        return 'Npcap 无法打开抓包接口，请检查驱动及网卡状态'
    if any(word in raw for word in ('1223','uac_cancel','elevation_cancel','用户取消','管理员申请取消')):
        return '管理员授权已取消，请重新开始采集并允许授权'
    if any(word in raw for word in ('检测到多个游戏进程', '请手动选择游戏进程')):
        return '请选择要采集的游戏进程，可在采集中心填写游戏 PID'
    if any(word in raw for word in ('游戏 pid 无效', '未找到 pid', '未找到 yysls.exe', '未找到 wwm.exe')):
        return '未找到指定的游戏进程，请核对采集中心填写的游戏 PID'
    if '游戏进程身份不完整' in raw:
        return '无法核验所选进程的身份，请重新选择游戏进程'
    if any(word in raw for word in ('磁盘空间不足','no space left','disk full','enospc','winerror 112')):
        return '记录盘空间不足，请释放空间后重试'
    if any(word in raw for word in ('access denied','access is denied','拒绝访问','winerror 5','permission denied','eacces')):
        if any(word in raw for word in ('记录目录','yylogs_imported','battle.json','checkpoint','导入','保存')):
            return '战斗记录文件无法访问，请检查记录目录权限或文件占用'
        if any(word in raw for word in ('游戏','process','进程','readprocessmemory')):
            return '无法读取游戏进程，请确认管理员授权后重试'
        return '采集所需资源访问被拒绝，请检查权限及本地诊断'
    if any(word in raw for word in ('所选游戏已退出','所选实例已退出','未找到游戏','未找到运行中的游戏','game_not_running','process_not_found')):
        return '未找到运行中的游戏，请启动游戏并进入角色后重试'
    if any(word in raw for word in ('绑定不可用','绑定不匹配','process binding','process identity','重新选择进程','重新选择游戏')):
        return '游戏状态已变化，请重新选择游戏后开始采集'
    if '无法读取 pid' in raw:
        return '无法读取所选游戏进程，请确认管理员授权后重试'
    if any(word in raw for word in ('缺少采集','缺少抓包','python 环境','采集规则文件缺失','spawn enoent')):
        return f'采集组件不可用，请重新检测或重新安装 {APP_DISPLAY_NAME}'
    if any(word in raw for word in ('当前仅有 ipv6','尚不支持该连接类型')):
        return '当前连接类型不受本次采集支持，请更新 战鉴 或切换网络连接后重试'
    if any(word in raw for word in ('暂未发现可用连接','没有可验证的 udp 端点','kcp remote endpoint unavailable')):
        return '未发现所选游戏的可用连接，请确认已进入角色并核对所选进程'
    if any(word in raw for word in ('等待游戏数据','没有收到游戏数据','初始化数据不足','waiting-game')):
        return '等待游戏数据，请保持角色在线'
    for tokens, message in (
            (('初始化抓包提前结束', 'capture failed'), '初始化抓包提前退出，请检查 Npcap 和网卡'),
            (('采集进程已退出','pipeline exited'), '采集进程提前退出，正在尝试恢复'),
            (('连接改变','连接已变化','连接变化','conversation changed','connection changed'), '游戏网络连接已变化，正在重新识别'),
            (('kcp 有多个协议校验结果',), '检测到多个符合条件的 KCP 连接，未选定游戏连接'),
            (('尚未通过会话解码校验','未找到唯一通过协议校验','kcp 尚未得到唯一'), '收到连接数据，但未能验证会话解码，请尝试重新登录游戏'),
            (('解码状态尚未准备好','解码状态未就绪'), '当前角色的解码状态尚未就绪，请保持在线等待'),
            (('initialization buffer exceeded','初始化抓包超过安全大小','candidate flow limit'), '初始化采集数据超过安全上限，请检查网络后重试'),
            (('未响应本场保存',), '采集端未响应本场保存请求，可稍后重试'),
            (('封存证据','存档身份不匹配','账本边界无效'), '本场保存证据未通过核验，原始数据已保留'),
            (('当前采集尚未停止','已有 hook 或抓包采集会话'), '已有采集或清理尚未完成，请勿重复开始'),
            (('必须通过 windows 管理员授权','采集必须通过'), '采集工作进程未获得管理员授权，请重新开始并允许授权'),
            (('开始前已取消',), '采集在启动前已取消')):
        if any(token in raw for token in tokens):
            return message
    if '未收到具有战斗边界' in raw or '未收到有战斗边界' in raw:
        return '未收到有效战斗记录，请进入副本战斗后再保存'
    if any(word in raw for word in ('保存','导入','import','storage','记录目录')):
        return '战斗记录保存失败，请检查记录目录和磁盘空间'
    if code == 'service_exited':
        return _PACKET_FAILURE_CODES[code]
    return '采集暂时不可用，请稍后重试；详细原因已写入本地诊断'


def packet_preparing_text(state):
    code=state.get('service_status_code')
    if code=='unsupported_client_edition':return '无法采集：不支持 Win64rh 客户端，请使用 Win64r 客户端'
    message=state.get('message','')
    detail=state.get('detail','')
    if code=='unsupported_client_build':return '无法采集：'+_packet_unsupported_build(detail or message)
    if code=='unsupported_property_resource':return '无法采集：'+_PACKET_FAILURE_CODES[code]
    if (not state.get('service_status_pending') and message in ('等待采集恢复','正在恢复采集')
            and isinstance(code,str) and code in _PACKET_BINDING_REASONS):
        return '失败重连 · '+_PACKET_BINDING_REASONS[code]
    # Read old workers' diagnostics too; a build mismatch must not become a
    # generic retry merely because an older service lacks a structured code.
    reason=packet_failure_reason(detail or message, code=code, discovery=state.get('discovery_diagnostic'))
    if '不支持 Win64rh' in reason or '尚未适配' in reason:return '无法采集：'+reason
    if state.get('service_status_pending'):return '准备中 · 正在读取采集状态'
    if message in ('无法采集','采集启动失败','采集服务错误'):
        return '采集失败：'+reason
    if message in ('等待采集恢复','正在恢复采集'):
        return '失败重连 · '+reason
    if message in ('等待游戏数据','正在初始化当前登录会话'):
        return '准备中 · 等待游戏数据，请保持角色在线'
    if message in ('正在校验游戏连接','正在校验会话','正在初始化 KCP 游戏连接','采集启动中'):
        return '准备中 · 正在校验游戏状态'
    if message=='正在绑定所选进程':return '准备中 · 正在识别游戏'
    return '准备中 · 正在初始化采集'

def capture_status_text(state):
    kind=state.get('state','idle')
    if state.get('backend')=='packet':
        if kind in ('cleanup_unverified','worker_lost') or state.get('cleanup_verified') is False and kind in ('saved','failed'):
            return '采集失败：采集进程清理未确认，请勿再次采集'
        def capture_failure():
            return packet_failure_reason(state.get('error'), code=state.get('host_stop_reason') or
                                         state.get('service_status_code'), discovery=state.get('discovery_diagnostic'))
        if state.get('deferred_round_saving'):
            return '正在处理待保存战斗…'
        if state.get('round_choice_offline'):
            if state.get('round_save_error'):
                return '本场保存失败：'+packet_failure_reason(state['round_save_error'])+'；仍可重试'
            if kind == 'failed' and state.get('error'):
                return '采集已中断：'+capture_failure()+'；上一场仍可保存或清除'
            return ('采集已中断 · 上一场仍可保存或清除' if kind == 'failed'
                    else '上一场已结束，仍可保存或清除')
        if state.get('deferred_round_notice'):
            return state['deferred_round_notice'] + (' · 采集已中断' if kind == 'failed' else '')
        if kind in ('preparing','recording') and state.get('round_save_error'):
            return '本场保存失败：'+packet_failure_reason(state['round_save_error'])+'；采集继续，原始日志已保留'
        if kind in ('preparing','recording') and state.get('round_choice'):
            return '本场已结束，等待保存或清除'
        if kind in ('preparing','recording') and state.get('round_choice_notice'):
            return state['round_choice_notice']
        if kind in ('preparing','recording') and state.get('round_save_diagnostic'):
            return '自动保存检查暂不可用，正在重试；采集数据仍保留'
        if kind in ('preparing','recording') and state.get('auto_save_pending'):
            return '正在保存上一场，采集继续' if state.get('continuous_rounds') else '战斗结束，正在收尾并自动保存'
        if state.get('error') or kind == 'failed' and state.get('host_stop_reason') in _PACKET_FAILURE_CODES:
            return '采集失败：'+capture_failure()
        if kind=='saved' and state.get('deleted_record_count') and not state.get('record_ids'):
            return '采集已结束；本次保存的战斗记录已删除'
        if kind=='saved' and state.get('manual_round_selection') and not state.get('record_ids'):
            return '采集已结束；本次未保存战斗记录'
        if kind=='saved' and state.get('host_stop_reason') in ('packet_safety_cap','packet_storage_cap'):
            return '采集已停止：达到'+('会话时长上限' if state['host_stop_reason']=='packet_safety_cap' else '日志大小上限')+'，已有记录已保存'
        if kind=='preparing':
            return packet_preparing_text(state)
        return {'idle':'未采集',
                'recording':'采集运行中','stopping':'正在停止并保存记录',
                'saved':'采集成功 · 已保存战斗记录', 'failed':'采集失败：未收到有战斗边界的记录'}.get(kind,kind)
    if kind in ('cleanup_unverified','worker_lost'):
        return '采集失败：'+('采集进程异常退出，清理状态未确认' if kind=='worker_lost' else '采集清理未完成')+'；请勿再次采集'
    if kind in ('saved','failed') and state.get('cleanup_verified') is False:
        return '采集失败：采集清理未完成，请勿再次采集'
    # Nested preflight failure is more specific than the worker's outer
    # preflight_failed_no_attach string. Surface it before the generic error.
    for key,title in (('boundary_preflight_failure','Boss 校验'),('damage_preflight_failure','伤害入口校验')):
        detail=state.get(key)
        if isinstance(detail,dict) and detail:
            reason=detail.get('failed_operation') or detail.get('status')
            if str(reason)=='unexpected_error_no_retry':
                kind=str(detail.get('error_type') or '异常')
                text=str(detail.get('error_detail') or '').strip().replace('\n',' ')
                # Keep the complete detail through failure_reason so missing
                # packaged rules can be recognized even when the path is long;
                # failure_reason still bounds what reaches the UI.
                reason=f'{reason} - {kind}' + (f': {text}' if text else '')
            return '采集失败：'+title+'失败（'+failure_reason(reason)+'）'
    if state.get('boundary_error'):
        return '采集失败：Boss 状态校验未通过（'+failure_reason(state['boundary_error'])+'）'
    if state.get('error'):
        return '采集失败：'+failure_reason(state['error'])
    if kind=='failed':
        return '采集失败：'+failure_reason(state.get('result_status'))
    if kind=='saved':
        if state.get('timeline_error'):return '采集失败：时间轴生成失败（'+failure_reason(state['timeline_error'])+'）；原始日志已保留'
        if state.get('damage_export_error'):return '采集失败：伤害导出失败（'+failure_reason(state['damage_export_error'])+'）；原始日志已保留'
        if state.get('boss_debuff_observation_failed'):return '采集失败：Boss Debuff 观测异常；其他已采记录已保留'
        reason=str(state.get('host_stop_reason') or '')
        if reason=='target_unavailable_not_verified_death' and state.get('observation_window_available'):
            return '已保存部分记录：Boss 提前不可读，结束和击杀未验证'
        encounter=state.get('encounter_status') or {}
        if (reason in ('operator_requested','manual_stop_not_boss_death')
                and encounter.get('phase')=='target_unavailable'
                and state.get('observation_window_available')):
            return '已保存部分记录：Boss 提前不可读后手动停止，结束和击杀未验证'
        if reason=='wait_for_pull_timeout':return '采集失败：等待开战超时（2 分钟未开战）'
        if reason in ('safety_cap','combat_safety_cap','joint_hard_safety_cap'):return '采集失败：达到时长上限；现有记录已保存'
        if reason.startswith('ui_heartbeat_'):return '采集失败：界面连接中断；现有记录已保存'
        if reason=='agent_stopped':return '采集失败：采集通道提前停止；现有记录已保存'
        if reason=='target_unavailable_not_verified_death':return '采集失败：Boss 目标提前不可读；现有记录已保存'
        if reason=='boss_boundary_failed':return '采集失败：战斗边界观测失败；现有记录已保存'
        if state.get('combat_window_verified') is False and not state.get('partial_observation'):
            return '采集失败：未识别到有效战斗区间；原始日志已保留'
        if state.get('boundary_error'):return '采集失败：战斗观测中断（'+failure_reason(state['boundary_error'])+'）；现有记录已保存'
        settlement=state.get('settlement_channel') or {}
        if settlement.get('error'):
            return '采集失败：结算通道异常（'+failure_reason(settlement['error'])+'）；其他已采记录已保留'
        damage=state.get('damage_channel') or {}
        if damage.get('error') or damage.get('failed'):
            return '采集失败：伤害通道异常（'+failure_reason(damage.get('error') or damage.get('reason'))+'）；现有记录已保存'
        damage_stop=damage.get('agent_stop') or {}
        if damage_stop.get('reason') in ('record_budget','decode_budget'):
            return '采集失败：伤害记录达到安全上限；现有记录已保存'
        return '采集成功'
    if kind=='stopping':return '正在保存，请稍候'
    if state.get('settlement_wait'):return '等待结算并自动保存（最多等待90秒）'
    phase=state.get('encounter_phase')
    if phase=='waiting_for_pull':return '采集就绪，等待开战'
    if phase=='target_unavailable':return 'Boss 暂不可读，等待结算或手动保存'
    if phase=='boss_death_observed':return '战斗结束，正在保存'
    if kind=='preparing':return '正在准备采集，请稍候'
    if kind=='recording':
        if state.get('boundary_warning'):return '正在采集；目标观测异常：'+failure_reason(state['boundary_warning'])
        return '正在采集'
    return '未开始采集'
