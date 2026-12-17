"""Two-phase, local-only exercise. A receipt proves a mock inbox readback."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from datetime import date
from pathlib import Path, PureWindowsPath

PHASES = ("feedback", "daily")
FIELDS = {"key", "account", "target", "kind", "value", "phase"}


class SimulatedInterruption(RuntimeError):
    """The mock inbox committed an item before its receipt was recorded."""


def _json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _payload(root, item):
    value = item["value"]
    if item["kind"] == "text":
        return value.encode("utf-8")
    # Reject foreign-platform absolute paths and drive-relative paths as well.
    path = PureWindowsPath(value)
    reserved = getattr(os.path, "isreserved", None)  # Windows, Python 3.13+
    if (path.anchor or not path.parts or ".." in path.parts or ":" in value
            or any(part.endswith((" ", ".")) for part in path.parts)
            or (reserved(value) if reserved else os.name == "nt" and path.is_reserved())):
        raise ValueError("附件必须使用工作目录内的相对路径")
    source = root.joinpath(*path.parts).resolve()
    if (not source.is_relative_to(root) or source.is_relative_to(root / "outbox")
            or not source.is_file()):
        raise ValueError("附件缺失或路径越界")
    return source.read_bytes()


def _prepare(root, day, items, evidence=None):
    if not isinstance(items, list) or not items:
        raise ValueError("清单不能为空")
    rows, payloads = [], {}
    for item in items:
        if (not isinstance(item, dict) or set(item) != FIELDS
                or any(not isinstance(v, str) or not v.strip() or "\x00" in v
                       for v in item.values())
                or item["phase"] not in PHASES
                or item["kind"] not in ("text", "image", "file")):
            raise ValueError("清单字段、阶段或类型无效")
        key = item["key"]
        if key in payloads:
            raise ValueError("同日清单的 key 必须唯一")
        data = _payload(root, item)
        payloads[key] = data
        rows.append({**item, "sha256": _digest(data)})
    manifest = {"mode": "local-mock", "day": day, "items": rows}
    if evidence is not None:
        manifest["evidence"] = evidence
    return _digest(_json(manifest).encode("utf-8")), manifest, payloads


@contextmanager
def _session(root, day):
    if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
        raise ValueError("日期应为 YYYY-MM-DD")
    folder = root / "outbox"
    if folder.resolve() != folder or (folder / day).resolve() != folder / day:
        raise ValueError("投递目录不能重定向")
    (folder / day).mkdir(parents=True, exist_ok=True)
    for name in ("state.sqlite3", "mock-inbox.sqlite3"):
        if (folder / name).resolve() != folder / name:
            raise ValueError("数据库路径不能重定向")
    with closing(sqlite3.connect(folder / "state.sqlite3", timeout=0)) as db, db:
        try:
            # Hold the writer lock throughout validation, delivery and readback.
            db.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            raise RuntimeError("无法锁定投递账本，请检查并发任务和文件权限") from exc
        db.execute("""CREATE TABLE IF NOT EXISTS active (
            day TEXT PRIMARY KEY, version TEXT, revision INTEGER)""")
        db.execute("""CREATE TABLE IF NOT EXISTS approvals (
            day TEXT, version TEXT, revision INTEGER, phase TEXT,
            approved_utc TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(day, revision, phase))""")
        db.execute("""CREATE TABLE IF NOT EXISTS receipts (
            day TEXT, key TEXT, version TEXT, message_id INTEGER, envelope TEXT,
            verified_utc TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(day, key))""")
        # Independent durable side effect, even if the state transaction rolls back.
        with closing(sqlite3.connect(folder / "mock-inbox.sqlite3",
                                     isolation_level=None)) as inbox:
            inbox.execute("""CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT, key TEXT, version TEXT,
                envelope TEXT, payload BLOB, delivered_utc TEXT DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(day, key))""")
            yield db, inbox


def _inspect(db, inbox, day, row, payload):
    """Return (message_id or None, verified). Ambiguity always stops delivery."""
    slot = (day, row["key"])
    message = inbox.execute(
        "SELECT id, envelope, payload FROM messages WHERE day=? AND key=?", slot
    ).fetchone()
    proof = db.execute(
        "SELECT message_id, envelope FROM receipts WHERE day=? AND key=?", slot
    ).fetchone()
    if message and message[1:] != (_json(row), payload):
        raise ValueError("同一 key 的模拟投递记录与清单不符，请人工核对")
    if proof and (not message or proof != message[:2]):
        raise RuntimeError("模拟回执与收件箱不符，停止重试")
    return (message[0] if message else None), bool(proof)


def stage(root: Path, day: str, items: list[dict], *, evidence=None) -> str:
    """Publish a new ordered manifest. Identical restaging preserves approval."""
    root = Path(root).resolve()
    with _session(root, day) as (db, inbox):
        version, manifest, payloads = _prepare(root, day, items, evidence)
        for row in manifest["items"]:
            _inspect(db, inbox, day, row, payloads[row["key"]])
        folder = root / "outbox" / day
        target = folder / f"{version}.json"
        stream = tempfile.NamedTemporaryFile(dir=folder, delete=False)
        temp = Path(stream.name)
        try:
            with stream:
                stream.write(json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)
        db.execute("""INSERT INTO active VALUES (?, ?, 1) ON CONFLICT(day)
            DO UPDATE SET version=excluded.version, revision=revision+1
            WHERE active.version<>excluded.version""", (day, version))
        return version


def _load(root, db, day, version):
    current = db.execute("SELECT version, revision FROM active WHERE day=?", (day,)).fetchone()
    if not current or current[0] != version:
        raise ValueError("请指定当天当前清单的完整版本号")
    path = root / "outbox" / day / f"{version}.json"
    if path.resolve() != path or not path.is_file():
        raise ValueError("清单丢失或路径越界")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if _digest(_json(manifest).encode("utf-8")) != version:
        raise ValueError("清单已修改，请重新生成并确认")
    items = [{k: row[k] for k in FIELDS} for row in manifest["items"]]
    actual, _, payloads = _prepare(root, day, items, manifest.get("evidence"))
    if actual != version:
        raise ValueError("附件已修改，请重新生成并确认")
    return current[1], manifest["items"], payloads


def _counts(db, inbox, day, rows, payloads):
    counts = {phase: {"total": 0, "verified": 0} for phase in PHASES}
    for row in rows:
        _, verified = _inspect(db, inbox, day, row, payloads[row["key"]])
        phase = counts[row["phase"]]
        phase["total"] += 1
        phase["verified"] += int(verified)
    return counts


def status(root: Path, day: str, version: str) -> dict:
    """Count existing matching receipts without recording new ones."""
    root = Path(root).resolve()
    with _session(root, day) as (db, inbox):
        _, rows, payloads = _load(root, db, day, version)
        return _counts(db, inbox, day, rows, payloads)


def _gate(db, inbox, day, phase, rows, payloads):
    if phase not in PHASES:
        raise ValueError("未知投递阶段")
    feedback = _counts(db, inbox, day, rows, payloads)["feedback"]
    if phase == "daily" and feedback["verified"] != feedback["total"]:
        raise ValueError("须先核完当前清单的反馈回执")


def approve(root: Path, day: str, version: str, phase: str) -> None:
    """Approve one phase of the current local simulation only."""
    root = Path(root).resolve()
    with _session(root, day) as (db, inbox):
        revision, rows, payloads = _load(root, db, day, version)
        _gate(db, inbox, day, phase, rows, payloads)
        db.execute("""INSERT OR IGNORE INTO approvals(day,version,revision,phase)
                      VALUES (?,?,?,?)""", (day, version, revision, phase))


def dispatch(root: Path, day: str, version: str, phase: str, *,
             interrupt_after: int = 0) -> dict:
    """Reconcile before inserting. Interrupt after N new mock deliveries if N > 0."""
    if type(interrupt_after) is not int or interrupt_after < 0:
        raise ValueError("interrupt_after 应为非负整数")
    root = Path(root).resolve()
    with _session(root, day) as (db, inbox):
        revision, rows, payloads = _load(root, db, day, version)
        _gate(db, inbox, day, phase, rows, payloads)
        if not db.execute("""SELECT 1 FROM approvals
                WHERE day=? AND version=? AND revision=? AND phase=?""",
                (day, version, revision, phase)).fetchone():
            raise ValueError("请先确认当前版本的这个阶段")
        sent = 0
        for row in rows:
            if row["phase"] != phase:
                continue
            key = row["key"]
            data = payloads[key]
            message_id, verified = _inspect(db, inbox, day, row, data)
            if verified:
                continue
            if message_id is None:
                inbox.execute("""INSERT INTO messages(day,key,version,envelope,payload)
                    VALUES (?,?,?,?,?)""", (day, key, version, _json(row), data))
                sent += 1
                if sent == interrupt_after:
                    db.commit()  # Preserve earlier proofs. This item's proof is missing.
                    raise SimulatedInterruption("已模拟中断，重跑同一投递命令可核对并继续")
                message_id, _ = _inspect(db, inbox, day, row, data)
                if message_id is None:
                    raise RuntimeError("无法读回模拟投递，请人工核对")
            db.execute("""INSERT INTO receipts(day,key,version,message_id,envelope)
                VALUES (?,?,?,?,?)""", (day, key, version, message_id, _json(row)))
        return _counts(db, inbox, day, rows, payloads)
