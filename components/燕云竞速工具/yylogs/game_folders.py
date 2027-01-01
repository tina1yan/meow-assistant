"""Locate installed client folders without querying or starting the game.

国服 yysls.exe 与国际服 wwm.exe 都在 Engine\\Binaries\\Win64r 或 Win64rh 下；
国服老包还会多一层 yysls_medium，国际服则常见 wwm_lite 或 Steam 的 Where Winds Meet。
"""
import os
from pathlib import Path


GAME_FOLDERS = ('Win64r', 'Win64rh')
GAME_EXES = ('yysls.exe', 'wwm.exe')
BINARIES_PATHS = (
    Path('Engine', 'Binaries'),
    Path('yysls_medium', 'Engine', 'Binaries'),
    Path('wwm_lite', 'Engine', 'Binaries'),
)
INSTALL_CHILD_NAMES = ('yysls_fast', 'yysls_medium', 'wwm_lite', 'Where Winds Meet',
                       'WhereWindsMeet')


def game_exe(folder, edition):
    """返回指定变体目录下的游戏程序：国服 yysls.exe 或国际服 wwm.exe。"""
    for name in GAME_EXES:
        path = Path(folder) / edition / name
        if path.is_file():
            return path
    return None


def has_client(folder, edition=None):
    editions = (edition,) if edition else GAME_FOLDERS
    return any(game_exe(folder, item) is not None for item in editions)


def game_binaries(selected):
    selected = Path(selected)
    if selected.is_file():
        selected = selected.parent
    candidates = [
        selected,
        selected.parent,
        selected / 'Binaries',
    ]
    for relative in BINARIES_PATHS:
        candidates.append(selected / relative)
    for child in INSTALL_CHILD_NAMES:
        candidates.append(selected / child / 'Engine' / 'Binaries')
        candidates.append(selected / child / 'yysls_medium' / 'Engine' / 'Binaries')
    seen = set()
    for folder in candidates:
        try:
            key = str(folder).casefold()
        except OSError:
            key = str(folder)
        if key in seen:
            continue
        seen.add(key)
        if folder.name.casefold() == 'binaries' and has_client(folder):
            return folder
    return None


def _known_roots(root):
    base = Path(root)
    roots = [
        base / 'yysls',
        base / 'yysls' / 'yysls_fast',
        base / '游戏' / 'yysls' / 'yysls_fast',
        base / 'wwm' / 'wwm_lite',
        base / '游戏' / 'wwm' / 'wwm_lite',
        base / 'Where Winds Meet',
        base / 'Steam' / 'steamapps' / 'common' / 'Where Winds Meet',
        base / 'SteamLibrary' / 'steamapps' / 'common' / 'Where Winds Meet',
        base / 'Program Files (x86)' / 'Steam' / 'steamapps' / 'common' / 'Where Winds Meet',
        base / 'Program Files' / 'Steam' / 'steamapps' / 'common' / 'Where Winds Meet',
    ]
    for child in ('yysls', '游戏'):
        base_child = base / child
        if base_child.is_dir():
            try:
                for entry in base_child.iterdir():
                    if entry.is_dir() and any(token in entry.name.casefold()
                                              for token in ('yysls', 'wwm', 'where winds')):
                        roots.append(entry)
            except OSError:
                pass
    return roots


def find_game_binaries():
    if os.name != 'nt':
        return None
    from ctypes import WinDLL

    windows = WinDLL('kernel32')
    drives = windows.GetLogicalDrives()
    for letter in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ':
        if not (drives & (1 << (ord(letter) - ord('A')))):
            continue
        root = letter + ':\\'
        if windows.GetDriveTypeW(root) != 3:  # Local fixed drive.
            continue
        for candidate in _known_roots(root):
            folder = game_binaries(candidate)
            if folder is not None:
                return folder
    return None