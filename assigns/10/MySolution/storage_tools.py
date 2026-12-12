"""Validated SQLite snapshots and offline restore. Never copy a live WAL file alone."""

from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import time

from jsonschema import Draft202012Validator, FormatChecker

from .auth_policy import username
from .database_errors import ApiError
from .database_validation import MAX_RECORDS, MAX_SOURCE_BYTES, SCHEMA, parse_json
from .passwords import Passwords
from .storage_lock import StorageError, companion, maintenance_lease, service_lease
from .storage_schema import SCHEMA_VERSION, validate_structure

SIDECARS = ('-wal', '-shm', '-journal')
RESERVED = SIDECARS + ('.service.lock', '.maintenance.lock', '.restore-pending')
RECORD_VALIDATORS = {
    kind: Draft202012Validator({'$defs': SCHEMA['$defs'], '$ref': '#/$defs/' + name},
                              format_checker=FormatChecker())
    for kind, name in [('programs', 'Program'), ('collections', 'Collection')]
}


def open_readonly(path):
    path = Path(path).resolve()
    if not path.is_file():
        raise StorageError('The database file does not exist or is not a regular file.')
    connection = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=5, isolation_level=None)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA query_only=ON')
        connection.execute('PRAGMA foreign_keys=ON')
        return connection
    except BaseException:
        connection.close()
        raise


def validate_connection(connection):
    """One consistent read transaction; return counts, never account/hash contents."""
    connection.execute('BEGIN')
    try:
        if [row[0] for row in connection.execute('PRAGMA integrity_check')] != ['ok']:
            raise StorageError('SQLite integrity check failed.')
        if connection.execute('PRAGMA foreign_key_check').fetchone() is not None:
            raise StorageError('Database ownership links failed the foreign-key check.')
        validate_structure(connection)
        accounts = {}
        for row in connection.execute('SELECT * FROM accounts'):
            try:
                normalized = username(row['username'])
            except (ApiError, TypeError):
                raise StorageError('An account has an invalid username.') from None
            if (normalized != row['username'] or row['disabled'] not in (0, 1)
                    or not Passwords.supported(row['password_hash'])):
                raise StorageError('An account contains invalid stored data or an unsupported verifier.')
            # Reuse the same ID/timestamp schemas as public records.
            for value, name in [(row['id'], 'Id'), (row['created_at'], 'Timestamp')]:
                if not Draft202012Validator(SCHEMA['$defs'][name], format_checker=FormatChecker()).is_valid(value):
                    raise StorageError('An account has an invalid ID or timestamp.')
            accounts[row['id']] = 0
        counts = {'schema_version': SCHEMA_VERSION, 'accounts': len(accounts),
                  'programs': 0, 'collections': 0, 'cases': 0}
        for row in connection.execute('SELECT * FROM records'):
            try:
                if not isinstance(row['payload'], str):
                    raise StorageError('A library payload is not stored as text.')
                record = parse_json(row['payload'].encode('utf-8'))
                validator = RECORD_VALIDATORS.get(row['kind'])
                if validator is None or not validator.is_valid(record):
                    raise StorageError('A library record does not match its schema.')
                if record['id'] != row['id'] or record['name'] != row['name'] or row['owner_id'] not in accounts:
                    raise StorageError('A library record has inconsistent identity or ownership.')
                cases = record.get('cases', [])
                if len({c['id'] for c in cases}) != len(cases) or len({c['name'] for c in cases}) != len(cases):
                    raise StorageError('A collection has duplicate case IDs or names.')
                sources = [record] if row['kind'] == 'programs' else cases
                if any(len(item['source'].encode('utf-8')) > MAX_SOURCE_BYTES for item in sources):
                    raise StorageError('A stored source exceeds the byte limit.')
                accounts[row['owner_id']] += 1 + len(cases)
                if accounts[row['owner_id']] > MAX_RECORDS:
                    raise StorageError('An account exceeds the live-record limit.')
                counts[row['kind']] += 1
                counts['cases'] += len(cases)
            except (ApiError, UnicodeError, TypeError, KeyError):
                raise StorageError('A library record contains invalid data.') from None
        return counts
    finally:
        connection.rollback()  # End the read snapshot; no data was changed.


def _check_file(path):
    with closing(open_readonly(path)) as connection:
        return validate_connection(connection)


def check_database(path):
    path = Path(path).resolve()
    with maintenance_lease(path):
        if companion(path, '.restore-pending').exists():
            raise StorageError('A restore is pending. Complete restore before checking the live database.')
        return _check_file(path)


def _sync_file(path):
    with open(path, 'r+b') as handle:
        handle.flush()
        os.fsync(handle.fileno())


def _sync_directory(path):
    if os.name != 'nt':
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _temporary(parent, prefix):
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor, name = tempfile.mkstemp(dir=parent, prefix=prefix, suffix='.sqlite3')
    os.close(descriptor)
    return Path(name)


def _remove_stage(stage):
    for path in [stage, *(companion(stage, suffix) for suffix in SIDECARS)]:
        path.unlink(missing_ok=True)


def _snapshot(source, stage):
    started = time.monotonic()
    def progress(status, remaining, total):
        if time.monotonic() - started > 60:
            raise StorageError('Backup did not finish within 60 seconds. Retry when the store is less busy.')
    with closing(open_readonly(source)) as src, closing(sqlite3.connect(stage, isolation_level=None)) as dst:
        dst.execute('PRAGMA synchronous=FULL')
        src.backup(dst, pages=128, progress=progress, sleep=0.01)
        # Standalone snapshots must not depend on WAL files. VACUUM removes unused
        # pages; protocol secrets never enter this database in the first place.
        dst.execute('PRAGMA journal_mode=DELETE')
        dst.execute('VACUUM')
    result = _check_file(stage)
    _sync_file(stage)
    return result


def _distinct(source, target):
    if source == target or (source.exists() and target.exists() and source.samefile(target)):
        raise StorageError('Source and destination must be different files.')


def backup_database(source, destination):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    _distinct(source, destination)
    if destination in {companion(source, suffix) for suffix in RESERVED}:
        raise StorageError('A backup cannot replace a live database companion file.')
    if destination.exists():
        raise StorageError('Backup destination already exists. Choose a new filename.')
    with maintenance_lease(source):
        if companion(source, '.restore-pending').exists():
            raise StorageError('Complete the pending restore before making a backup.')
        stage = _temporary(destination.parent, '.backup-stage-')
        try:
            result = _snapshot(source, stage)
            # Atomic publication without overwriting any existing backup.
            os.link(stage, destination)
            _sync_directory(destination.parent)
            return {**result, 'backup': str(destination)}
        finally:
            _remove_stage(stage)


def _archive_current(live, backup_dir):
    backup_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    archive = Path(tempfile.mkdtemp(dir=backup_dir, prefix='pre-restore-' + stamp + '-'))
    for source in [live, *(companion(live, suffix) for suffix in SIDECARS)]:
        if source.exists():
            if not source.is_file():
                raise StorageError('A live database companion is not a regular file.')
            target = archive / source.name
            descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with open(source, 'rb') as src, os.fdopen(descriptor, 'wb') as dst:
                shutil.copyfileobj(src, dst)
                dst.flush()
                os.fsync(dst.fileno())
    _sync_directory(archive)
    _sync_directory(backup_dir)
    return archive


def _write_pending(live, source, archive):
    descriptor, name = tempfile.mkstemp(dir=live.parent, prefix='.restore-marker-', suffix='.tmp')
    marker_stage = Path(name)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
            json.dump({'backup': str(source), 'previous_store': str(archive)}, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(marker_stage, companion(live, '.restore-pending'))
        _sync_directory(live.parent)
    finally:
        marker_stage.unlink(missing_ok=True)


def _publish_restore(stage, live):
    os.replace(stage, live)


def restore_database(source, live, backup_dir):
    source, live, backup_dir = Path(source).resolve(), Path(live).resolve(), Path(backup_dir).resolve()
    _distinct(source, live)
    if source in {companion(live, suffix) for suffix in RESERVED}:
        raise StorageError('A live companion file cannot be used as a restore backup.')
    if live.exists() and not live.is_file():
        raise StorageError('Restore destination is not a regular file.')
    live.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # The same lease is held for the entire lifetime of a running backend.
    with maintenance_lease(live), service_lease(live), maintenance_lease(source):
        stage = _temporary(live.parent, '.restore-stage-')
        try:
            result = _snapshot(source, stage)  # Validate BEFORE touching live data.
            archive = _archive_current(live, backup_dir)
            _write_pending(live, source, archive)
            # Stale WAL must never be applied to the replacement database.
            # Originals were copied to the restricted pre-restore archive.
            for suffix in SIDECARS:
                companion(live, suffix).unlink(missing_ok=True)
            _publish_restore(stage, live)
            _sync_directory(live.parent)
            _check_file(live)
            companion(live, '.restore-pending').unlink()
            _sync_directory(live.parent)
            return {**result, 'restored': str(live), 'previous_store': str(archive)}
        finally:
            _remove_stage(stage)
