from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from .eval import _current_local_date_iso, compute_reward, has_volatile_datetime_formula
from .messages import format_exception as _format_exception
from .messages import public_worker_message as _public_worker_message
from .platform import Platform, detect_platform, normalize_platform


logger = logging.getLogger(__name__)

class _FatalRecalcExitError(RuntimeError):
    def __init__(self, recalc_msg: str) -> None:
        super().__init__(recalc_msg)
        self.recalc_msg = recalc_msg


def _recalc_spreadsheet(
    platform: Platform,
    file_path: Path,
    *,
    excel_pid_file: Path | None = None,
) -> tuple[int, str]:
    if platform is Platform.WINDOWS:
        from .recalc_on_windows import recalc_spreadsheet

        return recalc_spreadsheet(file_path, excel_pid_file=excel_pid_file)
    raise RuntimeError(f"Unsupported platform: {platform}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Async reward worker (recalc + eval)")
    parser.add_argument("--platform", choices=["windows"])
    parser.add_argument("--gt-file")
    parser.add_argument("--proc-file", required=True)
    parser.add_argument("--answer-position")
    parser.add_argument("--recalc-only", action="store_true")
    parser.add_argument("--excel-pid-file")
    parser.add_argument("--log-level", default="info")
    args = parser.parse_args(argv)
    logging.basicConfig(
        stream=sys.stderr,
        level=getattr(logging, str(args.log_level).upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if not args.recalc_only and (not args.gt_file or not args.answer_position):
        parser.error("--gt-file and --answer-position are required unless --recalc-only is set")

    platform = normalize_platform(args.platform) or detect_platform()

    gt_file = Path(args.gt_file) if args.gt_file else None
    proc_file = Path(args.proc_file)
    answer_position = args.answer_position or ""
    excel_pid_file = Path(args.excel_pid_file) if args.excel_pid_file else None

    def _recalc_gt_copy(path: Path) -> None:
        gt_status, gt_recalc_msg = _recalc_spreadsheet(
            platform,
            path,
            excel_pid_file=excel_pid_file,
        )
        if gt_status == 2:
            raise _FatalRecalcExitError(gt_recalc_msg)
        if gt_status != 0 or not path.exists():
            raise RuntimeError(gt_recalc_msg or "ground truth recalc failed")

    try:
        if args.recalc_only:
            status, recalc_msg = _recalc_spreadsheet(platform, proc_file, excel_pid_file=excel_pid_file)
            if status == 2:
                # Parsed by the API parent process; keep this exact raw stderr sentinel.
                print(f"[worker] fatal recalc failed: {recalc_msg}", file=sys.stderr, flush=True)
                return 2
            if status != 0 or not proc_file.exists():
                logger.warning(f"[worker] recalc failed: {recalc_msg}")
                msg = _public_worker_message(recalc_msg, fallback="recalc failed")
                print(json.dumps({"ok": False, "msg": msg}), flush=True)
                return 0
            print(json.dumps({"ok": True, "msg": ""}), flush=True)
            return 0

        assert gt_file is not None
        gt_is_volatile = has_volatile_datetime_formula(gt_file)
        reward = 0.0
        msg = ""
        for attempt in range(2):
            eval_date = _current_local_date_iso()
            status, recalc_msg = _recalc_spreadsheet(platform, proc_file, excel_pid_file=excel_pid_file)
            if status == 2:
                print(f"[worker] fatal recalc failed: {recalc_msg}", file=sys.stderr, flush=True)
                return 2
            if status != 0 or not proc_file.exists():
                logger.warning(f"[worker] recalc failed: {recalc_msg}")
                fail_msg = _public_worker_message(recalc_msg, fallback="recalc failed")
                print(json.dumps({"ok": False, "reward": 0.0, "msg": fail_msg}), flush=True)
                return 0

            reward, msg = compute_reward(
                gt_file,
                proc_file,
                answer_position,
                recalc_fn=_recalc_gt_copy if gt_is_volatile else None,
                eval_date=eval_date,
            )
            if attempt == 1 or not gt_is_volatile or _current_local_date_iso() == eval_date:
                break

        public_msg = _public_worker_message(msg, fallback="")
        print(json.dumps({"ok": True, "reward": float(reward), "msg": public_msg}), flush=True)
        return 0
    except _FatalRecalcExitError as fatal_exc:
        print(f"[worker] fatal recalc failed: {fatal_exc.recalc_msg}", file=sys.stderr, flush=True)
        return 2
    except Exception as exc:  # noqa: BLE001
        raw_msg = f"worker error: {_format_exception(exc)}"
        logger.warning(f"[worker] {raw_msg}")
        public_msg = _public_worker_message(raw_msg, fallback="worker error")
        if args.recalc_only:
            print(
                json.dumps({"ok": False, "msg": public_msg}),
                flush=True,
            )
        else:
            print(
                json.dumps({"ok": False, "reward": 0.0, "msg": public_msg}),
                flush=True,
            )
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
