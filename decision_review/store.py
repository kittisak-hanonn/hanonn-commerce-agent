"""Transactional, local-only review queue and offline snapshot exports."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile

from .engine import evaluate
from .pages import render

STATES = {"open": "รอผู้ตรวจ", "awaiting_evidence": "ผู้ตรวจขอหลักฐานเพิ่ม",
          "closed_unconfirmed": "ปิดงานโดยยังยืนยันไม่ได้"}
OUTPUTS = ("trace.json", "customer.html", "review.html")
APPLICATION_ID = 0x484E4452  # HNDR, the local Decision Review store


def _json(value):
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _write(path, content):
    with NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=path.parent, delete=False) as file:
        temp = Path(file.name)
        try:
            file.write(content)
        except OSError:
            file.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _rows(db):
    return {i: {"ticket": ticket, "state": state, "state_label": STATES[state], "reviewer": reviewer, "note": note}
            for i, ticket, state, reviewer, note in db.execute("SELECT ordinal,code,state,reviewer,note FROM tasks ORDER BY ordinal")}


def _export(db, out):
    db.execute("BEGIN IMMEDIATE")
    try:
        trace = json.loads(db.execute("SELECT trace FROM snapshot WHERE id=1").fetchone()[0])
        rows = _rows(db)
        _write(out / "customer.html", render(trace, rows))
        _write(out / "review.html", render(trace, rows, staff=True))
        _write(out / "trace.json", _json({**trace, "local_tasks": list(rows.values())}))
        db.commit()
    except Exception:
        db.rollback()
        raise


def _path(out):
    return Path(out).resolve() / "review.sqlite3"


def build(case, output, proposal=None):
    """Create or resume a snapshot. A different input needs a new directory."""
    trace = evaluate(case, proposal)
    data = _json({**case, "proposal": case.get("proposal") if proposal is None else proposal})
    fingerprint = sha256(data.encode()).hexdigest()
    path = _path(output)
    out = path.parent
    out.mkdir(parents=True, exist_ok=True)
    if not path.exists() and any((out / name).exists() for name in OUTPUTS):
        raise ValueError("Unrelated files use these export names; choose a fresh output directory")
    with closing(sqlite3.connect(path, timeout=30)) as db:
        db.execute("BEGIN IMMEDIATE")
        owner = db.execute("PRAGMA application_id").fetchone()[0]
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if owner != APPLICATION_ID and (owner != 0 or tables):
            raise ValueError("The existing SQLite database belongs to another application; choose a new output directory")
        db.execute(f"PRAGMA application_id = {APPLICATION_ID}")
        db.execute("CREATE TABLE IF NOT EXISTS snapshot(id INTEGER PRIMARY KEY, digest TEXT, trace TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS tasks(ordinal INTEGER PRIMARY KEY, code TEXT UNIQUE, state TEXT, reviewer TEXT, note TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS changes(seq INTEGER PRIMARY KEY, code TEXT, state TEXT, reviewer TEXT, note TEXT, recorded_at TEXT)")
        row = db.execute("SELECT digest FROM snapshot WHERE id=1").fetchone()
        if row and row[0] != fingerprint:
            raise ValueError("This output belongs to another input; use a new directory for the new edition")
        if not row:
            db.execute("INSERT INTO snapshot VALUES (1,?,?)", (fingerprint, _json(trace)))
            for n, need in enumerate(trace["needs"], 1):
                if need["at_answer"]["status"] != "supported":
                    code = f"R-{fingerprint[:10]}-{n}"
                    db.execute("INSERT INTO tasks VALUES (?,?,?,'','')", (n, code, "open"))
        db.commit()
        _export(db, out)
        return _rows(db)


def _existing(output):
    path = _path(output)
    if not path.is_file():
        raise ValueError("No local review queue. Build the snapshot first.")
    db = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=30)
    try:
        if db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
            raise ValueError("Unrecognized review database")
        return db
    except Exception:
        db.close()
        raise


def tickets(output):
    with closing(_existing(output)) as db:
        trace = json.loads(db.execute("SELECT trace FROM snapshot WHERE id=1").fetchone()[0])
        rows = _rows(db)
        return [{**task, "need": trace["needs"][i - 1]["label"],
                 "review_question": trace["needs"][i - 1]["review_question"]} for i, task in rows.items()]


def review(output, ticket, state, reviewer, note):
    """Record a named local review. A changed answer requires evidence and a new snapshot."""
    if state not in ("awaiting_evidence", "closed_unconfirmed"):
        raise ValueError("Unknown review disposition")
    if not isinstance(reviewer, str) or not reviewer.strip() or not isinstance(note, str) or not note.strip():
        raise ValueError("Reviewer name and note are required")
    with closing(_existing(output)) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT state,reviewer,note FROM tasks WHERE code=?", (ticket,)).fetchone()
        if not row:
            raise ValueError("Unknown ticket for this snapshot")
        if row != (state, reviewer, note):
            if row[0] == "closed_unconfirmed":
                raise ValueError("The task is closed. Build a new edition when new evidence arrives.")
            db.execute("UPDATE tasks SET state=?,reviewer=?,note=? WHERE code=?", (state, reviewer, note, ticket))
            db.execute("INSERT INTO changes(code,state,reviewer,note,recorded_at) VALUES(?,?,?,?,?)",
                       (ticket, state, reviewer, note, datetime.now(timezone.utc).isoformat()))
        db.commit()
        _export(db, _path(output).parent)
