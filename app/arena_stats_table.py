"""Read a statistics table from a local CSV or Excel workbook."""

from collections import Counter
import csv
import io
from pathlib import Path
import unicodedata
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile


_HEADERS = {
    'id': ('card_id', 'dbf_id', '卡牌编号', '卡牌ID', '卡牌 ID', 'DBF ID'),
    'card_name': ('name', 'name_en', '卡名', '卡牌', '牌名', '卡牌名', '卡牌名称', '中文名', '英文名'),
    'class_name': ('class', 'hero_class', '职业', '职业名', '职业名称'),
    'mode': ('game_mode', '模式', '赛制'),
    'patch': ('version', '版本', '补丁', '补丁版本'),
    'observed_date': ('date', '日期', '统计日期', '样本日期'),
    'region': ('server', '区服', '地区', '服务器'),
    'win_rate': ('winrate', '胜率', '套牌胜率', '入组胜率', '胜率(%)'),
    'pick_rate': ('pickrate', '选取率', '选牌率', '选取率(%)'),
    'deck_rate': ('deckrate', '入组率', '入套率', '带牌率', '入组率(%)'),
    'sample_size': ('sample', 'games', '样本量', '样本数', '对局数', '对局样本数'),
}
_REQUIRED = ('class_name', 'mode', 'patch', 'observed_date', 'region')
METRICS = ('win_rate', 'pick_rate', 'deck_rate')


def cell_text(value):
    if value is None:
        return ''
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return unicodedata.normalize('NFKC', str(value)).strip()


def name_key(value):
    return ' '.join(cell_text(value).casefold().split())


_COLUMN_KEYS = {name_key(alias): column for column, aliases in _HEADERS.items() for alias in (column, *aliases)}


def _csv_rows(path):
    data = path.read_bytes()
    encodings = ('utf-16',) if data.startswith((b'\xff\xfe', b'\xfe\xff')) else ('utf-8-sig', 'gb18030')
    for encoding in encodings:
        try:
            content = data.decode(encoding)
            break
        except UnicodeError:
            continue
    else:
        raise ValueError('无法识别 CSV 编码，请另存为 UTF-8 或 GBK 后再导入')
    if '\x00' in content:
        raise ValueError('CSV 含有无效字符，请另存为 UTF-8 或 GBK 后再导入')
    sample = next((line for line in content.splitlines() if line.strip()), '')
    delimiter = max((',', '\t', ';'), key=lambda char: len(next(csv.reader([sample], delimiter=char))))
    reader = csv.reader(io.StringIO(content, newline=''), delimiter=delimiter, strict=True)
    try:
        for row in reader:
            yield reader.line_num, row
    except csv.Error as error:
        raise ValueError(f'CSV 第 {reader.line_num} 行格式无效，请检查分隔符和引号') from error


def _xlsx_rows(path):
    try:
        from openpyxl import load_workbook
        from openpyxl.utils.exceptions import InvalidFileException
    except ImportError as error:
        raise ValueError('当前版本缺少 XLSX 读取组件，请更新助手') from error
    workbook = None
    try:
        workbook = load_workbook(path, read_only=True, data_only=True, keep_links=False)
        if workbook.worksheets:
            yield from enumerate(workbook.worksheets[0].iter_rows(values_only=True), start=1)
    except (BadZipFile, InvalidFileException, ParseError, KeyError, IndexError, TypeError, ValueError) as error:
        raise ValueError('无法打开 XLSX 工作簿，请确认文件格式正确、未加密且可以在 Excel 中打开') from error
    finally:
        if workbook is not None:
            workbook.close()


def _xls_rows(path):
    try:
        import xlrd
        from xlrd import XLRDError
        from xlrd.compdoc import CompDocError
        from xlrd.xldate import XLDateError
    except ImportError as error:
        raise ValueError('当前版本缺少 XLS 读取组件，请更新助手或将文件另存为 XLSX') from error
    workbook = None
    try:
        workbook = xlrd.open_workbook(str(path), on_demand=True, ragged_rows=True, logfile=io.StringIO())
        if workbook.nsheets:
            sheet = workbook.sheet_by_index(0)
            for row_number in range(sheet.nrows):
                cells = []
                for cell in sheet.row(row_number):
                    value = cell.value
                    if cell.ctype == xlrd.XL_CELL_DATE:
                        value = xlrd.xldate_as_datetime(value, workbook.datemode)
                    elif cell.ctype == xlrd.XL_CELL_ERROR:
                        value = xlrd.error_text_from_code.get(value, '#ERROR!')
                    elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                        value = bool(value)
                    cells.append(value)
                yield row_number + 1, cells
    except (XLRDError, CompDocError, XLDateError, IndexError, ValueError) as error:
        raise ValueError('无法打开 XLS 工作簿，请确认它是未加密的 Excel 97–2003 工作簿') from error
    finally:
        if workbook is not None:
            workbook.release_resources()


def _columns(table, line, cells):
    fields = [_COLUMN_KEYS.get(name_key(cell)) for cell in cells]
    unknown = [cell_text(cell) for field, cell in zip(fields, cells) if not field and cell_text(cell)]
    duplicates = [field for field, count in Counter(filter(None, fields)).items() if count > 1]
    missing = [field for field in _REQUIRED if field not in fields]
    if 'id' not in fields and 'card_name' not in fields:
        missing.insert(0, 'id 或 card_name')
    if not any(metric in fields for metric in METRICS):
        missing.append('win_rate、pick_rate 或 deck_rate 中至少一项')
    problems = []
    if missing:
        problems.append('缺少 ' + '、'.join(missing))
    if duplicates:
        problems.append('重复 ' + '、'.join(duplicates))
    if unknown:
        problems.append('无法识别 ' + '、'.join(unknown))
    if problems:
        raise ValueError(f'{table} 第 {line} 行表头无效（' + '。'.join(problems) + '）')
    return fields


def statistics_rows(path):
    path = Path(path)
    readers = {'.csv': _csv_rows, '.xls': _xls_rows, '.xlsx': _xlsx_rows}
    extension = path.suffix.lower()
    if extension not in readers:
        raise ValueError('请选择 CSV、XLS 或 XLSX 统计文件')
    table = extension[1:].upper()
    fields = None
    for line, cells in readers[extension](path):
        if not any(cell_text(cell) for cell in cells):
            continue
        if fields is None:
            fields = _columns(table, line, cells)
            continue
        outside = [cell for field, cell in zip(fields, cells) if field is None] + list(cells[len(fields):])
        if any(cell_text(cell) for cell in outside) or (extension == '.csv' and len(cells) < len(fields)):
            raise ValueError(f'{table} 第 {line} 行列数与表头不一致')
        yield f'{table} 第 {line} 行', {field: value for field, value in zip(fields, cells) if field}
