"""Small leased FIFO for interactive investigations. No browser-owned workers."""
import hashlib
import json
import secrets
import time
import uuid
from contextlib import contextmanager

from backend.services.investigation_history import _connection, remote_store

LEASE = 90
MAX_ATTEMPTS = 3


@contextmanager
def transaction():
    with _connection() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS research_jobs (
            id TEXT PRIMARY KEY, secret TEXT UNIQUE, agent TEXT, payload TEXT,
            state TEXT, created REAL, until_at REAL DEFAULT 0, owner TEXT,
            attempts INTEGER DEFAULT 0, progress TEXT DEFAULT '{}', result TEXT,
            reason TEXT)""")
        db.execute("""CREATE TABLE IF NOT EXISTS research_cards (
            job TEXT, card TEXT, data TEXT, PRIMARY KEY(job,card))""")
        db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()


def token(key):
    return hashlib.sha256(str(key).encode()).hexdigest()


def rpc(op, **args):
    return remote_store().rpc("aegis_queue", {"op": op, "args": {
        k: v for k, v in args.items() if v is not None}}).execute().data


def submit(agent, payload, key):
    if remote_store() is not None:
        result = rpc("submit", agent=agent, payload=payload, secret=token(key))
        if result == "full":
            raise OverflowError
        if result == "conflict":
            raise ValueError
        return result
    data = json.dumps(payload, sort_keys=True, allow_nan=False)
    with transaction() as db:
        row = db.execute("SELECT id,agent,payload FROM research_jobs WHERE secret=?", (token(key),)).fetchone()
        if row:
            if (row[1], row[2]) != (agent, data):
                raise ValueError("Key already used for another request")
            return row[0]
        if db.execute("SELECT COUNT(*) FROM research_jobs WHERE state IN ('queued','running')").fetchone()[0] >= 24:
            raise OverflowError
        identifier = str(uuid.uuid4())
        db.execute("INSERT INTO research_jobs(id,secret,agent,payload,state,created) VALUES(?,?,?,?,'queued',?)",
                   (identifier, token(key), agent, data, time.time()))
        return identifier


def claim():
    if remote_store() is not None:
        return rpc("claim", owner=secrets.token_hex(16))
    now = time.time()
    with transaction() as db:
        db.execute("""UPDATE research_jobs SET state='failed',reason='Recovery limit reached'
                      WHERE state='running' AND until_at<? AND attempts>=?""", (now, MAX_ATTEMPTS))
        if db.execute("SELECT 1 FROM research_jobs WHERE state='running' AND until_at>=?", (now,)).fetchone():
            return
        row = db.execute("""SELECT id,agent,payload FROM research_jobs WHERE state IN ('queued','running')
                            AND until_at<=? ORDER BY created LIMIT 1""", (now,)).fetchone()
        if not row:
            return
        owner = secrets.token_hex(16)
        db.execute("""UPDATE research_jobs SET state='running',owner=?,until_at=?,attempts=attempts+1
                      WHERE id=?""", (owner, now + LEASE, row[0]))
        return row[0], owner, row[1], json.loads(row[2])


def update(uid, owner, *, state='running', progress=None, card=None, result=None, reason=None):
    if remote_store() is not None:
        extra = {k: v for k, v in result.items() if k != "unified_report"} if result else None
        return rpc("update", id=uid, owner=owner, state=state, progress=progress, card=card,
                   extra=extra, reason=reason)
    with transaction() as db:
        if not db.execute("SELECT 1 FROM research_jobs WHERE id=? AND owner=? AND state='running'",
                          (uid, owner)).fetchone():
            return False
        if card:
            db.execute("INSERT OR IGNORE INTO research_cards VALUES(?,?,?)",
                       (uid, card["id"], json.dumps(card)))
        db.execute("""UPDATE research_jobs SET state=?,until_at=?,progress=coalesce(?,progress),
                   result=?,reason=?,attempts=attempts-? WHERE id=?""",
                   (state, time.time() + (3 if state == 'queued' else LEASE),
                    json.dumps(progress) if progress else None,
                    json.dumps(result, allow_nan=False) if result is not None else None, reason,
                    int(state == "queued"), uid))
        return True


def cancel(uid, key):
    if remote_store() is not None:
        return rpc("cancel", id=uid, secret=token(key))
    with transaction() as db:
        return db.execute("""UPDATE research_jobs SET state='cancelled'
                        WHERE id=? AND secret=? AND state IN ('queued','running')""",
                          (uid, token(key))).rowcount == 1


def read(uid, after=0):
    if remote_store() is not None:
        return rpc("read", id=uid, after=after)
    with transaction() as db:
        row = db.execute("SELECT state,progress,result,reason,created FROM research_jobs WHERE id=?", (uid,)).fetchone()
        if not row:
            return
        cards = db.execute("SELECT rowid,data FROM research_cards WHERE job=? AND rowid>? ORDER BY rowid",
                           (uid, after)).fetchall()
    return dict(id=uid, state=row[0], progress=json.loads(row[1]),
                result=json.loads(row[2]) if row[2] else None, reason=row[3],
                elapsed_seconds=round(time.time() - row[4], 1),
                cursor=cards[-1][0] if cards else after, articles=[json.loads(c[1]) for c in cards])
