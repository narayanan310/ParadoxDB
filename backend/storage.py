"""Coordinator records and an isolated simulator payload store."""

import copy
import hashlib
import json
import os
import sqlite3
from collections import defaultdict
from contextlib import closing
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

    def children(self, event_id, collection="events"):
        return [record for record in self.list(collection) if event_id in record["parent_event_ids"]]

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
        with closing(self._connect()) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS records (bucket TEXT, key TEXT, body TEXT,"
                       " PRIMARY KEY(bucket, key))")

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=5.0)
        db.execute("PRAGMA busy_timeout=5000")
        return db

    def get(self, collection, key):
        with closing(self._connect()) as db:
            row = db.execute("SELECT body FROM records WHERE bucket=? AND key=?",
                             (collection, key)).fetchone()
        return json.loads(row[0]) if row else None

    def list(self, collection, **fields):
        with closing(self._connect()) as db:
            rows = db.execute("SELECT body FROM records WHERE bucket=?", (collection,)).fetchall()
        records = [json.loads(body) for body, in rows]
        return [record for record in records
                if all(record.get(field) == value and type(record.get(field)) is type(value)
                       for field, value in fields.items())]

    def children(self, event_id, collection="events"):
        # JSON string literals for valid IDs contain no escape sequences, so instr is a sound prefilter.
        needle = json.dumps(event_id)
        with closing(self._connect()) as db:
            rows = db.execute("SELECT body FROM records WHERE bucket=? AND instr(body, ?) > 0",
                              (collection, needle)).fetchall()
        return [record for record in (json.loads(body) for body, in rows)
                if event_id in record["parent_event_ids"]]

    def save(self, collection, key, record):
        payload = encoded(record).decode("utf-8")
        with closing(self._connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO records VALUES (?,?,?)", (collection, key, payload))

    def insert(self, collection, key, record):
        payload = encoded(record).decode("utf-8")
        with closing(self._connect()) as db, db:
            cursor = db.execute("INSERT OR IGNORE INTO records VALUES (?,?,?)",
                                (collection, key, payload))
            if cursor.rowcount == 0:
                previous = db.execute("SELECT body FROM records WHERE bucket=? AND key=?",
                                      (collection, key)).fetchone()
                if previous is None or encoded(json.loads(previous[0])) != encoded(record):
                    raise Invalid(f"Conflicting {collection} identifier: {key}")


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
        self.db.edge_log.create_index([("replica_id", ASCENDING), ("local_sequence", ASCENDING)])
        self.db.edge_log.create_index("scenario")
        self.db.edge_log.create_index("parent_event_ids")
        self.db.snapshots.create_index("scenario")
        self.db.evidence_catalog.create_index("snapshot_id")
        self.db.acquisition_logs.create_index("snapshot_id")
        self.db.decisions.create_index([("snapshot_id", ASCENDING), ("decision_id", ASCENDING)])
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

    def children(self, event_id, collection="events"):
        return self.list(collection, parent_event_ids=event_id)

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


def connect(*, include_private=True):
    uri = os.getenv("PARADOX_MONGO_URI")
    if uri:
        database = os.getenv("PARADOX_DATABASE") or "paradoxdb"
        public = Mongo(uri, database)
        return public, Mongo(uri, database + "_remote", remote=True) if include_private else None
    directory = Path(os.getenv("PARADOX_DATA", ".paradox"))
    public = SQLite(directory / "coordinator.sqlite3")
    return public, SQLite(directory / "remote.sqlite3") if include_private else None
