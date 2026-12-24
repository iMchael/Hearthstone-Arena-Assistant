"""Read three visible card names from a user-cropped clipboard image."""

from base64 import b64encode
import json
import os
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path
import subprocess
import sys
import unicodedata

from arena_pool_update import offer_allowed


# Animated backgrounds can split one printed glyph into separate OCR words.
# Keep the original reading as well and apply this only to card names.
TITLE_COMPONENTS = {
    "彳亍": "行", "礻呈": "程", "才呈": "程", "亻呆": "保", "王白": "珀",
    "讠甬": "诵", "讠司": "词", "钅同": "铜", "刍隹": "雏", "马奇": "骑",
    "马区": "驱", "亻寺": "侍", "亻曾": "僧", "犭良": "狼", "日寸": "时",
    "虫堂": "螳", "女夭": "妖", "扌妾": "接",
}


def merge_title_glyphs(word):
    for parts, glyph in TITLE_COMPONENTS.items():
        word = word.replace(parts, glyph)
    return word


class RecognitionError(RuntimeError):
    pass


def _normalize(text):
    return ''.join(character for character in unicodedata.normalize('NFKC', text).casefold()
                   if character.isalnum())


def _resolve_column(lines, index, ranked_names):
    words = [_normalize(line) for line in lines if isinstance(line, str)]
    words = [word for word in words if len(word) >= 2]
    variants = set(words)
    variants.update(left + right for left, right in zip(words, words[1:]))
    variants |= {merge_title_glyphs(word) for word in variants}
    exact = {card_id for word in variants for card_id in index.get(word, ())}
    if len(exact) == 1:
        return next(iter(exact))
    if exact:
        return None

    candidates = defaultdict(float)
    for word in variants:
        if not 5 <= len(word) <= 35:
            continue
        for name, card_id in ranked_names:
            if len(name) < 5 or abs(len(name) - len(word)) > 2:
                continue
            score = SequenceMatcher(None, word, name, autojunk=False).ratio()
            if score >= 0.78:
                candidates[card_id] = max(candidates[card_id], score)
    matches = sorted(candidates.items(), key=lambda match: match[1], reverse=True)
    if matches and matches[0][1] >= 0.90:
        if len(matches) == 1 or matches[0][1] - matches[1][1] >= 0.10:
            return matches[0][0]
    return None


def match_columns(columns, cards, class_name):
    if len(columns) != 3:
        raise RecognitionError('截图识别需要三列候选牌名。')
    index = defaultdict(set)
    ranked_names = []
    for card in cards:
        if card.get('pool_status') in {'outside', 'outside_known_sets'} or not offer_allowed(card, class_name):
            continue
        classes = card.get('classes', [])
        names = {card.get('name'), card.get('name_en')}
        names.update(card.get('aliases', ()))
        for name in names:
            if not isinstance(name, str):
                continue
            normalized = _normalize(name)
            if normalized:
                index[normalized].add(card['id'])
                if not classes or 'NEUTRAL' in classes or class_name in classes:
                    ranked_names.append((normalized, card['id']))
    picked = [_resolve_column(column, index, ranked_names) for column in columns]
    missing = [str(position) for position, card_id in enumerate(picked, 1) if card_id is None]
    if missing:
        raise RecognitionError(f'第 {"、".join(missing)} 列牌名无法可靠识别。请只截取三张大牌的名称条，或手动输入。')
    return picked


def read_columns(image_path=None):
    if sys.platform == 'darwin':
        from arena_apple_capture import read_columns as read_mac_columns
        return read_mac_columns(image_path)
    if os.name != 'nt':
        raise RecognitionError('剪贴板截图识别需要 Windows。')
    powershell = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe'
    script = Path(__file__).with_name('ocr_clipboard.ps1')
    # Pass the packaged OCR script as a single command, with the optional test
    # path as data in the child environment. Leave system policy unchanged.
    source = script.read_text(encoding='utf-8')
    command = '& {\n' + source + '\n} -ImagePath $env:ARENA_OCR_TEST_IMAGE'
    encoded = b64encode(command.encode('utf-16-le')).decode('ascii')
    arguments = [str(powershell), '-NoProfile', '-NonInteractive', '-STA', '-EncodedCommand', encoded]
    environment = os.environ.copy()
    environment.pop('ARENA_OCR_TEST_IMAGE', None)
    if image_path is not None:
        environment['ARENA_OCR_TEST_IMAGE'] = str(image_path)
    try:
        result = subprocess.run(arguments, capture_output=True, timeout=15, env=environment,
                                creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RecognitionError('Windows 文字识别未能运行。请手动输入牌名。') from error
    if result.returncode:
        messages = {
            b'CLIPBOARD_EMPTY': '剪贴板中没有截图。请用 Win+Shift+S 截取三张大牌的名称条。',
            b'CLIPBOARD_ACCESS': 'Windows 暂时无法读取剪贴板，请重试。',
            b'CROP_NEEDED': '请截取横向的窄条图，把三张大牌的名称从左到右一起截入。',
            b'OCR_LANGUAGE': '请在 Windows 安装对应的文字识别语言包，或手动输入牌名。',
        }
        for token, message in messages.items():
            if token in result.stderr:
                raise RecognitionError(message)
        raise RecognitionError('Windows 文字识别未能读取截图。请手动输入牌名。')
    try:
        payload = json.loads(result.stdout.decode('utf-8-sig'))
        return [column['lines'] for column in payload]
    except (ValueError, KeyError, TypeError) as error:
        raise RecognitionError('Windows 文字识别返回格式异常。请手动输入牌名。') from error


def recognize_clipboard(cards, class_name):
    return match_columns(read_columns(), cards, class_name)
