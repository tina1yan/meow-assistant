"""Elevated, explicitly started LQ capture worker. Never imports a Hook collector."""
import argparse
import ctypes
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from yylogs.manual_recording import atomic_json, read_json, process_identity
from yylogs.capture_backends import check_packet_runtime
from yylogs.npcap_dependency import require_npcap


class StatusPublicationUnavailable(OSError):
    """Local status remained blocked; not a game-process permission failure."""


class StatusPublisher:
    def __init__(self, path, *, grace_seconds=5.0):
        self.path = Path(path)
        self.grace_seconds = grace_seconds
        self.blocked_since = None
        self.last_error = None

    def publish(self, value, *, now=None):
        now = time.monotonic() if now is None else now
        try:
            atomic_json(self.path, value)
        except OSError as exc:
            if getattr(exc, 'winerror', None) not in (5, 32, 33):
                raise
            self.last_error = str(exc)
            if self.blocked_since is None:
                self.blocked_since = now
            if (value.get('state') in ('preparing', 'recording')
                    and now - self.blocked_since < self.grace_seconds):
                return False
            raise StatusPublicationUnavailable(
                '本地采集状态文件持续无法写入；已保留原始日志，请检查记录目录权限或文件占用') from exc
        self.blocked_since = None
        return True


class ServiceStatusUnavailable(OSError):
    """A public status file stayed unreadable beyond a bounded retry window."""


class ServiceStatusReader:
    def __init__(self, path, *, grace_seconds=5.0):
        self.path = Path(path)
        self.grace_seconds = grace_seconds
        self.blocked_since = None
        self.last_error = None

    def read(self, *, now=None):
        now = time.monotonic() if now is None else now
        try:
            value = read_json(self.path)
        except OSError as exc:
            # Windows atomic replacement can deny opening a delete-pending file.
            # This applies only to the derived service status, never identity,
            # stop markers, safety checks, or the capture evidence ledgers.
            if not (isinstance(exc, PermissionError) or getattr(exc, 'winerror', None) in (5, 32, 33)):
                raise
            self.last_error = str(exc)
            if self.blocked_since is None:
                self.blocked_since = now
            if now - self.blocked_since >= self.grace_seconds:
                raise ServiceStatusUnavailable('本地采集状态文件持续无法读取超过5秒；已停止采集，原始数据和已保存记录保留') from exc
            return None
        if value is not None and not isinstance(value, dict):
            raise ValueError('抓包服务状态不是对象')
        self.blocked_since = None
        self.last_error = None
        return value or {}


def select_game(rows, pid=0):
    if type(pid) is not int or not 0 <= pid <= 2147483647:
        raise ValueError('游戏 PID 无效，请填写任务管理器中的进程 PID')
    rows = rows if isinstance(rows, list) else [rows]
    rows = [row for row in rows if isinstance(row, dict)]
    selected = [row for row in rows if row.get('pid') == pid] if pid else rows
    if not selected:
        raise ValueError(f'未找到 PID {pid} 的进程，请确认游戏仍在运行且 PID 正确' if pid else
                         '未找到 yysls.exe / wwm.exe；游戏程序改名后请在采集中心填写游戏 PID')
    if len(selected) != 1:
        raise ValueError('检测到多个游戏进程，请在采集中心填写所选游戏 PID')
    row = selected[0]
    if row.get('accessible') is not True:
        raise ValueError(f'无法读取 PID {row.get("pid")} 的进程信息，请确认管理员授权和进程访问权限')
    if type(row.get('pid')) is not int or row['pid'] <= 0 or not row.get('startedAt') or not row.get('path'):
        raise ValueError('游戏进程身份不完整')
    return row


def game_process_command(runtime, pid=0):
    if type(pid) is not int or not 0 <= pid <= 2147483647:
        raise ValueError('游戏 PID 无效，请填写任务管理器中的进程 PID')
    command = ['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass',
               '-File', str(runtime / 'tools/list-game-processes.ps1')]
    if pid:
        command += ['-GameProcessId', str(pid)]
    return command


def stop_service(child, stop_file=None):
    if child is None or child.poll() is not None:
        return True
    if stop_file is not None:
        # A dedicated stop marker also works when inherited Windows stdin is
        # unavailable. The service and pipeline both poll their own marker.
        marker = Path(stop_file)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.touch()
    try:
        child.stdin.write(b'stop\n')
        child.stdin.flush()
    except (BrokenPipeError, OSError, ValueError):
        pass
    try:
        child.wait(timeout=25)
    except subprocess.TimeoutExpired:
        # Only the worker-owned service and its helper descendants, never the game.
        subprocess.run(['taskkill.exe', '/PID', str(child.pid), '/T', '/F'],
                       creationflags=subprocess.CREATE_NO_WINDOW, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=10)
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            return False
    return child.poll() is not None


def run(folder):
    folder = Path(folder).resolve()
    request = read_json(folder / 'request.json') or {}
    from yylogs.packet_round_saver import SESSION_SECONDS, SESSION_BYTES
    continuous = request.get('continuous_rounds', False)
    choice_enabled = continuous and type(request.get('auto_save_rounds')) is bool
    if (request.get('schema') != 'yylogs.packet-capture/1'
            or request.get('session_id') != folder.name or request.get('initiated_by_user') is not True
            or request.get('hook_fallback') is not False or request.get('mode') != 'pve'
            or type(request.get('maximum_seconds')) is not int
            or type(continuous) is not bool
            or ('auto_save_rounds' in request and not choice_enabled)
            or not 1 <= request['maximum_seconds'] <= (SESSION_SECONDS if continuous else 600)):
        raise ValueError('无效的手动抓包请求')
    child = None
    job = None
    clean = True
    reason = 'operator_requested'
    error = None
    imported = []
    timings = {}
    round_saver = None
    round_status = {}
    final_choices = {}
    final_discovery = None
    stop_saved_choice = False
    pending_from_other_session = None
    stopped_by_user = False
    service_reader = ServiceStatusReader(folder / 'packet/service.json')
    status_publisher = StatusPublisher(folder / 'controller_status.json')
    def publish(state, **detail):
        return status_publisher.publish({
            'state': state, 'backend': 'packet', 'folder': str(folder), **detail})
    def retire_previous_choice(status):
        nonlocal pending_from_other_session
        if not pending_from_other_session:
            return
        from yylogs.packet_records import timestamp
        from yylogs.packet_round_choice import PENDING, round_key
        latest = round_key(status.get('latest_round_key'))
        previous = pending_from_other_session[1]['key']
        try:
            if latest and timestamp(latest[2]) > timestamp(previous[2]):
                atomic_json(folder.parents[1] / PENDING, {})
                pending_from_other_session = None
        except (OSError, ValueError, TypeError, AttributeError, OverflowError):
            pass  # Retry without interrupting collection.
    try:
        # Must precede process enumeration, connection discovery and all memory reads.
        if os.name != 'nt' or not ctypes.windll.shell32.IsUserAnAdmin():
            raise ValueError('抓包采集必须通过 Windows 管理员授权启动')
        identity = process_identity(os.getpid())
        atomic_json(folder / 'worker_identity.json', {**identity, 'session_id': folder.name})
        if (folder / 'stop.request').exists():
            raise ValueError('开始前已取消采集')
        require_npcap()
        initialization_started = time.monotonic()
        publish('preparing',message='正在校验抓包组件')
        runtime = check_packet_runtime(request['runtime'], verify_hashes=True)
        if continuous and not (runtime/'tools/battle-checkpoint.cjs').is_file():
            raise ValueError('抓包组件缺少连续战斗保存功能，请使用完整新版目录')
        timings['runtime_verification_seconds'] = time.monotonic()-initialization_started
        publish('preparing',message='正在绑定游戏连接')
        creationflags = subprocess.CREATE_NO_WINDOW
        output = subprocess.run(game_process_command(runtime, request.get('game_pid', 0)), capture_output=True,
            creationflags=creationflags, timeout=20, check=True)
        selected = select_game(json.loads(output.stdout.decode('utf-8-sig')), request.get('game_pid', 0))
        binding = folder / 'packet-binding.private.json'
        atomic_json(binding, {'pid': selected['pid'], 'startedAt': selected['startedAt'], 'path': selected['path']})
        log = (folder / 'packet-worker.log').open('xb')
        try:
            from yylogs.packet_job import CollectorJob
            job=CollectorJob()
            worker_environment=dict(os.environ)
            if request.get('fanhua_diagnostic') is True:
                worker_environment['YYLOGS_FANHUA_DIAGNOSTIC']='1'
            child = subprocess.Popen([sys.executable,str(ROOT/'scripts/run_yylogs_packet_service.py'),
                '--runtime',str(runtime), '--data', str(folder / 'packet'),
                '--binding', str(binding), '--identity-cache',
                str(folder.parents[1] / 'packet-identity-cache.json')], cwd=runtime, creationflags=creationflags,
                stdin=subprocess.PIPE, stdout=log, stderr=log, env=worker_environment)
            clean = False
            job.assign(child)
            child.stdin.write(b'go\n');child.stdin.flush()
            started = time.monotonic()
            from yylogs.packet_auto_save import PacketAutoSave
            auto_save = PacketAutoSave(folder)
            if continuous:
                from yylogs.packet_round_saver import PacketRoundSaver
                choice = {'auto_save':request['auto_save_rounds']} if choice_enabled else {}
                round_saver = PacketRoundSaver(folder, folder.parents[1]/'yylogs_imported/battles', **choice)
                if choice_enabled:
                    from yylogs.packet_round_choice import deferred_round
                    pending_from_other_session = deferred_round(folder.parents[1])
            ready_reported = False
            checked_bytes_at = started - 10
            while child.poll() is None:
                if (folder / 'stop.request').exists():
                    stopped_by_user = True
                    if choice_enabled:
                        round_status = round_saver.poll()
                    break
                if time.monotonic()-started >= request['maximum_seconds']:
                    reason = 'packet_safety_cap'
                    break
                if continuous and time.monotonic()-checked_bytes_at>=10:
                    from yylogs.packet_round_saver import capture_bytes
                    checked_bytes_at = time.monotonic()
                    if capture_bytes(folder)>=SESSION_BYTES:
                        reason = 'packet_storage_cap'
                        break
                heartbeat = folder / 'ui.heartbeat'
                if not heartbeat.exists() or time.time()-heartbeat.stat().st_mtime > 20:
                    reason = 'ui_heartbeat_lost'
                    break
                service = service_reader.read()
                status_pending = service is None
                service = service or {}
                ready = service.get('message') == '采集已就绪'
                if ready and not ready_reported:
                    timings['initialization_seconds'] = time.monotonic()-initialization_started
                    ready_reported = True
                if continuous:
                    round_status = round_saver.poll()
                    retire_previous_choice(round_status)
                else:
                    saving = auto_save.poll()
                    if saving['ready']:
                        reason = 'packet_battle_ended_auto_save'
                        timings['auto_save_tail_seconds'] = saving['wait_seconds']
                        break
                    round_status = {'auto_save_pending':saving['pending']}
                publish('recording' if ready or status_pending and ready_reported else 'preparing',
                        encounter_phase='packet_status_pending' if status_pending else 'packet_ready' if ready else 'packet_preparing',
                        message=('采集继续 · 状态文件暂时被占用' if ready_reported else '准备中 · 状态文件暂时被占用')
                                if status_pending else service.get('message', '正在准备抓包采集'),
                        detail='服务仍在运行，正在重试读取本地状态。' if status_pending else service.get('detail', ''),
                        service_status_pending=status_pending, armed_verified=ready,
                        service_status_code=service.get('statusCode'),
                        discovery_diagnostic=service.get('discoveryDiagnostic'),
                        continuous_rounds=continuous, **round_status)
                time.sleep(.5)
            if child.poll() is not None and not (folder / 'stop.request').exists():
                reason = 'service_exited'
                final_service = service_reader.read() or {}
                reason = final_service.get('statusCode') or reason
                error = final_service.get('detail') or '抓包服务已退出'
                final_discovery = final_service.get('discoveryDiagnostic')
            publish('stopping',continuous_rounds=continuous,**round_status)
            stopped_at = time.monotonic()
            clean = stop_service(child, folder / 'packet/stop') and job.finish()
            timings['stop_seconds'] = time.monotonic() - stopped_at
        finally:
            if child is not None and child.poll() is None:
                clean = stop_service(child, folder / 'packet/stop') and job.finish()
            log.close()
        # Publication/import is offline, after capture has stopped. No private
        # cipher, transport dump or connection state enters a battle bundle.
        if clean:
            from yylogs.packet_records import import_packet_sessions
            import_started = time.monotonic()
            if round_saver:
                round_saver.close()
                imported = round_saver.record_ids
                if choice_enabled:
                    final_choices = round_saver.finish_choices()
            options = {'exclude_battles':round_saver.saved_paths if round_saver else ()}
            if choice_enabled:
                options = round_saver.stop_import_options(stopped_by_user=stopped_by_user)
            remaining = import_packet_sessions(folder / 'packet', folder.parents[1] / 'yylogs_imported/battles',
                                               **options)
            if final_choices.get('deferred_round_choice') and remaining:
                deferred = final_choices['deferred_round_choice']
                path = Path(deferred['key'][0]).parent/'battles'/deferred['battle']/'battle.json'
                only = options.get('only_battles')
                stop_saved_choice = path not in options['exclude_battles'] and (only is None or path in only)
            imported = list(dict.fromkeys([*imported,*remaining]))
            timings['import_seconds'] = time.monotonic() - import_started
    except Exception as exc:
        reason = ('service_status_unreadable' if isinstance(exc, ServiceStatusUnavailable)
                  else 'status_publication_unavailable' if isinstance(exc, StatusPublicationUnavailable) else 'worker_error')
        error = str(exc)
    finally:
        try:
            if child is not None and child.poll() is None:
                clean = stop_service(child, folder / 'packet/stop') and (job.finish() if job else False)
            if job:clean=job.finish() and clean
        except Exception as exc:
            clean=False;error=error or ('抓包子进程清理未确认：'+str(exc))
        finally:
            if job:job.close()
            if child and child.stdin:child.stdin.close()
            if round_saver:
                round_saver.close()
                imported = list(dict.fromkeys([*round_saver.record_ids,*imported]))
                if clean and choice_enabled and not final_choices:
                    final_choices = round_saver.finish_choices()
        saved_rounds = getattr(round_saver, 'saved', ()) if round_saver else ()
        saved_count = len(saved_rounds) if isinstance(saved_rounds, list) else 0
        manual_selection = choice_enabled and (
            request['auto_save_rounds'] is False or (round_saver is not None and round_saver.manual_used))
        # Keep the verified, ended round actionable after a disconnect, but
        # don't offer the same round again if Stop & Save already published it.
        deferred = final_choices.get('deferred_round_choice')
        if deferred:
            path = Path(deferred['key'][0]).parent/'battles'/deferred['battle']/'battle.json'
            if not manual_selection or not path.is_file() or stop_saved_choice:
                final_choices['deferred_round_choice'] = None
        handled = bool(imported or saved_count or (manual_selection and error is None and clean))
        deleted_count = max(0, saved_count - len(imported))
        result = {'schema': 'yylogs.packet-result/1', 'backend': 'packet',
                  'status': 'saved' if handled else 'failed', 'cleanup_verified': clean,
                  'hook_mounted': False, 'game_memory_written': False,
                  'host_stop_reason': reason, 'error': error, 'record_ids': imported,
                  'discovery_diagnostic': final_discovery,
                  'deleted_record_count': deleted_count,
                  'continuous_rounds':continuous,
                  'manual_round_selection': manual_selection,
                  'timings': timings,
                  'service_status_read_error': service_reader.last_error,
                  'status_publication_error': status_publisher.last_error,
                  'finished_at': datetime.now().astimezone().isoformat(),
                  **final_choices}
        atomic_json(folder / 'packet_capture_result.json', result)
        if clean and choice_enabled:
            try:
                from yylogs.packet_round_choice import PENDING
                if final_choices.get('deferred_round_choice'):
                    atomic_json(folder.parents[1] / PENDING, {'session':folder.name})
                else:
                    retire_previous_choice(final_choices)
            except OSError:
                # In this UI the durable session result remains actionable.
                pass
        if handled:
            atomic_json(folder / 'packet_records.json', {'record_ids': imported})
        try:
            publish('cleanup_unverified' if not clean else 'saved' if handled else 'failed',
                    cleanup_verified=clean, error=error or (None if handled else '未收到具有战斗边界的副本记录'),
                    manual_round_selection=manual_selection,
                    host_stop_reason=reason, record_ids=imported, deleted_record_count=deleted_count,
                    discovery_diagnostic=final_discovery,
                    **final_choices)
        except StatusPublicationUnavailable as exc:
            # The durable result is already present. A locked derived status
            # file must not turn cleanup into an unhandled worker exception.
            error = error or str(exc)
            result['error'] = error
            result['status_publication_error'] = status_publisher.last_error
            if reason == 'operator_requested':
                result['host_stop_reason'] = 'status_publication_unavailable'
            atomic_json(folder / 'packet_capture_result.json', result)
    return 0 if clean and handled and error is None else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--session', required=True)
    raise SystemExit(run(parser.parse_args().session))
