"""macOS foreground Hearthstone capture and on-device Apple Vision OCR."""

from dataclasses import dataclass
from io import BytesIO
from itertools import islice, zip_longest
from pathlib import Path
import subprocess
import tempfile
import time

from PIL import Image, ImageChops

from arena_ocr import RecognitionError, match_columns
from arena_opening_vision import OpeningRecognizer
from arena_redraft_vision import recognize_editor
from arena_vision import Recognizer, _atlas_words, _make_atlas


@dataclass(frozen=True)
class _Window:
    pid: int
    number: int
    box: tuple[int, int, int, int]


def request_capture_permission():
    """Call only in response to the user's enabling the screen reader."""
    try:
        import Quartz

        return bool(Quartz.CGPreflightScreenCaptureAccess() or Quartz.CGRequestScreenCaptureAccess())
    except Exception:
        return False


def _largest_window(pid, windows):
    choices = []
    for entry in windows:
        if entry.get('kCGWindowOwnerPID') != pid or entry.get('kCGWindowLayer') != 0:
            continue
        rect = entry.get('kCGWindowBounds') or {}
        if (entry.get('kCGWindowAlpha', 1) <= 0 or not entry.get('kCGWindowIsOnscreen', True)
                or rect.get('Width', 0) < 480 or rect.get('Height', 0) < 300):
            continue
        window_id = int(entry.get('kCGWindowNumber') or 0)
        if window_id <= 0:
            continue
        x, y, w, h = (round(rect[k]) for k in ('X', 'Y', 'Width', 'Height'))
        choices.append((w * h, _Window(pid, window_id, (x, y, x + w, y + h))))
    return max(choices, key=lambda item: item[0])[1] if choices else None


def _front_window():
    import AppKit
    import objc
    import Quartz

    with objc.autorelease_pool():
        front = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
        if front is None:
            return None
        executable = front.executableURL()
        if executable is None or str(executable.lastPathComponent()).casefold() != 'hearthstone':
            return None
        pid = int(front.processIdentifier())
        options = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
        windows = Quartz.CGWindowListCopyWindowInfo(options, Quartz.kCGNullWindowID)
        return _largest_window(pid, windows or ())


def game_bounds():
    """Foreground game bounds in logical points, not Retina pixels."""
    try:
        current = _front_window()
        return current.box if current else None
    except Exception:
        return None


def _capture(window):
    import Quartz

    if not Quartz.CGPreflightScreenCaptureAccess():
        raise RecognitionError('请在「系统设置 → 隐私与安全性 → 屏幕录制」中允许助手截取游戏窗口，然后重新打开助手。')
    if _front_window() != window:
        return None
    # A window ID is mandatory. Never fall back to capturing the whole desktop.
    with tempfile.TemporaryDirectory(prefix='arena-window-') as folder:
        target = Path(folder) / 'client.png'
        subprocess.run(['/usr/sbin/screencapture', '-x', '-o', '-l', str(window.number), str(target)],
                       check=True, timeout=4, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if _front_window() != window:
            return None
        with Image.open(target) as image:
            return image.convert('RGB')


def _vision_words(board):
    """Convert Vision's normalized bottom-left coordinates to top-left pixels."""
    try:
        import objc
        import Vision
        from Foundation import NSData

        with objc.autorelease_pool():
            payload = BytesIO()
            board.save(payload, format='PNG', compress_level=1)
            png = payload.getvalue()
            data = NSData.dataWithBytes_length_(png, len(png))
            request = Vision.VNRecognizeTextRequest.alloc().init()
            request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
            request.setRecognitionLanguages_(['zh-Hans', 'en-US'])
            request.setUsesLanguageCorrection_(False)
            # Small type in a multi-row atlas can be below Vision's default.
            request.setMinimumTextHeight_(min(.02, 9 / board.height))
            handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(data, {})
            outcome = handler.performRequests_error_([request], None)
            if not (outcome[0] if isinstance(outcome, tuple) else outcome):
                raise RecognitionError('macOS 文字识别未完成，请重试或手动输入牌名。')
            observations = []
            for observation in request.results() or ():
                choices = observation.topCandidates_(1)
                if choices:
                    (x, y), (w, h) = observation.boundingBox()
                    observations.append(((x + w / 2) * board.width, (1 - y - h / 2) * board.height,
                                         h * board.height, str(choices[0].string())))
    except RecognitionError:
        raise
    except Exception as error:
        raise RecognitionError('无法使用 macOS 的简体中文文字识别，请重试或手动输入牌名。') from error
    # Vision sometimes breaks a mixed Chinese/English line into several pieces.
    lines = []
    for x, y, height, text in sorted(observations, key=lambda item: item[1]):
        if not lines or y - last_y > .4 * min(height, last_height):
            lines.append({'words': []})
            last_y, last_height = y, height
        lines[-1]['words'].append({'x': x, 'y': y, 'text': text})
    return lines


def read_groups(groups, timeout=8, deadline=None):
    """Interleave lanes so even slow Macs can read all three titles early."""
    end = time.monotonic() + timeout
    if deadline is not None:
        end = min(deadline, end)
    batches = zip_longest(*(tiles.items() for tiles in groups.values()))
    entries = (((name, item[0]), item[1]) for batch in batches for name, item in zip(groups, batch)
               if item is not None)
    readings = {}
    # Keep one column and limit the atlas height to avoid merging adjacent cards.
    while time.monotonic() < end:
        tiles = dict(islice(entries, 16))
        if not tiles:
            break
        board, layout = _make_atlas(tiles)
        observed = _atlas_words(_vision_words(board), layout)
        for (group, variant), lines in observed.items():
            readings.setdefault(group, {})[variant] = lines
    return readings


def _clipboard_image():
    import AppKit
    import objc

    with objc.autorelease_pool():
        board = AppKit.NSPasteboard.generalPasteboard()
        for image_type in (AppKit.NSPasteboardTypePNG, AppKit.NSPasteboardTypeTIFF):
            data = board.dataForType_(image_type)
            if data is not None:
                with Image.open(BytesIO(bytes(data))) as image:
                    return image.convert('RGB')
    raise RecognitionError('剪贴板中没有截图。请按 Control + Shift + Command + 4 截取三张牌的名称条。')


def read_columns(image_path=None):
    try:
        if image_path is None:
            image = _clipboard_image()
        else:
            with Image.open(image_path) as original:
                image = original.convert('RGB')
    except RecognitionError:
        raise
    except Exception as error:
        raise RecognitionError('无法读取截图，请重新截取三张牌的名称条。') from error
    w, h = image.size
    if w < 150 or h < 18 or w < 2 * h:
        raise RecognitionError('请截取横向窄条图，将三张牌的名称从左到右一起截入。')
    tiles = {i: image.crop((w * i // 3, 0, w * (i + 1) // 3, h)) for i in range(3)}
    readings = read_groups({'clipboard': tiles}).get('clipboard', {})
    return [readings.get(i, []) for i in range(3)]


def recognize_clipboard(cards, hero=None):
    return match_columns(read_columns(), cards, hero)


def _title_height(frame, logical_width):
    """Locate a standard macOS title bar by its aligned red, yellow and green buttons."""
    scale = frame.width / logical_width
    corner = frame.crop((0, 0, round(88 * scale), round(28 * scale))).resize((88, 28))
    pixels = corner.load()
    rows = []
    for y in range(4, 26):
        for x in range(7, 28):
            r, g, b = pixels[x, y]
            if not (r > 200 and g < 132 and b < 132):
                continue
            for pitch in range(18, 23):
                yr, yg, yb = pixels[x + pitch, y]
                gr, gg, gb = pixels[x + 2 * pitch, y]
                if yr > 200 and yg > 140 and yb < 100 and gr < 120 and gg > 150 and gb < 130:
                    rows.append(y)
                    break
            if rows and rows[-1] == y:
                break
    return round((rows[0] + rows[-1] + 1) * scale) if len(rows) >= 6 else 0


def _stamp(frame, deck=False):
    # Sample the title and artwork area, excluding the animated game controls.
    w, h = frame.size
    if deck:
        return frame.crop((w // 2, 0, w, h)).convert('L').resize((96, 128))
    return frame.crop((w // 7, h // 5, 4 * w // 5, 2 * h // 3)).convert('L').resize((96, 48))


def _changed(first, second, deck=False):
    deltas = ImageChops.difference(first, second).histogram()
    return sum(deltas[25:]) > (.012 if deck else .075) * sum(deltas)


def _coordinates(result, window, image_size, title):
    x0, y0, x1, y1 = window.box
    sx, sy = (x1 - x0) / image_size[0], (y1 - y0) / image_size[1]
    mapped = dict(result)
    for name in ('anchors', 'hitboxes'):
        if name in result:
            mapped[name] = [tuple(round((value + title) * sy) if index % 2 else round(value * sx)
                                  for index, value in enumerate(point)) for point in result[name]]
    return mapped


class GameScanner:
    """Call on a background thread only while the user has enabled game recognition."""

    def __init__(self, cards):
        self.ordinary = Recognizer(cards)
        self.opening = OpeningRecognizer(cards)
        self._last = None
        self.unchanged = False

    def _read(self, view, hero, include_deck, redraft, edit, pool, count, recover):
        if edit:
            return recognize_editor(view, self.ordinary, pool, count)
        self.ordinary._redraft_editor_rows = None
        deadline = time.monotonic() + 8
        result = self.opening.recognize(view, class_name=hero, deadline=deadline)
        if result:
            return result
        result = self.ordinary.recognize(view, class_name=hero, include_deck=include_deck,
                                         deadline=deadline)
        if result:
            result = self.opening.from_card_offer(result, view.size) or result
        if (include_deck or recover) and (not result or result.get('redraft')):
            deck = self.ordinary.recognize_deck(view, class_name=hero, redraft=redraft,
                                                known_count=count, recover=recover)
            if deck and result:
                return {**deck, **result}
            if deck:
                return deck
            if redraft and not result and count is not None and count >= 34:
                return recognize_editor(view, self.ordinary, pool, count)
        return result

    def scan(self, hero=None, *, force=False, include_deck=False, redraft=False,
             redraft_edit=False, cut_pool=(), known_count=None, recover=False):
        """A None with unchanged=True means the previous offer remains on screen."""
        self.unchanged = False
        try:
            window = _front_window()
            if not window:
                self._last = None
                return None
            frame = _capture(window)
            if frame is None:
                self._last = None
                return None
            deck_only = redraft_edit or recover
            mark = _stamp(frame, deck_only)
            key = window, frame.size, hero, include_deck, redraft, redraft_edit, known_count, recover
            if not force and self._last is not None:
                previous, last_mark, until, detected = self._last
                if key == previous and time.monotonic() < until and not _changed(last_mark, mark, deck_only):
                    self.unchanged = detected
                    return None
            title = _title_height(frame, window.box[2] - window.box[0])
            view = frame.crop((0, title, frame.width, frame.height)) if title else frame
            saved_rows = getattr(self.ordinary, '_redraft_editor_rows', None)
            result = self._read(view, hero, include_deck, redraft, redraft_edit, cut_pool, known_count, recover)
            if not result:
                self._last = key, mark, time.monotonic() + 2, False
                return None
            # Never publish an old offer after a pick, resize or focus change during OCR.
            fresh = _capture(window)
            if fresh is None or fresh.size != frame.size or _changed(mark, _stamp(fresh, deck_only), deck_only):
                self._last = None
                self.ordinary._redraft_editor_rows = saved_rows
                return None
            self._last = key, mark, time.monotonic() + (1 if deck_only else 12), bool(result.get('ids'))
            return _coordinates(result, window, frame.size, title)
        except RecognitionError:
            self._last = None
            raise
        except Exception as error:
            self._last = None
            raise RecognitionError('无法截取炉石窗口，请确认屏幕录制权限并将炉石切至前台。') from error
        finally:
            # The shared opening recognizer caches the frame for geometry reuse.
            self.opening._hero_layout = self.opening._group_layout = (None, None)
