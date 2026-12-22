from __future__ import annotations

import os
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import openpyxl
from openpyxl.styles import Border, Font, PatternFill, Side
from openpyxl.styles.colors import Color
from openpyxl.worksheet.formula import ArrayFormula

import async_reward_api.eval as eval_mod
from async_reward_api.config import EVAL_MODE_THREE_CHECK, EVAL_MODE_VALUES_ONLY, _get_eval_mode
from async_reward_api.eval import compare_workbooks, compute_reward


def _assert_equal(label: str, got: object, expected: object) -> None:
    if got != expected:
        raise AssertionError(f"{label}:\n  got={got!r}\n  expected={expected!r}")


def _assert_true(label: str, cond: bool, detail: str = "") -> None:
    if not cond:
        raise AssertionError(f"{label}: {detail}" if detail else label)


def _inject_cached_formula_values(xlsx_path: Path, cached_by_coord: dict[str, tuple[str, str]]) -> None:
    """Write OOXML cached <v> values into sheet1.xml so openpyxl data_only=True sees recalculated values."""
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    ET.register_namespace("", ns)
    with zipfile.ZipFile(xlsx_path, "r") as zin:
        entries = {name: zin.read(name) for name in zin.namelist()}

    root = ET.fromstring(entries["xl/worksheets/sheet1.xml"])
    for cell in root.iter(f"{{{ns}}}c"):
        coord = cell.attrib.get("r", "")
        if coord not in cached_by_coord:
            continue
        cell_type, raw_val = cached_by_coord[coord]
        if cell_type:
            cell.attrib["t"] = cell_type
        else:
            cell.attrib.pop("t", None)
        v_el = cell.find(f"{{{ns}}}v")
        if v_el is None:
            v_el = ET.SubElement(cell, f"{{{ns}}}v")
        v_el.text = raw_val

    entries["xl/worksheets/sheet1.xml"] = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    with zipfile.ZipFile(xlsx_path, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        for name, payload in entries.items():
            zout.writestr(name, payload)


def _clear_gt_cache() -> None:
    with eval_mod._GT_CACHE_LOCK:
        eval_mod._GT_CACHE.clear()
        eval_mod._GT_INFLIGHT.clear()


def _test_formula_presence_and_equivalence(tmp_path: Path) -> None:
    gt_path = tmp_path / "gt_formula.xlsx"
    wb_gt = openpyxl.Workbook()
    ws_gt = wb_gt.active
    ws_gt.title = "Sheet1"
    ws_gt["A1"] = 10
    ws_gt["A2"] = 32
    ws_gt["B1"] = "=SUM(A1:A2)"
    ws_gt["B2"] = ArrayFormula("B2", "=SUM(A1:A2)*2")
    wb_gt.save(gt_path)
    wb_gt.close()
    _inject_cached_formula_values(gt_path, {"B1": ("", "42"), "B2": ("", "84")})

    # 1. Hardcoded constant matching cached value must fail in three_check, pass in values_only
    const_path = tmp_path / "proc_const.xlsx"
    wb_const = openpyxl.Workbook()
    ws_const = wb_const.active
    ws_const.title = "Sheet1"
    ws_const["B1"] = 42
    ws_const["B2"] = 84
    wb_const.save(const_path)
    wb_const.close()

    _clear_gt_cache()
    ok, msg = compare_workbooks(gt_path, const_path, "Sheet1!B1:B2")
    _assert_equal("hardcoded constant rejected by three_check", ok, False)
    _assert_true("formula mismatch coordinate", "Formula mismatch at B1" in msg, msg)

    ok_vo, msg_vo = compare_workbooks(gt_path, const_path, "Sheet1!B1:B2", eval_mode=EVAL_MODE_VALUES_ONLY)
    _assert_equal("hardcoded constant accepted by values_only", (ok_vo, msg_vo), (True, ""))

    # 2. Differently written equivalent formula with matching cached value must pass
    equiv_path = tmp_path / "proc_equiv.xlsx"
    wb_eq = openpyxl.Workbook()
    ws_eq = wb_eq.active
    ws_eq.title = "Sheet1"
    ws_eq["A1"] = 10
    ws_eq["A2"] = 32
    ws_eq["B1"] = "=A1+A2"
    ws_eq["B2"] = "=(A1+A2)*2"
    wb_eq.save(equiv_path)
    wb_eq.close()
    _inject_cached_formula_values(equiv_path, {"B1": ("", "42"), "B2": ("", "84")})

    reward, msg_eq = compute_reward(gt_path, equiv_path, "Sheet1!B1:B2")
    _assert_equal("equivalent formula accepted", (reward, msg_eq), (1.0, ""))


def _test_rgb_fill_and_font_formatting(tmp_path: Path) -> None:
    gt_path = tmp_path / "gt_format.xlsx"
    wb_gt = openpyxl.Workbook()
    ws_gt = wb_gt.active
    ws_gt.title = "Sheet1"
    ws_gt["A1"] = "Alert"
    ws_gt["A1"].fill = PatternFill(fill_type="solid", fgColor="FFFFC7CE")
    ws_gt["A1"].font = Font(name="Calibri", size=11, bold=True, color="FF9C0006")
    ws_gt["A1"].border = Border(left=Side(style="thick", color="FF000000"))
    ws_gt["A2"] = "Plain"
    wb_gt.save(gt_path)
    wb_gt.close()

    # 1. Matching 6-digit RGB (openpyxl 00RRGGBB) with DIFFERENT non-scored styles (italic, font name/size, no border)
    good_path = tmp_path / "proc_good_fmt.xlsx"
    wb_good = openpyxl.Workbook()
    ws_good = wb_good.active
    ws_good.title = "Sheet1"
    ws_good["A1"] = "Alert"
    ws_good["A1"].fill = PatternFill(fill_type="solid", fgColor="FFC7CE")  # 6-hex -> 00FFC7CE in openpyxl
    ws_good["A1"].font = Font(name="Arial", size=16, bold=False, italic=True, color="9C0006")
    ws_good["A2"] = "Plain"
    ws_good["A2"].font = Font(color=Color(theme=1))  # theme=1 black matches unstyled default black
    wb_good.save(good_path)
    wb_good.close()

    _clear_gt_cache()
    _assert_equal(
        "6-digit vs 8-digit RGB match & non-scored styles ignored",
        compare_workbooks(gt_path, good_path, "Sheet1!A1:A2"),
        (True, ""),
    )

    # 2. Wrong RGB fill color fails
    bad_fill_path = tmp_path / "proc_bad_fill.xlsx"
    wb_bf = openpyxl.Workbook()
    ws_bf = wb_bf.active
    ws_bf.title = "Sheet1"
    ws_bf["A1"] = "Alert"
    ws_bf["A1"].fill = PatternFill(fill_type="solid", fgColor="FFFF00")
    ws_bf["A1"].font = Font(color="9C0006")
    ws_bf["A2"] = "Plain"
    wb_bf.save(bad_fill_path)
    wb_bf.close()

    ok, msg = compare_workbooks(gt_path, bad_fill_path, "Sheet1!A1:A2")
    _assert_equal("wrong RGB fill rejected", ok, False)
    _assert_true("fill mismatch message", "Fill color mismatch at A1: expected RGB #FFC7CE" in msg, msg)
    _assert_equal(
        "wrong RGB fill accepted in values_only mode",
        compare_workbooks(gt_path, bad_fill_path, "Sheet1!A1:A2", eval_mode=EVAL_MODE_VALUES_ONLY),
        (True, ""),
    )

    # 3. Wrong RGB font color fails
    bad_font_path = tmp_path / "proc_bad_font.xlsx"
    wb_bc = openpyxl.Workbook()
    ws_bc = wb_bc.active
    ws_bc.title = "Sheet1"
    ws_bc["A1"] = "Alert"
    ws_bc["A1"].fill = PatternFill(fill_type="solid", fgColor="FFC7CE")
    ws_bc["A1"].font = Font(color="0000FF")
    ws_bc["A2"] = "Plain"
    wb_bc.save(bad_font_path)
    wb_bc.close()

    ok, msg = compare_workbooks(gt_path, bad_font_path, "Sheet1!A1:A2")
    _assert_equal("wrong RGB font rejected", ok, False)
    _assert_true("font mismatch message", "Font color mismatch at A1: expected RGB #9C0006" in msg, msg)

    # 4. Unsolicited RGB highlight on an unfilled oracle cell (A2) fails
    extra_fill_path = tmp_path / "proc_extra_fill.xlsx"
    wb_ef = openpyxl.Workbook()
    ws_ef = wb_ef.active
    ws_ef.title = "Sheet1"
    ws_ef["A1"] = "Alert"
    ws_ef["A1"].fill = PatternFill(fill_type="solid", fgColor="FFC7CE")
    ws_ef["A1"].font = Font(color="9C0006")
    ws_ef["A2"] = "Plain"
    ws_ef["A2"].fill = PatternFill(fill_type="solid", fgColor="FF0000")
    wb_ef.save(extra_fill_path)
    wb_ef.close()

    ok, msg = compare_workbooks(gt_path, extra_fill_path, "Sheet1!A1:A2")
    _assert_equal("unsolicited RGB fill on unfilled oracle cell rejected", ok, False)
    _assert_true("A2 fill mismatch message", "Fill color mismatch at A2" in msg, msg)


def _test_grouped_and_streaming_parity_and_env(tmp_path: Path) -> None:
    gt_path = tmp_path / "gt_multi.xlsx"
    proc_path = tmp_path / "proc_multi.xlsx"

    wb_gt = openpyxl.Workbook()
    ws_gt = wb_gt.active
    ws_gt.title = "Sheet1"
    ws_gt["A1"] = 5
    ws_gt["C1"] = "=A1*2"
    wb_gt.save(gt_path)
    wb_gt.close()
    _inject_cached_formula_values(gt_path, {"C1": ("", "10")})

    wb_proc = openpyxl.Workbook()
    ws_proc = wb_proc.active
    ws_proc.title = "Sheet1"
    ws_proc["A1"] = 5
    ws_proc["C1"] = 10  # hardcoded constant on second range in grouped scan
    wb_proc.save(proc_path)
    wb_proc.close()

    _clear_gt_cache()
    prepared_res = compare_workbooks(gt_path, proc_path, "Sheet1!A1,Sheet1!C1")

    orig_max_cells = eval_mod._get_gt_prepared_max_cells
    try:
        eval_mod._get_gt_prepared_max_cells = lambda: 1  # force streaming path (2 cells > 1)
        streaming_res = compare_workbooks(gt_path, proc_path, "Sheet1!A1,Sheet1!C1")
    finally:
        eval_mod._get_gt_prepared_max_cells = orig_max_cells

    _assert_equal("grouped prepared and streaming mismatch parity", prepared_res, streaming_res)
    _assert_equal("grouped mismatch fails", prepared_res[0], False)
    _assert_true("grouped mismatch reports C1 formula", "Formula mismatch at C1" in prepared_res[1], prepared_res[1])

    # Test REWARD_API_EVAL_MODE env switch and invalid value rejection
    prev_env = os.environ.get("REWARD_API_EVAL_MODE")
    try:
        os.environ.pop("REWARD_API_EVAL_MODE", None)
        _assert_equal("default env eval mode", _get_eval_mode(), EVAL_MODE_THREE_CHECK)
        os.environ["REWARD_API_EVAL_MODE"] = "values_only"
        _assert_equal("values_only env eval mode", _get_eval_mode(), EVAL_MODE_VALUES_ONLY)
        _assert_equal(
            "env values_only accepts hardcoded constant",
            compare_workbooks(gt_path, proc_path, "Sheet1!A1,Sheet1!C1"),
            (True, ""),
        )
        os.environ["REWARD_API_EVAL_MODE"] = "invalid_mode"
        raised = False
        try:
            _get_eval_mode()
        except ValueError:
            raised = True
        _assert_true("invalid REWARD_API_EVAL_MODE raises ValueError", raised)
    finally:
        if prev_env is None:
            os.environ.pop("REWARD_API_EVAL_MODE", None)
        else:
            os.environ["REWARD_API_EVAL_MODE"] = prev_env


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="async_reward_api_three_check_") as tmp:
        tmp_path = Path(tmp)
        _test_formula_presence_and_equivalence(tmp_path)
        _test_rgb_fill_and_font_formatting(tmp_path)
        _test_grouped_and_streaming_parity_and_env(tmp_path)
    print("OK: three-check evaluator tests passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
