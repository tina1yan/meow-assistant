"""Local installation checks only; never loads a DLL or starts a driver."""
from dataclasses import dataclass
from pathlib import Path
import os

# Official download verified on 2026-11-01; never mirror the installer in YYLOGS.
NPCAP_DOWNLOAD_URL = 'https://npcap.com/dist/npcap-1.90.exe'


@dataclass(frozen=True)
class NpcapStatus:
    state: str
    message: str
    detail: str = ''

    @property
    def ready(self):
        return self.state == 'installed'


def _service_start():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                           r'SYSTEM\CurrentControlSet\Services\npcap',
                           0, winreg.KEY_READ) as key:
            return winreg.QueryValueEx(key, 'Start')[0]
    except FileNotFoundError:
        return None


def npcap_status():
    if os.name != 'nt':
        return NpcapStatus('unsupported', 'Npcap 仅支持 Windows')
    system = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'System32'
    try:
        files = ('Npcap/wpcap.dll', 'Npcap/Packet.dll', 'drivers/npcap.sys')
        present = [bool((system / name).stat().st_size) if (system / name).is_file()
                   else False for name in files]
        start = _service_start()
        if not any(present) and start is None:
            return NpcapStatus('missing', '尚未安装 Npcap', '请下载安装程序，安装后重新检测。')
        if not all(present) or start is None:
            return NpcapStatus('incomplete', 'Npcap 安装不完整', '请重新安装 Npcap，然后重新检测。')
        if start == 4:
            return NpcapStatus('disabled', 'Npcap 驱动已禁用', '请修复或重新安装 Npcap，然后重新检测。')
        if type(start) is not int or start not in (0, 1, 2, 3):
            return NpcapStatus('incomplete', 'Npcap 服务配置无效', '请修复或重新安装 Npcap，然后重新检测。')
        return NpcapStatus('installed', 'Npcap 已安装')
    except OSError as exc:
        return NpcapStatus('error', '无法检测 Npcap', '请检查访问权限后重试。'+str(exc))


def require_npcap():
    status = npcap_status()
    if not status.ready:
        raise ValueError(status.message+'；'+status.detail)
