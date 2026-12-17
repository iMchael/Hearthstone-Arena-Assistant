"""Read only visible pixels from the foreground Hearthstone client."""

from ctypes import Structure, WINFUNCTYPE, WinDLL, byref, c_short, create_unicode_buffer, c_int, c_void_p, sizeof
from ctypes.wintypes import BOOL, DWORD, HANDLE, HWND, LPARAM, POINT, RECT, UINT
from dataclasses import dataclass
from pathlib import PureWindowsPath
import time

from PIL import ImageChops, ImageGrab, ImageOps, ImageStat, Image


user32 = WinDLL('user32', use_last_error=True)
kernel32 = WinDLL('kernel32', use_last_error=True)
user32.GetForegroundWindow.restype = HWND
user32.GetWindowThreadProcessId.argtypes = (HWND, c_void_p)
user32.GetWindowThreadProcessId.restype = DWORD
user32.GetAncestor.argtypes = (HWND, UINT)
user32.GetAncestor.restype = HWND
user32.GetWindowRect.argtypes = (HWND, c_void_p)
user32.GetWindowRect.restype = BOOL
user32.GetCursorPos.argtypes = (c_void_p,)
user32.GetCursorPos.restype = BOOL
user32.GetAsyncKeyState.argtypes = (c_int,)
user32.GetAsyncKeyState.restype = c_short
user32.MonitorFromRect.argtypes = (c_void_p, DWORD)
user32.MonitorFromRect.restype = HANDLE
user32.GetMonitorInfoW.argtypes = (HANDLE, c_void_p)
user32.GetMonitorInfoW.restype = BOOL
user32.GetClientRect.argtypes = (HWND, c_void_p)
user32.GetClientRect.restype = BOOL
user32.ClientToScreen.argtypes = (HWND, c_void_p)
user32.ClientToScreen.restype = BOOL
user32.IsIconic.argtypes = (HWND,)
user32.IsIconic.restype = BOOL
user32.IsWindowVisible.argtypes = (HWND,)
user32.IsWindowVisible.restype = BOOL
user32.GetWindowPlacement.argtypes = (HWND, c_void_p)
user32.GetWindowPlacement.restype = BOOL
_EnumProc = WINFUNCTYPE(BOOL, HWND, LPARAM)
user32.EnumWindows.argtypes = (_EnumProc, LPARAM)
user32.EnumWindows.restype = BOOL
user32.GetSystemMetrics.argtypes = (c_int,)
user32.GetSystemMetrics.restype = c_int
kernel32.OpenProcess.argtypes = (DWORD, BOOL, DWORD)
kernel32.OpenProcess.restype = HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = (HANDLE, DWORD, c_void_p, c_void_p)
kernel32.QueryFullProcessImageNameW.restype = BOOL
kernel32.CloseHandle.argtypes = (HANDLE,)
kernel32.CloseHandle.restype = BOOL


@dataclass(frozen=True)
class Client:
    hwnd: int
    box: tuple[int, int, int, int]
    visible: tuple[int, int, int, int] | None = None


class _MonitorInfo(Structure):
    _fields_ = [('size', DWORD), ('monitor', RECT), ('work', RECT), ('flags', DWORD)]


class _WindowPlacement(Structure):
    _fields_ = [('length', UINT), ('flags', UINT), ('show', UINT), ('minimized', POINT),
                ('maximized', POINT), ('normal', RECT)]


def pointer_state():
    point = POINT()
    if not user32.GetCursorPos(byref(point)):
        return None, False
    return (point.x, point.y), bool(user32.GetAsyncKeyState(1) & 0x8000)


def candidate_at(client, anchors, point):
    if point is None:
        return None
    left, top, _, bottom = client.box
    height = bottom - top
    x, y = point[0] - left, point[1] - top
    for index, (center, card_top) in enumerate(anchors):
        if abs(x - center) <= .110 * height and card_top <= y <= card_top + .328 * height:
            return index
    return None


def sidebar_box(client):
    left, top, right, bottom = client.box
    area = RECT(left, top, right, bottom)
    monitor = user32.MonitorFromRect(byref(area), 2)
    bounds = _MonitorInfo(size=sizeof(_MonitorInfo))
    if monitor and user32.GetMonitorInfoW(monitor, byref(bounds)):
        work = bounds.work
    else:
        work = area
    size = bottom - top
    width = min(535, max(230, round(size * .25)))
    height = min(round(size * .68), max(240, work.bottom - work.top - 24))
    y = min(max(top + round(size * .155), work.top + 10), work.bottom - height - 10)
    gap = max(9, round(size * .010))
    if right + width + gap * 2 <= work.right:
        x = right + gap
    else:
        x = max(work.left + gap, min(right, work.right) - width - gap)
    return x, y, x + width, y + height


def enable_physical_pixels():
    try:
        configure = user32.SetProcessDpiAwarenessContext
        configure.argtypes = (c_void_p,)
        configure.restype = BOOL
        if configure(c_void_p(-4)):
            return
    except AttributeError:
        pass
    try:
        user32.SetThreadDpiAwarenessContext.argtypes = (c_void_p,)
        user32.SetThreadDpiAwarenessContext.restype = c_void_p
        user32.SetThreadDpiAwarenessContext(c_void_p(-4))
    except AttributeError:
        user32.SetProcessDPIAware()


def foreground_handle():
    return user32.GetForegroundWindow()


def foreground_is(hwnd):
    foreground = foreground_handle()
    return bool(hwnd and foreground and (user32.GetAncestor(foreground, 2) or foreground) == hwnd)


def client_area(hwnd):
    if not hwnd or user32.IsIconic(hwnd) or not user32.IsWindowVisible(hwnd):
        return None
    bounds, origin = RECT(), POINT()
    if not user32.GetClientRect(hwnd, byref(bounds)) or not user32.ClientToScreen(hwnd, byref(origin)):
        return None
    width, height = bounds.right, bounds.bottom
    if width < 640 or height < 360 or width * height > 34_000_000:
        return None
    x, y = origin.x, origin.y
    left, top, span_x, span_y = (user32.GetSystemMetrics(index) for index in (76, 77, 78, 79))
    box = x, y, x + width, y + height
    visible = max(x, left), max(y, top), min(x + width, left + span_x), min(y + height, top + span_y)
    if visible[2] - visible[0] < width * .90 or visible[3] - visible[1] < height * .90:
        return None
    return Client(hwnd, box, None if visible == box else visible)


def _hearthstone_process(pid):
    process = kernel32.OpenProcess(0x1000, False, pid)
    if not process:
        return None
    try:
        pathname = create_unicode_buffer(32768)
        size = DWORD(len(pathname))
        if kernel32.QueryFullProcessImageNameW(process, 0, pathname, byref(size)):
            executable = PureWindowsPath(pathname.value)
            if executable.name.casefold() == 'hearthstone.exe':
                return executable.parent
        return None
    finally:
        kernel32.CloseHandle(process)


def _window_pid(hwnd):
    pid = DWORD()
    user32.GetWindowThreadProcessId(hwnd, byref(pid))
    return pid.value


def _top_level_windows():
    windows = []

    @_EnumProc
    def collect(hwnd, _):
        if user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            windows.append(hwnd)
        return True

    user32.EnumWindows(collect, 0)
    return windows


def _restored_area(hwnd):
    if not user32.IsIconic(hwnd):
        return None
    placement = _WindowPlacement(length=sizeof(_WindowPlacement))
    if not user32.GetWindowPlacement(hwnd, byref(placement)):
        return None
    box = placement.normal
    width, height = box.right - box.left, box.bottom - box.top
    if 640 <= width and 360 <= height and width * height <= 34_000_000:
        return Client(hwnd, (box.left, box.top, box.right, box.bottom))
    return None


class GameWindowLocator:
    """Locate Hearthstone for sidebar placement without taking focus or reading pixels."""

    def __init__(self):
        self.client = None
        self.pid = 0
        self.directory = None
        self._next_discovery = 0.0

    def locate(self, foreground=None, directory=None):
        if foreground is not None and directory:
            self.client = foreground
            self.pid = _window_pid(foreground.hwnd)
            self.directory = directory
            return self.client
        if self.client is not None and self.pid and _window_pid(self.client.hwnd) == self.pid:
            self.client = client_area(self.client.hwnd) or self.client
            return self.client
        if self.client is not None:
            self._next_discovery = 0.0
        self.client = self.directory = None
        self.pid = 0
        now = time.monotonic()
        if now < self._next_discovery:
            return None
        self._next_discovery = now + .8
        processes = {}
        matches = []
        for hwnd in _top_level_windows():
            pid = _window_pid(hwnd)
            if not pid:
                continue
            if pid not in processes:
                processes[pid] = _hearthstone_process(pid)
            if not processes[pid]:
                continue
            visible = client_area(hwnd)
            client = visible or _restored_area(hwnd)
            if client is not None:
                left, top, right, bottom = client.box
                matches.append((visible is not None, (right - left) * (bottom - top), client, pid, processes[pid]))
        if matches:
            _, _, self.client, self.pid, self.directory = max(matches, key=lambda match: match[:2])
        return self.client


class GameCapture:
    def __init__(self):
        self.last_process = None
        self.last_check = 0.0
        self.last_result = False
        self.status = 'waiting'

    @property
    def game_directory(self):
        return self.last_result or None

    def active(self):
        hwnd = foreground_handle()
        if not hwnd:
            self.status = 'waiting'
            return None
        hwnd = user32.GetAncestor(hwnd, 2) or hwnd
        pid = _window_pid(hwnd)
        now = time.monotonic()
        if (hwnd, pid) != self.last_process or now - self.last_check > 4:
            self.last_process = hwnd, pid
            self.last_check = now
            self.last_result = _hearthstone_process(pid) if pid else None
        client = client_area(hwnd) if self.last_result else None
        self.status = 'capturing' if client else 'window_unavailable' if self.last_result else 'waiting'
        return client

    def grab(self, client, *, window_first=False, require_preferred=False):
        image = grab_client(client, window_first=window_first, require_preferred=require_preferred)
        return image if self.active() == client else None


def _grab_screen(client):
    left, top, right, bottom = client.box
    shot = ImageGrab.grab(bbox=client.visible or client.box, include_layered_windows=False,
                          all_screens=True).convert('RGB')
    if client.visible:
        complete = Image.new('RGB', (right - left, bottom - top))
        complete.paste(shot, (client.visible[0] - left, client.visible[1] - top))
        return complete
    return shot


def _grab_window(client):
    left, top, right, bottom = client.box
    shot = ImageGrab.grab(window=client.hwnd).convert('RGB')
    if shot.size != (right - left, bottom - top):
        frame = RECT()
        if not user32.GetWindowRect(client.hwnd, byref(frame)):
            raise OSError('无法读取游戏边框尺寸')
        x1, y1, x2, y2 = left - frame.left, top - frame.top, right - frame.left, bottom - frame.top
        if not (0 <= x1 < x2 <= shot.width and 0 <= y1 < y2 <= shot.height):
            raise OSError('游戏窗口截图与当前客户区尺寸不符')
        shot = shot.crop((x1, y1, x2, y2))
    return shot


def grab_client(client, *, window_first=False, require_preferred=False):
    methods = (_grab_window, _grab_screen) if window_first else (_grab_screen, _grab_window)
    for method in methods[:1] if require_preferred else methods:
        try:
            shot = method(client)
            if shot.resize((24, 14)).convert('L').getextrema()[1] >= 10:
                return shot
        except (OSError, ValueError):
            pass
    if require_preferred:
        return None
    raise OSError('游戏画面返回黑屏或无法捕获')


def fingerprint(image):
    """Take a cheap signature of the candidate name lane, below the score pills."""
    width, height = image.size
    center = width / 2
    lane = image.crop((max(0, round(center - .66 * height)), round(.360 * height),
                       min(width, round(center + .24 * height)), round(.412 * height)))
    return lane.convert('L').resize((96, 14), Image.Resampling.BILINEAR)


def offer_fingerprint(image, anchors):
    """Compare each card's artwork and title independently of nearby UI."""
    if len(anchors or ()) != 3:
        return fingerprint(image)
    height = image.height
    signature = Image.new('L', (96, 14))
    for index, (x, y) in enumerate(anchors):
        region = image.crop((round(x - .070 * height), round(y + .052 * height),
                             round(x + .070 * height), round(y + .198 * height)))
        tile = region.convert('L').resize((32, 14), Image.Resampling.BILINEAR)
        signature.paste(ImageOps.autocontrast(tile, cutoff=2), (32 * index, 0))
    return signature


def offer_change_columns(before, after):
    """Return visual lanes that changed enough to justify checking card identities."""
    difference = ImageChops.difference(before, after)
    changed = set()
    for index in range(3):
        tile = difference.crop((32 * index, 0, 32 * (index + 1), 14))
        histogram = tile.histogram()
        if ImageStat.Stat(tile).mean[0] > 18 and sum(histogram[26:]) > .32 * tile.width * tile.height:
            changed.add(index)
    return changed


def frame_changed(before, after):
    if before is None:
        return True
    difference = ImageChops.difference(before, after)
    bins = difference.histogram()
    if sum(bins[23:]) / (difference.width * difference.height) > .085 or ImageStat.Stat(difference).mean[0] > 6.5:
        return True
    for center in (25, 53, 81):
        title = difference.crop((center - 9, 4, center + 9, 10))
        if ImageStat.Stat(title).mean[0] > 9:
            return True
    return False


def offer_replaced(before, after):
    """Require a substantial change in the title lanes for the post-OCR check."""
    difference = ImageChops.difference(before, after)
    centers = (25, 53, 81)
    changed = 0
    for center in centers:
        title = difference.crop((center - 9, 4, center + 9, 10))
        histogram = title.histogram()
        if ImageStat.Stat(title).mean[0] > 24 and sum(histogram[30:]) > .38 * title.width * title.height:
            changed += 1
    return changed >= 2
