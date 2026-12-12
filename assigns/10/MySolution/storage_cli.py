"""Run from assigns/10: python -B -m MySolution.storage_cli --help."""

import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys
from datetime import datetime, timezone
from uuid import uuid4

from .auth_policy import database_path
from .sqlite_store import SQLiteDatabase
from .storage_lock import StorageError
from .storage_tools import backup_database, check_database, restore_database

BASE = Path(__file__).resolve().parent


def local_path(value):
    path = Path(value)
    return (path if path.is_absolute() else BASE / path).resolve()


def main(argv=None):
    parser = argparse.ArgumentParser(description='Initialize, check, back up, or restore the private SQLite store.')
    parser.add_argument('--database', type=local_path, default=database_path(), help='Database path; relative to MySolution/.')
    parser.add_argument('--backup-dir', type=local_path,
                        default=local_path(os.environ.get('BACKUP_DIR', 'backups')),
                        help='Backup/archive directory; relative to MySolution/.')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('init', help='Install initial schema or validate the existing schema. Stop the app first.')
    commands.add_parser('check', help='Read-only integrity, schema, ownership, and record checks; may run online.')
    backup = commands.add_parser('backup', help='Create and validate a new standalone snapshot; may run online.')
    backup.add_argument('--output', type=local_path, help='New backup filename. Existing files are never overwritten.')
    restore = commands.add_parser('restore', help='Validate and restore a backup. Stop the app first.')
    restore.add_argument('--from', dest='source', required=True, type=local_path, help='Backup to restore.')
    args = parser.parse_args(argv)
    try:
        if args.command == 'init':
            with SQLiteDatabase(args.database):
                pass
            result = check_database(args.database)
        elif args.command == 'check':
            result = check_database(args.database)
        elif args.command == 'backup':
            stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
            output = args.output or args.backup_dir / ('library-' + stamp + '-' + uuid4().hex[:8] + '.sqlite3')
            result = backup_database(args.database, output)
        else:
            result = restore_database(args.source, args.database, args.backup_dir)
        print(json.dumps({'status': 'ok', **result}, indent=2))
        return 0
    except StorageError as error:
        print(json.dumps({'status': 'error', 'message': str(error)}), file=sys.stderr)
        return 1
    except (sqlite3.Error, OSError, ValueError):
        print(json.dumps({'status': 'error', 'message': 'Storage operation failed. Check file paths, permissions, and database integrity.'}), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
