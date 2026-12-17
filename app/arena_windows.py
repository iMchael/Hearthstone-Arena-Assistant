"""Small Win32 desktop utilities used by the standalone overlay."""

from ctypes import Structure, WinDLL, addressof, byref, cast, create_unicode_buffer, sizeof
from ctypes.wintypes import BOOL, DWORD, HANDLE, HWND, LPARAM, LPCWSTR, LPVOID, MSG, UINT, WORD
import os
from pathlib import Path
import re
import winreg


user32 = WinDLL('user32', use_last_error=True)
user32.PeekMessageW.argtypes = (LPVOID, HWND, UINT, UINT, UINT)
user32.PeekMessageW.restype = BOOL
user32.TranslateMessage.argtypes = (LPVOID,)
user32.DispatchMessageW.argtypes = (LPVOID,)
user32.DispatchMessageW.restype = LPARAM
user32.MessageBoxW.argtypes = (HWND, LPCWSTR, LPCWSTR, UINT)


def pump_messages():
    message = MSG()
    while user32.PeekMessageW(byref(message), None, 0, 0, 1):
        user32.TranslateMessage(byref(message))
        user32.DispatchMessageW(byref(message))


def show_error(title, body):
    user32.MessageBoxW(None, body, title, 0x10)


def launch_hearthstone():
    """Ask the installed Battle.net client to launch Hearthstone (product WTCG)."""
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r'battlenet\shell\open\command') as key:
            command = winreg.QueryValueEx(key, '')[0]
    except OSError:
        command = ''

    # The registered command may already have protocol-handler arguments.
    registered = re.match(r'^\s*"?(.+?\.exe)(?:"|\s|$)', os.path.expandvars(command), re.IGNORECASE)
    candidates = [Path(registered[1])] if registered else []
    for variable in ('ProgramFiles(x86)', 'ProgramFiles'):
        if base := os.environ.get(variable):
            candidates.append(Path(base) / 'Battle.net' / 'Battle.net.exe')
    for executable in candidates:
        if executable.is_absolute() and executable.is_file():
            os.startfile(str(executable), 'open', '--exec="launch WTCG"', str(executable.parent))
            return
    raise OSError('找不到战网客户端。请先安装战网，再通过竞技场助手启动炉石。')


class _OpenFile(Structure):
    _fields_ = [('size', DWORD), ('owner', HWND), ('instance', HANDLE), ('filter', LPCWSTR),
                ('custom_filter', LPVOID), ('custom_capacity', DWORD), ('selected_filter', DWORD),
                ('path', LPVOID), ('capacity', DWORD), ('file_title', LPVOID), ('file_title_capacity', DWORD),
                ('initial_dir', LPCWSTR), ('title', LPCWSTR), ('flags', DWORD), ('file_offset', WORD),
                ('extension_offset', WORD), ('default_extension', LPCWSTR), ('data', LPARAM),
                ('hook', LPVOID), ('template', LPCWSTR), ('reserved', LPVOID),
                ('reserved_word', DWORD), ('extra_flags', DWORD)]


def pick_statistics_file():
    dialog = WinDLL('comdlg32', use_last_error=True)
    dialog.GetOpenFileNameW.argtypes = (LPVOID,)
    dialog.GetOpenFileNameW.restype = BOOL
    path = create_unicode_buffer(32768)
    types = create_unicode_buffer('统计表（Excel、CSV）\0*.xlsx;*.xls;*.csv\0'
                                 'Excel 工作簿\0*.xlsx;*.xls\0CSV 统计表\0*.csv\0\0')
    request = _OpenFile(size=sizeof(_OpenFile), filter=cast(types, LPCWSTR), selected_filter=1,
                        path=addressof(path), capacity=len(path), title='导入竞技场统计表',
                        flags=0x00080000 | 0x00001000 | 0x00000800 | 0x00000008)
    return path.value if dialog.GetOpenFileNameW(byref(request)) else None
