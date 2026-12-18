#!/usr/bin/env python3
"""在 logs/ 生成一份四节式变更日志模板，同名文件已存在时拒绝覆盖。

用法: python scripts/new_log.py --task example-task [--date YYYY-MM-DD]
"""
import argparse
import re
import sys
from datetime import date
from pathlib import Path

TEMPLATE = """# {title}

## 变更

## 影响

## 验证
<!-- 只写实际执行过的步骤与结果，未验证项如实标注 -->

## 规范建议
无
"""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", required=True, help="英文短名，如 storyboard-prompts")
    parser.add_argument("--date", default=date.today().isoformat(), help="默认今天")
    parser.add_argument("--title", default="", help="日志标题，默认用 task")
    args = parser.parse_args()

    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", args.task):
        print("task 只能用小写字母、数字和连字符", file=sys.stderr)
        return 2
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.date):
        print("date 格式应为 YYYY-MM-DD", file=sys.stderr)
        return 2

    root = Path(__file__).resolve().parent.parent
    path = root / "logs" / f"{args.date}-{args.task}.md"
    if path.exists():
        print(f"已存在，不覆盖: {path}", file=sys.stderr)
        return 1
    path.parent.mkdir(exist_ok=True)
    path.write_text(TEMPLATE.format(title=args.title or args.task), encoding="utf-8")
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
