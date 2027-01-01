"""User-operated packet worker, sharing the cross-edition capture lock."""
from datetime import datetime
from pathlib import Path
import os
import time
from uuid import uuid4
from yylogs.manual_recording import ManualRecordingController, atomic_json, read_json
from yylogs.capture_backends import check_packet_runtime, packet_runtime
from yylogs.packet_round_choice import COMMAND, deferred_round, round_key, round_preferences, update_round_preference


class PacketRecordingController(ManualRecordingController):
    backend = 'packet'

    def __init__(self, workspace, launcher_factory=None):
        if launcher_factory is None:
            super().__init__(workspace)
        else:
            super().__init__(workspace, launcher_factory)
        self.game_pid = 0
        self.round_preferences = self.workspace / 'logs_research' if self.workspace else None
        preferences = round_preferences(self.round_preferences) if self.round_preferences is not None else {}
        self.auto_save_rounds = preferences.get('auto_save') is not False
        self._held_round = deferred_round(self.round_preferences) if self.round_preferences else None
        self._offline_round_action = None
        self._queued_round_action = None
        self._offline_notice = None
        self._offline_notice_until = 0
        self._offline_record_ids = ()
        self.fanhua_diagnostic = False

    def set_round_auto_save(self, enabled):
        if self.round_preferences is None:
            raise ValueError('未配置记录目录')
        update_round_preference(self.round_preferences, 'auto_save', enabled)
        self.auto_save_rounds = bool(enabled)

    def request_round_action(self, round_choice, action):
        key = round_key(round_choice.get('key'))
        battle = round_choice.get('battle')
        status = self.poll()
        if (not key
                or not isinstance(battle, str) or not battle
                or status.get('round_choice') != round_choice or action not in ('save', 'discard')
                or self._offline_round_action is not None):
            raise ValueError('待处理的战斗已变更，请重新确认')
        token = uuid4().hex
        if status.get('round_choice_offline') and self._held_round:
            if self.busy and self._new_pull_already_observed(key):
                self._held_round = None
                raise ValueError('下一场已经开战，上一场不再待保存')
            self._start_offline_action(self._held_round[0], round_choice, action, token)
        elif self.folder is not None and status.get('state') in ('recording', 'preparing'):
            atomic_json(self.folder / COMMAND, {'token':token, 'action':action, 'key':list(key), 'battle':battle,
                                               'requested_at_ms':time.time_ns() // 1_000_000})
            self._queued_round_action = self.folder, round_choice, action, token
        else:
            raise ValueError('待处理的战斗已变更，请重新确认')
        return token

    def _new_pull_already_observed(self, previous):
        """Close the gap between a new pull marker and the next worker tick."""
        from yylogs.packet_records import timestamp
        try:
            packet = self.folder.resolve() / 'packet'
            service = read_json(packet / 'service.json') or {}
            path = Path(service['latestPath'])
            capture = path.parent
            relative = capture.relative_to(packet / 'sessions')
            if len(relative.parts) != 2 or capture.resolve() != capture or capture.name != 'capture':
                return False
            marker = capture / 'latest-pull.json'
            if marker.is_symlink() or marker.is_junction():
                return False
            pull = read_json(marker) or {}
            start = pull.get('startObservedAt')
            return bool(start and timestamp(start) > timestamp(previous[2]))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
            return False

    def _start_offline_action(self, folder, choice, action, token):
        from concurrent.futures import ThreadPoolExecutor
        from yylogs.packet_round_choice import deferred_action
        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='packet-deferred-save')
        try:
            future = pool.submit(deferred_action, folder, choice, action, token)
        finally:
            pool.shutdown(wait=False)
        self._offline_round_action = folder, token, future
        self._offline_notice = None

    @property
    def round_action_running(self):
        return self._offline_round_action is not None

    def _lock_path(self):
        from yylogs.runtime_paths import install_root
        base=(Path(os.environ.get('LOCALAPPDATA',Path.home()/'AppData/Local'))/'战鉴'
              if install_root() else self.workspace)
        return base/'logs_research/manual_captures/active_session.json'

    def _release_lock(self):
        path=self._lock_path();lock=read_json(path)
        if lock and self.folder and lock.get('folder')==str(self.folder):path.unlink()

    def requirements(self):
        from yylogs.runtime_paths import capture_runtime, install_root
        if install_root():
            python, _ = capture_runtime(self.workspace)
        else:
            python = Path(self.workspace) / '.venv_yylogs/Scripts/python.exe'
        code_root = Path(__file__).resolve().parents[1]
        worker = code_root / 'scripts/run_yylogs_packet_capture.py'
        if install_root():
            worker = install_root() / 'scripts/run_yylogs_packet_capture.py'
        elif not python.is_file():
            python = code_root / '.venv_yylogs/Scripts/python.exe'
        if not python.is_file() or not worker.is_file():
            raise ValueError('缺少抓包工作进程或 Python 环境')
        # 工作进程会用同一个 python 去起 scripts\run_yylogs_packet_service.py，
        # 这个文件缺失时子进程一启动就退出，界面只会看到「抓包服务已退出」，
        # 先在这里点名，免得客户拿着笼统的报错来回试。
        if not (worker.parent / 'run_yylogs_packet_service.py').is_file():
            raise ValueError('安装不完整：缺少抓包服务脚本 scripts\\run_yylogs_packet_service.py，'
                             '请重新安装最新版本')
        check_packet_runtime(packet_runtime())
        return python, worker

    def start(self, mode, **unused):
        if self.round_action_running:
            raise ValueError('正在处理上一场战斗，请稍候')
        if self.busy or self.status['state'] in ('cleanup_unverified', 'worker_lost'):
            raise ValueError('当前采集尚未停止或清理，不能重复开始')
        if mode != 'pve':
            raise ValueError('当前仅支持副本 PVE 采集')
        from yylogs.npcap_dependency import require_npcap
        require_npcap()
        python, worker = self.requirements()
        base = self.workspace / 'logs_research/manual_captures'
        base.mkdir(parents=True, exist_ok=True)
        folder = base / (datetime.now().strftime('%Y%m%d_%H%M%S')+'_packet_'+uuid4().hex[:8])
        lock = self._lock_path()
        lock.parent.mkdir(parents=True,exist_ok=True)
        try:
            with lock.open('x', encoding='utf8') as stream:
                import json
                json.dump({'folder': str(folder), 'owner_ui_pid': os.getpid(), 'backend': 'packet'}, stream)
        except FileExistsError:
            # 切主题重建主窗时旧控制器未必来得及收尾，会留下同一进程 PID 的
            # 已结束会话锁；先按已完成会话回收一次，能回收就直接接着开。
            if not self.recover_completed_session():
                raise ValueError('已有 Hook 或抓包采集会话；请先停止并完成清理') from None
            self.folder = folder
            try:
                with lock.open('x', encoding='utf8') as stream:
                    import json
                    json.dump({'folder': str(folder), 'owner_ui_pid': os.getpid(), 'backend': 'packet'}, stream)
            except FileExistsError:
                raise ValueError('已有 Hook 或抓包采集会话；请先停止并完成清理') from None
        self.folder = folder
        self._offline_notice = None
        self.finalized = False
        self.launcher_dead_since = self.verification_error_since = None
        try:
            folder.mkdir()
            from yylogs.packet_round_saver import SESSION_SECONDS
            atomic_json(folder / 'request.json', {
                'schema': 'yylogs.packet-capture/1', 'backend': 'packet', 'mode': mode,
                'session_id': folder.name, 'game_pid': self.game_pid,
                'runtime': str(packet_runtime()), 'maximum_seconds': SESSION_SECONDS, 'continuous_rounds': True,
                'auto_save_rounds': self.auto_save_rounds,
                'initiated_by_user': True, 'requested_at': datetime.now().astimezone().isoformat(),
                'instrumentation_authorized': False, 'hook_fallback': False,
                **({'fanhua_diagnostic': True} if self.fanhua_diagnostic else {})})
            # Custom Buffs can be tracked even when the overlay is hidden. A
            # broken UI preference must never prevent a user-started capture.
            from yylogs.live_buff_monitor import BuffSelection
            try:
                selection = BuffSelection.load(self.workspace / 'logs_research/ui_preferences.json')
                if selection.custom_ids or selection.boss_watch_ids:
                    selection.write_capture_selection(folder)
            except (OSError, ValueError, TypeError, RecursionError):
                pass
            (folder / 'ui.heartbeat').touch()
            self.last_heartbeat = self.started_at = time.monotonic()
            self.launcher = self.launcher_factory()
            self.status = {'state': 'preparing', 'backend': 'packet', 'folder': str(folder)}
            self.launch_pending = True
            try:
                self.launcher.launch(python, worker, folder)
            finally:
                self.launch_pending = False
        except Exception as exc:
            if self.launcher is None or not getattr(self.launcher, 'launch_started', False):
                self.status = {'state': 'failed', 'backend': 'packet', 'error': str(exc),
                               'cleanup_verified': True, 'folder': str(folder)}
                self.finalized = True
                if folder.is_dir():atomic_json(folder / 'controller_status.json', self.status)
                self._release_lock()
            raise
        return folder

    def poll(self):
        status = {**super().poll(), 'backend': 'packet'}
        if self._offline_round_action is not None:
            folder, token, future = self._offline_round_action
            if future.done():
                self._offline_round_action = None
                try:
                    result = future.result()
                    self._offline_record_ids = tuple(result.get('record_ids') or ())
                    self._offline_notice = {'deferred_round_notice':result['deferred_round_notice'],
                                            'deferred_round_ack':token}
                    self._offline_notice_until = time.monotonic()+5
                    if self._held_round and self._held_round[0] == folder:
                        self._held_round = None
                    if folder == self.folder:
                        self.status = {**self.status, **result}
                        status = {**status, **result}
                except (OSError, ValueError, KeyError, TypeError, AttributeError):
                    self._offline_notice = {'round_save_error':'保存操作失败，请检查记录目录后重试',
                                            'deferred_round_ack':token}
                    self._offline_notice_until = time.monotonic()+20
        choice = status.get('deferred_round_choice')
        if (self.finalized and status.get('cleanup_verified') is True
                and isinstance(choice, dict) and round_key(choice.get('key'))):
            self._held_round = self.folder, choice
        if status.get('state') not in ('preparing','recording'):
            status.pop('round_choice', None)
        if self._held_round:
            from yylogs.packet_records import timestamp
            previous = round_key(self._held_round[1]['key'])
            latest = round_key(status.get('latest_round_key'))
            try:
                newer = latest and timestamp(latest[2]) > timestamp(previous[2])
            except (ValueError, TypeError, OverflowError):
                newer = False
            if newer or not (self._held_round[0]/'packet_capture_result.json').is_file():
                self._held_round = None
                self._offline_notice = None
        if self._queued_round_action is not None:
            folder, choice, action, token = self._queued_round_action
            if self.folder != folder or status.get('round_choice_ack') == token:
                self._queued_round_action = None
            elif self.finalized:
                self._queued_round_action = None
                if self._held_round == (folder, choice) and not self.round_action_running:
                    self._start_offline_action(folder, choice, action, token)
        if (self._held_round and not status.get('round_choice')
                and status.get('state') not in ('stopping','cleanup_unverified','worker_lost')):
            status.update(round_choice=self._held_round[1], round_choice_offline=True)
        if (self._offline_notice and time.monotonic() < self._offline_notice_until
                and (not status.get('round_choice') or status.get('round_choice_offline'))):
            status.update(self._offline_notice)
            if self._queued_round_action is None:
                status['round_choice_ack'] = status['deferred_round_ack']
        if self.round_action_running:
            status.update(deferred_round_saving=True)
        if self._offline_record_ids:
            status.update(deferred_record_ids=self._offline_record_ids)
        if self.finalized and status.get('record_ids'):
            status['rounds_saved_verified'] = True
        return status

    def recover_completed_session(self):
        # Unknown owners remain locked. Recovery never starts a collector.
        base = self.workspace / 'logs_research/manual_captures' if self.workspace else None
        lock = read_json(self._lock_path()) if base else None
        if not lock or lock.get('backend') != 'packet':
            return False
        folder = Path(lock['folder']).resolve()
        if folder.parent != base.resolve():
            return False
        status = read_json(folder / 'controller_status.json') or {}
        from yylogs.manual_recording import process_identity, published_worker_alive
        owner_absent = process_identity(lock['owner_ui_pid']) is None
        # 同进程重建（如切主题）时旧控制器已销毁，但 PID 还是当前进程；
        # 只有旧会话确认已收尾且 worker 已退出时，才把这个同 PID 的锁当残留回收。
        owner_same_pid = lock.get('owner_ui_pid') == os.getpid()
        worker_alive = published_worker_alive(folder)
        owner_allowed = owner_absent or owner_same_pid
        if not owner_allowed or worker_alive is True:
            return False
        # 上次启动在写入 request.json 之前就中断（只剩锁和空目录/空壳目录）：
        # 还没写请求就不可能启动过 worker，更不可能挂载采集，可直接回收锁。
        evidence = ('request.json', 'controller_status.json', 'worker.claim', 'worker_identity.json', 'packet')
        if not any((folder / name).exists() for name in evidence):
            self.folder = folder
            self.status = {'state': 'idle', 'backend': 'packet'}
            self.finalized = True
            self._release_lock()
            self.folder = None
            return True
        if worker_alive is not False:
            return False
        if owner_same_pid and not owner_absent:
            finished = status.get('state') in ('saved', 'failed') and status.get('cleanup_verified') is True
            if not finished:
                return False
        if status.get('state') not in ('saved', 'failed') or status.get('cleanup_verified') is not True:
            request = read_json(folder / 'request.json') or {}
            if (status.get('backend') != 'packet' or request.get('backend') != 'packet'
                    or request.get('instrumentation_authorized') is not False
                    or request.get('hook_fallback') is not False):
                return False
            # A dead packet worker cannot still own a capture. Preserve its
            # session data, but release the lock left by an interrupted UI.
            self.folder = folder
            self.status = {'state': 'idle', 'backend': 'packet'}
            self.finalized = True
            self._release_lock()
            return True
        self.folder, self.status, self.finalized = folder, status, True
        self._release_lock()
        return True
