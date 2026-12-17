"""Reproducible local intake, review and aggregation. No image or model I/O on import."""
from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

TZ = timezone(timedelta(hours=8))
GRADES = ("初一", "初二", "初三")
EDITIONS = ("初一上", "初一下", "初二", "初三")
CUTOFF = time(22, 1)


def require(test, why):
    if not test:
        raise ValueError(why)


def json_bytes(data):
    return json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def put(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(json_bytes(value) + b"\n")


def read(path):
    def unique(pairs):
        obj = dict(pairs)
        require(len(pairs) == len(obj), f"JSON 字段重复 {path.name}")
        return obj
    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def dayof(text):
    d = date.fromisoformat(text)
    require(d.isoformat() == text, "日期格式应为 YYYY-MM-DD")
    return d


def instant(text):
    dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    require(dt.tzinfo is not None, "消息时间须包含时区")
    return dt.astimezone(TZ)


def window(day):
    end = datetime.combine(dayof(day), CUTOFF, TZ)
    return end - timedelta(days=1), end


def ident(s):
    require(isinstance(s, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", s),
            "请使用 1 至 64 位字母数字编号，可带下划线或短横线")
    return s


def original(root, relative):
    base = root / "original"
    f = (base / relative).resolve()
    require(base.resolve() == base and f.is_relative_to(base) and f.is_file()
            and f.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")
            and f.stat().st_size <= 32 * 1024**2, "原图必须位于 original 目录并且不超过 32 MiB")
    return f


def bank_key(edition, day):
    return edition + "/" + day


def validate_bank(bank):
    for key, questions in bank.items():
        edition, day = key.split("/")
        dayof(day)
        require(edition in EDITIONS and isinstance(questions, dict) and questions, f"题库不完整 {key}")
        for q, spec in questions.items():
            ident(q)
            require(all(isinstance(spec.get(k), str) and spec[k].strip()
                        for k in ("problem", "answer", "reason")), f"题干、答案或依据缺失 {key}/{q}")
            require(spec.get("checked") is True, f"请先复核标准答案 {key}/{q}")


def expected_week(monday):
    start = dayof(monday)
    require(start.weekday() == 0, "请给出周一日期")
    return [bank_key(ed, (start + timedelta(days=i)).isoformat())
            for i in range(7) for ed in EDITIONS]


def load(root, day):
    start, end = window(day)
    cfg = read(root / "config.json")
    require(cfg.get("mode") in ("practice", "local"), "仅允许本地模式")
    students = {}
    for s in cfg["roster"]:
        sid = ident(s["id"])
        require(sid not in students and s["grade"] in GRADES and s["name"].strip()
                and s["alias"].strip() and s["alias"] != s["name"], "核实学生编号、年级、姓名和公开化名")
        require(s["rooms"] and all(ident(v) for v in s["rooms"]), "缺少授权会话")
        students[sid] = s
    require(students and len({(s["grade"], s["alias"]) for s in students.values()}) == len(students),
            "同年级化名须唯一")
    target = cfg["targets"]
    require(set(target) == set(GRADES) | {"助理"} and len(set(target.values())) == 4, "核实四个目标")
    rooms = {r for s in students.values() for r in s["rooms"]}
    private = cfg.get("private_rooms", [])
    require(isinstance(private, list) and set(private) <= rooms, "请核实私聊列表")
    require(not rooms.intersection(ident(x) for x in target.values()), "汇总目标与作业会话不能混用")
    require(ident(cfg["small"]) != ident(cfg["main"]), "两个账号必须区分")
    bank = read(root / "bank.json")
    validate_bank(bank)
    messages = {}
    for row in read(root / "inbox.json"):
        ident(row["id"])
        require(row["account"] == cfg["small"], "来源账号不匹配")
        ident(row["sender"])
        ident(row["room"])
        key = row["room"] + "/" + row["id"]
        require(key not in messages or messages[key] == row, f"同一消息有冲突 {key}")
        messages[key] = row
    return cfg, students, bank, sorted(messages.items(), key=lambda kv: (instant(kv[1]["at"]),kv[0])), start,end


def ticket(key, row, fingerprint, students, bank):
    options = [s for s in students.values() if row["room"] in s["rooms"]]
    stamp = instant(row["at"]).date()
    monday = stamp - timedelta(days=stamp.weekday())
    keys = [k for k in expected_week(monday.isoformat()) if k in bank]
    return {"source": key, "image": row["file"], "sha256": fingerprint,
            "binding": digest(json_bytes([row, fingerprint, options])),
            "candidates": [s["id"] for s in options],
            "bank": {k: digest(json_bytes(bank[k])) for k in keys}}


def history(root, students):
    rows = read(root / "history.json")
    scores = {}
    for r in rows:
        k = (r["student"], dayof(r["day"]).isoformat())
        require(k[0] in students and k not in scores and type(r["score"]) is int
                and r["score"] in (0, 1), "历史日分冲突")
        scores[k] = r["score"]
    return scores


def evaluate(root: Path, day: str):
    cfg, roster, bank, messages, start, end = load(root, day)
    reviews = read(root / "reviews.json")
    scores = history(root, roster)
    grouped, photos, proofs = defaultdict(list), {}, set()
    actions, questions, pending, tickets = {}, [], {}, {}
    for key, msg in messages:
        when = instant(msg["at"])
        if when < start or when >= end:
            actions[key] = "earlier" if when < start else "next_round"
            continue
        if msg["kind"] in ("question", "note"):
            if msg["kind"] == "question":
                questions.append({"source": key, "text": msg["text"]})
            actions[key] = msg["kind"]
            continue
        if msg["kind"] != "image":
            pending[key] = "未知消息类型，核对原会话"
            continue
        try:
            f = original(root, msg["file"])
            token = ticket(key, msg, digest(f.read_bytes()), roster, bank)
            tickets[key] = token
            rev = reviews.get(key, {})
            require(rev.get("binding") == token["binding"], "缺少复核或原图、身份映射、来件已变")
            require(rev.get("verified") is True and rev.get("evidence","").strip(), "待核原图及依据")
            if rev.get("classification") == "other":
                actions[key] = "non_homework"
                continue
            require(rev.get("classification") == "homework", "待判作业性质")
            sid = rev["student"]
            require(sid in token["candidates"], "未核实学生与会话映射")
            if len(token["candidates"]) > 1:
                require(rev.get("signed") is True and rev.get("identity_evidence","").strip(),
                        "多人会话缺少署名或家长确认依据")
            pages = rev["pages"]
            require(isinstance(pages, list) and pages, "没有卷面日期")
            tasks, marks, skipped, unique = [], [], [], set()
            for page in pages:
                date_text, edition = page["day"], page["edition"]
                paper = dayof(date_text)
                require(edition in EDITIONS and edition.startswith(roster[sid]["grade"]), "卷别与年级待核")
                if paper.isocalendar()[:2] != when.isocalendar()[:2]:
                    skipped.append(date_text)
                    continue
                index = bank_key(edition, date_text)
                require(index in bank and page.get("bank_sha256") == token["bank"][index],
                        f"缺题或题库版本变化 {index}")
                require(index not in unique, "同一张照片、同一版本同一天请合并题目")
                unique.add(index)
                qs = page["marks"]
                require(qs and len({q["q"] for q in qs}) == len(qs), "请核题号与批注")
                for mark in qs:
                    require(mark["q"] in bank[index] and type(mark["ok"]) is bool and
                            mark["observed"].strip() and all(type(mark[a]) in (float,int)
                            and 0 <= mark[a] <= 1 and math.isfinite(mark[a]) for a in ("x","y")),
                            "答题依据、题号或坐标无效")
                tasks.append((index, date_text, qs, page.get("revision") is True))
                marks.extend({a:q[a] for a in ("x","y","ok")} for q in qs)
            if not tasks:
                actions[key] = "out_of_week"
                continue
            proof = (sid, token["sha256"])
            signature = digest(json_bytes([rev["pages"], msg['room']]))
            if proof in proofs:
                require(photos[proof]["signature"] == signature, "同图复核冲突或涉及多个目标")
                actions[key] = "duplicate"
                continue
            proofs.add(proof)
            photos[proof] = dict(key=key, file=f, room=msg["room"], sid=sid, marks=marks,
                                 sha=token["sha256"],signature=signature)
            for index, dt, qs, correction in tasks:
                grouped[sid,dt].append((index, key, msg["room"], qs, correction, when))
            actions[key] = "graded" if not skipped else "graded_partial_week"
        except (ValueError, KeyError, TypeError, OSError, AttributeError) as exc:
            pending[key] = str(exc)
    changes = []
    for (sid, dt), parts in sorted(grouped.items()):
        try:
            require(len({p[2] for p in parts}) == 1, "同一学生日涉及多个会话，需人工核回执")
            result, required, previous = {}, set(), scores.get((sid,dt))
            for index,key,room,answers,correction,ts in parts:
                required.update((index,q) for q in bank[index])
                if correction:
                    require((previous == 0 or any(not ok for ok,_ in result.values()))
                            and all(ts > stamp for _,stamp in result.values()), "订正缺前序错题或时间冲突")
                for q in answers:
                    k = (index,q["q"])
                    require(k not in result or correction, "同题重复，需核实是否订正")
                    result[k] = (q["ok"], ts)
            require(set(result) == required, "题号未覆盖，请补页或核实是否漏答")
            earned = int(all(ok for ok,_ in result.values()))
            if previous is not None:
                require(previous == 0 and earned == 1 and any(p[4] for p in parts), "已有日分，先核旧图及原回执")
            scores[sid,dt] = earned
            changes.append(dict(student=sid, day=dt, score=earned, previous=previous,
                                room=room,sources=[p[1] for p in parts]))
        except ValueError as exc:
            pending[sid+"/"+dt] = str(exc)
            for part in parts:
                actions[part[1]] = "pending"
    for key in pending:
        if key in dict(messages):
            actions[key]="pending"
    return cfg, roster, scores, [p for p in photos.values() if actions[p["key"]] != "pending"], changes, dict(
        day=day, start=start.isoformat(), end_exclusive=end.isoformat(), actions=actions,
        counts=dict(Counter(actions.values())), pending=pending, questions=questions, tickets=tickets)
