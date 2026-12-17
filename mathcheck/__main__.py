"""CLI for a local teaching assistant rehearsal. No remote transport."""
import argparse
import json
import sys
from pathlib import Path


def cli(argv):
    if argv == ["doctor"]:
        from .doctor import run
        return run()

    parser = argparse.ArgumentParser(prog="python -m mathcheck", description="Local only / 本地助教演练")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor", help="离线检查环境")
    for cmd, help_text in (
        ("practice", "新建未填复核的虚构来件，供 Agent 练习看图"),
        ("demo", "新建虚构数据并跑通本地演示"), ("init", "新建空白工作区"),
        ("week", "检查一周四套题库"), ("prepare", "核对、生成候选表和计划"),
        ("status", "核验当前模拟回执"), ("approve", "确认本地模拟阶段"),
        ("dispatch", "投入本地 SQLite 模拟收件箱"),
    ):
        group = commands.add_parser(cmd, help=help_text)
        group.add_argument("--root", required=True, type=Path)
        if cmd == "week":
            group.add_argument("--monday", required=True)
        if cmd in ("prepare", "status", "approve", "dispatch"):
            group.add_argument("--day", required=True)
        if cmd in ("status", "approve", "dispatch"):
            group.add_argument("--version", required=True)
        if cmd in ("approve", "dispatch"):
            group.add_argument("--phase", required=True, choices=("feedback", "daily"))
        if cmd == "dispatch":
            group.add_argument("--interrupt-after", type=int, default=0)
    args = parser.parse_args(argv)

    from . import demo, outbox, pipeline
    from .engine import expected_week, read, validate_bank

    root = args.root.resolve()
    project = Path(__file__).resolve().parents[1]
    if root.is_relative_to(project):
        raise ValueError("请将 --root 放在项目之外，例如 ../ta-demo")
    command = args.command
    code = 0
    if command == "init":
        pipeline.initialize(root)
        result = {"created": True, "mode": "local"}
    elif command == "week":
        bank = read(root / "bank.json")
        validate_bank(bank)
        missing = [key for key in expected_week(args.monday) if key not in bank]
        result = {"matched": 28 - len(missing), "missing": missing}
        code = 2 if missing else 0
    elif command in ("demo", "practice", "prepare"):
        if command != "prepare":
            demo.build(root, with_reviews=command == "demo")
            args.day = demo.DAY
        result = pipeline.prepare(root, args.day)
        if command == "practice":
            result["exercise"] = "核对 original 目录原图并填写 reviews.json，然后运行 prepare"
        elif not result["ready"]:
            code = 2
        elif command == "demo":
            for phase in outbox.PHASES:
                ver = result["version"]
                pipeline.check(root, args.day, ver)
                outbox.approve(root, args.day, ver, phase)
                result["mock_receipts"] = outbox.dispatch(root, args.day, ver, phase)
    else:
        params = root, args.day, args.version
        status = pipeline.check(*params)
        if command == "approve":
            outbox.approve(*params, args.phase)
        elif command == "dispatch":
            status = outbox.dispatch(*params, args.phase, interrupt_after=args.interrupt_after)
        result = {"mode": "local-mock", "mock_receipts": status, "command": command}
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return code


def main():
    try:
        return cli(sys.argv[1:])
    except FileExistsError:
        print("工作区已存在，拒绝覆盖。请换新目录或使用 prepare。", file=sys.stderr)
    except ImportError as exc:
        print(f"依赖不可用 {exc}，请执行 python -m mathcheck doctor", file=sys.stderr)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError) as exc:
        print(f"已暂停。{exc}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
