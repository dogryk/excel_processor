"""Local CLI: ``python -m excel_processor [--input ... --output ... --mappings ...]``.

Same code path as Airflow uses — handy for smoke runs and debugging.
"""

import argparse
import sys

from excel_processor.runner import run_batch


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="excel_processor",
        description="Process every Excel file in --input once, then exit.",
    )
    parser.add_argument("--input", dest="input_dir", default=None, help="input folder (default: settings)")
    parser.add_argument("--output", dest="output_dir", default=None, help="output folder (default: settings)")
    parser.add_argument("--mappings", dest="mappings_dir", default=None, help="mappings folder (default: settings)")
    parser.add_argument("--ignore-recent-seconds", type=int, default=None, help="skip files modified within N seconds")
    parser.add_argument("--log-level", default=None, help="DEBUG / INFO / WARNING / ERROR")
    args = parser.parse_args(argv)

    result = run_batch(
        input_dir=args.input_dir,
        output_dir=args.output_dir,
        mappings_dir=args.mappings_dir,
        ignore_recent_seconds=args.ignore_recent_seconds,
        log_level=args.log_level,
    )
    print(
        f"tick_id={result['tick_id']} status={result['status']} "
        f"ok={result['ok_count']} err={result['err_count']} "
        f"groups={len(result['groups'])} duration_ms={result['duration_ms']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
