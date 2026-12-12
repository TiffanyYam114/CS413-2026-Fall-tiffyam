"""Initial schema strategy: install version 1 atomically; never reset old data."""

from .storage_lock import StorageError

SCHEMA_VERSION = 1


def initialize(connection):
    version = connection.execute('PRAGMA user_version').fetchone()[0]
    if version not in {0, SCHEMA_VERSION}:
        raise StorageError('Unsupported database schema version. No migration was applied.')
    if version == 0:
        if connection.execute("SELECT name FROM sqlite_master WHERE name NOT GLOB 'sqlite_*'").fetchone():
            raise StorageError('Unversioned database is not empty. No schema changes were applied.')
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
    validate_structure(connection)


def validate_structure(connection):
    if connection.execute('PRAGMA user_version').fetchone()[0] != SCHEMA_VERSION:
        raise StorageError('Unsupported database schema version.')
    objects = list(connection.execute("SELECT type,name FROM sqlite_master WHERE name NOT GLOB 'sqlite_*'"))
    tables = {row[1] for row in objects if row[0] == 'table'}
    if tables != {'accounts', 'records'} or any(row[0] in {'view', 'trigger'} for row in objects):
        raise StorageError('Unexpected database tables, views, or triggers.')
    expected = {
        'accounts': [('id', 'TEXT', 0, 1), ('username', 'TEXT', 1, 0),
                     ('password_hash', 'TEXT', 1, 0), ('disabled', 'INTEGER', 1, 0),
                     ('created_at', 'TEXT', 1, 0)],
        'records': [('id', 'TEXT', 0, 1), ('owner_id', 'TEXT', 1, 0), ('kind', 'TEXT', 1, 0),
                    ('name', 'TEXT', 1, 0), ('payload', 'TEXT', 1, 0)],
    }
    for table, columns in expected.items():
        actual = [(r[1], r[2].upper(), r[3], r[5]) for r in connection.execute('SELECT * FROM pragma_table_info(?)', (table,))]
        if actual != columns:
            raise StorageError('Database columns do not match the supported schema.')
        unique = set()
        for index in connection.execute('SELECT * FROM pragma_index_list(?)', (table,)):
            if index[2] and not index[4]:
                unique.add(tuple(row[2] for row in connection.execute('SELECT * FROM pragma_index_info(?)', (index[1],))))
        required = ('username',) if table == 'accounts' else ('owner_id', 'kind', 'name')
        if required not in unique:
            raise StorageError('A required uniqueness constraint is missing.')
    keys = list(connection.execute("PRAGMA foreign_key_list('records')"))
    if not any(row[2] == 'accounts' and row[3] == 'owner_id' and row[4] == 'id' and row[6] == 'CASCADE' for row in keys):
        raise StorageError('The record ownership foreign key is missing.')
