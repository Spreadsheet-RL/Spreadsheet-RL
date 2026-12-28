from __future__ import annotations

import contextlib
import datetime
import hashlib
import io
import json
import os
import stat
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import openpyxl
from openpyxl.styles import Font, PatternFill

os.environ["REWARD_API_ALLOW_UNSUPPORTED_HOST_FOR_TESTS"] = "1"
os.environ["REWARD_API_PLATFORM"] = "windows"

import async_reward_api.eval as eval_mod  # noqa: E402
import async_reward_api.excel_worker_server as excel_worker_server_mod  # noqa: E402
import async_reward_api.worker as worker_mod  # noqa: E402
from async_reward_api.eval import compare_workbooks, compute_reward, has_volatile_datetime_formula  # noqa: E402
from async_reward_api.platform import Platform  # noqa: E402


def _assert_equal(label: str, got: object, expected: object) -> None:
    if got != expected:
        raise AssertionError(f"{label}:\n  got={got!r}\n  expected={expected!r}")


def _assert_true(label: str, cond: bool, detail: str = "") -> None:
    if not cond:
        raise AssertionError(f"{label}: {detail}" if detail else label)


def _excel_serial_for_date(iso_date: str) -> float:
    d = datetime.date.fromisoformat(iso_date)
    return float((d - datetime.date(1899, 12, 30)).days)


def _inject_cached_formula_values(xlsx_path: Path, cached_by_coord: dict[str, tuple[str, str]]) -> None:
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


def _clear_caches() -> None:
    eval_mod._GT_LRU_CACHE.clear()
    eval_mod._GT_VOLATILE_LRU_CACHE.clear()


def _build_today_dependent_workbook(path: Path, *, cached_iso_date: str) -> None:
    """Create a workbook mimicking Financial_Model/15_01:
    B8 = maturity date (2027-06-30), B9 = =TODAY(), B14 = =((B8-B9)/365)*12 with RGB fill & font."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Formats"
    maturity_serial = _excel_serial_for_date("2027-06-30")
    ws["B8"] = maturity_serial
    ws["B9"] = "=TODAY()"
    ws["B14"] = "=((B8-B9)/365)*12"
    ws["B14"].fill = PatternFill(fill_type="solid", fgColor="D9E1F2")
    ws["B14"].font = Font(color="1F4E78")
    wb.save(path)
    wb.close()

    today_serial = _excel_serial_for_date(cached_iso_date)
    dep_val = ((maturity_serial - today_serial) / 365.0) * 12.0
    _inject_cached_formula_values(
        path,
        {
            "B9": ("", str(int(today_serial))),
            "B14": ("", repr(dep_val)),
        },
    )


def _test_non_volatile_workbooks_skip_recalc(tmp_path: Path) -> None:
    wb_path = tmp_path / "non_volatile.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws["A1"] = "TODAY()"
    ws["A2"] = '="Report generated TODAY() and NOW()"'
    ws2 = wb.create_sheet("TODAY()")
    ws2["A1"] = 42
    ws["A3"] = "='TODAY()'!A1"
    ws["A4"] = "=MY_TODAY()"
    wb.save(wb_path)
    wb.close()
    _inject_cached_formula_values(
        wb_path,
        {
            "A2": ("str", "Report generated TODAY() and NOW()"),
            "A3": ("", "42"),
            "A4": ("", "7"),
        },
    )

    _clear_caches()
    _assert_equal("non-volatile detection", has_volatile_datetime_formula(wb_path), False)
    calls: list[Path] = []
    ok, msg = compare_workbooks(
        wb_path,
        wb_path,
        "Sheet1!A1:A4",
        recalc_fn=lambda p: calls.append(p),
    )
    _assert_equal("non-volatile self-compare passes", (ok, msg), (True, ""))
    _assert_equal("recalc_fn never called for non-volatile GT", len(calls), 0)


def _test_today_recalc_readonly_preservation_and_per_date_cache(tmp_path: Path) -> None:
    gt_path = tmp_path / "target.xlsx"
    proc_path = tmp_path / "proc.xlsx"
    _build_today_dependent_workbook(gt_path, cached_iso_date="2026-06-30")
    _build_today_dependent_workbook(proc_path, cached_iso_date="2026-09-06")

    # Make gt_path read-only on disk to verify temp copy stays writable and gt_path is untouched
    os.chmod(gt_path, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    orig_sha = hashlib.sha256(gt_path.read_bytes()).hexdigest()

    try:
        _clear_caches()
        _assert_equal("TODAY() detected", has_volatile_datetime_formula(gt_path), True)

        # Without recalc_fn (or when disabled), stale June-30 GT mismatches Sept-6 proc
        ok_stale, msg_stale = compare_workbooks(gt_path, proc_path, "'Formats'!B8:B14")
        _assert_equal("stale GT mismatches without recalc_fn", ok_stale, False)
        _assert_true("mismatch at B9", "Value mismatch at B9" in msg_stale, msg_stale)

        active_clock = {"date": "2026-09-06"}
        recalc_calls: list[Path] = []

        def fake_excel_recalc(path: Path) -> None:
            _assert_true("temp GT path differs from source gt_path", path.resolve() != gt_path.resolve())
            _assert_true("temp GT path is writable", os.access(path, os.W_OK))
            recalc_calls.append(path)
            s = _excel_serial_for_date(active_clock["date"])
            dep = ((_excel_serial_for_date("2027-06-30") - s) / 365.0) * 12.0
            _inject_cached_formula_values(path, {"B9": ("", str(int(s))), "B14": ("", repr(dep))})

        orig_date_fn = eval_mod._current_local_date_iso
        eval_mod._current_local_date_iso = lambda: active_clock["date"]
        try:
            _clear_caches()
            # 1st call on 2026-09-06 recalculates temp copy once and caches
            reward1, msg1 = compute_reward(
                gt_path,
                proc_path,
                "'Formats'!B8:B14",
                recalc_fn=fake_excel_recalc,
                eval_date="2026-09-06",
            )
            _assert_equal("1st call on 2026-09-06 passes", (reward1, msg1), (1.0, ""))
            _assert_equal("1st call ran recalc_fn once", len(recalc_calls), 1)
            _assert_true("temp dir cleaned up", not recalc_calls[-1].exists())

            # 2nd call on same date 2026-09-06 hits cache without calling Excel again
            reward2, msg2 = compute_reward(
                gt_path,
                proc_path,
                "'Formats'!B8:B14",
                recalc_fn=fake_excel_recalc,
                eval_date="2026-09-06",
            )
            _assert_equal("2nd call on 2026-09-06 passes from cache", (reward2, msg2), (1.0, ""))
            _assert_equal("2nd call did not re-run Excel", len(recalc_calls), 1)

            # Three-check still rejects hardcoded constant on recalculated volatile GT
            const_proc = tmp_path / "const_proc.xlsx"
            wb_c = openpyxl.Workbook()
            ws_c = wb_c.active
            ws_c.title = "Formats"
            s_sep = _excel_serial_for_date("2026-09-06")
            ws_c["B8"] = _excel_serial_for_date("2027-06-30")
            ws_c["B9"] = s_sep
            ws_c["B14"] = ((_excel_serial_for_date("2027-06-30") - s_sep) / 365.0) * 12.0
            ws_c["B14"].fill = PatternFill(fill_type="solid", fgColor="D9E1F2")
            ws_c["B14"].font = Font(color="1F4E78")
            wb_c.save(const_proc)
            wb_c.close()
            r_const, m_const = compute_reward(
                gt_path,
                const_proc,
                "'Formats'!B8:B14",
                recalc_fn=fake_excel_recalc,
                eval_date="2026-09-06",
            )
            _assert_equal("hardcoded constant rejected under three_check", r_const, 0.0)
            _assert_true("formula mismatch reported", "Formula mismatch at B9" in m_const, m_const)

            # Advancing date to 2026-09-07 invalidates yesterday's cache entry and recalculates
            active_clock["date"] = "2026-09-07"
            _build_today_dependent_workbook(proc_path, cached_iso_date="2026-09-07")
            reward3, msg3 = compute_reward(
                gt_path,
                proc_path,
                "'Formats'!B8:B14",
                recalc_fn=fake_excel_recalc,
                eval_date="2026-09-07",
            )
            _assert_equal("next-day call passes", (reward3, msg3), (1.0, ""))
            _assert_equal("next-day call ran recalc_fn a 2nd time", len(recalc_calls), 2)

            # Streaming mode (> max_prepared_cells) also recalculates volatile GT cleanly
            orig_max_prep = eval_mod._get_gt_prepared_max_cells
            eval_mod._get_gt_prepared_max_cells = lambda: 2
            try:
                ok_stream, msg_stream = compare_workbooks(
                    gt_path,
                    proc_path,
                    "'Formats'!B8:B14",
                    recalc_fn=fake_excel_recalc,
                    eval_date="2026-09-07",
                )
                _assert_equal("streaming mode volatile GT passes", (ok_stream, msg_stream), (True, ""))
                _assert_equal("streaming mode ran recalc_fn", len(recalc_calls), 3)
            finally:
                eval_mod._get_gt_prepared_max_cells = orig_max_prep

            # Disabling REWARD_API_RECALC_VOLATILE_GT=0 restores static GT behavior
            os.environ["REWARD_API_RECALC_VOLATILE_GT"] = "0"
            try:
                _assert_equal("disabled flag reports False", has_volatile_datetime_formula(gt_path), False)
                ok_off, _ = compare_workbooks(
                    gt_path,
                    proc_path,
                    "'Formats'!B8:B14",
                    recalc_fn=fake_excel_recalc,
                )
                _assert_equal("disabled flag grades against static June-30 GT", ok_off, False)
            finally:
                os.environ.pop("REWARD_API_RECALC_VOLATILE_GT", None)
        finally:
            eval_mod._current_local_date_iso = orig_date_fn

        _assert_equal("source gt_path bytes untouched", hashlib.sha256(gt_path.read_bytes()).hexdigest(), orig_sha)
    finally:
        os.chmod(gt_path, stat.S_IRUSR | stat.S_IWUSR)


def _test_now_and_defined_name_volatility(tmp_path: Path) -> None:
    now_gt = tmp_path / "now_gt.xlsx"
    now_proc = tmp_path / "now_proc.xlsx"
    for p, yr in ((now_gt, "2025"), (now_proc, "2026")):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Sheet1"
        ws["A1"] = "=YEAR(NOW())"
        wb.save(p)
        wb.close()
        _inject_cached_formula_values(p, {"A1": ("", yr)})

    _clear_caches()
    calls = {"n": 0}

    def recalc_now(p: Path) -> None:
        calls["n"] += 1
        _inject_cached_formula_values(p, {"A1": ("", "2026")})

    r1, _ = compute_reward(now_gt, now_proc, "Sheet1!A1", recalc_fn=recalc_now)
    r2, _ = compute_reward(now_gt, now_proc, "Sheet1!A1", recalc_fn=recalc_now)
    _assert_equal("NOW() rewards pass", (r1, r2), (1.0, 1.0))
    _assert_equal("NOW() recalculates per job without day-long caching", calls["n"], 2)

    # DefinedName containing TODAY() + single-quoted sheet names with embedded double quotes
    dn_gt = tmp_path / "dn_gt.xlsx"
    wb_dn = openpyxl.Workbook()
    ws_dn = wb_dn.active
    ws_dn.title = '10" Pipe'
    ws_dn["A1"] = 1
    ws_dn2 = wb_dn.create_sheet('12" Pipe')
    ws_dn2["A1"] = "='10\" Pipe'!A1+TODAY()+'12\" Pipe'!A1"
    wb_dn.defined_names.add(openpyxl.workbook.defined_name.DefinedName("AsOfDate", attr_text="TODAY()"))
    wb_dn.save(dn_gt)
    wb_dn.close()
    _clear_caches()
    _assert_equal("DefinedName & quoted-inch-sheet TODAY() detected", has_volatile_datetime_formula(dn_gt), True)


def _test_worker_and_pooled_server_midnight_rollover_and_errors(tmp_path: Path) -> None:
    gt_path = tmp_path / "midnight_gt.xlsx"
    proc_path = tmp_path / "midnight_proc.xlsx"
    _build_today_dependent_workbook(gt_path, cached_iso_date="2026-06-30")
    _build_today_dependent_workbook(proc_path, cached_iso_date="2026-06-30")
    _clear_caches()

    # Simulate midnight rolling over right after proc_file recalc on attempt 0:
    # attempt 0: eval_date="2026-12-28" -> proc recalcs on "2026-12-28" -> clock flips to "2026-12-29" ->
    # GT recalcs on "2026-12-29" (mismatching proc & marked uncacheable!) -> outer loop detects rollover
    # and retries attempt 1 cleanly on "2026-12-29"!
    clock_state = {"date": "2026-12-28", "proc_recalcs": 0, "gt_recalcs": 0}

    class _MidnightFakeSession:
        excel_pid = 4242

        def start(self) -> None:
            return None

        def shutdown(self) -> None:
            return None

        def recalc_and_save(self, path: Path) -> None:
            is_proc = path.resolve() == proc_path.resolve()
            if is_proc:
                clock_state["proc_recalcs"] += 1
                d_use = clock_state["date"]
                if clock_state["proc_recalcs"] == 1:
                    # Flip clock right after 1st proc recalc!
                    clock_state["date"] = "2026-12-29"
            else:
                clock_state["gt_recalcs"] += 1
                d_use = clock_state["date"]
            s = _excel_serial_for_date(d_use)
            dep = ((_excel_serial_for_date("2027-06-30") - s) / 365.0) * 12.0
            _inject_cached_formula_values(path, {"B9": ("", str(int(s))), "B14": ("", repr(dep))})

    orig_eval_date = eval_mod._current_local_date_iso
    orig_srv_date = excel_worker_server_mod._current_local_date_iso
    orig_wrk_date = worker_mod._current_local_date_iso
    orig_session_cls = excel_worker_server_mod._WindowsExcelSession
    orig_stdin = sys.stdin

    get_clock = lambda: clock_state["date"]
    eval_mod._current_local_date_iso = get_clock
    excel_worker_server_mod._current_local_date_iso = get_clock
    worker_mod._current_local_date_iso = get_clock
    excel_worker_server_mod._WindowsExcelSession = _MidnightFakeSession
    sys.stdin = io.StringIO(
        json.dumps(
            {
                "type": "job",
                "job_id": "midnight-1",
                "gt_file": str(gt_path),
                "proc_file": str(proc_path),
                "answer_position": "'Formats'!B8:B14",
            }
        )
        + "\n"
        + json.dumps({"type": "shutdown"})
        + "\n"
    )
    try:
        out_buf = io.StringIO()
        with contextlib.redirect_stdout(out_buf):
            rc = excel_worker_server_mod.main(["--platform", "windows"])
        _assert_equal("pooled server exit 0", rc, 0)
        msgs = [json.loads(line) for line in out_buf.getvalue().splitlines() if line.strip()]
        _assert_equal("pooled server midnight retry reward=1.0", msgs[1]["reward"], 1.0)
        _assert_equal("pooled server retried proc + gt across midnight", (clock_state["proc_recalcs"], clock_state["gt_recalcs"]), (2, 2))
        with eval_mod._GT_CACHE_LOCK:
            cached_dates = [k[4] for k in eval_mod._GT_CACHE.keys()]
        _assert_equal("cross-midnight 2026-12-28 entry was NOT cached; only 2026-12-29 cached", cached_dates, ["2026-12-29"])
    finally:
        sys.stdin = orig_stdin
        excel_worker_server_mod._WindowsExcelSession = orig_session_cls
        eval_mod._current_local_date_iso = orig_eval_date
        excel_worker_server_mod._current_local_date_iso = orig_srv_date
        worker_mod._current_local_date_iso = orig_wrk_date

    # Also test one-shot worker.py fatal status==2 and normal status==1 during GT recalc
    orig_recalc_sp = worker_mod._recalc_spreadsheet
    pid_seen: list[Path | None] = []

    def fatal_on_gt_recalc(platform: Platform, file_path: Path, *, excel_pid_file=None):
        pid_seen.append(excel_pid_file)
        if file_path.resolve() == proc_path.resolve():
            return 0, ""
        return 2, "Excel recalc fatal failure: hung GT close"

    worker_mod._recalc_spreadsheet = fatal_on_gt_recalc
    try:
        _clear_caches()
        pid_arg = tmp_path / "pid.json"
        out_w = io.StringIO()
        err_w = io.StringIO()
        with contextlib.redirect_stdout(out_w), contextlib.redirect_stderr(err_w):
            rc_w = worker_mod.main(
                [
                    "--platform",
                    "windows",
                    "--gt-file",
                    str(gt_path),
                    "--proc-file",
                    str(proc_path),
                    "--answer-position",
                    "'Formats'!B8:B14",
                    "--excel-pid-file",
                    str(pid_arg),
                ]
            )
        _assert_equal("worker.py propagates status==2 on GT fatal recalc", rc_w, 2)
        _assert_equal("worker.py emits no stdout JSON on fatal GT recalc", out_w.getvalue(), "")
        _assert_true("worker.py stderr sentinel present", "[worker] fatal recalc failed:" in err_w.getvalue(), err_w.getvalue())
        _assert_equal("worker.py passed excel_pid_file to both proc and GT recalc", pid_seen, [pid_arg, pid_arg])

        def err_on_gt_recalc(platform: Platform, file_path: Path, *, excel_pid_file=None):
            if file_path.resolve() == proc_path.resolve():
                return 0, ""
            return 1, "Excel recalc failed: open failed for C:\\Users\\Alice\\Temp\\target.xlsx"

        worker_mod._recalc_spreadsheet = err_on_gt_recalc
        _clear_caches()
        out_w2 = io.StringIO()
        with contextlib.redirect_stdout(out_w2):
            rc_w2 = worker_mod.main(
                [
                    "--platform",
                    "windows",
                    "--gt-file",
                    str(gt_path),
                    "--proc-file",
                    str(proc_path),
                    "--answer-position",
                    "'Formats'!B8:B14",
                ]
            )
        _assert_equal("worker.py normal exit 0 on GT recalc error", rc_w2, 0)
        payload2 = json.loads(out_w2.getvalue())
        _assert_equal("worker.py reports ok=False on GT recalc error", payload2["ok"], False)
        _assert_true("worker.py redacts Windows path in GT recalc error", "Alice" not in payload2["msg"], str(payload2))
    finally:
        worker_mod._recalc_spreadsheet = orig_recalc_sp


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="reward_volatile_gt_test_") as tmp:
        tmp_path = Path(tmp)
        _test_non_volatile_workbooks_skip_recalc(tmp_path)
        _test_today_recalc_readonly_preservation_and_per_date_cache(tmp_path)
        _test_now_and_defined_name_volatility(tmp_path)
        _test_worker_and_pooled_server_midnight_rollover_and_errors(tmp_path)
    print("14_volatile_gt_recalc: all checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
