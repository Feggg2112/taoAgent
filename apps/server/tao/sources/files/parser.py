"""受限子进程文件解析引擎：解析 ``.xlsx``、``.xls``、``.csv`` 并输出标准 Parquet。

本模块设计为可在完全隔离的子进程中以 ``python -m tao.sources.files.parser`` 独立运行，
不初始化 Django、不连接数据库、不访问网络，仅读取输入文件并将 Parquet 与 JSON 摘要写出。

核心规则见《02 数据源与文件 · 文件的处理 / CSV 怎么读》：
- Excel 统一使用 ``python-calamine`` 读取（公式单元格取保存值，不执行宏和外部链接），
  对 ``.xlsx`` 检查解压后总大小上限（500 MiB）与加密条目，防压缩炸弹。
- CSV 严格按 BOM / UTF-8 / GB18030 / UTF-16 识别，首次按 GB18030 推断时标记 ``encoding_guessed=True``；
  分隔符在 ``,`` / ``\\t`` / ``;`` / ``|`` 间判定；自研 RFC-4180 扫描器追踪 1 起始行号与未闭合引号。
- 全列扫描定类型：数字一律按 ``decimal`` 登记（保留列小数位），以 0 开头的编号或超 18 位数字按文本，
  支持千分位逗号，空单元格存 NULL，``-`` / ``暂无`` 不当空值，``=`` 开头只当文本。
- 换版时按已确认类型解析，转换失败报 ``TYPE_CONFLICT`` 并附出错行号。
"""

from __future__ import annotations

import json
import math
import re
import sys
import zipfile
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from tao.sources.files import PARSER_VERSION

if TYPE_CHECKING:
    import pyarrow as pa

#: 与 tao.common.limits.FILE_UNZIPPED_MAX_BYTES 保持一致（子进程不导入 Django）
FILE_UNZIPPED_MAX_BYTES = 500 * 1024 * 1024
_MAX_ZIP_ENTRIES = 10_000
_MAX_PROBLEM_ROWS = 20
_MAX_DECIMAL_SCALE = 12
_PREVIEW_ROWS = 5
_DELIMITER_SAMPLE_ROWS = 100
_CSV_DELIMITERS = (",", "\t", ";", "|")

_OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_BIFF_MAGICS = (b"\x09\x00", b"\x09\x02", b"\x09\x04", b"\x09\x08")
_BINARY_PREFIXES = (
    b"PK\x03\x04",
    b"PK\x05\x06",
    _OLE2_MAGIC,
    b"%PDF-",
    b"\x89PNG\r\n\x1a\n",
    b"GIF87a",
    b"GIF89a",
    b"\xff\xd8\xff",
)

# 千分位或普通十进制数字（禁止科学计数法，避免将形如 1E05 的编码误判为数字）
_NUMBER_RE = re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$")

# ISO / 年月日日期与日期时间
_YMD_DATE_RE = re.compile(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})$")
_YMD_DT_RE = re.compile(
    r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})[T ](\d{1,2}):(\d{2})(?::(\d{2})(?:\.(\d{1,6}))?)?"
    r"(Z|[+-]\d{2}:?\d{2})?$"
)
# 日/月/年 或 月/日/年（支持可选时分秒）
_DMY_MDY_RE = re.compile(
    r"^(\d{1,2})[-/](\d{1,2})[-/](\d{4})"
    r"(?:[T ](\d{1,2}):(\d{2})(?::(\d{2})(?:\.(\d{1,6}))?)?)?$"
)


class _QuoteUnclosedError(Exception):
    """CSV 引号未闭合异常，携带 1 起始行号。"""

    def __init__(self, start_line: int) -> None:
        self.start_line = start_line
        super().__init__(f"第 {start_line} 行引号未闭合")


# ---------------------------------------------------------------- 文件头与压缩炸弹检查
def _check_xlsx_archive(path: Path) -> bool:
    """校验 ``.xlsx`` 为合法非加密 OOXML 压缩包且解压总大小不超过 500 MiB。"""
    try:
        with open(path, "rb") as fh:
            head = fh.read(4)
        if head not in (b"PK\x03\x04", b"PK\x05\x06"):
            return False
        with zipfile.ZipFile(path, "r") as zf:
            infos = zf.infolist()
            if not infos or len(infos) > _MAX_ZIP_ENTRIES:
                return False
            total_size = 0
            names_lower: set[str] = set()
            for info in infos:
                # 位 0 置位表示条目加密
                if info.flag_bits & 0x1:
                    return False
                if info.file_size < 0:
                    return False
                total_size += info.file_size
                if total_size > FILE_UNZIPPED_MAX_BYTES:
                    return False
                names_lower.add(info.filename.lower())
            if "[content_types].xml" not in names_lower and not any(
                n.startswith("xl/") for n in names_lower
            ):
                return False
        return True
    except (OSError, zipfile.BadZipFile, zipfile.LargeZipFile):
        return False


def _check_xls_magic(path: Path) -> bool:
    """校验 ``.xls`` 文件头为 OLE2 复合文档或传统 BIFF 记录。"""
    try:
        with open(path, "rb") as fh:
            head = fh.read(8)
        if len(head) < 8:
            return False
        return head == _OLE2_MAGIC or head[:2] in _BIFF_MAGICS
    except OSError:
        return False


def _is_disguised_binary(raw: bytes) -> bool:
    """判断 CSV 字节流是否为伪装的压缩包、Office 二进制、PDF 或图片。"""
    return any(raw.startswith(prefix) for prefix in _BINARY_PREFIXES)


# ---------------------------------------------------------------- CSV 解码与 RFC-4180 扫描
def _decode_csv_bytes(
    raw: bytes, explicit_encoding: str | None
) -> tuple[str | None, str | None, bool]:
    """按规则解码 CSV 字节流，返回 ``(text, encoding, encoding_guessed)``。"""
    if explicit_encoding is not None:
        if explicit_encoding == "utf-8":
            if b"\x00" in raw:
                return None, None, False
            try:
                return raw.decode("utf-8-sig", errors="strict"), "utf-8", False
            except UnicodeDecodeError:
                return None, None, False
        if explicit_encoding == "gb18030":
            if b"\x00" in raw:
                return None, None, False
            try:
                return raw.decode("gb18030", errors="strict"), "gb18030", False
            except UnicodeDecodeError:
                return None, None, False
        if explicit_encoding == "utf-16":
            try:
                if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
                    return raw.decode("utf-16", errors="strict"), "utf-16", False
                if len(raw) % 2 != 0:
                    return None, None, False
                # 无 BOM 时默认尝试 UTF-16LE
                return raw.decode("utf-16-le", errors="strict"), "utf-16", False
            except UnicodeDecodeError:
                return None, None, False
        return None, None, False

    # 自动识别：先看 BOM
    if raw.startswith(b"\xef\xbb\xbf"):
        if b"\x00" in raw:
            return None, None, False
        try:
            return raw.decode("utf-8-sig", errors="strict"), "utf-8", False
        except UnicodeDecodeError:
            return None, None, False

    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return raw.decode("utf-16", errors="strict"), "utf-16", False
        except UnicodeDecodeError:
            return None, None, False

    # 无 BOM：文本 CSV 不含 NUL 字节，先严格 UTF-8，再严格 GB18030
    if b"\x00" in raw:
        return None, None, False
    try:
        return raw.decode("utf-8", errors="strict"), "utf-8", False
    except UnicodeDecodeError:
        pass
    try:
        return raw.decode("gb18030", errors="strict"), "gb18030", True
    except UnicodeDecodeError:
        return None, None, False


def _scan_csv_records(
    text: str, delimiter: str, *, max_records: int | None = None
) -> Iterator[tuple[int, list[str]]]:
    """按 RFC-4180 扫描 CSV，产出 ``(1起始物理行号, 列列表)`` 并精确捕捉未闭合引号。"""
    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    n = len(norm)
    i = 0
    line_no = 1
    row_start_line = 1
    row: list[str] = []
    field_chars: list[str] = []
    in_quotes = False
    at_field_start = True
    quote_start_line = 1
    yielded = 0

    while i < n:
        ch = norm[i]
        if in_quotes:
            if ch == '"':
                if i + 1 < n and norm[i + 1] == '"':
                    field_chars.append('"')
                    i += 2
                else:
                    in_quotes = False
                    i += 1
            else:
                if ch == "\n":
                    line_no += 1
                field_chars.append(ch)
                i += 1
            continue

        if at_field_start and ch == '"':
            in_quotes = True
            at_field_start = False
            quote_start_line = line_no
            i += 1
        elif ch == delimiter:
            row.append("".join(field_chars))
            field_chars = []
            at_field_start = True
            i += 1
        elif ch == "\n":
            row.append("".join(field_chars))
            field_chars = []
            yield row_start_line, row
            yielded += 1
            if max_records is not None and yielded >= max_records:
                return
            row = []
            at_field_start = True
            line_no += 1
            row_start_line = line_no
            i += 1
        else:
            field_chars.append(ch)
            at_field_start = False
            i += 1

    if in_quotes:
        raise _QuoteUnclosedError(quote_start_line)

    if row or field_chars:
        row.append("".join(field_chars))
        yield row_start_line, row


def _is_empty_row_cells(cells: list[Any]) -> bool:
    """整行单元格均为空（None 或仅空白字符）时返回真。"""
    for v in cells:
        if v is None:
            continue
        if isinstance(v, str) and v.strip() == "":
            continue
        return False
    return True


def _detect_csv_delimiter(text: str) -> tuple[str | None, int | None]:
    """在 ``,`` / ``\\t`` / ``;`` / ``|`` 中识别唯一合法分隔符。

    Returns:
        ``(delimiter, quote_unclosed_line)``。
        唯一合法时返回 ``(delim, None)``；若无合法分隔符且恰有一个候选因引号未闭合失败，
        返回 ``(delim, start_line)`` 以便准确报告 ``QUOTE_UNCLOSED``；否则返回 ``(None, None)``。
    """
    valid: list[str] = []
    quote_failures: list[tuple[str, int]] = []

    for delim in _CSV_DELIMITERS:
        header_len: int | None = None
        sample_total = 0
        sample_matched = 0
        try:
            for idx, (_, cells) in enumerate(_scan_csv_records(text, delim, max_records=250)):
                if idx == 0:
                    if _is_empty_row_cells(cells) or len(cells) < 2:
                        header_len = 0
                        break
                    header_len = len(cells)
                    continue
                if _is_empty_row_cells(cells):
                    continue
                sample_total += 1
                if len(cells) == header_len:
                    sample_matched += 1
                if sample_total >= _DELIMITER_SAMPLE_ROWS:
                    break
        except _QuoteUnclosedError as exc:
            # 若表头至少两列后才遇到引号未闭合，暂记为候选以区分 QUOTE_UNCLOSED 与 DELIMITER_UNKNOWN
            if header_len is not None and header_len >= 2:
                quote_failures.append((delim, exc.start_line))
            elif header_len is None:
                # 引号未闭合就发生在首行，若首行在未闭合前已出现该分隔符也纳入候选
                first_line = text.replace("\r\n", "\n").split("\n", 1)[0]
                if delim in first_line:
                    quote_failures.append((delim, exc.start_line))
            continue

        if header_len is not None and header_len >= 2:
            if sample_total == 0 or sample_matched * 2 > sample_total:
                valid.append(delim)

    if len(valid) == 1:
        return valid[0], None
    if len(valid) == 0 and len(quote_failures) == 1:
        return quote_failures[0]
    return None, None


# ---------------------------------------------------------------- 单元格值与类型推断
def _is_empty_cell(value: Any) -> bool:
    if value is None:
        return True
    return isinstance(value, str) and value.strip() == ""


def _parse_decimal_string(text: str, *, strict_id_rules: bool) -> Decimal | None:
    """解析数字文本。``strict_id_rules=True`` 时以 0 开头的编号或超 18 位数字按文本处理。"""
    s = text.strip()
    if not s or s.startswith("="):
        return None
    if not _NUMBER_RE.match(s):
        return None
    nosign = s.lstrip("+-")
    int_part = nosign.split(".", 1)[0].replace(",", "")
    if strict_id_rules:
        # 00123 / 01 等以 0 开头的编号必须保留前导零按文本处理；0、0.5、-0.5 属于正常数字
        if len(int_part) > 1 and int_part.startswith("0"):
            return None
        digits_only = sum(1 for ch in nosign if ch.isdigit())
        if digits_only > 18:
            return None
    try:
        dec = Decimal(s.replace(",", ""))
    except InvalidOperation:
        return None
    if not dec.is_finite():
        return None
    return dec


def _excel_number_to_decimal(value: int | float) -> Decimal | None:
    """将 Excel 数值单元格转为十进制，消除 IEEE-754 尾差（如 0.30000000000000004 → 0.3）。"""
    if isinstance(value, int):
        return Decimal(value)
    if not math.isfinite(value):
        return None
    # Excel 有效精度为 15 位有效数字，按 .15g 格式化可还原干净的十进制表示
    raw = f"{value:.15g}"
    try:
        dec = Decimal(raw)
    except InvalidOperation:
        return None
    if not dec.is_finite():
        return None
    # 将科学计数法（如 1E+18）展平为常规十进制
    tup = dec.as_tuple()
    if isinstance(tup.exponent, int) and tup.exponent > 0:
        dec = dec.quantize(Decimal(1))
    return dec


def _parse_tz_offset(raw_tz: str) -> timezone:
    if raw_tz == "Z":
        return UTC
    sign = 1 if raw_tz[0] == "+" else -1
    clean = raw_tz[1:].replace(":", "")
    hours, minutes = int(clean[:2]), int(clean[2:4])
    return timezone(timedelta(hours=sign * hours, minutes=sign * minutes))


def _try_parse_ymd(
    s: str,
) -> tuple[str, date | datetime, str | None] | None:
    """解析明确年-月-日格式的日期或日期时间，返回 ``(kind, value, time_basis)``。"""
    m = _YMD_DATE_RE.match(s)
    if m:
        try:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            return "date", d, None
        except ValueError:
            return None

    m = _YMD_DT_RE.match(s)
    if m:
        y, mo, da = int(m.group(1)), int(m.group(2)), int(m.group(3))
        hh, mm = int(m.group(4)), int(m.group(5))
        ss = int(m.group(6) or 0)
        frac = m.group(7)
        us = int(frac.ljust(6, "0")) if frac else 0
        raw_tz = m.group(8)
        try:
            dt = datetime(y, mo, da, hh, mm, ss, us)
        except ValueError:
            return None
        if raw_tz:
            tz = _parse_tz_offset(raw_tz)
            utc_dt = dt.replace(tzinfo=tz).astimezone(UTC).replace(tzinfo=None)
            return "datetime", utc_dt, ("utc" if raw_tz == "Z" else "offset")
        return "datetime", dt, "business"
    return None


def _try_parse_dmy_mdy(s: str, order: str) -> tuple[str, date | datetime, str | None] | None:
    """按指定的 ``dmy`` 或 ``mdy`` 顺序解析 ``A/B/YYYY`` 写法。"""
    m = _DMY_MDY_RE.match(s)
    if not m:
        return None
    a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if order == "dmy":
        day_val, month_val = a, b
    elif order == "mdy":
        month_val, day_val = a, b
    else:
        return None
    if m.group(4) is None:
        try:
            return "date", date(y, month_val, day_val), None
        except ValueError:
            return None
    hh, mm = int(m.group(4)), int(m.group(5))
    ss = int(m.group(6) or 0)
    frac = m.group(7)
    us = int(frac.ljust(6, "0")) if frac else 0
    try:
        return "datetime", datetime(y, month_val, day_val, hh, mm, ss, us), "business"
    except ValueError:
        return None


def _looks_like_data_header(cell: Any) -> bool:
    """判断单个表头单元格是否像数字或日期（用于拦截无表头直接放数据的文件）。"""
    if isinstance(cell, bool):
        return False
    if isinstance(cell, (int, float, date, datetime)):
        return True
    s = str(cell).strip()
    if not s:
        return False
    if _parse_decimal_string(s, strict_id_rules=False) is not None:
        return True
    if _try_parse_ymd(s) is not None:
        return True
    if _DMY_MDY_RE.match(s) is not None:
        return True
    return False


def _cell_to_text(value: Any) -> str | None:
    """将任意单元格转成纯文本字符串，空值返回 ``None``。"""
    if _is_empty_cell(value):
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float):
        dec = _excel_number_to_decimal(value)
        if dec is not None:
            return format(dec.normalize() if dec != 0 else Decimal(0), "f")
        return str(value)
    return str(value)


def _cell_to_preview_text(value: Any) -> str | None:
    """预览用的纯文本转换：保留原始字符串内容（不做数值归一）。"""
    if value is None:
        return None
    if isinstance(value, str):
        return None if value == "" else value
    return _cell_to_text(value)


def _validate_header(
    raw_header: list[Any],
    *,
    sheet: str | None,
    row_no: int,
) -> tuple[list[str] | None, dict[str, Any] | None]:
    """校验表头非空、无重复且不呈现数据行特征，绝不自动猜测列名。"""
    if not raw_header or _is_empty_row_cells(raw_header):
        return None, {"sheet": sheet, "column": None, "rows": [row_no], "row_count": 1}

    names: list[str] = []
    seen: set[str] = set()
    data_like = 0
    for cell in raw_header:
        text = (_cell_to_text(cell) or "").strip()
        if not text:
            return None, {"sheet": sheet, "column": None, "rows": [row_no], "row_count": 1}
        if text in seen:
            return None, {"sheet": sheet, "column": text, "rows": [row_no], "row_count": 1}
        seen.add(text)
        names.append(text)
        if _looks_like_data_header(cell):
            data_like += 1

    # 过半列名像数字或日期，说明首行很可能是数据而非表头
    if data_like * 2 > len(names):
        return None, {"sheet": sheet, "column": None, "rows": [row_no], "row_count": 1}
    return names, None


def _parse_bool_cell(value: Any) -> tuple[bool, bool | None]:
    if isinstance(value, bool):
        return True, value
    if isinstance(value, str):
        low = value.strip().lower()
        if low == "true":
            return True, True
        if low == "false":
            return True, False
    return False, None


def _parse_decimal_cell(value: Any, *, strict_id_rules: bool) -> tuple[bool, Decimal | None]:
    if isinstance(value, bool):
        return False, None
    if isinstance(value, (int, float)):
        dec = _excel_number_to_decimal(value)
        return (True, dec) if dec is not None else (False, None)
    if isinstance(value, str):
        dec = _parse_decimal_string(value, strict_id_rules=strict_id_rules)
        return (True, dec) if dec is not None else (False, None)
    return False, None


def _analyze_date_column(
    col_cells: list[tuple[int, Any]],
    explicit_date_order: str | None,
) -> dict[str, Any]:
    """整列分析日期/时间类型，识别 ``dmy`` / ``mdy`` 歧义与非法日期行。"""
    slash_entries: list[tuple[int, str, re.Match[str]]] = []
    has_datetime = False
    bad_rows: list[int] = []
    time_bases: set[str] = set()

    # 第一遍：收集需要判断日/月顺序的条目，并检查其余条目
    for row_no, val in col_cells:
        if isinstance(val, datetime):
            has_datetime = True
            if val.tzinfo is not None:
                time_bases.add("offset")
            else:
                time_bases.add("business")
            continue
        if isinstance(val, date):
            continue
        if not isinstance(val, str):
            bad_rows.append(row_no)
            continue
        s = val.strip()
        if s.startswith("="):
            bad_rows.append(row_no)
            continue
        ymd = _try_parse_ymd(s)
        if ymd is not None:
            kind, _, basis = ymd
            if kind == "datetime":
                has_datetime = True
                if basis:
                    time_bases.add(basis)
            continue
        m = _DMY_MDY_RE.match(s)
        if m is not None:
            slash_entries.append((row_no, s, m))
            if m.group(4) is not None:
                has_datetime = True
                time_bases.add("business")
            continue
        bad_rows.append(row_no)

    if bad_rows:
        return {
            "ok": False,
            "ambiguous_rows": [],
            "bad_rows": bad_rows,
            "inferred_order": None,
        }

    chosen_order: str | None = explicit_date_order
    if slash_entries:
        if explicit_date_order in ("dmy", "mdy"):
            for row_no, s, _ in slash_entries:
                if _try_parse_dmy_mdy(s, explicit_date_order) is None:
                    bad_rows.append(row_no)
            if bad_rows:
                return {
                    "ok": False,
                    "ambiguous_rows": [],
                    "bad_rows": bad_rows,
                    "inferred_order": explicit_date_order,
                }
        elif explicit_date_order == "ymd":
            # 明确要求年-月-日时，出现 A/B/YYYY 判为类型冲突
            return {
                "ok": False,
                "ambiguous_rows": [],
                "bad_rows": [r for r, _, _ in slash_entries],
                "inferred_order": "ymd",
            }
        else:
            dmy_ok = all(_try_parse_dmy_mdy(s, "dmy") is not None for _, s, _ in slash_entries)
            mdy_ok = all(_try_parse_dmy_mdy(s, "mdy") is not None for _, s, _ in slash_entries)
            if dmy_ok and not mdy_ok:
                chosen_order = "dmy"
            elif mdy_ok and not dmy_ok:
                chosen_order = "mdy"
            elif dmy_ok and mdy_ok:
                # 若所有条目日和月数字相同（如 05/05/2026）则无歧义，否则必须让上传者指定
                ambiguous = [r for r, _, m in slash_entries if int(m.group(1)) != int(m.group(2))]
                if ambiguous:
                    return {
                        "ok": False,
                        "ambiguous_rows": ambiguous,
                        "bad_rows": [],
                        "inferred_order": None,
                    }
                chosen_order = "dmy"
            else:
                return {
                    "ok": False,
                    "ambiguous_rows": [],
                    "bad_rows": [r for r, _, _ in slash_entries],
                    "inferred_order": None,
                }

    # 第二遍：产出规范化 Python date / datetime 列表
    is_dt = has_datetime
    parsed_by_row: dict[int, date | datetime] = {}
    for row_no, val in col_cells:
        if isinstance(val, datetime):
            if val.tzinfo is not None:
                parsed_by_row[row_no] = val.astimezone(UTC).replace(tzinfo=None)
            else:
                parsed_by_row[row_no] = val
        elif isinstance(val, date):
            parsed_by_row[row_no] = datetime.combine(val, time.min) if is_dt else val
        else:
            s = str(val).strip()
            res = _try_parse_ymd(s)
            if res is None:
                assert chosen_order in ("dmy", "mdy")
                res = _try_parse_dmy_mdy(s, chosen_order)
            assert res is not None
            _, parsed_val, _ = res
            if is_dt and isinstance(parsed_val, date) and not isinstance(parsed_val, datetime):
                parsed_by_row[row_no] = datetime.combine(parsed_val, time.min)
            else:
                parsed_by_row[row_no] = parsed_val

    if is_dt:
        if "offset" in time_bases:
            basis_out: str | None = "offset"
        elif "utc" in time_bases and "business" not in time_bases:
            basis_out = "utc"
        else:
            basis_out = "business"
    else:
        basis_out = None

    return {
        "ok": True,
        "kind": "datetime" if is_dt else "date",
        "values": parsed_by_row,
        "time_basis": basis_out,
        "inferred_order": chosen_order if slash_entries else None,
        "ambiguous_rows": [],
        "bad_rows": [],
    }


def _decimal_scale(values: list[Decimal | None]) -> int:
    """按列确定十进制小数位数（上限 12 位，兼顾 DuckDB 与 PyArrow 精度）。"""
    scale = 0
    for v in values:
        if v is None:
            continue
        exp = v.as_tuple().exponent
        if isinstance(exp, int) and exp < 0:
            scale = max(scale, -exp)
    return min(scale, _MAX_DECIMAL_SCALE)


def _format_decimal_sum(total: Decimal, scale: int) -> str:
    """精确格式化金额列合计字符串，保留至少 ``scale`` 位小数且不丢失有效尾数。"""
    norm = total.normalize()
    if norm == 0:
        norm = Decimal(0)
    exp = norm.as_tuple().exponent
    if isinstance(exp, int):
        if -exp < scale:
            norm = norm.quantize(Decimal(1).scaleb(-scale))
        elif exp > 0:
            norm = norm.quantize(Decimal(1))
    return format(norm, "f")


def _coverage_iso(val: date | datetime, *, time_basis: str | None, tz_name: str) -> str:
    """将日期/时间极值转为业务时区的无偏移 ISO 时间字符串，对应 ``FileCoverageRange``。"""
    if isinstance(val, datetime):
        if time_basis in ("utc", "offset"):
            local_dt = val.replace(tzinfo=UTC).astimezone(ZoneInfo(tz_name)).replace(tzinfo=None)
            return local_dt.replace(microsecond=0).isoformat()
        return val.replace(microsecond=0).isoformat()
    return datetime.combine(val, time.min).isoformat()


def _infer_and_convert_table(
    *,
    sheet_name: str,
    report_sheet: str | None,
    display_name: str | None,
    headers: list[str],
    data_rows: list[tuple[int, list[Any]]],
    is_excel: bool,
    parse_config: dict[str, Any],
    expected_types: dict[tuple[str | None, str], str],
    tz_name: str,
) -> dict[str, Any]:
    """对单张表做整列类型推断/按已确认类型转换，返回 Arrow 表、结构、问题、提示和统计。"""
    import pyarrow as pa

    explicit_date_order: str | None = parse_config.get("date_order")
    type_overrides: dict[tuple[str | None, str], str] = {}
    for item in parse_config.get("column_types") or ():
        type_overrides[(item.get("sheet"), item["column"])] = item["type"]

    ambiguous_problems: list[dict[str, Any]] = []
    conflict_problems: list[dict[str, Any]] = []
    notices: list[dict[str, Any]] = []
    inferred_date_orders: set[str] = set()

    fields_meta: list[dict[str, Any]] = []
    arrow_arrays: dict[str, pa.Array] = {}
    col_totals: dict[str, str] = {}
    col_coverage: dict[str, dict[str, str]] = {}

    for col_idx, col_name in enumerate(headers):
        non_null: list[tuple[int, Any]] = []
        precision_lost_rows: list[int] = []
        has_null = False

        for row_no, cells in data_rows:
            val = cells[col_idx] if col_idx < len(cells) else None
            if _is_empty_cell(val):
                has_null = True
                continue
            if is_excel and not isinstance(val, bool) and isinstance(val, (int, float)):
                # Excel 浮点仅保留 15 位有效数字，16 位及以上的长编号已发生精度丢失
                if abs(val) >= 10**15:
                    precision_lost_rows.append(row_no)
            non_null.append((row_no, val))

        if precision_lost_rows:
            notices.append(
                {
                    "code": "PRECISION_LOST",
                    "sheet": report_sheet,
                    "column": col_name,
                    "rows": precision_lost_rows[:_MAX_PROBLEM_ROWS],
                    "row_count": len(precision_lost_rows),
                }
            )

        override_type = type_overrides.get((report_sheet, col_name))
        expected_type = expected_types.get((report_sheet, col_name))
        fixed_type = override_type or expected_type

        col_type: str
        col_scale: int | None = None
        col_precision: int | None = None
        col_time_basis: str | None = None
        converted_by_row: dict[int, Any] = {}

        if fixed_type is not None:
            # 人工指定或换版已确认类型：逐行严格校验，任何转换失败都报 TYPE_CONFLICT
            if fixed_type == "text":
                col_type = "text"
                for row_no, val in non_null:
                    converted_by_row[row_no] = _cell_to_text(val)
            elif fixed_type in ("decimal", "integer"):
                bad: list[int] = []
                for row_no, val in non_null:
                    ok, dec = _parse_decimal_cell(val, strict_id_rules=False)
                    if not ok or dec is None:
                        bad.append(row_no)
                    else:
                        converted_by_row[row_no] = dec
                if bad:
                    conflict_problems.append(
                        {
                            "sheet": report_sheet,
                            "column": col_name,
                            "rows": bad[:_MAX_PROBLEM_ROWS],
                            "row_count": len(bad),
                        }
                    )
                    continue
                col_type = "decimal"
            elif fixed_type == "boolean":
                bad = []
                for row_no, val in non_null:
                    ok, bv = _parse_bool_cell(val)
                    if not ok:
                        bad.append(row_no)
                    else:
                        converted_by_row[row_no] = bv
                if bad:
                    conflict_problems.append(
                        {
                            "sheet": report_sheet,
                            "column": col_name,
                            "rows": bad[:_MAX_PROBLEM_ROWS],
                            "row_count": len(bad),
                        }
                    )
                    continue
                col_type = "boolean"
            elif fixed_type in ("date", "datetime"):
                date_res = _analyze_date_column(non_null, explicit_date_order)
                if not date_res["ok"]:
                    if date_res["ambiguous_rows"]:
                        ambiguous_problems.append(
                            {
                                "sheet": report_sheet,
                                "column": col_name,
                                "rows": date_res["ambiguous_rows"][:_MAX_PROBLEM_ROWS],
                                "row_count": len(date_res["ambiguous_rows"]),
                            }
                        )
                    else:
                        conflict_problems.append(
                            {
                                "sheet": report_sheet,
                                "column": col_name,
                                "rows": date_res["bad_rows"][:_MAX_PROBLEM_ROWS],
                                "row_count": len(date_res["bad_rows"]),
                            }
                        )
                    continue
                if date_res["inferred_order"]:
                    inferred_date_orders.add(date_res["inferred_order"])
                # 若已确认类型为 date，但出现了带非零时分秒的日期时间，也记为不兼容
                if fixed_type == "date" and date_res["kind"] == "datetime":
                    dt_bad = [
                        r
                        for r, v in date_res["values"].items()
                        if isinstance(v, datetime)
                        and (v.hour or v.minute or v.second or v.microsecond)
                    ]
                    if dt_bad:
                        conflict_problems.append(
                            {
                                "sheet": report_sheet,
                                "column": col_name,
                                "rows": dt_bad[:_MAX_PROBLEM_ROWS],
                                "row_count": len(dt_bad),
                            }
                        )
                        continue
                    converted_by_row = {
                        r: (v.date() if isinstance(v, datetime) else v)
                        for r, v in date_res["values"].items()
                    }
                    col_type = "date"
                elif fixed_type == "datetime":
                    converted_by_row = {
                        r: (v if isinstance(v, datetime) else datetime.combine(v, time.min))
                        for r, v in date_res["values"].items()
                    }
                    col_type = "datetime"
                    col_time_basis = date_res["time_basis"] or "business"
                else:
                    converted_by_row = date_res["values"]
                    col_type = "date"
            else:
                col_type = "text"
                for row_no, val in non_null:
                    converted_by_row[row_no] = _cell_to_text(val)
        else:
            # 首次上传或新增列：看完整列决定类型
            if not non_null:
                col_type = "text"
            else:
                # 1. 布尔
                bool_vals: dict[int, bool] = {}
                all_bool = True
                for row_no, val in non_null:
                    ok, bv = _parse_bool_cell(val)
                    if not ok or bv is None:
                        all_bool = False
                        break
                    bool_vals[row_no] = bv
                if all_bool:
                    col_type = "boolean"
                    converted_by_row = bool_vals
                else:
                    # 2. 数字（以 0 开头或超 18 位编号按文本，其余数字一律登记为 decimal）
                    dec_vals: dict[int, Decimal] = {}
                    non_num_rows: list[int] = []
                    for row_no, val in non_null:
                        ok, dec = _parse_decimal_cell(val, strict_id_rules=True)
                        if ok and dec is not None:
                            dec_vals[row_no] = dec
                        else:
                            non_num_rows.append(row_no)
                    if not non_num_rows:
                        col_type = "decimal"
                        converted_by_row = dec_vals
                    else:
                        # 3. 日期 / 日期时间
                        date_res = _analyze_date_column(non_null, explicit_date_order)
                        if date_res["ok"]:
                            col_type = date_res["kind"]
                            converted_by_row = date_res["values"]
                            col_time_basis = date_res["time_basis"]
                            if date_res["inferred_order"]:
                                inferred_date_orders.add(date_res["inferred_order"])
                        elif date_res["ambiguous_rows"]:
                            ambiguous_problems.append(
                                {
                                    "sheet": report_sheet,
                                    "column": col_name,
                                    "rows": date_res["ambiguous_rows"][:_MAX_PROBLEM_ROWS],
                                    "row_count": len(date_res["ambiguous_rows"]),
                                }
                            )
                            continue
                        else:
                            # 4. 文本兜底；若多数是数字少数不是，给出 NUMBER_AS_TEXT 提示
                            col_type = "text"
                            for row_no, val in non_null:
                                converted_by_row[row_no] = _cell_to_text(val)
                            if len(dec_vals) > len(non_num_rows):
                                notices.append(
                                    {
                                        "code": "NUMBER_AS_TEXT",
                                        "sheet": report_sheet,
                                        "column": col_name,
                                        "rows": non_num_rows[:_MAX_PROBLEM_ROWS],
                                        "row_count": len(non_num_rows),
                                    }
                                )

        # 按类型构造 PyArrow 列、字段元数据及数值合计 / 时间覆盖统计
        ordered_values = [converted_by_row.get(row_no) for row_no, _ in data_rows]
        if col_type == "decimal":
            col_scale = _decimal_scale(ordered_values)
            col_precision = 38
            quant = Decimal(1).scaleb(-col_scale)
            quantized = [
                v.quantize(quant, rounding=ROUND_HALF_UP) if v is not None else None
                for v in ordered_values
            ]
            arrow_arrays[col_name] = pa.array(
                quantized, type=pa.decimal128(col_precision, col_scale)
            )
            physical_type = f"decimal({col_precision},{col_scale})"
            total_val = sum((v for v in quantized if v is not None), Decimal(0))
            if any(v is not None for v in quantized):
                col_totals[col_name] = _format_decimal_sum(total_val, col_scale)
        elif col_type == "date":
            arrow_arrays[col_name] = pa.array(ordered_values, type=pa.date32())
            physical_type = "date"
            present_dates = [v for v in ordered_values if v is not None]
            if present_dates:
                col_coverage[col_name] = {
                    "earliest": _coverage_iso(min(present_dates), time_basis=None, tz_name=tz_name),
                    "latest": _coverage_iso(max(present_dates), time_basis=None, tz_name=tz_name),
                }
        elif col_type == "datetime":
            arrow_arrays[col_name] = pa.array(ordered_values, type=pa.timestamp("us"))
            physical_type = "timestamp"
            present_dts = [v for v in ordered_values if v is not None]
            if present_dts:
                col_coverage[col_name] = {
                    "earliest": _coverage_iso(
                        min(present_dts), time_basis=col_time_basis, tz_name=tz_name
                    ),
                    "latest": _coverage_iso(
                        max(present_dts), time_basis=col_time_basis, tz_name=tz_name
                    ),
                }
        elif col_type == "boolean":
            arrow_arrays[col_name] = pa.array(ordered_values, type=pa.bool_())
            physical_type = "boolean"
        else:
            arrow_arrays[col_name] = pa.array(ordered_values, type=pa.string())
            physical_type = "varchar"

        fields_meta.append(
            {
                "name": col_name,
                "data_type": col_type,
                "physical_type": physical_type,
                "precision": col_precision,
                "scale": col_scale,
                "nullable": has_null or (len(data_rows) == 0),
                "time_basis": col_time_basis,
            }
        )

    if ambiguous_problems:
        return {
            "failure_code": "DATE_AMBIGUOUS",
            "problems": ambiguous_problems,
            "notices": notices,
            "inferred_date_orders": inferred_date_orders,
        }
    if conflict_problems:
        return {
            "failure_code": "TYPE_CONFLICT",
            "problems": conflict_problems,
            "notices": notices,
            "inferred_date_orders": inferred_date_orders,
        }

    return {
        "failure_code": None,
        "table": {
            "schema": "",
            "name": sheet_name,
            "display_name": display_name,
            "fields": fields_meta,
        },
        "arrow_table": pa.table(arrow_arrays),
        "row_count": len(data_rows),
        "notices": notices,
        "totals": col_totals,
        "coverage": col_coverage,
        "inferred_date_orders": inferred_date_orders,
    }


# ---------------------------------------------------------------- CSV / Excel 解析入口
def _parse_csv(
    *,
    raw_path: Path,
    output_dir: Path | None,
    parse_config: dict[str, Any],
    expected_types: dict[tuple[str | None, str], str],
    original_name: str,
    tz_name: str,
    preview_only: bool,
) -> dict[str, Any]:
    try:
        raw = raw_path.read_bytes()
    except OSError:
        return _fail("FILE_UNREADABLE", csv_info=None)

    if not raw or _is_disguised_binary(raw):
        return _fail("FILE_UNREADABLE", csv_info=None)

    explicit_enc = parse_config.get("encoding")
    explicit_delim = parse_config.get("delimiter")
    explicit_date_order = parse_config.get("date_order")

    text, encoding, encoding_guessed = _decode_csv_bytes(raw, explicit_enc)
    if text is None or encoding is None:
        return _fail(
            "ENCODING_UNKNOWN",
            csv_info={
                "encoding": None,
                "encoding_guessed": False,
                "delimiter": explicit_delim,
                "date_order": explicit_date_order,
            },
        )

    if explicit_delim is not None:
        delimiter = explicit_delim
        quote_err_line = None
    else:
        delimiter, quote_err_line = _detect_csv_delimiter(text)

    if delimiter is None:
        # 分隔符识别不出来时，预览模式仍返回原始前 5 行文本方便用户判断
        preview_list: list[dict[str, Any]] = []
        if preview_only:
            raw_lines = [
                ln
                for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
                if ln.strip()
            ][: _PREVIEW_ROWS + 1]
            if raw_lines:
                preview_list = [
                    {
                        "sheet": None,
                        "columns": [raw_lines[0]],
                        "rows": [[ln] for ln in raw_lines[1 : _PREVIEW_ROWS + 1]],
                    }
                ]
        return {
            **_fail(
                "DELIMITER_UNKNOWN",
                csv_info={
                    "encoding": encoding,
                    "encoding_guessed": encoding_guessed,
                    "delimiter": None,
                    "date_order": explicit_date_order,
                },
            ),
            "preview": preview_list,
        }

    if quote_err_line is not None:
        return _fail(
            "QUOTE_UNCLOSED",
            problems=[{"sheet": None, "column": None, "rows": [quote_err_line], "row_count": 1}],
            csv_info={
                "encoding": encoding,
                "encoding_guessed": encoding_guessed,
                "delimiter": delimiter,
                "date_order": explicit_date_order,
            },
        )

    csv_info = {
        "encoding": encoding,
        "encoding_guessed": encoding_guessed,
        "delimiter": delimiter,
        "date_order": explicit_date_order,
    }

    # 预览模式仅读取首行与前 5 条非空数据行，不写 Parquet
    if preview_only:
        try:
            header_cells: list[str] | None = None
            sample_rows: list[list[str | None]] = []
            for idx, (_, cells) in enumerate(_scan_csv_records(text, delimiter, max_records=200)):
                if idx == 0:
                    header_cells = [c.strip() for c in cells]
                    continue
                if _is_empty_row_cells(cells):
                    continue
                sample_rows.append([_cell_to_preview_text(c) for c in cells])
                if len(sample_rows) >= _PREVIEW_ROWS:
                    break
        except _QuoteUnclosedError:
            return {"preview": []}
        if not header_cells:
            return {"preview": []}
        return {"preview": [{"sheet": None, "columns": header_cells, "rows": sample_rows}]}

    # 全量扫描 CSV
    try:
        all_records = list(_scan_csv_records(text, delimiter))
    except _QuoteUnclosedError as exc:
        return _fail(
            "QUOTE_UNCLOSED",
            problems=[{"sheet": None, "column": None, "rows": [exc.start_line], "row_count": 1}],
            csv_info=csv_info,
        )

    if not all_records:
        return _fail("FILE_UNREADABLE", csv_info=csv_info)

    header_line, raw_header = all_records[0]
    headers, header_problem = _validate_header(raw_header, sheet=None, row_no=header_line)
    if headers is None:
        assert header_problem is not None
        return _fail("HEADER_INVALID", problems=[header_problem], csv_info=csv_info)

    expected_width = len(headers)
    data_rows: list[tuple[int, list[Any]]] = []
    bad_width_rows: list[int] = []
    for row_no, cells in all_records[1:]:
        if _is_empty_row_cells(cells):
            continue
        if len(cells) != expected_width:
            bad_width_rows.append(row_no)
            continue
        data_rows.append((row_no, cells))

    if bad_width_rows:
        return _fail(
            "ROW_WIDTH",
            problems=[
                {
                    "sheet": None,
                    "column": None,
                    "rows": bad_width_rows[:_MAX_PROBLEM_ROWS],
                    "row_count": len(bad_width_rows),
                }
            ],
            csv_info=csv_info,
        )

    stem = Path(original_name).stem.strip() or original_name.strip() or "数据"
    conv = _infer_and_convert_table(
        sheet_name="data",
        report_sheet=None,
        display_name=stem,
        headers=headers,
        data_rows=data_rows,
        is_excel=False,
        parse_config=parse_config,
        expected_types=expected_types,
        tz_name=tz_name,
    )

    orders = conv["inferred_date_orders"]
    if explicit_date_order is None and len(orders) == 1:
        csv_info["date_order"] = next(iter(orders))

    if conv["failure_code"] is not None:
        return {
            **_fail(
                conv["failure_code"],
                problems=conv["problems"],
                csv_info=csv_info,
            ),
            "notices": conv["notices"],
        }

    if output_dir is not None:
        import pyarrow.parquet as pq

        output_dir.mkdir(parents=True, exist_ok=True)
        pq.write_table(conv["arrow_table"], str(output_dir / "0.parquet"))
        (output_dir / "manifest.json").write_text(
            json.dumps({"data": "0.parquet"}, ensure_ascii=False), encoding="utf-8"
        )

    return {
        "failure_code": None,
        "parser_version": PARSER_VERSION,
        "row_count": conv["row_count"],
        "tables": [conv["table"]],
        "csv": csv_info,
        "problems": [],
        "notices": conv["notices"],
        "totals": {"data": conv["totals"]},
        "coverage": {"data": conv["coverage"]},
    }


def _trim_excel_header(raw_header: list[Any], after_rows: list[list[Any]]) -> tuple[list[Any], int]:
    """裁掉表头末尾多余的纯空列，同时检查数据行是否越过表头列宽。"""
    last_header_col = -1
    for i, v in enumerate(raw_header):
        if not _is_empty_cell(v):
            last_header_col = i
    max_data_col = -1
    for r in after_rows:
        if _is_empty_row_cells(r):
            continue
        for i in range(len(r) - 1, -1, -1):
            if not _is_empty_cell(r[i]):
                if i > max_data_col:
                    max_data_col = i
                break
    width = max(last_header_col + 1, max_data_col + 1)
    if width <= 0:
        return [], 0
    padded = list(raw_header[:width])
    if len(padded) < width:
        padded.extend([""] * (width - len(padded)))
    return padded, width


def _parse_excel(
    *,
    raw_path: Path,
    file_format: str,
    output_dir: Path | None,
    parse_config: dict[str, Any],
    expected_types: dict[tuple[str | None, str], str],
    tz_name: str,
    preview_only: bool,
) -> dict[str, Any]:
    if file_format == "xlsx":
        if not _check_xlsx_archive(raw_path):
            return _fail("FILE_UNREADABLE", csv_info=None)
    elif file_format == "xls":
        if not _check_xls_magic(raw_path):
            return _fail("FILE_UNREADABLE", csv_info=None)
    else:
        return _fail("FILE_UNREADABLE", csv_info=None)

    try:
        from python_calamine import CalamineWorkbook

        wb = CalamineWorkbook.from_path(str(raw_path))
        sheet_names = list(wb.sheet_names)
    except Exception:  # noqa: BLE001 损坏或加密文件统一归类为 FILE_UNREADABLE
        return _fail("FILE_UNREADABLE", csv_info=None)

    if not sheet_names:
        return _fail("FILE_UNREADABLE", csv_info=None)

    header_rows_map: dict[str, int] = {
        item["sheet"]: int(item["row"]) for item in (parse_config.get("header_rows") or ())
    }

    if preview_only:
        previews: list[dict[str, Any]] = []
        for sname in sheet_names:
            try:
                raw_rows = wb.get_sheet_by_name(sname).to_python(skip_empty_area=False)
            except Exception:  # noqa: BLE001
                continue
            if not raw_rows or all(_is_empty_row_cells(r) for r in raw_rows):
                continue
            hdr_no = header_rows_map.get(sname, 1)
            if hdr_no > len(raw_rows):
                # 兜底取首行用于预览
                hdr_no = 1
            raw_hdr, width = _trim_excel_header(
                raw_rows[hdr_no - 1], raw_rows[hdr_no : hdr_no + 20]
            )
            cols = [(_cell_to_preview_text(c) or "") for c in raw_hdr]
            sample: list[list[str | None]] = []
            for r in raw_rows[hdr_no:]:
                if _is_empty_row_cells(r):
                    continue
                row_vals = [
                    _cell_to_preview_text(r[i] if i < len(r) else None) for i in range(width)
                ]
                sample.append(row_vals)
                if len(sample) >= _PREVIEW_ROWS:
                    break
            previews.append({"sheet": sname, "columns": cols, "rows": sample})
        return {"preview": previews}

    tables_meta: list[dict[str, Any]] = []
    arrow_tables: list[tuple[str, pa.Table]] = []
    all_notices: list[dict[str, Any]] = []
    all_problems: list[dict[str, Any]] = []
    failure_code: str | None = None
    total_rows = 0
    totals_by_table: dict[str, dict[str, str]] = {}
    coverage_by_table: dict[str, dict[str, dict[str, str]]] = {}

    for sname in sheet_names:
        try:
            raw_rows = wb.get_sheet_by_name(sname).to_python(skip_empty_area=False)
        except Exception:  # noqa: BLE001
            return _fail("FILE_UNREADABLE", csv_info=None)

        if not raw_rows or all(_is_empty_row_cells(r) for r in raw_rows):
            continue

        hdr_no = header_rows_map.get(sname, 1)
        if hdr_no < 1 or hdr_no > len(raw_rows):
            all_problems.append({"sheet": sname, "column": None, "rows": [hdr_no], "row_count": 1})
            failure_code = failure_code or "HEADER_INVALID"
            continue

        after_rows = raw_rows[hdr_no:]
        trimmed_hdr, width = _trim_excel_header(raw_rows[hdr_no - 1], after_rows)
        headers, header_problem = _validate_header(trimmed_hdr, sheet=sname, row_no=hdr_no)
        if headers is None:
            assert header_problem is not None
            all_problems.append(header_problem)
            failure_code = failure_code or "HEADER_INVALID"
            continue

        data_rows: list[tuple[int, list[Any]]] = []
        for offset, r in enumerate(after_rows):
            if _is_empty_row_cells(r):
                continue
            excel_row_no = hdr_no + 1 + offset
            padded = list(r[:width])
            if len(padded) < width:
                padded.extend([None] * (width - len(padded)))
            data_rows.append((excel_row_no, padded))

        conv = _infer_and_convert_table(
            sheet_name=sname,
            report_sheet=sname,
            display_name=sname,
            headers=headers,
            data_rows=data_rows,
            is_excel=True,
            parse_config=parse_config,
            expected_types=expected_types,
            tz_name=tz_name,
        )
        all_notices.extend(conv["notices"])
        if conv["failure_code"] is not None:
            if failure_code is None or conv["failure_code"] == "DATE_AMBIGUOUS":
                failure_code = conv["failure_code"]
            all_problems.extend(conv["problems"])
            continue

        tables_meta.append(conv["table"])
        arrow_tables.append((sname, conv["arrow_table"]))
        total_rows += conv["row_count"]
        totals_by_table[sname] = conv["totals"]
        coverage_by_table[sname] = conv["coverage"]

    if failure_code is not None:
        return {
            **_fail(failure_code, problems=all_problems, csv_info=None),
            "notices": all_notices,
        }

    if not tables_meta:
        return _fail("FILE_UNREADABLE", csv_info=None)

    if output_dir is not None:
        import pyarrow.parquet as pq

        output_dir.mkdir(parents=True, exist_ok=True)
        manifest: dict[str, str] = {}
        for idx, (sname, atable) in enumerate(arrow_tables):
            fname = f"{idx}.parquet"
            pq.write_table(atable, str(output_dir / fname))
            manifest[sname] = fname
        (output_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
        )

    return {
        "failure_code": None,
        "parser_version": PARSER_VERSION,
        "row_count": total_rows,
        "tables": tables_meta,
        "csv": None,
        "problems": [],
        "notices": all_notices,
        "totals": totals_by_table,
        "coverage": coverage_by_table,
    }


def _fail(
    code: str,
    *,
    problems: list[dict[str, Any]] | None = None,
    csv_info: dict[str, Any] | None,
) -> dict[str, Any]:
    return {
        "failure_code": code,
        "parser_version": PARSER_VERSION,
        "row_count": None,
        "tables": [],
        "csv": csv_info,
        "problems": problems or [],
        "notices": [],
        "totals": {},
        "coverage": {},
    }


def execute_request(req: dict[str, Any]) -> dict[str, Any]:
    """执行一次解析或预览请求，供子进程入口直接调用。"""
    raw_path = Path(req["input_path"])
    file_format = req["format"]
    output_dir = Path(req["output_dir"]) if req.get("output_dir") else None
    parse_config = req.get("parse_config") or {}
    raw_expected = req.get("expected_types") or []
    expected_types: dict[tuple[str | None, str], str] = {
        (item["sheet"], item["column"]): item["type"] for item in raw_expected
    }
    original_name = req.get("original_name") or raw_path.name
    tz_name = req.get("timezone") or "Asia/Shanghai"
    preview_only = bool(req.get("preview_only", False))

    if file_format == "csv":
        return _parse_csv(
            raw_path=raw_path,
            output_dir=output_dir,
            parse_config=parse_config,
            expected_types=expected_types,
            original_name=original_name,
            tz_name=tz_name,
            preview_only=preview_only,
        )
    return _parse_excel(
        raw_path=raw_path,
        file_format=file_format,
        output_dir=output_dir,
        parse_config=parse_config,
        expected_types=expected_types,
        tz_name=tz_name,
        preview_only=preview_only,
    )


def main() -> int:
    """受限子进程 CLI 入口：从 stdin 读取 JSON 请求，向 stdout 输出 JSON 结果。"""
    raw_in = sys.stdin.read()
    req = json.loads(raw_in)
    result = execute_request(req)
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
