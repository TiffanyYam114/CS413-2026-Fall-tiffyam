"""Transactional account records and a per-owner Assign09 storage adapter.

Cases stay ordered inside their collection's JSON payload. The SQL owner column
is authoritative and never comes from the JSON body. Backup tooling is Task 3.
"""

from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3
from threading import RLock, local
from uuid import uuid4


class SQLiteDatabase:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = RLock()
        self.local = local()
        with closing(self.connect()) as connection:
            connection.execute('PRAGMA journal_mode=WAL')
        with self.transaction() as connection:
            version = connection.execute('PRAGMA user_version').fetchone()[0]
            if version not in {0, 1}:
                raise RuntimeError('Unsupported database schema version.')
            if version == 0:
                # Never treat an unversioned existing database as an empty store.
                if connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchone():
                    raise RuntimeError('Unversioned database is not empty.')
                connection.execute('''CREATE TABLE accounts (
                    id TEXT PRIMARY KEY, username TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL, disabled INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
                )''')
                connection.execute('''CREATE TABLE records (
                    id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                    kind TEXT NOT NULL CHECK(kind IN ('programs','collections')),
                    name TEXT NOT NULL, payload TEXT NOT NULL CHECK(json_valid(payload)),
                    UNIQUE(owner_id, kind, name)
                )''')
                connection.execute('CREATE INDEX records_owner ON records(owner_id, kind)')
                connection.execute('PRAGMA user_version=1')
            # Fail during startup for an incomplete or damaged known schema.
            connection.execute('SELECT id,username,password_hash,disabled,created_at FROM accounts LIMIT 0')
            connection.execute('SELECT id,owner_id,kind,name,payload FROM records LIMIT 0')

    def connect(self):
        connection = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute('PRAGMA foreign_keys=ON')
            connection.execute('PRAGMA synchronous=FULL')
            return connection
        except BaseException:
            connection.close()
            raise

    @contextmanager
    def transaction(self):
        with self.lock:
            connection = self.connect()
            try:
                connection.execute('BEGIN IMMEDIATE')
                self.local.connection = connection
                yield connection
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
            finally:
                self.local.connection = None
                connection.close()

    def account_by_name(self, name):
        with self.transaction() as c:
            row = c.execute('SELECT * FROM accounts WHERE username=?', (name,)).fetchone()
            return dict(row) if row else None

    def account_by_id(self, account_id):
        with self.transaction() as c:
            row = c.execute('SELECT * FROM accounts WHERE id=?', (account_id,)).fetchone()
            return dict(row) if row else None

    def register(self, name, encoded):
        with self.transaction() as c:
            # Both the new-name and duplicate-name path hash before this call.
            c.execute('INSERT INTO accounts(id,username,password_hash) VALUES(?,?,?) '
                      'ON CONFLICT(username) DO NOTHING', (uuid4().hex, name, encoded))

    def change_password(self, account_id, encoded):
        with self.transaction() as c:
            result = c.execute('UPDATE accounts SET password_hash=? WHERE id=? AND disabled=0',
                               (encoded, account_id))
            if result.rowcount != 1:
                raise RuntimeError('Account update failed.')


class OwnerStore:
    def __init__(self, database, owner_id):
        self.database = database
        self.owner_id = owner_id

    def transaction(self):
        return self.database.transaction()

    @property
    def connection(self):
        connection = getattr(self.database.local, 'connection', None)
        if connection is None:
            raise RuntimeError('Library operations require a transaction.')
        return connection

    def get(self, kind, record_id):
        row = self.connection.execute('SELECT payload FROM records WHERE owner_id=? AND kind=? AND id=?',
                                      (self.owner_id, kind, record_id)).fetchone()
        return json.loads(row[0]) if row else None

    def all(self, kind):
        return [json.loads(row[0]) for row in self.connection.execute(
            'SELECT payload FROM records WHERE owner_id=? AND kind=?', (self.owner_id, kind))]

    def save(self, kind, record):
        result = self.connection.execute('''INSERT INTO records(id,owner_id,kind,name,payload) VALUES(?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET name=excluded.name,payload=excluded.payload
            WHERE records.owner_id=excluded.owner_id AND records.kind=excluded.kind''',
            (record['id'], self.owner_id, kind, record['name'], json.dumps(record, ensure_ascii=False)))
        if result.rowcount != 1:
            raise RuntimeError('Record could not be saved.')

    def delete(self, kind, record_id):
        self.connection.execute('DELETE FROM records WHERE owner_id=? AND kind=? AND id=?',
                                (self.owner_id, kind, record_id))

    def count(self):
        return self.connection.execute('''SELECT COALESCE(SUM(1 + CASE WHEN kind='collections'
            THEN json_array_length(payload, '$.cases') ELSE 0 END),0)
            FROM records WHERE owner_id=?''', (self.owner_id,)).fetchone()[0]
