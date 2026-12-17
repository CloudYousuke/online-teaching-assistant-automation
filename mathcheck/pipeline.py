"""Build a dated, versioned rehearsal from files. No network or desktop access."""
from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path

from openpyxl import load_workbook
from PIL import Image

from . import outbox, render
from .engine import GRADES, dayof, digest, evaluate, json_bytes, put, read, require


def initialize(root):
    root.mkdir(parents=True, exist_ok=False)
    (root / "original").mkdir()
    targets = dict(zip(GRADES, ("grade-7", "grade-8", "grade-9")))
    put(root / "config.json", dict(mode="local", small="small", main="main",
                                   targets={**targets, "助理": "assistant"}, roster=[], private_rooms=[]))
    for name, data in (("inbox", []), ("history", []), ("bank", {}), ("reviews", {})):
        put(root / (name + ".json"), data)


def stamp(root, audit):
    evidence = {name: digest((root / (name + ".json")).read_bytes())
                for name in ("inbox", "config", "bank", "reviews", "history")}
    evidence["images"] = {k: v["sha256"] for k, v in audit["tickets"].items()}
    return digest(json_bytes(evidence))


def count_today(day, roster, scores):
    counts = Counter(roster[sid]["grade"] for sid, d in scores if d == day)
    return {g: counts[g] for g in GRADES}


def verify_table(path, day, students, scores):
    book = load_workbook(path, read_only=True)
    try:
        it = book.active.values
        days = sorted({d for _, d in scores if d <= day} | {day})
        require(tuple(next(it)[4:]) == tuple(days), "表头日期不一致")
        for s in students:
            pts = [scores.get((s["id"], d)) for d in days]
            expected = (s["id"], s["name"], s["grade"], pts.count(1), *pts)
            require(next(it, None) == expected, "汇总表回读失败")
        require(next(it, None) is None, "汇总表存在额外记录")
    finally:
        book.close()


def build_items(root, cfg, roster, day, photos, changes, files, counts):
    items, private = [], set(cfg.get("private_rooms", []))

    def item(key, phase, account, target, value, kind="text"):
        if kind != "text":
            value = value.relative_to(root).as_posix()
        items.append(dict(key=key, phase=phase, account=cfg[account],
                          target=target, value=value, kind=kind))

    rooms = defaultdict(list)
    for photo in photos:
        rooms[photo["room"]].append(photo)
    for room in sorted(rooms.keys() - private):
        for photo in rooms[room]:
            item("photo/" + photo["key"], "feedback", "small", room, photo["corrected"], "image")
        multi = sum(room in s["rooms"] for s in roster.values()) > 1
        for row in changes:
            if row["room"] != room:
                continue
            s, d = row["student"], dayof(row["day"])
            prefix = roster[s]["name"] + " " if multi else ""
            text = f"{prefix}{d.month}月{d.day}日 {row['score']}分"
            item(f"score/{s}/{d}", "feedback", "small", room, text)
    targets = cfg["targets"]
    for grade in GRADES:
        item(grade + "/text", "daily", "small", targets[grade],
             f"今日参与打卡{counts[grade]}人，得分如下。")
        item(grade + "/image", "daily", "small", targets[grade], files[grade], "image")
    d = dayof(day)
    item("summary", "daily", "main", targets["助理"], files["助理"], "image")
    item("count", "daily", "main", targets["助理"],
         f"{d.month}月{d.day}日，参与打卡人数{sum(counts.values())}人")
    item("table", "daily", "main", targets["助理"], files["Excel"], "file")
    return items


def folder(root, day):
    dayof(day)
    run = root / "runs" / day
    require(run.resolve() == run, "工作目录不能重定向")
    if run.exists():
        require(all(p.resolve() == p for p in run.rglob("*")), "输出中发现重定向")
    return run


def prepare(root: Path, day: str):
    run = folder(root, day)
    cfg, roster, scores, photos, changes, audit = evaluate(root, day)
    put(run / "audit.json", audit)
    if audit["pending"]:
        result = {"ready": False, "pending": len(audit["pending"]), "day": day}
        put(run / "plan.json", result)
        return result
    fingerprint = stamp(root, audit)
    # Each day has one active candidate. The ledger checks the payload bytes on reuse.
    for p in photos:
        require(digest(p["file"].read_bytes()) == p["sha"], "原图在处理时发生变化")
        dest = run / "corrected" / digest(p["key"].encode()) / "marked.png"
        p["corrected"] = render.annotate(p["file"], dest, p["marks"])
        with Image.open(dest) as image:
            image.verify()
    students = list(roster.values())
    files = render.reports(run, day, students, scores)
    verify_table(files["Excel"], day, students, scores)
    render.biweekly(run, day, students, scores)
    counts = count_today(day, roster, scores)
    items = build_items(root, cfg, roster, day, photos, changes, files, counts)
    daily = [v for v in items if v["phase"] == "daily"]
    require(len(daily) == 9 and all(i["target"] == cfg["targets"]["助理"]
            for i in items if i["kind"] == "file"), "核对日报和附件")
    rows = [dict(student=s, day=d, score=value) for (s, d), value in sorted(scores.items())]
    put(run / "scores.json", rows)
    put(run / "changes.json", changes)
    result = dict(ready=True, day=day, counts=counts, participants=sum(counts.values()),
                  zero=sum(v == 0 for (_, d), v in scores.items() if d == day),
                  questions=len(audit["questions"]), evidence=fingerprint, mode="local-mock")
    result["version"] = outbox.stage(root, day, items, evidence=fingerprint)
    put(run / "plan.json", result)
    return result


def check(root, day, version):
    run = folder(root, day)
    plan = read(run / "plan.json")
    require(plan.get("ready") and version == plan["version"], "清单待核或版本不符")
    _, _, scores, _, _, audit = evaluate(root, day)
    require(not audit["pending"] and stamp(root, audit) == plan["evidence"],
            "来件、映射、题库、审核或原图已变化，请重新检查")
    expected = [dict(student=s, day=d, score=v) for (s, d), v in sorted(scores.items())]
    require(read(run / "scores.json") == expected, "候选日分发生变化")
    return outbox.status(root, day, version)
