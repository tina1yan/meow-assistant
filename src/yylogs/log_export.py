"""Export decoded ClientLocalLog records to JSON lines for local inspection."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from yylogs.clv2_log import read_records


def export_file(source, dest):
    rows, _ = read_records(Path(source).read_bytes())
    Path(dest).write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )
    return len(rows)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 2:
        print("用法: python -m yylogs.log_export 日志.bin 输出.jsonl", file=sys.stderr)
        return 2
    count = export_file(argv[0], argv[1])
    print(f"写出 {count} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
