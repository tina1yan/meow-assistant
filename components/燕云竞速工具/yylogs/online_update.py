"""Verify and download Windows Packet installers from the release channel."""
import base64
import ctypes
from dataclasses import dataclass
from enum import IntEnum
import hashlib
from http.client import HTTPException, IncompleteRead
import json
from pathlib import Path
import re
from ssl import SSLEOFError
import tempfile
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request

SCHEMA = 'yylogs.packet-update/2'
BUILD_REVISION = 1
UPDATE_PROTOCOL = 2
RELEASE_TAG = 'yylogs'
MANIFEST_ASSET = 'YYLOGS_Packet_Update.json'
WEBSITE_DOWNLOAD_CONFIG = 'https://yylogs.lzh666.icu/downloads.json'
GITHUB_ASSET_HOSTS = frozenset(('release-assets.githubusercontent.com', 'objects.githubusercontent.com'))
MAX_INSTALLER_BYTES = 768 * 1024 * 1024
BLOCK_BYTES = 256 * 1024
DOWNLOAD_DEADLINE = 1800
DELTA_SCHEMA = 'yylogs.packet-delta/2'
MAX_MANIFEST_BYTES = 16384


class DownloadRoute(IntEnum):
    WEBSITE = 3


@dataclass(frozen=True)
class UpdateBuild:
    version: str
    revision: int

    def __post_init__(self):
        if (not isinstance(self.version, str)
                or not re.fullmatch(r'(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){1,3}', self.version)
                or type(self.revision) is not int or not 1 <= self.revision <= 99999):
            raise ValueError('更新版本或修订号无效')

    def __gt__(self, other):
        return self._order() > other._order()

    def _order(self):
        version = tuple(map(int, self.version.split('.')))
        return version + (0,) * (4 - len(version)) + (self.revision,)


def valid_asset(asset, prefix, version, ext):
    return isinstance(asset, str) and bool(re.fullmatch(
        re.escape(f'YYLOGS_Packet_{prefix}_{version}_') + r'[A-Za-z0-9._-]{1,100}' + re.escape(ext), asset))


class UpdateCancelled(Exception):
    pass


@dataclass(frozen=True)
class InstallerRelease:
    version: str
    revision: int
    tag: str
    asset: str
    size: int
    sha256: str
    delta: 'DeltaRelease | None' = None
    manifest: dict | None = None

    @property
    def build(self):
        return UpdateBuild(self.version, self.revision)

    def signed_bytes(self):
        fields = (SCHEMA, 'packet', self.version, str(self.revision), self.tag, self.asset, str(self.size), self.sha256)
        return ('\n'.join(fields) + '\n').encode('ascii')


@dataclass(frozen=True)
class DeltaRelease:
    base: UpdateBuild
    asset: str
    size: int
    sha256: str

    def signed_bytes(self, full):
        fields = (DELTA_SCHEMA, self.base.version, str(self.base.revision), self.asset, str(self.size), self.sha256)
        return full.signed_bytes() + ('\n'.join(fields) + '\n').encode('ascii')


def _read_delta(value, full, current, public_key):
    if not isinstance(value, dict):
        return None
    try:
        base = UpdateBuild(value.get('base_version'), value.get('base_revision'))
    except ValueError:
        return None
    asset, size, digest, signature = (value.get(k) for k in ('asset', 'size', 'sha256', 'signature'))
    if (base != current or not full.build > base or not valid_asset(asset, 'Delta', full.version, '.zip')
            or type(size) is not int or not 0 < size < full.size
            or not isinstance(digest, str) or not re.fullmatch(r'[a-f0-9]{64}', digest)
            or not isinstance(signature, str) or not re.fullmatch(r'[A-Za-z0-9+/]{512}', signature)):
        return None
    delta = DeltaRelease(base, asset, size, digest)
    try:
        _verify_signature(public_key, delta.signed_bytes(full), base64.b64decode(signature, validate=True))
    except ValueError:
        # The independently verified full installer remains an option.
        return None
    return delta


def read_manifest(value, *, current, public_key=None):
    if not isinstance(value, dict) or value.get('schema') != SCHEMA or value.get('edition') != 'packet':
        raise ValueError('更新清单格式有误')
    version, tag, asset = (value.get(field) for field in ('version', 'tag', 'asset'))
    revision, size, sha256, signature = (value.get(field) for field in ('revision', 'size', 'sha256', 'signature'))
    target = UpdateBuild(version, revision)
    for field, pattern in ((tag, r'[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}'),
                           (sha256, r'[a-f0-9]{64}'), (signature, r'[A-Za-z0-9+/]{512}')):
        if not isinstance(field, str) or not re.fullmatch(pattern, field):
            raise ValueError('更新清单字段有误')
    if (tag != RELEASE_TAG or not valid_asset(asset, 'Setup', version, '.exe')
            or type(size) is not int or not 0 < size <= MAX_INSTALLER_BYTES):
        raise ValueError('该安装包不适用于 战鉴 更新')
    release = InstallerRelease(version, revision, tag, asset, size, sha256)
    if public_key is None:
        from yylogs.update_public_key import RSA_PUBLIC_BLOB
        public_key = RSA_PUBLIC_BLOB
    _verify_signature(public_key, release.signed_bytes(), base64.b64decode(signature, validate=True))
    if not target > current:
        return None
    delta = _read_delta(value.get('delta'), release, current, public_key)
    return InstallerRelease(version, revision, tag, asset, size, sha256, delta, value if delta else None)


def _verify_signature(public_key, message, signature):
    """Use Windows CNG to verify RSA/PKCS1 SHA-256."""
    from ctypes import wintypes

    class Padding(ctypes.Structure):
        _fields_ = [('algorithm', wintypes.LPCWSTR)]

    dll = ctypes.WinDLL('bcrypt.dll', winmode=0x800)
    void, ulong, wide = ctypes.c_void_p, wintypes.ULONG, wintypes.LPCWSTR
    functions = {
        'BCryptOpenAlgorithmProvider': [ctypes.POINTER(void), wide, wide, ulong],
        'BCryptImportKeyPair': [void, void, wide, ctypes.POINTER(void), ctypes.c_char_p, ulong, ulong],
        'BCryptVerifySignature': [void, ctypes.POINTER(Padding), ctypes.c_char_p, ulong, ctypes.c_char_p, ulong, ulong],
        'BCryptDestroyKey': [void],
        'BCryptCloseAlgorithmProvider': [void, ulong],
    }
    for name, argtypes in functions.items():
        fn = getattr(dll, name)
        fn.argtypes, fn.restype = argtypes, ctypes.c_long
    provider, key = void(), void()
    if dll.BCryptOpenAlgorithmProvider(ctypes.byref(provider), 'RSA', None, 0):
        raise OSError('无法打开 Windows 更新验签服务')
    try:
        if dll.BCryptImportKeyPair(provider, None, 'RSAPUBLICBLOB', ctypes.byref(key), public_key, len(public_key), 0):
            raise OSError('无法加载更新公钥')
        digest = hashlib.sha256(message).digest()
        if dll.BCryptVerifySignature(key, ctypes.byref(Padding('SHA256')), digest, len(digest), signature, len(signature), 2):
            raise ValueError('更新清单签名验证失败')
    finally:
        if key.value:
            dll.BCryptDestroyKey(key)
        dll.BCryptCloseAlgorithmProvider(provider, 0)


def _check_response_url(url, source_url):
    parsed = urlsplit(url)
    source_host = urlsplit(source_url).hostname
    github_asset = source_host == 'github.com' and parsed.hostname in GITHUB_ASSET_HOSTS
    if (parsed.scheme != 'https' or parsed.username is not None or parsed.password is not None
            or parsed.port not in (None, 443) or not parsed.hostname
            or (parsed.hostname != source_host and not github_asset)):
        raise ValueError('下载跳转的地址无效')


def _open_download(request, timeout):
    from urllib.request import build_opener, HTTPRedirectHandler

    class ReleaseRedirect(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            _check_response_url(newurl, request.full_url)
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    return build_opener(ReleaseRedirect()).open(request, timeout=timeout)


def _website_asset_base(opener):
    request = Request(WEBSITE_DOWNLOAD_CONFIG, headers={'User-Agent': 'YYLOGS-Updater', 'Cache-Control': 'no-cache'})
    try:
        with opener(request, timeout=6) as response:
            _check_response_url(response.geturl(), WEBSITE_DOWNLOAD_CONFIG)
            data = response.read(MAX_MANIFEST_BYTES + 1)
        if len(data) > MAX_MANIFEST_BYTES:
            return None
        config = json.loads(data)
    except (OSError, HTTPException, ValueError):
        return None
    base = config.get('asset_base_url') if isinstance(config, dict) else None
    # A direct mirror directory, or a proxy prefix wrapping a GitHub Release directory.
    if not isinstance(base, str) or not re.fullmatch(
            r'https://[A-Za-z0-9.-]+(?::443)?/(?:'
            r'(?:[A-Za-z0-9._-]+/)*|https://github\.com/(?:[A-Za-z0-9._-]+/){2}'
            r'releases/download/[A-Za-z0-9._-]+/)', base):
        return None
    if any(part in ('.', '..') for part in urlsplit(base).path.split('/')):
        return None
    return base


def _configured_base(opener, cancelled):
    if cancelled():
        raise UpdateCancelled()
    base = _website_asset_base(opener)
    if cancelled():
        raise UpdateCancelled()
    if base is None:
        raise ValueError('无法读取官网更新线路配置')
    return base


def fetch_update(*, current, opener=_open_download, cancelled=lambda: False):
    url = _configured_base(opener, cancelled) + MANIFEST_ASSET
    try:
        with opener(Request(url, headers={'User-Agent': 'YYLOGS-Updater'}), timeout=8) as response:
            _check_response_url(response.geturl(), url)
            data = response.read(MAX_MANIFEST_BYTES + 1)
    except HTTPError as error:
        if error.code == 404:
            return None
        raise
    if len(data) > MAX_MANIFEST_BYTES:
        raise ValueError('更新清单过大')
    return read_manifest(json.loads(data), current=current)


def _download_route(release, url, stream, *, cancelled, progress, opener, deadline):
    if cancelled():
        raise UpdateCancelled()
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError('下载超时')
    offset = stream.tell()
    headers = {'User-Agent': 'YYLOGS-Updater', 'Accept-Encoding': 'identity'}
    if offset:
        headers['Range'] = f'bytes={offset}-'
    progress(offset)
    with opener(Request(url, headers=headers), timeout=min(10, remaining)) as response:
        _check_response_url(response.geturl(), url)
        if response.headers.get('Content-Encoding', 'identity').lower() != 'identity':
            raise ValueError('服务器返回了不支持的文件编码')
        if response.status == 200:
            start = 0
        elif offset and response.status == 206 and response.headers.get('Content-Range') == (
                f'bytes {offset}-{release.size - 1}/{release.size}'):
            start = offset
        else:
            raise ValueError('服务器返回的安装包续传范围不符')
        length = response.headers.get('Content-Length')
        if length is not None and int(length) != release.size - start:
            raise ValueError('服务器返回的安装包大小不符')
        if offset and not start:
            stream.seek(0)
            stream.truncate()
            progress(0)
        received = start
        while received < release.size:
            if cancelled():
                raise UpdateCancelled()
            if monotonic() >= deadline:
                raise TimeoutError('下载超时')
            data = response.read1(min(BLOCK_BYTES, release.size - received + 1))
            if not data:
                raise ConnectionError('下载连接提前结束')
            if received + len(data) > release.size:
                raise ValueError('安装包超出预定大小')
            stream.write(data)
            received += len(data)
            progress(received)


def download_installer(release, root, *, cancelled, progress, opener=_open_download):
    base = _configured_base(opener, cancelled)
    return _download_package(release, root, base, cancelled=cancelled, progress=progress, opener=opener)


def _download_package(release, root, base, *, cancelled, progress, opener):
    """Resume once on the configured route and promote only a verified file."""
    from shutil import disk_usage

    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,149}', release.asset):
        raise ValueError('更新文件名无效')
    url = base + release.asset
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    if disk_usage(root).free < release.size:
        raise OSError('可用磁盘空间不足')
    folder = Path(tempfile.mkdtemp(prefix='update-', dir=root))
    part = folder / 'download.part'
    installer = folder / ('delta.zip' if isinstance(release, DeltaRelease) else 'setup.exe')
    try:
        deadline = monotonic() + DOWNLOAD_DEADLINE
        with part.open('w+b') as stream:
            for attempt in range(2):
                try:
                    _download_route(release, url, stream, cancelled=cancelled,
                                    progress=lambda count: progress(DownloadRoute.WEBSITE, count),
                                    opener=opener, deadline=deadline)
                    break
                except HTTPError:
                    raise
                except (ConnectionError, TimeoutError, IncompleteRead, SSLEOFError, URLError):
                    if attempt or monotonic() >= deadline:
                        raise
            if cancelled():
                raise UpdateCancelled()
            stream.seek(0)
            if hashlib.file_digest(stream, 'sha256').hexdigest() != release.sha256:
                raise ValueError('安装包校验未通过')
        if cancelled():
            raise UpdateCancelled()
        part.replace(installer)
        return installer
    finally:
        if not installer.exists():
            part.unlink(missing_ok=True)
            folder.rmdir()


def remove_installer(path):
    path.unlink(missing_ok=True)
    path.parent.rmdir()


def download_update(release, app_root, cache, *, cancelled, progress, opener=_open_download):
    from yylogs.incremental_update import check_delta
    base = _configured_base(opener, cancelled)
    delta = release.delta
    if delta is not None:
        package = None
        try:
            package = _download_package(delta, cache, base, cancelled=cancelled, opener=opener,
                                        progress=lambda route, count: progress(delta, route, count))
            check_delta(package, app_root, delta.base, release.build)
            if cancelled():
                raise UpdateCancelled()
            return package
        except UpdateCancelled:
            if package is not None:
                remove_installer(package)
            raise
        except (OSError, ValueError, HTTPException):
            if package is not None:
                remove_installer(package)
    return _download_package(release, cache, base, cancelled=cancelled, opener=opener,
                             progress=lambda route, count: progress(release, route, count))


def installed_packet_executable(backend):
    import sys
    from yylogs.runtime_paths import install_root
    if backend != 'packet' or not getattr(sys, 'frozen', False) or sys.platform != 'win32':
        return None
    root = install_root()
    executable = Path(sys.executable).resolve()
    if root and executable.name.lower() == 'yylogs.exe' and any(root.glob('unins[0-9][0-9][0-9].exe')):
        return executable
    return None


def hold_packet_install_mutex():
    """Keep Inno Setup from overwriting any running Packet installation."""
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32.dll', use_last_error=True, winmode=0x800)
    create_mutex = kernel.CreateMutexW
    create_mutex.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    create_mutex.restype = wintypes.HANDLE
    ctypes.set_last_error(0)
    handle = create_mutex(None, False, r'Local\YYLOGS.Packet.Running')
    if not handle:
        raise OSError('无法创建 战鉴 安装保护锁')
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel.CloseHandle(handle)
        return None
    # Windows releases the handle when the application process exits.
    return handle


# The handoff waits outside YYLOGS so the one-file executable can fully exit.
# Dynamic arguments are passed as environment values, never executable script text.
_INSTALL_SCRIPT = r'''
$ErrorActionPreference = 'Stop'
$setup = $env:YYLOGS_UPDATE_SETUP
$app = $env:YYLOGS_UPDATE_APP
$appDir = [IO.Path]::GetDirectoryName($app)
$helper = $env:YYLOGS_UPDATE_HELPER
$file = $null
try {
    foreach ($idText in @($env:YYLOGS_UPDATE_PID, $env:YYLOGS_UPDATE_PARENT_PID)) {
        $proc = Get-Process -Id ([int]$idText) -ErrorAction SilentlyContinue
        if ($proc -and $proc.Path -eq $app -and -not $proc.WaitForExit(45000)) {
            throw '战鉴 did not exit in time.'
        }
    }
    if ($helper) {
        $env:PYINSTALLER_RESET_ENVIRONMENT = '1'
        $result = Start-Process -FilePath $helper -ArgumentList '--yylogs-apply-delta' -WorkingDirectory ([IO.Path]::GetDirectoryName($setup)) -Wait -PassThru
        if ($result.ExitCode -ne 0) {
            if ($result.ExitCode -eq 3 -and -not [IO.File]::Exists([IO.Path]::Combine($appDir, '.yylogs-update-pending'))) {
                Start-Process -FilePath $app -WorkingDirectory $appDir
            }
            throw ('Incremental update could not complete (code ' + $result.ExitCode + ').')
        }
    } else {
    $file = [IO.File]::Open($setup, 'Open', 'Read', 'Read')
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try { $digest = [BitConverter]::ToString($sha.ComputeHash($file)).Replace('-', '') }
    finally { $sha.Dispose() }
    if ($digest -ne $env:YYLOGS_UPDATE_SHA256) {
        throw 'Installer hash verification failed.'
    }
    $installArgs = '/SILENT /NORESTART /NOCLOSEAPPLICATIONS /DIR="' + $appDir + '"'
    $result = Start-Process -FilePath $setup -ArgumentList $installArgs -WorkingDirectory ([IO.Path]::GetDirectoryName($setup)) -Wait -PassThru
    if ($result.ExitCode -ne 0) { throw ('Installer exit code: ' + $result.ExitCode) }
    }
    $env:PYINSTALLER_RESET_ENVIRONMENT = '1'
    Start-Process -FilePath $app -WorkingDirectory $appDir
} catch {
    Add-Type -AssemblyName PresentationFramework
    [void][System.Windows.MessageBox]::Show(
        '战鉴 could not finish the update. Close other 战鉴 windows and try again, or use the manual installer.' + "`n" + $_.Exception.Message,
        '战鉴 Update')
} finally {
    if ($file) { $file.Dispose() }
    Remove-Item -LiteralPath $setup -Force -ErrorAction SilentlyContinue
    if ($helper) {
        Remove-Item -LiteralPath $helper -Force -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath $env:YYLOGS_UPDATE_MANIFEST -Force -ErrorAction SilentlyContinue
    }
    try { [IO.Directory]::Delete([IO.Path]::GetDirectoryName($setup)) } catch {}
}
'''


def launch_installer_after_exit(installer, app, release):
    import os
    import shutil
    import subprocess
    system = Path(os.environ['SystemRoot']) / 'System32'
    shell = system / 'WindowsPowerShell/v1.0/powershell.exe'
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(('_PYI_', 'YYLOGS_UPDATE_')) and key.upper() != 'PSMODULEPATH'}
    env.update(YYLOGS_UPDATE_SETUP=str(installer), YYLOGS_UPDATE_APP=str(app),
               YYLOGS_UPDATE_PID=str(os.getpid()), YYLOGS_UPDATE_PARENT_PID=str(os.getppid()),
               YYLOGS_UPDATE_SHA256=release.sha256)
    sidecars = []
    try:
        if installer.suffix == '.zip':
            helper, manifest = installer.parent / 'update-worker.exe', installer.parent / 'release.json'
            sidecars = [helper, manifest]
            with helper.open('xb') as output, app.open('rb') as source:
                shutil.copyfileobj(source, output)
            with manifest.open('x', encoding='utf-8') as output:
                json.dump(release.manifest, output)
            env.update(YYLOGS_UPDATE_HELPER=str(helper), YYLOGS_UPDATE_MANIFEST=str(manifest))
        encoded = base64.b64encode(_INSTALL_SCRIPT.encode('utf-16le')).decode('ascii')
        # A frozen one-file build changes the DLL search path. Do not propagate it.
        ctypes.windll.kernel32.SetDllDirectoryW(None)
        subprocess.Popen([str(shell), '-NoLogo', '-NoProfile', '-NonInteractive', '-EncodedCommand', encoded],
                         cwd=system, env=env, creationflags=subprocess.CREATE_NO_WINDOW,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        for path in sidecars:
            path.unlink(missing_ok=True)
        raise


def run_delta_worker():
    import os
    import sys
    from yylogs.incremental_update import apply_delta, digest, installed_build, RollbackFailed, _read_json_file
    try:
        app = Path(os.environ['YYLOGS_UPDATE_APP']).resolve(strict=True)
        package = Path(os.environ['YYLOGS_UPDATE_SETUP']).resolve(strict=True)
        manifest = Path(os.environ['YYLOGS_UPDATE_MANIFEST']).resolve(strict=True)
        if (not getattr(sys, 'frozen', False) or Path(sys.executable).resolve().parent != package.parent
                or manifest.parent != package.parent or app.parent == package.parent or app.name.lower() != 'yylogs.exe'
                or not any(app.parent.glob('unins[0-9][0-9][0-9].exe'))):
            return 3
        if not hold_packet_install_mutex():
            return 5
        base = installed_build(app.parent)
        release = read_manifest(_read_json_file(manifest, MAX_MANIFEST_BYTES), current=base)
        delta = release.delta if release else None
        if (delta is None or package.stat().st_size != delta.size or digest(package) != delta.sha256):
            return 3
        def check_runtime(root, rows):
            if any(row['path'].startswith('runtime/packet/') for row in rows):
                from yylogs.capture_backends import check_packet_runtime
                check_packet_runtime(root / 'runtime/packet', verify_hashes=True)

        apply_delta(package, app.parent, base, release.build, postcheck=check_runtime)
        return 0
    except RollbackFailed:
        return 4
    except Exception:
        return 3
