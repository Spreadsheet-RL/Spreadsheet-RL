from __future__ import annotations

import contextlib
import datetime
import logging
import math
import os
import re
import shutil
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import openpyxl
from openpyxl.utils.exceptions import InvalidFileException

from .config import (
    EVAL_MODE_THREE_CHECK,
    EVAL_MODE_VALUES_ONLY,
    _get_eval_mode,
    _get_gt_cache_max_cells,
    _get_gt_cache_size,
    _get_gt_prepared_max_cells,
    _normalize_eval_mode,
    _recalc_volatile_gt,
)
from .inflight_cache import Inflight
from .inflight_cache import InflightLruCache


logger = logging.getLogger(__name__)
_GroundTruthInflight = Inflight  # compat alias for tests

def datetime_to_float(dt: datetime.datetime | datetime.date) -> float:
    if isinstance(dt, datetime.datetime):
        dt_value = dt
    else:
        dt_value = datetime.datetime.combine(dt, datetime.time())
    if dt_value.tzinfo is not None:
        dt_value = dt_value.replace(tzinfo=None)
    excel_start_date = datetime.datetime(1899, 12, 30)
    delta = dt_value - excel_start_date
    return round(delta.total_seconds() / 86400.0, 8)


def transform_value(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        v = round(float(v), 2)
    elif isinstance(v, datetime.time):
        v = (v.hour * 3600 + v.minute * 60 + v.second + v.microsecond / 1_000_000) / 86400.0
        v = round(v, 8)
    elif isinstance(v, datetime.datetime):
        v = datetime_to_float(v)
    elif isinstance(v, datetime.date):
        v = datetime_to_float(v)
    elif isinstance(v, str):
        try:
            parsed = float(v)
        except ValueError:
            pass
        else:
            if math.isfinite(parsed):
                v = round(parsed, 2)
    return v


_PRIMITIVE_EXACT_MATCH_TYPES = {bool, float, int, str}


def compare_cell_value(v1, v2) -> bool:
    if type(v1) is type(v2) and type(v1) in _PRIMITIVE_EXACT_MATCH_TYPES and v1 == v2:
        return True
    v1 = transform_value(v1)
    v2 = transform_value(v2)
    if (v1 == "" and v2 is None) or (v1 is None and v2 == ""):
        return True
    if (v1 == "" and v2 == "") or (v1 is None and v2 is None):
        return True
    if type(v1) is not type(v2):
        return False
    return v1 == v2


def col_num2name(n: int) -> str:
    name = ""
    while n > 0:
        n, remainder = divmod(n - 1, 26)
        name = chr(65 + remainder) + name
    return name


def col_name2num(name: str) -> int:
    num = 0
    for c in name:
        num = num * 26 + (ord(c) - ord("A") + 1)
    return num


_EXCEL_MAX_COLUMN = 16384
_EXCEL_MAX_ROW = 1048576
_A1_CELL_RE = r"[A-Z]{1,3}[0-9]{1,7}"
_A1_RANGE_RE = re.compile(rf"^{_A1_CELL_RE}(?::{_A1_CELL_RE})?$")
_A1_CELL_COORD_RE = re.compile(r"^([A-Z]{1,3})([0-9]{1,7})$")
_A1_COLUMN_RANGE_RE = re.compile(r"^[A-Z]{1,3}:[A-Z]{1,3}$")
_A1_RANGE_START_RE = re.compile(rf"^{_A1_CELL_RE}")
_GROUPED_SCAN_MAX_CELLS = 100_000
_GROUPED_SCAN_MIN_CELLS = 1_024
_GROUPED_SCAN_MAX_EXPANSION = 4
_HEX6_OR_8_RE = re.compile(r"^[0-9A-Fa-f]{6}(?:[0-9A-Fa-f]{2})?$")

_FillColorSpec = tuple[str, str | None]
_FontColorSpec = tuple[str, str | None]
_CellExtraSpec = tuple[bool, _FillColorSpec, _FontColorSpec]

_DEFAULT_FILL_SPEC: _FillColorSpec = ("none", None)
_DEFAULT_FONT_SPEC: _FontColorSpec = ("default_black", None)
_DEFAULT_CELL_EXTRA: _CellExtraSpec = (False, _DEFAULT_FILL_SPEC, _DEFAULT_FONT_SPEC)


def _is_zero_tint(color: object | None) -> bool:
    tint = getattr(color, "tint", 0.0)
    if tint in (None, 0, 0.0):
        return True
    try:
        return abs(float(tint)) < 1e-9
    except (TypeError, ValueError):
        return False


def _cell_has_formula(cell: object | None) -> bool:
    if cell is None:
        return False
    if getattr(cell, "data_type", None) == "f":
        return True
    value = getattr(cell, "value", None)
    return isinstance(value, str) and value.startswith("=")


def _extract_fill_spec(cell: object | None) -> _FillColorSpec:
    if cell is None or not bool(getattr(cell, "has_style", False)):
        return _DEFAULT_FILL_SPEC
    fill = getattr(cell, "fill", None)
    fill_type = getattr(fill, "fill_type", None)
    if fill_type in (None, "", "none"):
        return _DEFAULT_FILL_SPEC
    fg = getattr(fill, "fgColor", None)
    fg_type = getattr(fg, "type", None)
    if fg_type == "rgb":
        rgb = getattr(fg, "rgb", None)
        if isinstance(rgb, str) and _HEX6_OR_8_RE.fullmatch(rgb):
            return ("rgb", rgb[-6:].upper())
        return _DEFAULT_FILL_SPEC
    if fg_type == "theme" and getattr(fg, "theme", None) == 0 and _is_zero_tint(fg):
        return ("white_non_rgb", None)
    if fg_type == "indexed" and getattr(fg, "indexed", None) in (9, 64, 65):
        return ("white_non_rgb", None)
    return ("other", None)


def _extract_font_spec(cell: object | None) -> _FontColorSpec:
    if cell is None or not bool(getattr(cell, "has_style", False)):
        return _DEFAULT_FONT_SPEC
    font = getattr(cell, "font", None)
    fc = getattr(font, "color", None)
    if fc is None:
        return _DEFAULT_FONT_SPEC
    fc_type = getattr(fc, "type", None)
    if fc_type in (None, "auto"):
        return _DEFAULT_FONT_SPEC
    if fc_type == "rgb":
        rgb = getattr(fc, "rgb", None)
        if isinstance(rgb, str) and _HEX6_OR_8_RE.fullmatch(rgb):
            hex6 = rgb[-6:].upper()
            if hex6 == "000000":
                return _DEFAULT_FONT_SPEC
            return ("rgb", hex6)
        return _DEFAULT_FONT_SPEC
    if fc_type == "theme":
        theme = getattr(fc, "theme", None)
        if theme == 1 and _is_zero_tint(fc):
            return _DEFAULT_FONT_SPEC
        if theme == 0 and _is_zero_tint(fc):
            return ("white_non_rgb", None)
        return ("other", None)
    if fc_type == "indexed":
        indexed = getattr(fc, "indexed", None)
        if indexed in (8, 64):
            return _DEFAULT_FONT_SPEC
        if indexed == 9:
            return ("white_non_rgb", None)
        return ("other", None)
    return ("other", None)


def _extract_cell_extra(cell: object | None) -> _CellExtraSpec:
    if cell is None:
        return _DEFAULT_CELL_EXTRA
    return (
        _cell_has_formula(cell),
        _extract_fill_spec(cell),
        _extract_font_spec(cell),
    )


def _fill_mismatch_message(
    coord: str,
    gt_fill: _FillColorSpec,
    proc_fill: _FillColorSpec,
) -> str | None:
    gt_kind, gt_rgb = gt_fill
    proc_kind, proc_rgb = proc_fill
    if gt_kind == "other":
        return None
    if gt_kind == "white_non_rgb":
        if proc_kind == "rgb" and proc_rgb != "FFFFFF":
            return f"Fill color mismatch at {coord}: expected unfilled/white cell, your workbook has #{proc_rgb}"
        return None
    if gt_kind == "none":
        if proc_kind == "rgb" and proc_rgb != "FFFFFF":
            return f"Fill color mismatch at {coord}: expected no fill, your workbook has #{proc_rgb}"
        return None
    assert gt_rgb is not None
    if gt_rgb == "FFFFFF":
        if proc_kind in ("none", "white_non_rgb") or (proc_kind == "rgb" and proc_rgb == "FFFFFF"):
            return None
        got = f"#{proc_rgb}" if proc_kind == "rgb" else "non-RGB fill"
        return f"Fill color mismatch at {coord}: expected RGB #FFFFFF, your workbook has {got}"
    if proc_kind == "rgb" and proc_rgb == gt_rgb:
        return None
    got = (
        f"#{proc_rgb}"
        if proc_kind == "rgb"
        else ("none" if proc_kind == "none" else "non-RGB fill")
    )
    return f"Fill color mismatch at {coord}: expected RGB #{gt_rgb}, your workbook has {got}"


def _font_mismatch_message(
    coord: str,
    gt_font: _FontColorSpec,
    proc_font: _FontColorSpec,
) -> str | None:
    gt_kind, gt_rgb = gt_font
    proc_kind, proc_rgb = proc_font
    if gt_kind == "other":
        return None
    if gt_kind == "default_black":
        if proc_kind == "rgb":
            return f"Font color mismatch at {coord}: expected default/black font, your workbook has #{proc_rgb}"
        return None
    if gt_kind == "white_non_rgb":
        if proc_kind == "rgb" and proc_rgb != "FFFFFF":
            return f"Font color mismatch at {coord}: expected white font, your workbook has #{proc_rgb}"
        return None
    assert gt_rgb is not None
    if gt_rgb == "FFFFFF" and proc_kind == "white_non_rgb":
        return None
    if proc_kind == "rgb" and proc_rgb == gt_rgb:
        return None
    got = (
        f"#{proc_rgb}"
        if proc_kind == "rgb"
        else ("default/black" if proc_kind == "default_black" else "non-RGB color")
    )
    return f"Font color mismatch at {coord}: expected RGB #{gt_rgb}, your workbook has {got}"


def _cell_extra_mismatch_message(
    coord: str,
    gt_extra: _CellExtraSpec,
    *,
    style_cell: object | None,
    formula_cell: object | None = None,
) -> str | None:
    gt_has_formula, gt_fill, gt_font = gt_extra
    if gt_has_formula and not _cell_has_formula(formula_cell):
        return (
            f"Formula mismatch at {coord}: reference cell holds a formula, "
            "your workbook has a non-formula value"
        )
    fill_msg = _fill_mismatch_message(coord, gt_fill, _extract_fill_spec(style_cell))
    if fill_msg is not None:
        return fill_msg
    return _font_mismatch_message(coord, gt_font, _extract_font_spec(style_cell))


class AnswerPositionError(ValueError):
    pass


@dataclass(frozen=True)
class _PreparedRange:
    sheet_name: str
    cell_range: str
    min_col: int
    min_row: int
    max_col: int
    max_row: int
    gt_missing: bool
    expected_rows: tuple[tuple[object | None, ...], ...]
    expected_extra_rows: tuple[tuple[_CellExtraSpec, ...], ...] = ()
    has_gt_formula: bool = False


@dataclass(frozen=True)
class _PreparedGroundTruth:
    ranges: tuple[_PreparedRange, ...]


@dataclass(frozen=True)
class _GroundTruthCacheEntry:
    prepared: _PreparedGroundTruth | None
    error: str | None
    prepared_cell_count: int = 0
    cacheable: bool = True


_VOLATILE_NONE = ""
_VOLATILE_TODAY = "today"
_VOLATILE_NOW = "now"
_VOLATILE_XML_HINT_RE = re.compile(rb"today|now", re.IGNORECASE)
_FORMULA_LITERAL_OR_SHEET_RE = re.compile(r'"(?:""|[^"])*"|\'(?:\'\'|[^\'])*\'(?=\s*!)')
_VOLATILE_DATETIME_FN_RE = re.compile(
    r"(?<![A-Za-z0-9_.])(?:_xlfn\.)?(TODAY|NOW)\s*\(\s*\)",
    re.IGNORECASE,
)
_VOLATILE_FORMULA_LOCAL_TAGS = frozenset(
    {"f", "definedName", "calculatedColumnFormula", "totalsRowFormula"}
)

_GT_INFLIGHT_WAIT_S = 30.0
_GT_LRU_CACHE: InflightLruCache[tuple[object, ...], _GroundTruthCacheEntry] = InflightLruCache(
    max_size_getter=_get_gt_cache_size,
    inflight_wait_s_getter=lambda: _GT_INFLIGHT_WAIT_S,
    max_weight_getter=_get_gt_cache_max_cells,
    weight_getter=lambda entry: entry.prepared_cell_count,
)
_GT_CACHE_LOCK = _GT_LRU_CACHE.lock
_GT_CACHE = _GT_LRU_CACHE.cache
_GT_INFLIGHT = _GT_LRU_CACHE.inflight

_GT_VOLATILE_LRU_CACHE: InflightLruCache[tuple[str, int, int], str] = InflightLruCache(
    max_size_getter=lambda: 0 if _get_gt_cache_size() <= 0 else max(256, _get_gt_cache_size() * 4),
    inflight_wait_s_getter=lambda: _GT_INFLIGHT_WAIT_S,
)


def _current_local_date_iso() -> str:
    return datetime.date.today().isoformat()


def _scan_xlsx_datetime_volatility(gt_path: Path) -> str:
    found_today = False
    try:
        with zipfile.ZipFile(gt_path, "r") as zf:
            for name in zf.namelist():
                nl = name.lower()
                if not (
                    (nl.startswith(("xl/worksheets/", "xl/tables/")) or nl == "xl/workbook.xml")
                    and nl.endswith(".xml")
                ):
                    continue
                raw = zf.read(name)
                if not raw.startswith((b"\xff\xfe", b"\xfe\xff")) and _VOLATILE_XML_HINT_RE.search(raw) is None:
                    continue
                root = ET.fromstring(raw)
                for el in root.iter():
                    tag = el.tag
                    local_tag = tag.rsplit("}", 1)[-1] if "}" in tag else tag
                    if local_tag not in _VOLATILE_FORMULA_LOCAL_TAGS:
                        continue
                    formula_text = el.text
                    if not formula_text:
                        continue
                    scrubbed = _FORMULA_LITERAL_OR_SHEET_RE.sub(" ", formula_text)
                    for match in _VOLATILE_DATETIME_FN_RE.finditer(scrubbed):
                        if match.group(1).upper() == "NOW":
                            return _VOLATILE_NOW
                        found_today = True
    except (OSError, zipfile.BadZipFile, ET.ParseError):
        return _VOLATILE_NONE
    return _VOLATILE_TODAY if found_today else _VOLATILE_NONE


def _detect_gt_datetime_volatility(gt_path: Path) -> str:
    try:
        stat = gt_path.stat()
        resolved = str(gt_path.resolve())
    except OSError:
        return _VOLATILE_NONE
    vkey = (resolved, int(stat.st_mtime_ns), int(stat.st_size))
    return _GT_VOLATILE_LRU_CACHE.get_or_compute(
        vkey,
        lambda: _scan_xlsx_datetime_volatility(gt_path),
    )


def has_volatile_datetime_formula(gt_file: str | Path) -> bool:
    if not _recalc_volatile_gt():
        return False
    return bool(_detect_gt_datetime_volatility(Path(gt_file)))


@contextlib.contextmanager
def _recalculated_gt_copy(gt_path: Path, recalc_fn: Callable[[Path], None]):
    tmp_dir = Path(tempfile.mkdtemp(prefix="reward_gt_recalc_"))
    try:
        suffix = gt_path.suffix if gt_path.suffix else ".xlsx"
        temp_gt_path = tmp_dir / f"target{suffix}"
        shutil.copyfile(gt_path, temp_gt_path)
        recalc_fn(temp_gt_path)
        yield temp_gt_path
    finally:
        delays_s = (0.0, 0.1, 0.5) if os.name == "nt" else (0.0,)
        for delay_s in delays_s:
            if delay_s:
                time.sleep(delay_s)
            try:
                shutil.rmtree(tmp_dir)
                break
            except FileNotFoundError:
                break
            except OSError:
                continue


def _estimate_answer_position_cells(answer_position: str) -> int | None:
    try:
        parsed_ranges = parse_answer_position(answer_position, default_sheet_name="Sheet1")
    except AnswerPositionError:
        return None

    total_cells = 0
    for _, cell_range in parsed_ranges:
        if _A1_COLUMN_RANGE_RE.fullmatch(cell_range):
            return _get_gt_prepared_max_cells() + 1
        try:
            min_col, min_row, max_col, max_row = _cell_range_boundaries(cell_range)
        except AnswerPositionError:
            return None
        total_cells += (max_col - min_col + 1) * (max_row - min_row + 1)
    return total_cells


def _extract_range_values(
    worksheet,
    *,
    min_col: int,
    min_row: int,
    max_col: int,
    max_row: int,
) -> tuple[tuple[object | None, ...], ...]:
    iter_rows = worksheet.iter_rows(
        min_row=min_row,
        max_row=max_row,
        min_col=min_col,
        max_col=max_col,
        values_only=True,
    )

    expected_cols = max_col - min_col + 1
    empty_row = (None,) * expected_cols
    rows: list[tuple[object | None, ...]] = []
    for _ in range(min_row, max_row + 1):
        try:
            row = next(iter_rows)
        except StopIteration:
            row = empty_row
        rows.append(tuple(row[offset] if offset < len(row) else None for offset in range(expected_cols)))
    return tuple(rows)


def _extract_range_extras(
    worksheet,
    *,
    min_col: int,
    min_row: int,
    max_col: int,
    max_row: int,
) -> tuple[tuple[_CellExtraSpec, ...], ...]:
    iter_rows = worksheet.iter_rows(
        min_row=min_row,
        max_row=max_row,
        min_col=min_col,
        max_col=max_col,
        values_only=False,
    )

    expected_cols = max_col - min_col + 1
    empty_row = (None,) * expected_cols
    rows: list[tuple[_CellExtraSpec, ...]] = []
    for _ in range(min_row, max_row + 1):
        try:
            row = next(iter_rows)
        except StopIteration:
            row = empty_row
        rows.append(
            tuple(
                _extract_cell_extra(row[offset]) if offset < len(row) else _DEFAULT_CELL_EXTRA
                for offset in range(expected_cols)
            )
        )
    return tuple(rows)


def _resolve_sheet_name(workbook, sheet_name: str) -> str | None:
    if sheet_name in workbook.sheetnames:
        return sheet_name
    folded = sheet_name.casefold()
    for candidate in workbook.sheetnames:
        if candidate.casefold() == folded:
            return candidate
    stripped = sheet_name.strip()
    if stripped and stripped != sheet_name:
        if stripped in workbook.sheetnames:
            return stripped
        stripped_folded = stripped.casefold()
        for candidate in workbook.sheetnames:
            if candidate.casefold() == stripped_folded:
                return candidate
    return None


def _ground_truth_cache_key(gt_path: Path, answer_position: str) -> tuple[str, str, int, int]:
    stat = gt_path.stat()
    resolved = gt_path.resolve()
    return str(resolved), answer_position, int(stat.st_mtime_ns), int(stat.st_size)


def _prepare_ground_truth(gt_path: Path, answer_position: str) -> _GroundTruthCacheEntry:
    wb_gt = None
    wb_gt_meta = None
    try:
        try:
            wb_gt = openpyxl.load_workbook(
                filename=str(gt_path),
                data_only=True,
                read_only=True,
                keep_links=False,
            )
            wb_gt_meta = openpyxl.load_workbook(
                filename=str(gt_path),
                data_only=False,
                read_only=True,
                keep_links=False,
            )
        except (OSError, zipfile.BadZipFile, InvalidFileException) as exc:
            logger.warning(f"[eval] Failed to load ground truth workbook ({gt_path}): {type(exc).__name__}: {exc}")
            return _GroundTruthCacheEntry(
                prepared=None,
                error="Failed to load ground truth workbook",
            )

        if not wb_gt.sheetnames:
            logger.warning(f"[eval] Ground truth workbook has no worksheets: {gt_path}")
            return _GroundTruthCacheEntry(
                prepared=None,
                error="Ground truth workbook has no worksheets",
            )

        try:
            parsed_ranges = parse_answer_position(
                answer_position, default_sheet_name=wb_gt.sheetnames[0]
            )
        except AnswerPositionError as exc:
            return _GroundTruthCacheEntry(prepared=None, error=str(exc))

        prepared_ranges: list[_PreparedRange] = []
        prepared_cell_count = 0
        for sheet_name, cell_range in parsed_ranges:
            gt_sheet_name = _resolve_sheet_name(wb_gt, sheet_name)
            ws_gt = wb_gt[gt_sheet_name] if gt_sheet_name is not None else None
            ws_gt_meta = (
                wb_gt_meta[gt_sheet_name]
                if gt_sheet_name is not None and gt_sheet_name in wb_gt_meta.sheetnames
                else None
            )
            max_row_hint = max(1, int(ws_gt.max_row or 1)) if ws_gt is not None else 1
            min_col, min_row, max_col, max_row = _cell_range_boundaries(
                cell_range,
                max_row_hint=max_row_hint,
            )
            if gt_sheet_name is None:
                prepared_ranges.append(
                    _PreparedRange(
                        sheet_name=sheet_name,
                        cell_range=cell_range,
                        min_col=min_col,
                        min_row=min_row,
                        max_col=max_col,
                        max_row=max_row,
                        gt_missing=True,
                        expected_rows=(),
                        expected_extra_rows=(),
                    )
                )
                continue

            expected_rows = _extract_range_values(
                ws_gt,
                min_col=min_col,
                min_row=min_row,
                max_col=max_col,
                max_row=max_row,
            )
            expected_extra_rows = (
                _extract_range_extras(
                    ws_gt_meta,
                    min_col=min_col,
                    min_row=min_row,
                    max_col=max_col,
                    max_row=max_row,
                )
                if ws_gt_meta is not None
                else ()
            )
            has_gt_formula = any(
                extra[0]
                for extra_row in expected_extra_rows
                for extra in extra_row
            )
            prepared_cell_count += (max_col - min_col + 1) * (max_row - min_row + 1)
            prepared_ranges.append(
                _PreparedRange(
                    sheet_name=sheet_name,
                    cell_range=cell_range,
                    min_col=min_col,
                    min_row=min_row,
                    max_col=max_col,
                    max_row=max_row,
                    gt_missing=False,
                    expected_rows=expected_rows,
                    expected_extra_rows=expected_extra_rows,
                    has_gt_formula=has_gt_formula,
                )
            )

        return _GroundTruthCacheEntry(
            prepared=_PreparedGroundTruth(ranges=tuple(prepared_ranges)),
            error=None,
            prepared_cell_count=prepared_cell_count,
        )
    finally:
        if wb_gt_meta is not None:
            try:
                wb_gt_meta.close()
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[eval] wb_gt_meta.close failed: {type(exc).__name__}: {exc}")
        if wb_gt is not None:
            try:
                wb_gt.close()
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[eval] wb_gt.close failed: {type(exc).__name__}: {exc}")


def _get_or_prepare_ground_truth(
    gt_path: Path,
    answer_position: str,
    *,
    volatility: str = _VOLATILE_NONE,
    recalc_fn: Callable[[Path], None] | None = None,
    eval_date: str | None = None,
) -> _GroundTruthCacheEntry:
    if volatility == _VOLATILE_NOW and recalc_fn is not None:
        with _recalculated_gt_copy(gt_path, recalc_fn) as temp_gt:
            return _prepare_ground_truth(temp_gt, answer_position)

    use_today_recalc = volatility == _VOLATILE_TODAY and recalc_fn is not None
    active_date = (eval_date or _current_local_date_iso()) if use_today_recalc else ""
    try:
        base_key = _ground_truth_cache_key(gt_path, answer_position)
    except OSError as exc:
        logger.warning(f"[eval] Failed to stat ground truth workbook ({gt_path}): {type(exc).__name__}: {exc}")
        return _GroundTruthCacheEntry(
            prepared=None,
            error="Failed to stat ground truth workbook",
        )
    cache_key: tuple[object, ...] = (*base_key, active_date) if active_date else base_key

    if use_today_recalc:
        assert recalc_fn is not None

        def _compute_today_gt() -> _GroundTruthCacheEntry:
            start_date = _current_local_date_iso()
            with _recalculated_gt_copy(gt_path, recalc_fn) as temp_gt:
                entry = _prepare_ground_truth(temp_gt, answer_position)
            end_date = _current_local_date_iso()
            if start_date != active_date or end_date != active_date:
                return _GroundTruthCacheEntry(
                    prepared=entry.prepared,
                    error=entry.error,
                    prepared_cell_count=entry.prepared_cell_count,
                    cacheable=False,
                )
            return entry

        return _GT_LRU_CACHE.get_or_compute(
            cache_key,
            _compute_today_gt,
            should_cache=lambda entry: entry.error is None and entry.cacheable,
        )

    return _GT_LRU_CACHE.get_or_compute(
        cache_key,
        lambda: _prepare_ground_truth(gt_path, answer_position),
        should_cache=lambda entry: entry.error is None and entry.cacheable,
    )


def _split_answer_position(answer_position: str) -> list[str]:
    """
    Split an answer_position string into individual sheet/range tokens.

    We split on commas, but allow commas inside a quoted sheet name, e.g.:
      'My, Sheet'!A1:B2

    We intentionally only treat a leading quote (after optional whitespace) as the
    start of a quoted sheet name. This keeps us resilient to malformed inputs
    like: Sheet1'!A1:B2 (dangling apostrophe).
    """
    tokens: list[str] = []
    buf: list[str] = []
    in_quoted_sheet_name = False
    at_token_start = True

    def _flush_token() -> None:
        token = "".join(buf).strip()
        if token:
            tokens.append(token)

    i = 0
    while i < len(answer_position):
        ch = answer_position[i]

        # Allow benign wrappers (whitespace, double-quotes) before the token proper.
        # This helps with inputs like:  "'My, Sheet'!A1:B2,'Other'!C3:D4"
        if at_token_start and (ch.isspace() or ch == '"'):
            buf.append(ch)
            i += 1
            continue

        if at_token_start and ch == "'":
            in_quoted_sheet_name = True
            at_token_start = False
            buf.append(ch)
            i += 1
            continue

        at_token_start = False

        if in_quoted_sheet_name and ch == "'":
            # Excel escapes an apostrophe inside a quoted sheet name as ''.
            if i + 1 < len(answer_position) and answer_position[i + 1] == "'":
                buf.append("'")
                buf.append("'")
                i += 2
                continue

            # End quoted sheet name if this quote is followed by:
            #   - a sheet separator (!), or
            #   - a token separator (,), or
            #   - a direct range start (malformed form like: 'Sheet!'A1:B2), or
            #   - the end of the string
            lookahead = answer_position[i + 1 :].lstrip()
            if (
                not lookahead
                or lookahead.startswith(("!", ","))
                or _A1_RANGE_START_RE.match(lookahead) is not None
            ):
                in_quoted_sheet_name = False

            buf.append(ch)
            i += 1
            continue

        if ch == "," and not in_quoted_sheet_name:
            _flush_token()
            buf = []
            at_token_start = True
            i += 1
            continue

        buf.append(ch)
        i += 1

    _flush_token()
    return tokens


def _normalize_sheet_name(sheet_name: str) -> str:
    # Drop obvious wrapper quotes first (common when passing through JSON/CLI).
    name = sheet_name.strip(" \t\n\r\f\v\"")

    if len(name) >= 2 and name[0] == "'" and name[-1] == "'":
        # Unwrap and unescape Excel-style '' -> '
        name = name[1:-1].replace("''", "'")
        return name

    # Handle malformed/dangling apostrophes like: Sheet1'!A1
    if name.startswith("'") and not name.endswith("'"):
        name = name[1:]
    elif name.endswith("'") and not name.startswith("'"):
        name = name[:-1]
    return name.strip()


def _normalize_cell_range(cell_range: str) -> str:
    # Drop obvious wrapper quotes first (common when passing through JSON/CLI).
    rng = cell_range.strip(" \t\n\r\f\v\"'")
    rng = rng.replace(" ", "")
    rng = rng.replace("\uff1a", ":")
    rng = rng.replace("：", ":")
    rng = rng.upper()

    # Recover malformed shorthand like "BD2:308" -> "BD2:BD308".
    match = re.fullmatch(r"^([A-Z]{1,3})([0-9]{1,7}):([0-9]{1,7})$", rng)
    if match is not None:
        col = match.group(1)
        start_row = match.group(2)
        end_row = match.group(3)
        return f"{col}{start_row}:{col}{end_row}"

    return rng


def _normalize_answer_position_text(answer_position: str) -> str:
    text = answer_position
    # Normalize common Unicode punctuation variants seen in dataset sources.
    text = text.replace("\uff1a", ":")
    text = text.replace("\u2018", "'").replace("\u2019", "'")
    text = text.replace("：", ":")
    text = text.replace("‘", "'").replace("’", "'")
    return text


def _is_supported_cell_range(cell_range: str) -> bool:
    if not (_A1_RANGE_RE.fullmatch(cell_range) or _A1_COLUMN_RANGE_RE.fullmatch(cell_range)):
        return False
    try:
        _cell_range_boundaries(
            cell_range,
            max_row_hint=1 if _A1_COLUMN_RANGE_RE.fullmatch(cell_range) else None,
        )
    except AnswerPositionError:
        return False
    return True


def parse_answer_position(answer_position: str, *, default_sheet_name: str) -> list[tuple[str, str]]:
    """
    Parse answer_position into a list of (sheet_name, cell_range) pairs.

    Supported forms:
      - A1
      - A1:B2
      - Sheet1!A1
      - Sheet1!A1:B2
      - 'Sheet With Spaces'!A1:B2

    Multiple tokens can be separated by commas.
    """
    if not isinstance(answer_position, str) or not answer_position.strip():
        raise AnswerPositionError("answer_position is empty")

    answer_position = _normalize_answer_position_text(answer_position)
    tokens = _split_answer_position(answer_position)

    parsed: list[tuple[str, str]] = []
    for token in tokens:
        token = token.strip(" \t\n\r\f\v\"")
        if not token:
            continue

        if "!" in token:
            if token.count("!") > 1:
                sheet_part, range_part = token.split("!", 1)
                # Recover malformed pattern like "'Received'!'Received!A1:G16'".
                # We only salvage when extra "!" appears inside a quoted range fragment.
                if "!" in range_part and range_part.lstrip().startswith("'"):
                    range_part = range_part.rsplit("!", 1)[-1]
                else:
                    raise AnswerPositionError(
                        f"Malformed sheet reference (multiple '!' characters): {token!r}"
                    )
            else:
                sheet_part, range_part = token.split("!", 1)
            sheet_name = _normalize_sheet_name(sheet_part)
            if not sheet_name:
                raise AnswerPositionError(f"Empty sheet name in token: {token!r}")
        else:
            sheet_name = default_sheet_name
            range_part = token

        cell_range = _normalize_cell_range(range_part)
        if not _is_supported_cell_range(cell_range):
            raise AnswerPositionError(
                f"Invalid cell range: {range_part!r} (normalized: {cell_range!r})"
            )

        parsed.append((sheet_name, cell_range))

    if not parsed:
        raise AnswerPositionError("answer_position is empty")

    return parsed


def _cell_range_boundaries(
    cell_range: str,
    *,
    max_row_hint: int | None = None,
) -> tuple[int, int, int, int]:
    if _A1_COLUMN_RANGE_RE.fullmatch(cell_range):
        start_col_name, end_col_name = cell_range.split(":", 1)
        start_col = col_name2num(start_col_name)
        end_col = col_name2num(end_col_name)
        min_col, max_col = sorted((start_col, end_col))
        if min_col < 1 or max_col > _EXCEL_MAX_COLUMN:
            raise AnswerPositionError(f"Column out of Excel bounds: {cell_range!r}")

        if max_row_hint is None:
            raise AnswerPositionError(
                f"Column-only range requires max_row_hint: {cell_range!r}"
            )
        max_row = max(1, int(max_row_hint))
        return min_col, 1, max_col, max_row

    if ":" in cell_range:
        start_cell, end_cell = cell_range.split(":", 1)
    else:
        start_cell, end_cell = cell_range, cell_range

    match_start = _A1_CELL_COORD_RE.fullmatch(start_cell)
    match_end = _A1_CELL_COORD_RE.fullmatch(end_cell)
    if match_start is None or match_end is None:
        raise AnswerPositionError(f"Invalid cell range: {cell_range!r}")

    start_col = col_name2num(match_start.group(1))
    start_row = int(match_start.group(2))
    end_col = col_name2num(match_end.group(1))
    end_row = int(match_end.group(2))

    min_col, max_col = sorted((start_col, end_col))
    min_row, max_row = sorted((start_row, end_row))
    if min_col < 1 or max_col > _EXCEL_MAX_COLUMN:
        raise AnswerPositionError(f"Column out of Excel bounds: {cell_range!r}")
    if min_row < 1 or max_row > _EXCEL_MAX_ROW:
        raise AnswerPositionError(f"Row out of Excel bounds: {cell_range!r}")
    return min_col, min_row, max_col, max_row


def _range_cell_count(item: _PreparedRange) -> int:
    return (item.max_col - item.min_col + 1) * (item.max_row - item.min_row + 1)


def _grouped_scan_bounds(
    indexed_ranges: list[tuple[int, _PreparedRange]],
) -> tuple[int, int, int, int, int]:
    min_col = min(item.min_col for _, item in indexed_ranges)
    min_row = min(item.min_row for _, item in indexed_ranges)
    max_col = max(item.max_col for _, item in indexed_ranges)
    max_row = max(item.max_row for _, item in indexed_ranges)
    bounding_cells = (max_col - min_col + 1) * (max_row - min_row + 1)
    return min_col, min_row, max_col, max_row, bounding_cells


def _can_merge_grouped_scan(*, bounding_cells: int, requested_cells: int) -> bool:
    return bounding_cells <= _GROUPED_SCAN_MAX_CELLS and bounding_cells <= max(
        _GROUPED_SCAN_MIN_CELLS,
        requested_cells * _GROUPED_SCAN_MAX_EXPANSION,
    )


@dataclass
class _GroupedScanState:
    indexed_ranges: list[tuple[int, _PreparedRange]]
    min_col: int
    min_row: int
    max_col: int
    max_row: int
    requested_cells: int


def _plan_grouped_scans(
    indexed_ranges: list[tuple[int, _PreparedRange]],
) -> list[list[tuple[int, _PreparedRange]]]:
    groups: list[_GroupedScanState] = []
    current_group: _GroupedScanState | None = None
    previous_index: int | None = None
    for indexed_range in indexed_ranges:
        index, item = indexed_range
        item_cells = _range_cell_count(item)
        if current_group is not None and previous_index is not None and index == previous_index + 1:
            min_col = min(current_group.min_col, item.min_col)
            min_row = min(current_group.min_row, item.min_row)
            max_col = max(current_group.max_col, item.max_col)
            max_row = max(current_group.max_row, item.max_row)
            bounding_cells = (max_col - min_col + 1) * (max_row - min_row + 1)
            requested_cells = current_group.requested_cells + item_cells
            if _can_merge_grouped_scan(
                bounding_cells=bounding_cells,
                requested_cells=requested_cells,
            ):
                current_group.indexed_ranges.append(indexed_range)
                current_group.min_col = min_col
                current_group.min_row = min_row
                current_group.max_col = max_col
                current_group.max_row = max_row
                current_group.requested_cells = requested_cells
                previous_index = index
                continue

        current_group = _GroupedScanState(
            indexed_ranges=[indexed_range],
            min_col=item.min_col,
            min_row=item.min_row,
            max_col=item.max_col,
            max_row=item.max_row,
            requested_cells=item_cells,
        )
        groups.append(current_group)
        previous_index = index
    return [group.indexed_ranges for group in groups]


def _compare_grouped_range_values(
    worksheet,
    indexed_ranges: list[tuple[int, _PreparedRange]],
    *,
    check_extras: bool = False,
    formula_worksheet=None,
) -> tuple[str | None, dict[int, str | None]]:
    min_col, min_row, max_col, max_row, _ = _grouped_scan_bounds(indexed_ranges)
    use_cell_objects = check_extras and any(
        bool(item.expected_extra_rows) for _, item in indexed_ranges
    )
    need_formula_scan = (
        use_cell_objects
        and formula_worksheet is not None
        and any(item.has_gt_formula for _, item in indexed_ranges)
    )
    iter_rows = worksheet.iter_rows(
        min_row=min_row,
        max_row=max_row,
        min_col=min_col,
        max_col=max_col,
        values_only=not use_cell_objects,
    )
    iter_formula_rows = (
        formula_worksheet.iter_rows(
            min_row=min_row,
            max_row=max_row,
            min_col=min_col,
            max_col=max_col,
            values_only=False,
        )
        if need_formula_scan
        else None
    )
    starts: dict[int, list[tuple[int, _PreparedRange]]] = {}
    stops: dict[int, list[int]] = {}
    mismatches: dict[int, str] = {}
    for index, item in indexed_ranges:
        starts.setdefault(item.min_row, []).append((index, item))
        stops.setdefault(item.max_row + 1, []).append(index)

    ordered_indices = sorted(index for index, _ in indexed_ranges)
    early_indices = [ordered_indices[0]]
    for index in ordered_indices[1:]:
        if index != early_indices[-1] + 1:
            break
        early_indices.append(index)

    active: dict[int, _PreparedRange] = {}
    completed: set[int] = set()
    early_offset = 0
    for row_idx in range(min_row, max_row + 1):
        for index in stops.get(row_idx, ()):
            active.pop(index, None)
        for index, item in starts.get(row_idx, ()):
            active[index] = item
        row = next(iter_rows, ())
        formula_row = next(iter_formula_rows, ()) if iter_formula_rows is not None else ()
        for index, item in active.items():
            if index in mismatches:
                continue
            start = item.min_col - min_col
            expected_cols = item.max_col - item.min_col + 1
            slice_items = (
                tuple(row[start : start + expected_cols]) if start < len(row) else ()
            )
            if len(slice_items) < expected_cols:
                slice_items += (None,) * (expected_cols - len(slice_items))
            formula_cells = (
                tuple(formula_row[start : start + expected_cols])
                if iter_formula_rows is not None and start < len(formula_row)
                else ()
            )
            if iter_formula_rows is not None and len(formula_cells) < expected_cols:
                formula_cells += (None,) * (expected_cols - len(formula_cells))
            expected_offset = row_idx - item.min_row
            expected_row = (
                item.expected_rows[expected_offset]
                if expected_offset < len(item.expected_rows)
                else (None,) * expected_cols
            )
            expected_extra_row = (
                item.expected_extra_rows[expected_offset]
                if use_cell_objects and expected_offset < len(item.expected_extra_rows)
                else ()
            )
            for offset in range(expected_cols):
                v_gt = expected_row[offset] if offset < len(expected_row) else None
                raw_entry = slice_items[offset]
                v_proc = getattr(raw_entry, "value", None) if use_cell_objects else raw_entry
                coord = f"{col_num2name(item.min_col + offset)}{row_idx}"
                if not compare_cell_value(v_gt, v_proc):
                    mismatches[index] = (
                        f"Value mismatch at {coord}: your workbook has {v_proc!r}"
                    )
                    break
                if use_cell_objects and item.expected_extra_rows:
                    gt_extra = (
                        expected_extra_row[offset]
                        if offset < len(expected_extra_row)
                        else _DEFAULT_CELL_EXTRA
                    )
                    formula_cell = (
                        formula_cells[offset]
                        if iter_formula_rows is not None
                        else None
                    )
                    extra_msg = _cell_extra_mismatch_message(
                        coord,
                        gt_extra,
                        style_cell=raw_entry,
                        formula_cell=formula_cell,
                    )
                    if extra_msg is not None:
                        mismatches[index] = extra_msg
                        break

        for index, item in active.items():
            if row_idx == item.max_row:
                completed.add(index)

        while early_offset < len(early_indices):
            index = early_indices[early_offset]
            mismatch = mismatches.get(index)
            if mismatch is not None:
                return mismatch, {}
            if index not in completed:
                break
            early_offset += 1

    return None, {index: mismatches.get(index) for index, _ in indexed_ranges}


def _range_mismatch_message(
    item: _PreparedRange,
    proc_rows,
    *,
    proc_rows_are_cells: bool = False,
    proc_formula_rows=None,
) -> str | None:
    proc_iter = iter(proc_rows)
    check_extras = proc_rows_are_cells and bool(item.expected_extra_rows)
    proc_formula_iter = iter(proc_formula_rows) if proc_formula_rows is not None else None
    expected_cols = item.max_col - item.min_col + 1
    empty_row = (None,) * expected_cols

    for row_offset, row_idx in enumerate(range(item.min_row, item.max_row + 1)):
        expected_row = item.expected_rows[row_offset] if row_offset < len(item.expected_rows) else empty_row
        proc_row = next(proc_iter, empty_row)
        expected_extra_row = (
            item.expected_extra_rows[row_offset]
            if check_extras and row_offset < len(item.expected_extra_rows)
            else ()
        )
        proc_formula_row = (
            next(proc_formula_iter, empty_row)
            if proc_formula_iter is not None
            else empty_row
        )

        for offset in range(expected_cols):
            v_gt = expected_row[offset]
            raw_entry = proc_row[offset] if offset < len(proc_row) else None
            v_proc = getattr(raw_entry, "value", None) if proc_rows_are_cells else raw_entry
            col_idx = item.min_col + offset
            coord = f"{col_num2name(col_idx)}{row_idx}"
            if not compare_cell_value(v_gt, v_proc):
                return f"Value mismatch at {coord}: your workbook has {v_proc!r}"
            if check_extras:
                gt_extra = (
                    expected_extra_row[offset]
                    if offset < len(expected_extra_row)
                    else _DEFAULT_CELL_EXTRA
                )
                formula_cell = (
                    proc_formula_row[offset]
                    if proc_formula_iter is not None and offset < len(proc_formula_row)
                    else None
                )
                extra_msg = _cell_extra_mismatch_message(
                    coord,
                    gt_extra,
                    style_cell=raw_entry,
                    formula_cell=formula_cell,
                )
                if extra_msg is not None:
                    return extra_msg
    return None


def _compare_proc_with_prepared(
    prepared: _PreparedGroundTruth,
    wb_proc,
    wb_proc_formula=None,
    *,
    check_extras: bool = False,
) -> tuple[bool, str]:
    proc_sheet_names = [
        _resolve_sheet_name(wb_proc, item.sheet_name)
        for item in prepared.ranges
    ]
    ranges_by_sheet: dict[str, list[tuple[int, _PreparedRange]]] = {}
    for index, (item, proc_sheet_name) in enumerate(zip(prepared.ranges, proc_sheet_names)):
        if item.gt_missing or proc_sheet_name is None:
            continue
        ranges_by_sheet.setdefault(proc_sheet_name, []).append((index, item))

    scan_by_index: dict[int, list[tuple[int, _PreparedRange]]] = {}
    for indexed_ranges in ranges_by_sheet.values():
        for scan in _plan_grouped_scans(indexed_ranges):
            for index, _ in scan:
                scan_by_index[index] = scan

    comparison_results: dict[int, str | None] = {}
    for index, item in enumerate(prepared.ranges):
        missing_in_gt = item.gt_missing
        proc_sheet_name = proc_sheet_names[index]
        missing_in_proc = proc_sheet_name is None
        if missing_in_gt or missing_in_proc:
            if missing_in_gt and missing_in_proc:
                return False, "Worksheet was not found in either workbook."
            if missing_in_gt:
                return False, "Worksheet was not found in the reference workbook."
            return False, "Worksheet was not found in your workbook."

        if index not in comparison_results:
            scan = scan_by_index[index]
            ws_proc = wb_proc[proc_sheet_name]
            ws_proc_formula = (
                wb_proc_formula[proc_sheet_name]
                if wb_proc_formula is not None and proc_sheet_name in wb_proc_formula.sheetnames
                else None
            )
            if len(scan) == 1:
                _, only_item = scan[0]
                use_cells = check_extras and bool(only_item.expected_extra_rows)
                proc_rows = ws_proc.iter_rows(
                    min_col=only_item.min_col,
                    min_row=only_item.min_row,
                    max_col=only_item.max_col,
                    max_row=only_item.max_row,
                    values_only=not use_cells,
                )
                proc_formula_rows = (
                    ws_proc_formula.iter_rows(
                        min_col=only_item.min_col,
                        min_row=only_item.min_row,
                        max_col=only_item.max_col,
                        max_row=only_item.max_row,
                        values_only=False,
                    )
                    if use_cells and only_item.has_gt_formula and ws_proc_formula is not None
                    else None
                )
                mismatch = _range_mismatch_message(
                    item,
                    proc_rows,
                    proc_rows_are_cells=use_cells,
                    proc_formula_rows=proc_formula_rows,
                )
            else:
                mismatch, scan_results = _compare_grouped_range_values(
                    ws_proc,
                    scan,
                    check_extras=check_extras,
                    formula_worksheet=ws_proc_formula,
                )
                if mismatch is not None:
                    return False, mismatch
                comparison_results.update(scan_results)
                mismatch = comparison_results.pop(index)
        else:
            mismatch = comparison_results.pop(index)

        if mismatch is not None:
            return False, mismatch
    return True, ""


def _compare_workbooks_streaming(
    gt_path: Path,
    proc_path: Path,
    answer_position: str,
    *,
    eval_mode: str = EVAL_MODE_THREE_CHECK,
) -> tuple[bool, str]:
    check_extras = eval_mode == EVAL_MODE_THREE_CHECK
    wb_gt = None
    wb_gt_meta = None
    wb_proc = None
    wb_proc_meta = None
    try:
        try:
            wb_gt = openpyxl.load_workbook(
                filename=str(gt_path),
                data_only=True,
                read_only=True,
                keep_links=False,
            )
            if check_extras:
                wb_gt_meta = openpyxl.load_workbook(
                    filename=str(gt_path),
                    data_only=False,
                    read_only=True,
                    keep_links=False,
                )
        except (OSError, zipfile.BadZipFile, InvalidFileException) as exc:
            logger.warning(f"[eval] Failed to load ground truth workbook ({gt_path}): {type(exc).__name__}: {exc}")
            return False, "Failed to load ground truth workbook"
        try:
            wb_proc = openpyxl.load_workbook(
                filename=str(proc_path),
                data_only=True,
                read_only=True,
                keep_links=False,
            )
            if check_extras:
                wb_proc_meta = openpyxl.load_workbook(
                    filename=str(proc_path),
                    data_only=False,
                    read_only=True,
                    keep_links=False,
                )
        except (OSError, zipfile.BadZipFile, InvalidFileException) as exc:
            logger.warning(f"[eval] Failed to load processed workbook ({proc_path}): {type(exc).__name__}: {exc}")
            return False, "Failed to load your processed workbook"

        if not wb_gt.sheetnames:
            logger.warning(f"[eval] Ground truth workbook has no worksheets: {gt_path}")
            return False, "Ground truth workbook has no worksheets"

        try:
            parsed_ranges = parse_answer_position(answer_position, default_sheet_name=wb_gt.sheetnames[0])
        except AnswerPositionError as exc:
            return False, str(exc)

        for sheet_name, cell_range in parsed_ranges:
            gt_sheet_name = _resolve_sheet_name(wb_gt, sheet_name)
            proc_sheet_name = _resolve_sheet_name(wb_proc, sheet_name)
            missing_in_gt = gt_sheet_name is None
            missing_in_proc = proc_sheet_name is None
            if missing_in_gt or missing_in_proc:
                if missing_in_gt and missing_in_proc:
                    return False, "Worksheet was not found in either workbook."
                if missing_in_gt:
                    return False, "Worksheet was not found in the reference workbook."
                return False, "Worksheet was not found in your workbook."

            ws_gt = wb_gt[gt_sheet_name]
            ws_proc = wb_proc[proc_sheet_name]
            ws_gt_meta = wb_gt_meta[gt_sheet_name] if wb_gt_meta is not None else None
            ws_proc_meta = wb_proc_meta[proc_sheet_name] if wb_proc_meta is not None else None
            max_row_hint = max(1, int(ws_gt.max_row or 1))
            if not _A1_COLUMN_RANGE_RE.fullmatch(cell_range):
                max_row_hint = max(max_row_hint, int(ws_proc.max_row or 1))
            min_col, min_row, max_col, max_row = _cell_range_boundaries(
                cell_range,
                max_row_hint=max_row_hint,
            )
            iter_gt = ws_gt.iter_rows(
                min_row=min_row,
                max_row=max_row,
                min_col=min_col,
                max_col=max_col,
                values_only=True,
            )
            iter_proc = ws_proc.iter_rows(
                min_row=min_row,
                max_row=max_row,
                min_col=min_col,
                max_col=max_col,
                values_only=True,
            )
            iter_gt_meta = (
                ws_gt_meta.iter_rows(
                    min_row=min_row,
                    max_row=max_row,
                    min_col=min_col,
                    max_col=max_col,
                    values_only=False,
                )
                if ws_gt_meta is not None
                else None
            )
            iter_proc_meta = (
                ws_proc_meta.iter_rows(
                    min_row=min_row,
                    max_row=max_row,
                    min_col=min_col,
                    max_col=max_col,
                    values_only=False,
                )
                if ws_proc_meta is not None
                else None
            )
            expected_cols = max_col - min_col + 1
            empty_row = (None,) * expected_cols

            for row_idx in range(min_row, max_row + 1):
                try:
                    gt_row = next(iter_gt)
                except StopIteration:
                    gt_row = empty_row
                try:
                    proc_row = next(iter_proc)
                except StopIteration:
                    proc_row = empty_row
                gt_meta_row = next(iter_gt_meta, empty_row) if iter_gt_meta is not None else empty_row
                proc_meta_row = next(iter_proc_meta, empty_row) if iter_proc_meta is not None else empty_row

                for offset in range(expected_cols):
                    v_gt = gt_row[offset] if offset < len(gt_row) else None
                    v_proc = proc_row[offset] if offset < len(proc_row) else None
                    col_idx = min_col + offset
                    coord = f"{col_num2name(col_idx)}{row_idx}"
                    if not compare_cell_value(v_gt, v_proc):
                        msg = f"Value mismatch at {coord}: your workbook has {v_proc!r}"
                        return False, msg
                    if check_extras:
                        gt_cell = gt_meta_row[offset] if offset < len(gt_meta_row) else None
                        proc_cell = proc_meta_row[offset] if offset < len(proc_meta_row) else None
                        extra_msg = _cell_extra_mismatch_message(
                            coord,
                            _extract_cell_extra(gt_cell),
                            style_cell=proc_cell,
                            formula_cell=proc_cell,
                        )
                        if extra_msg is not None:
                            return False, extra_msg

        return True, ""
    finally:
        for wb_name, wb_obj in (
            ("wb_proc_meta", wb_proc_meta),
            ("wb_proc", wb_proc),
            ("wb_gt_meta", wb_gt_meta),
            ("wb_gt", wb_gt),
        ):
            if wb_obj is not None:
                try:
                    wb_obj.close()
                except Exception as exc:  # noqa: BLE001
                    logger.warning(f"[eval] {wb_name}.close failed: {type(exc).__name__}: {exc}")


def compare_workbooks(
    gt_file: str | Path,
    proc_file: str | Path,
    answer_position: str,
    *,
    eval_mode: str | None = None,
    recalc_fn: Callable[[Path], None] | None = None,
    eval_date: str | None = None,
):
    resolved_mode = _get_eval_mode() if eval_mode is None else _normalize_eval_mode(eval_mode)
    gt_path = Path(gt_file)
    proc_path = Path(proc_file)

    if not gt_path.exists():
        logger.warning(f"[eval] Ground truth file does not exist: {gt_path}")
        return False, "Ground truth file does not exist"
    if not proc_path.exists():
        logger.warning(f"[eval] Processed file does not exist: {proc_path}")
        return False, "Your processed file does not exist"

    volatility = (
        _detect_gt_datetime_volatility(gt_path)
        if recalc_fn is not None and _recalc_volatile_gt()
        else _VOLATILE_NONE
    )

    estimated_cells = _estimate_answer_position_cells(answer_position)
    max_prepared_cells = _get_gt_prepared_max_cells()
    if estimated_cells is not None and estimated_cells > max_prepared_cells:
        if volatility and recalc_fn is not None:
            with _recalculated_gt_copy(gt_path, recalc_fn) as temp_gt:
                return _compare_workbooks_streaming(
                    temp_gt,
                    proc_path,
                    answer_position,
                    eval_mode=resolved_mode,
                )
        return _compare_workbooks_streaming(
            gt_path,
            proc_path,
            answer_position,
            eval_mode=resolved_mode,
        )

    gt_cache_entry = _get_or_prepare_ground_truth(
        gt_path,
        answer_position,
        volatility=volatility,
        recalc_fn=recalc_fn,
        eval_date=eval_date,
    )
    if gt_cache_entry.error is not None:
        return False, gt_cache_entry.error
    if gt_cache_entry.prepared is None:
        return False, "ground truth preparation failed"

    check_extras = resolved_mode == EVAL_MODE_THREE_CHECK
    need_formula_wb = check_extras and any(
        item.has_gt_formula for item in gt_cache_entry.prepared.ranges
    )
    wb_proc = None
    wb_proc_formula = None
    try:
        try:
            wb_proc = openpyxl.load_workbook(
                filename=str(proc_path),
                data_only=True,
                read_only=True,
                keep_links=False,
            )
            if need_formula_wb:
                wb_proc_formula = openpyxl.load_workbook(
                    filename=str(proc_path),
                    data_only=False,
                    read_only=True,
                    keep_links=False,
                )
        except (OSError, zipfile.BadZipFile, InvalidFileException) as exc:
            logger.warning(f"[eval] Failed to load processed workbook ({proc_path}): {type(exc).__name__}: {exc}")
            return False, "Failed to load your processed workbook"

        return _compare_proc_with_prepared(
            gt_cache_entry.prepared,
            wb_proc,
            wb_proc_formula=wb_proc_formula,
            check_extras=check_extras,
        )
    finally:
        if wb_proc_formula is not None:
            try:
                wb_proc_formula.close()
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[eval] wb_proc_formula.close failed: {type(exc).__name__}: {exc}")
        if wb_proc is not None:
            try:
                wb_proc.close()
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[eval] wb_proc.close failed: {type(exc).__name__}: {exc}")


def compute_reward(
    gt_file: Path,
    proc_file: Path,
    answer_position: str,
    *,
    eval_mode: str | None = None,
    recalc_fn: Callable[[Path], None] | None = None,
    eval_date: str | None = None,
) -> tuple[float, str]:
    ok, msg = compare_workbooks(
        gt_file,
        proc_file,
        answer_position,
        eval_mode=eval_mode,
        recalc_fn=recalc_fn,
        eval_date=eval_date,
    )
    reward = 1.0 if ok else 0.0
    return reward, msg
