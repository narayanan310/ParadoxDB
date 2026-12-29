"""Coordinator records and an isolated simulator payload store."""

import copy
import hashlib
import json
import os
import sqlite3
import threading
from collections import defaultdict
from pathlib import Path

from .logic import Invalid


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def fingerprint(value):
    return hashlib.sha256(encoded(value)).hexdigest()


class Memory:
    def __init__(self):
        self.records = defaultdict(dict)

    def get(self, collection, key):
        return copy.deepcopy(self.records[collection].get(key))

    def list(self, collection, **fields):
        return [copy.deepcopy(record) for record in self.records[collection].values()
                if all(record.get(field) == value and type(record.get(field)) is type(value)
                       for field, value in fields.items())]

    def children(self, event_id):
        return [record for record in self.list("events") if event_id in record["parent_event_ids"]]

    def lookup_dependencies(self, snapshot_id, tokens):
        token_set = set(tokens)
        if not token_set:
            return set()
        return {
            record["result_id"]
            for record in self.records["decision_dependencies"].values()
            if record.get("snapshot_id") == snapshot_id and record.get("token") in token_set
        }

    def decisions_for_revision(self, snapshot_id, revision_id):
        return self.list("decisions", snapshot_id=snapshot_id, evidence_revision=revision_id)

    def save(self, collection, key, record):
        self.records[collection][key] = copy.deepcopy(record)

    def insert(self, collection, key, record):
        old = self.get(collection, key)
        if old is None:
            self.save(collection, key, record)
        elif encoded(old) != encoded(record):
            raise Invalid(f"Conflicting {collection} identifier: {key}")


class SQLite(Memory):
    """Durable offline mode for environments without a MongoDB server."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._conns = []
        self._conns_lock = threading.Lock()
        db = self._conn()
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS records (bucket TEXT, key TEXT, body TEXT,"
                       " PRIMARY KEY(bucket, key))")
            db.execute("CREATE TABLE IF NOT EXISTS dep_index ("
                       " snapshot_id TEXT, token TEXT, result_id TEXT,"
                       " PRIMARY KEY(snapshot_id, token, result_id))")
            db.execute("CREATE INDEX IF NOT EXISTS idx_dep_snapshot_token"
                       " ON dep_index(snapshot_id, token)")
            db.execute("CREATE TABLE IF NOT EXISTS decision_rev_index ("
                       " snapshot_id TEXT, evidence_revision TEXT, result_id TEXT,"
                       " PRIMARY KEY(snapshot_id, evidence_revision, result_id))")
            db.execute("CREATE INDEX IF NOT EXISTS idx_dec_snapshot_rev"
                       " ON decision_rev_index(snapshot_id, evidence_revision)")
            self._backfill_indexes(db)

    def _backfill_indexes(self, db):
        has_deps = db.execute("SELECT 1 FROM dep_index LIMIT 1").fetchone()
        if not has_deps:
            rows = db.execute("SELECT body FROM records WHERE bucket='decision_dependencies'").fetchall()
            if rows:
                db.executemany(
                    "INSERT OR IGNORE INTO dep_index VALUES (?,?,?)",
                    [(rec["snapshot_id"], rec["token"], rec["result_id"])
                     for rec in (json.loads(body) for body, in rows)],
                )
        has_decs = db.execute("SELECT 1 FROM decision_rev_index LIMIT 1").fetchone()
        if not has_decs:
            rows = db.execute("SELECT key, body FROM records WHERE bucket='decisions'").fetchall()
            if rows:
                db.executemany(
                    "INSERT OR IGNORE INTO decision_rev_index VALUES (?,?,?)",
                    [(rec["snapshot_id"], rec["evidence_revision"], key)
                     for key, rec in ((k, json.loads(b)) for k, b in rows)],
                )

    def _conn(self):
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            return conn
        conn = sqlite3.connect(self.path, timeout=5.0, check_same_thread=True)
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA journal_mode=WAL")
        self._local.conn = conn
        with self._conns_lock:
            self._conns.append(conn)
        return conn

    def close(self):
        with self._conns_lock:
            conns, self._conns = self._conns, []
        for conn in conns:
            try:
                conn.close()
            except sqlite3.Error:
                pass
        if hasattr(self._local, "conn"):
            delattr(self._local, "conn")

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    @staticmethod
    def _index_write(db, collection, key, record):
        if collection == "decision_dependencies":
            db.execute("INSERT OR IGNORE INTO dep_index VALUES (?,?,?)",
                       (record["snapshot_id"], record["token"], record["result_id"]))
        elif collection == "decisions":
            db.execute("INSERT OR REPLACE INTO decision_rev_index VALUES (?,?,?)",
                       (record["snapshot_id"], record["evidence_revision"], key))

    def get(self, collection, key):
        row = self._conn().execute("SELECT body FROM records WHERE bucket=? AND key=?",
                                   (collection, key)).fetchone()
        return json.loads(row[0]) if row else None

    def list(self, collection, **fields):
        rows = self._conn().execute("SELECT body FROM records WHERE bucket=?", (collection,)).fetchall()
        records = [json.loads(body) for body, in rows]
        return [record for record in records
                if all(record.get(field) == value and type(record.get(field)) is type(value)
                       for field, value in fields.items())]

    def children(self, event_id):
        # JSON string literals for valid IDs contain no escape sequences, so instr is a sound prefilter.
        needle = json.dumps(event_id)
        rows = self._conn().execute(
            "SELECT body FROM records WHERE bucket='events' AND instr(body, ?) > 0",
            (needle,),
        ).fetchall()
        return [record for record in (json.loads(body) for body, in rows)
                if event_id in record["parent_event_ids"]]

    def lookup_dependencies(self, snapshot_id, tokens):
        token_list = list(dict.fromkeys(tokens))
        if not token_list:
            return set()
        db = self._conn()
        found = set()
        for start in range(0, len(token_list), 500):
            chunk = token_list[start:start + 500]
            placeholders = ",".join("?" for _ in chunk)
            rows = db.execute(
                f"SELECT DISTINCT result_id FROM dep_index WHERE snapshot_id=? AND token IN ({placeholders})",
                [snapshot_id, *chunk],
            ).fetchall()
            found.update(row[0] for row in rows)
        return found

    def decisions_for_revision(self, snapshot_id, revision_id):
        rows = self._conn().execute(
            "SELECT r.body FROM decision_rev_index i"
            " JOIN records r ON r.bucket='decisions' AND r.key=i.result_id"
            " WHERE i.snapshot_id=? AND i.evidence_revision=?",
            (snapshot_id, revision_id),
        ).fetchall()
        return [json.loads(body) for body, in rows]

    def save(self, collection, key, record):
        payload = encoded(record).decode("utf-8")
        db = self._conn()
        with db:
            if collection in ("decision_dependencies", "decisions"):
                prev = db.execute("SELECT body FROM records WHERE bucket=? AND key=?", (collection, key)).fetchone()
                if prev is not None:
                    old = json.loads(prev[0])
                    if collection == "decision_dependencies":
                        db.execute(
                            "DELETE FROM dep_index WHERE snapshot_id=? AND token=? AND result_id=?",
                            (old["snapshot_id"], old["token"], old["result_id"]),
                        )
                    else:
                        db.execute(
                            "DELETE FROM decision_rev_index WHERE snapshot_id=? AND evidence_revision=? AND result_id=?",
                            (old["snapshot_id"], old["evidence_revision"], key),
                        )
            db.execute("INSERT OR REPLACE INTO records VALUES (?,?,?)", (collection, key, payload))
            self._index_write(db, collection, key, record)

    def insert(self, collection, key, record):
        payload = encoded(record).decode("utf-8")
        db = self._conn()
        with db:
            cursor = db.execute("INSERT OR IGNORE INTO records VALUES (?,?,?)",
                                (collection, key, payload))
            if cursor.rowcount == 0:
                previous = db.execute("SELECT body FROM records WHERE bucket=? AND key=?",
                                      (collection, key)).fetchone()
                if previous is None or encoded(json.loads(previous[0])) != encoded(record):
                    raise Invalid(f"Conflicting {collection} identifier: {key}")
            else:
                self._index_write(db, collection, key, record)


class Mongo(Memory):
    def __init__(self, uri, database, *, remote=False):
        from pymongo import ASCENDING, MongoClient

        self.client = MongoClient(uri, serverSelectionTimeoutMS=3000)
        self.client.admin.command("ping")
        self.db = self.client[database]
        if remote:
            return
        self.db.events.create_index([("replica_id", ASCENDING), ("local_sequence", ASCENDING)],
                                    unique=True)
        self.db.events.create_index("scenario")
        self.db.events.create_index("parent_event_ids")
        self.db.replicas.create_index("scenario")
        self.db.edge_log.create_index("replica_id")
        self.db.snapshots.create_index("scenario")
        self.db.evidence_catalog.create_index("snapshot_id")
        self.db.evidence_quarantine.create_index("snapshot_id")
        self.db.acquisition_logs.create_index("snapshot_id")
        self.db.decisions.create_index([("snapshot_id", ASCENDING), ("decision_id", ASCENDING)])
        self.db.decisions.create_index([("snapshot_id", ASCENDING), ("evidence_revision", ASCENDING)])
        self.db.decisions.create_index("decision_id")
        self.db.decision_dependencies.create_index("decision_id")
        self.db.decision_dependencies.create_index([("snapshot_id", ASCENDING), ("token", ASCENDING)])
        self.db.acquired_evidence.create_index("snapshot_id")

    @staticmethod
    def without_key(record):
        if record is not None:
            record.pop("_id", None)
        return record

    def get(self, collection, key):
        return self.without_key(self.db[collection].find_one({"_id": key}))

    def list(self, collection, **fields):
        return [self.without_key(record) for record in self.db[collection].find(fields)]

    def children(self, event_id):
        return self.list("events", parent_event_ids=event_id)

    def lookup_dependencies(self, snapshot_id, tokens):
        token_list = list(dict.fromkeys(tokens))
        if not token_list:
            return set()
        cursor = self.db.decision_dependencies.find(
            {"snapshot_id": snapshot_id, "token": {"$in": token_list}},
            {"result_id": 1, "_id": 0},
        )
        return {doc["result_id"] for doc in cursor}

    def decisions_for_revision(self, snapshot_id, revision_id):
        return [self.without_key(record) for record in self.db.decisions.find(
            {"snapshot_id": snapshot_id, "evidence_revision": revision_id}
        )]

    def save(self, collection, key, record):
        self.db[collection].replace_one({"_id": key}, record | {"_id": key}, upsert=True)

    def insert(self, collection, key, record):
        from pymongo.errors import DuplicateKeyError

        try:
            self.db[collection].insert_one(record | {"_id": key})
        except DuplicateKeyError as error:
            existing = self.get(collection, key)
            if existing is None or encoded(existing) != encoded(record):
                raise Invalid(f"Conflicting identifier or replica sequence in {collection}: {key}") from error


def connect():
    uri = os.getenv("PARADOX_MONGO_URI")
    if uri:
        database = os.getenv("PARADOX_DATABASE") or "paradoxdb"
        return Mongo(uri, database), Mongo(uri, database + "_remote", remote=True)
    directory = Path(os.getenv("PARADOX_DATA", ".paradox"))
    return SQLite(directory / "coordinator.sqlite3"), SQLite(directory / "remote.sqlite3")
