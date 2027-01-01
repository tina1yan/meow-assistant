"""Entry point for the local Windows desktop application."""
from pathlib import Path
import os
import sys
import logging
import logging.handlers
import ctypes
import json
import traceback

ROOT = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path[:0] = [str(ROOT), str(ROOT/'deps')]
for key in ['QT_PLUGIN_PATH', 'QT_QPA_PLATFORM_PLUGIN_PATH', 'QT_QPA_PLATFORM',
            'QML_IMPORT_PATH', 'QML2_IMPORT_PATH', 'QT_STYLE_OVERRIDE']:
    os.environ.pop(key, None)
os.environ['QT_PLUGIN_PATH'] = str(ROOT/'deps/PySide6/plugins')
os.environ['QT_QPA_PLATFORM_PLUGIN_PATH'] = str(ROOT/'deps/PySide6/plugins/platforms')
os.environ['QT_QPA_PLATFORM'] = 'offscreen' if '--self-test' in sys.argv else 'windows'
os.environ['QT_LOGGING_RULES'] = 'qt.qpa.*=false'
if hasattr(os,'add_dll_directory'):
    _handles=[os.add_dll_directory(str(p)) for p in (ROOT/'deps/PySide6',ROOT/'deps/shiboken6') if p.is_dir()]
from yylogs.runtime_paths import default_workspace,user_workspace
from capture.live_log import setup as setup_live_log
HOME = default_workspace()
HOME.mkdir(parents=True, exist_ok=True)
os.chdir(HOME)
handler = logging.handlers.RotatingFileHandler(HOME/'meow.log',maxBytes=524288,backupCount=2,encoding='utf-8')
logging.basicConfig(handlers=[handler],level=logging.WARNING,format='%(asctime)s %(levelname)s %(message)s')
setup_live_log(handler)

def record_error(etype, value, tb):
    # Keep stack locations for diagnosis without copying user content into logs.
    paths = ', '.join(f'{Path(f.filename).name}@{f.lineno}' for f in traceback.extract_tb(tb))
    logging.error('%s %s',etype.__name__,paths)

sys.excepthook=record_error

def main():
    from PySide6.QtCore import QLockFile,QTimer,Qt
    from PySide6.QtWidgets import QApplication
    from yylogs.icons import app_icon
    from yylogs.app import Window,apply_readable_default_font
    args=sys.argv[1:]
    check=args in (['--self-test'],['--self-test-windows'])
    migrating=args[:1]==['--migrate']
    layout=args in (['--migrate-layout'],['--capture-check'],['--layout-check'])
    if args and not (check or migrating or layout):return 64
    if migrating and not (len(args)==1 or (len(args)==3 and args[1]=='--previous-settings')):return 64
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('MeowAssistant.Desktop')
    lock=QLockFile(str(HOME/'instance.lock'))
    lock.setStaleLockTime(0)
    if not lock.tryLock(200):
        if args:return 72
        (HOME/'raise.request').touch()
        return 0
    if migrating:
        from yylogs.move_in import transfer
        previous=Path(args[2]) if len(args)>1 else None
        if previous is not None and not previous.is_absolute():return 64
        result=transfer(assistant=previous)
        return 10 if result['failed'] else 0
    if args==['--migrate-layout']:
        from capture.migrate import migrate_layout
        from yylogs.runtime_paths import install_root
        report=migrate_layout(install_root(), HOME)
        return 0 if report.get('deleted') is False else 10
    if args in (['--capture-check'],['--layout-check']):
        from capture.supervise import self_check
        from yylogs.runtime_paths import install_root
        info=self_check(install_root(), HOME)
        print(json.dumps(info, ensure_ascii=False))
        return 0 if info.get('ready') else 11
    app=QApplication(sys.argv[:1])
    app.setApplicationName('喵喵小助手')
    app.setOrganizationName('MeowAssistant')
    app.setApplicationVersion('1.2.3')
    app.setWindowIcon(app_icon())
    app.setStyle('Fusion')
    apply_readable_default_font(app)
    from capture.supervise import CaptureSupervisor
    supervisor=CaptureSupervisor(ROOT, user_workspace())
    if not check:
        try:supervisor.start()
        except OSError:pass
    win=Window(user_workspace(),close_to_tray=not check,capture_backend='packet',defer_initial_load=True,
               remember_overlays=not check)
    if check:
        win.setAttribute(Qt.WA_DontShowOnScreen)
        # No hotkeys or auxiliary windows in the installation smoke test.
        def verify():
            if win._startup_worker is not None:return
            timer.stop()
            if app_icon().isNull() or not (ROOT/'lens/MeowLens.exe').is_file():
                app.exit(73)
            else:
                win.request_quit()
        timer=QTimer()
        timer.timeout.connect(verify)
        timer.start(125)
        QTimer.singleShot(30000,lambda:app.exit(74))
    win.show()
    code=app.exec()
    supervisor.stop()
    lock.unlock()
    return code

if __name__=='__main__':
    try:
        rc=main()
    except Exception as exc:
        record_error(*sys.exc_info())
        if len(sys.argv)==1:
            message=f'无法打开喵喵小助手。请检查数据目录是否可用。\n{HOME}\n\n错误类型  {type(exc).__name__}'
            ctypes.windll.user32.MessageBoxW(None,message,'喵喵小助手',0x10)
        rc=71
    raise SystemExit(rc)
