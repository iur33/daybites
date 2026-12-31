"""A local SQLite sandbox, never opened by the read-only replay application."""

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

LAB_DIR = Path(__file__).resolve().parents[1] / ".lab"
APP_ID = 0x44425433

SCHEMA = f"""
BEGIN IMMEDIATE;
PRAGMA application_id={APP_ID};
PRAGMA user_version=1;
CREATE TABLE accounts(
 owner TEXT PRIMARY KEY, login_hash TEXT NOT NULL UNIQUE,
 state TEXT NOT NULL DEFAULT '{{}}', epoch TEXT, wording INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE sessions(
 digest TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES accounts, expires INTEGER NOT NULL
);
CREATE TABLE turns(
 owner TEXT NOT NULL REFERENCES accounts, id TEXT NOT NULL, nonce TEXT NOT NULL,
 digest TEXT NOT NULL, day TEXT NOT NULL, window_day TEXT NOT NULL,
 result TEXT NOT NULL, status TEXT NOT NULL, epoch TEXT, wording TEXT,
 receipt TEXT, PRIMARY KEY(owner,id), UNIQUE(owner,nonce)
);
CREATE TABLE usage(
 owner TEXT NOT NULL, turn TEXT NOT NULL, stage TEXT NOT NULL,
 input INTEGER NOT NULL,cached INTEGER NOT NULL,output INTEGER NOT NULL,missing INTEGER NOT NULL,
 FOREIGN KEY(owner,turn) REFERENCES turns(owner,id)
);
CREATE INDEX used_by ON usage(owner);
CREATE TABLE samples(
 owner TEXT NOT NULL, turn TEXT NOT NULL, ids TEXT NOT NULL, wording TEXT,
 PRIMARY KEY(owner,turn), FOREIGN KEY(owner,turn) REFERENCES turns(owner,id)
);
COMMIT;
"""


class Sandbox:
    def __init__(
        self,
        directory: Path = LAB_DIR,
        *,
        production=False,
        create=True,
        readonly=False,
    ):
        if directory.is_symlink():
            raise ValueError("invalid lab directory")
        self.readonly = readonly
        if create and not readonly:
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = directory / (
            "journal.sqlite3" if production else "daybites-phase3-test.sqlite3"
        )
        if not create or readonly:
            if (
                not self.path.is_file()
                or self.path.is_symlink()
                or self.path.stat().st_nlink != 1
            ):
                raise ValueError("找不到已有的有效数据库，请检查数据目录")
            with self.connection():
                pass
            return
        try:
            os.close(os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            if (
                self.path.is_symlink()
                or not self.path.is_file()
                or self.path.stat().st_nlink != 1
            ):
                raise ValueError("unsafe database path") from None
        else:
            with self.connection(initialize=True) as db:
                db.executescript(SCHEMA)
        with self.connection():
            pass

    @contextmanager
    def connection(self, *, initialize=False):
        db = sqlite3.connect(
            self.path.as_uri() + ("?mode=ro" if self.readonly else "?mode=rw"),
            uri=True,
            isolation_level=None,
        )
        try:
            if self.readonly:
                db.execute("PRAGMA query_only=ON")
            if not initialize and (
                db.execute("PRAGMA application_id").fetchone()[0] != APP_ID
                or db.execute("PRAGMA user_version").fetchone()[0] != 1
            ):
                raise ValueError("not a phase 3 test database")
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            if not self.readonly:
                db.execute("PRAGMA secure_delete=ON")
            yield db
        finally:
            db.close()

    @contextmanager
    def transaction(self):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.commit()
            finally:
                if db.in_transaction:
                    db.rollback()


def meter(db, owner, turn, trace):
    for step in trace:
        usage = step["usage"] or {}
        incoming, outgoing = usage.get("prompt_tokens"), usage.get("completion_tokens")
        missing = incoming is None or outgoing is None
        if missing:
            incoming = outgoing = 0
        hit = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
        if hit is None:
            hit = usage.get("prompt_cache_hit_tokens")
        if step["stage"] == "voice" or type(hit) is not int or not 0 <= hit <= incoming:
            hit = 0
        db.execute(
            "INSERT INTO usage VALUES(?,?,?,?,?,?,?)",
            (owner, turn, step["stage"], incoming, hit, outgoing, int(missing)),
        )


def totals(db, owner, baseline=None):
    row = db.execute(
        """SELECT coalesce(sum(input),0),coalesce(sum(cached),0),coalesce(sum(output),0),
    coalesce(sum(missing),0), count(*)
    FROM usage WHERE owner=?""",
        (owner,),
    ).fetchone()
    return summarize(row, baseline)


def summarize(row, baseline=None):
    i, c, o, m, n = row
    if baseline is not None:
        i += baseline["input"]
        c += baseline["cached"]
        o += baseline["output"]
        m += baseline["missing"]
        n += baseline["metered"] + baseline["missing"]
    return {
        "input": i,
        "cached": c,
        "output": o,
        "missing": m,
        "requests": n - m,
        "total": i + o,
        # Keep the legacy field. Usage rows have no model or tariff history.
        "yuan": None,
    }
