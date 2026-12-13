"""SQLite保存 + 画面用 data.json 出力"""
from __future__ import annotations

import gzip
import json
import sqlite3
from datetime import datetime
from pathlib import Path

from .common import JST, extract_conditions, norm, status_of

SCHEMA = """
CREATE TABLE IF NOT EXISTS tenders (
  id TEXT PRIMARY KEY, data TEXT NOT NULL,
  first_seen TEXT, last_seen TEXT, enriched INTEGER DEFAULT 0
);
"""


def open_db(path: str) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    return con


def upsert(con: sqlite3.Connection, items: list[dict]) -> tuple[int, int]:
    now = datetime.now(JST).isoformat(timespec="seconds")
    new = upd = 0
    for it in items:
        row = con.execute("SELECT data, first_seen FROM tenders WHERE id=?", (it["id"],)).fetchone()
        if row:
            old = json.loads(row[0])
            # 既に深掘り済みの条件は保持
            for k in ("conditions", "grades", "amount_yen", "period_end", "enriched"):
                if k in old and k not in it:
                    it[k] = old[k]
            con.execute(
                "UPDATE tenders SET data=?, last_seen=?, enriched=? WHERE id=?",
                (json.dumps(it, ensure_ascii=False), now, int(bool(it.get("enriched"))), it["id"]),
            )
            upd += 1
        else:
            if "conditions" not in it:
                it.update(extract_conditions(it.get("title", "") + " " + it.get("summary", "")))
            con.execute(
                "INSERT INTO tenders VALUES (?,?,?,?,?)",
                (it["id"], json.dumps(it, ensure_ascii=False), now, now, int(bool(it.get("enriched")))),
            )
            new += 1
    con.commit()
    return new, upd


def pending_enrich(con: sqlite3.Connection, limit: int) -> list[dict]:
    """未深掘りで、受付中・予定を優先(新しい順)"""
    rows = con.execute("SELECT data FROM tenders WHERE enriched=0").fetchall()
    items = [json.loads(r[0]) for r in rows]
    prio = {"受付中": 0, "予定": 1, "終了": 2}
    items.sort(key=lambda i: (prio[status_of(i)], -(int((i.get("issue_date") or "0000-00-00").replace("-", "")))))
    return items[:limit]


def export_json(con: sqlite3.Connection, out_path: str) -> int:
    rows = con.execute("SELECT data, first_seen FROM tenders").fetchall()
    items = []
    for data, first_seen in rows:
        it = json.loads(data)
        it["status"] = status_of(it)
        it["first_seen"] = first_seen
        it["summary"] = (it.get("summary") or "")[:300]
        items.append(it)
    items.sort(key=lambda i: (i.get("issue_date") or ""), reverse=True)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(
        json.dumps(
            {"updated_at": datetime.now(JST).isoformat(timespec="minutes"), "count": len(items), "items": items},
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        encoding="utf-8",
    )
    return len(items)


def load_snapshot(con: sqlite3.Connection, path: str) -> int:
    """前回の保存(jsonl.gz)をDBに復元"""
    p = Path(path)
    if not p.exists():
        return 0
    n = 0
    with gzip.open(p, "rt", encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            con.execute("INSERT OR REPLACE INTO tenders VALUES (?,?,?,?,?)",
                        (r["id"], json.dumps(r["data"], ensure_ascii=False), r["first_seen"], r["last_seen"], int(r["enriched"])))
            n += 1
    con.commit()
    return n


def save_snapshot(con: sqlite3.Connection, path: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as f:
        for id_, data, fs, ls, en in con.execute("SELECT id,data,first_seen,last_seen,enriched FROM tenders"):
            f.write(json.dumps({"id": id_, "data": json.loads(data), "first_seen": fs, "last_seen": ls, "enriched": en}, ensure_ascii=False) + "\n")
