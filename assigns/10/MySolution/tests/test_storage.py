"""Real SQLite/HTTP recovery tests. Child-process barriers are test-only."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.cookiejar import CookieJar
import json
import os
from pathlib import Path
from queue import Queue, Empty
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import build_opener, HTTPCookieProcessor, Request

from MySolution.database_app import create_app
from MySolution.sqlite_store import SQLiteDatabase
from MySolution.storage_lock import StorageError, companion
from MySolution.storage_tools import backup_database, check_database, restore_database

TEN = Path(__file__).resolve().parents[2]
ORIGIN = 'http://127.0.0.1:8001'
PASSWORD = 'violet river paper lanterns'  # Temporary test accounts only.
NEW_PASSWORD = 'silver forest gentle sunrise'
CASE = {'name': 'Value', 'source': '40 + 2', 'description': 'Saved source',
        'expected': {'kind': 'value', 'value': '42'}}


class Browser:
    def __init__(self, app):
        self.client = app.test_client()
        self.token = None

    def request(self, method, path, body=None, revision=None):
        headers = {'Origin': ORIGIN}
        if self.token:
            headers['X-CSRF-Token'] = self.token
        if revision is not None:
            headers['If-Match'] = f'"{revision}"'
        kwargs = {'json': body} if body is not None else {}
        response = self.client.open('/api/v1' + path, method=method, base_url=ORIGIN,
                                    headers=headers, **kwargs)
        if response.is_json and 'csrf_token' in response.json:
            self.token = response.json['csrf_token']
        return response

    def cookie(self):
        return self.client.get_cookie('lambda_session', domain='127.0.0.1').value


class NetworkBrowser:
    """Actual HTTP client. Its cookie jar is kept only in process memory."""

    def __init__(self, origin):
        self.origin = origin
        self.opener = build_opener(HTTPCookieProcessor(CookieJar()))
        self.token = None

    def request(self, method, path, body=None, revision=None):
        headers = {'Origin': self.origin}
        if revision is not None:
            headers['If-Match'] = f'"{revision}"'
        if self.token:
            headers['X-CSRF-Token'] = self.token
        data = None
        if body is not None:
            data = json.dumps(body).encode('utf-8')
            headers['Content-Type'] = 'application/json'
        req = Request(self.origin + '/api/v1' + path, data=data, method=method, headers=headers)
        try:
            response = self.opener.open(req, timeout=10)
        except HTTPError as error:
            response = error
        with response:
            raw = response.read()
            result = json.loads(raw) if raw else None
            if result and 'csrf_token' in result:
                self.token = result['csrf_token']
            return response.code, result


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.path = self.folder / 'live.sqlite3'
        self.backups = self.folder / 'backups'
        self.new_app()
        self.browser = self.user()

    @property
    def database(self):
        return self.app.extensions['sqlite_database']

    def new_app(self):
        self.app = create_app(self.path)
        self.addCleanup(self.app.extensions['sqlite_database'].close)

    def user(self, name='alice', password=PASSWORD, register=True):
        browser = Browser(self.app)
        self.ok(browser.request('GET', '/auth/csrf'), 200)
        if register:
            self.ok(browser.request('POST', '/auth/register', {'username': name, 'password': password}), 200)
        self.ok(browser.request('POST', '/auth/login', {'username': name, 'password': password}), 200)
        return browser

    def ok(self, response, status):
        self.assertEqual(response.status_code, status, response.get_data(as_text=True))
        return response.json if response.data else None

    def seed(self):
        program = self.ok(self.browser.request('POST', '/programs',
                                              {'name': 'Answer', 'source': '40 + 2'}), 201)['program']
        collection = self.ok(self.browser.request('POST', '/collections', {'name': 'Examples'}), 201)['collection']
        return program, collection

    def backup(self, name='saved.sqlite3'):
        path = self.backups / name
        backup_database(self.path, path)
        return path

    def start_worker(self, mode, *args):
        process = subprocess.Popen([sys.executable, '-B', '-m', 'MySolution.tests.storage_worker',
                                    mode, str(self.path), *(str(arg) for arg in args)],
                                   cwd=TEN, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True, encoding='utf-8')
        self.addCleanup(self.stop_worker, process)
        messages = Queue()
        reader = Thread(target=lambda: messages.put(process.stdout.readline()), daemon=True)
        reader.start()
        try:
            line = messages.get(timeout=20)
            if not line:
                _, errors = process.communicate(timeout=10)
                self.fail('Storage worker exited before its barrier: ' + errors)
            result = json.loads(line)
            self.assertTrue(result['ready'])
            return process, result
        except Empty:
            self.stop_worker(process)
            self.fail('Storage worker did not reach its barrier within 20 seconds.')

    @staticmethod
    def stop_worker(process):
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=10)

    def cli(self, *args, success=True):
        result = subprocess.run([sys.executable, '-B', '-m', 'MySolution.storage_cli',
                                 '--database', str(self.path), '--backup-dir', str(self.backups), *map(str, args)],
                                cwd=TEN, text=True, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0 if success else 1, result.stderr)
        return json.loads(result.stdout if success else result.stderr)

    def test_connection_durability_settings_and_idempotent_schema(self):
        program, _ = self.seed()
        for _ in range(2):
            with closing(self.database.connect()) as connection:
                self.assertEqual(connection.execute('PRAGMA journal_mode').fetchone()[0], 'wal')
                self.assertEqual(connection.execute('PRAGMA synchronous').fetchone()[0], 2)
                self.assertEqual(connection.execute('PRAGMA foreign_keys').fetchone()[0], 1)
        self.database.close()
        self.cli('init')
        self.cli('init')
        self.new_app()
        self.browser = self.user(register=False)
        self.assertEqual(self.browser.request('GET', '/programs/' + program['id']).json['program'], program)

    def test_schema_initialization_is_atomic(self):
        path = self.folder / 'new.sqlite3'
        with patch('MySolution.storage_schema.validate_structure', side_effect=StorageError('Injected schema failure.')):
            with self.assertRaises(StorageError):
                SQLiteDatabase(path)
        with closing(sqlite3.connect(path)) as connection:
            self.assertEqual(connection.execute('PRAGMA user_version').fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(), [])
        with SQLiteDatabase(path):
            pass
        self.assertEqual(check_database(path)['accounts'], 0)

    def test_unknown_and_unversioned_schemas_are_not_reset(self):
        path = self.folder / 'other.sqlite3'
        with closing(sqlite3.connect(path, isolation_level=None)) as connection:
            connection.execute('CREATE TABLE keep_me(value TEXT)')
            connection.execute("INSERT INTO keep_me VALUES('preserve this data')")
        with self.assertRaises(StorageError):
            SQLiteDatabase(path)
        with closing(sqlite3.connect(path, isolation_level=None)) as connection:
            connection.execute('PRAGMA user_version=99')
        with self.assertRaises(StorageError):
            SQLiteDatabase(path)
        with closing(sqlite3.connect(path)) as connection:
            self.assertEqual(connection.execute('SELECT value FROM keep_me').fetchone()[0], 'preserve this data')
            self.assertEqual(connection.execute('PRAGMA user_version').fetchone()[0], 99)

    def test_online_backup_captures_wal_and_excludes_protocol_secrets(self):
        with closing(self.database.connect()) as keeper:
            keeper.execute('PRAGMA wal_autocheckpoint=0')
            program, collection = self.seed()
            self.ok(self.browser.request('POST', '/collections/' + collection['id'] + '/cases', CASE, 1), 201)
            self.assertGreater(companion(self.path, '-wal').stat().st_size, 0)
            (self.folder / '.env').write_text('DEPLOYMENT_KEY=not-a-real-key', encoding='utf-8')
            backup = self.backup()
            summary = check_database(backup)
            self.assertEqual((summary['accounts'], summary['programs'], summary['collections'], summary['cases']), (1, 1, 1, 1))
            raw = backup.read_bytes()
            for secret in [PASSWORD, self.browser.cookie(), self.browser.token, 'DEPLOYMENT_KEY=not-a-real-key']:
                self.assertNotIn(secret.encode('utf-8'), raw)
            self.assertIn(b'$argon2id$', raw)  # Backups contain sensitive password verifiers.
            self.assertFalse(companion(backup, '-wal').exists())
            self.assertFalse(companion(backup, '-shm').exists())

    def test_online_backup_is_consistent_during_http_writes(self):
        _, collection = self.seed()
        writer_browser = self.user(register=False)
        started = Event()
        def write():
            revision = 1
            for index in range(40):
                body = {**CASE, 'name': 'Case ' + str(index)}
                result = writer_browser.request('POST', '/collections/' + collection['id'] + '/cases', body, revision)
                self.assertEqual(result.status_code, 201)
                revision = result.json['collection']['revision']
                started.set()
                time.sleep(0.002)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(write)
            self.assertTrue(started.wait(5))
            backup = self.backup()
            future.result(timeout=20)
        with closing(sqlite3.connect(backup)) as connection:
            record = json.loads(connection.execute("SELECT payload FROM records WHERE kind='collections'").fetchone()[0])
        self.assertEqual(record['revision'], len(record['cases']) + 1)
        self.assertEqual([case['name'] for case in record['cases']], ['Case ' + str(i) for i in range(len(record['cases']))])
        self.assertEqual(check_database(backup)['cases'], len(record['cases']))

    def test_backup_refuses_same_files_sidecars_and_overwrite(self):
        self.seed()
        existing = self.backup()
        before = existing.read_bytes()
        for destination in [self.path, companion(self.path, '-wal'), existing]:
            with self.subTest(destination=destination), self.assertRaises(StorageError):
                backup_database(self.path, destination)
        alias = self.folder / 'alias.sqlite3'
        os.link(self.path, alias)
        with self.assertRaises(StorageError):
            backup_database(self.path, alias)
        self.assertEqual(existing.read_bytes(), before)

    def test_check_rejects_corrupt_schema_owners_payload_and_verifiers(self):
        self.seed()
        mutations = {
            'version': 'PRAGMA user_version=88',
            'extra_table': 'CREATE TABLE deployment_secrets(value TEXT)',
            'owner': "UPDATE records SET owner_id='missing'",
            'payload': "UPDATE records SET payload='{}'",
            'metadata': "UPDATE records SET name='different'",
            'verifier': "UPDATE accounts SET password_hash='unsupported'",
        }
        for name, statement in mutations.items():
            with self.subTest(name=name):
                backup = self.backup(name + '.sqlite3')
                with closing(sqlite3.connect(backup, isolation_level=None)) as connection:
                    connection.execute('PRAGMA foreign_keys=OFF')
                    connection.execute(statement)
                with self.assertRaises(StorageError):
                    check_database(backup)
                with self.assertRaises(StorageError):
                    backup_database(backup, self.backups / ('bad-copy-' + name + '.sqlite3'))
        corrupt = self.folder / 'corrupt.sqlite3'
        corrupt.write_bytes(b'not a SQLite database')
        with self.assertRaises((StorageError, sqlite3.Error)):
            check_database(corrupt)

    def test_restore_refuses_running_server(self):
        program, _ = self.seed()
        backup = self.backup()
        with self.assertRaises(StorageError):
            restore_database(backup, self.path, self.backups)
        self.assertEqual(self.browser.request('GET', '/programs/' + program['id']).json['program'], program)
        self.assertEqual(self.cli('restore', '--from', backup, success=False)['status'], 'error')

    def test_invalid_restore_does_not_touch_live_data(self):
        self.seed()
        backup = self.backup()
        with closing(sqlite3.connect(backup, isolation_level=None)) as connection:
            connection.execute('PRAGMA user_version=99')
        self.database.close()
        before = self.path.read_bytes()
        with self.assertRaises(StorageError):
            restore_database(backup, self.path, self.backups)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(companion(self.path, '.restore-pending').exists())
        self.assertFalse(list(self.backups.glob('pre-restore-*')))

    def test_restore_preserves_previous_store_and_revokes_old_sessions(self):
        program, collection = self.seed()
        self.ok(self.browser.request('POST', '/collections/' + collection['id'] + '/cases', CASE, 1), 201)
        error_case = {**CASE, 'name': 'Expected error', 'source': '1 + true',
                      'expected': {'kind': 'error', 'category': 'type'}}
        self.ok(self.browser.request('POST', '/collections/' + collection['id'] + '/cases', error_case, 2), 201)
        saved_collection = self.browser.request('GET', '/collections/' + collection['id']).json['collection']
        backup = self.backup()
        self.ok(self.browser.request('DELETE', '/collections/' + collection['id'] + '/cases/' + saved_collection['cases'][0]['id'], revision=3), 200)
        self.ok(self.browser.request('PUT', '/programs/' + program['id'], {'name': 'Answer', 'source': '100'}, 1), 200)
        self.ok(self.browser.request('PUT', '/auth/password', {'current_password': PASSWORD, 'new_password': NEW_PASSWORD}), 200)
        old_cookie = self.browser.cookie()
        self.database.close()
        result = restore_database(backup, self.path, self.backups)
        archive = Path(result['previous_store'])
        self.assertTrue((archive / self.path.name).is_file())
        self.assertEqual(check_database(archive / self.path.name)['programs'], 1)
        self.new_app()
        replay = Browser(self.app)
        replay.client.set_cookie('lambda_session', old_cookie, domain='127.0.0.1')
        self.ok(replay.request('GET', '/auth/me'), 401)
        self.browser = self.user(register=False)  # The backup contains the old password hash.
        self.assertEqual(self.browser.request('GET', '/programs/' + program['id']).json['program'], program)
        self.assertEqual(self.browser.request('GET', '/collections/' + collection['id']).json['collection'], saved_collection)

    def test_restore_can_replace_a_corrupt_store(self):
        self.seed()
        backup = self.backup()
        self.database.close()
        self.path.write_bytes(b'corrupt original database')
        result = restore_database(backup, self.path, self.backups)
        self.assertEqual((Path(result['previous_store']) / self.path.name).read_bytes(), b'corrupt original database')
        self.assertEqual(check_database(self.path)['programs'], 1)

    def test_restored_accounts_keep_ownership_revisions_and_private_cursors(self):
        alice_program, collection = self.seed()
        self.ok(self.browser.request('POST', '/programs', {'name': 'Second', 'source': '2'}), 201)
        cursor = self.browser.request('GET', '/programs?limit=1').json['next_cursor']
        bravo = self.user('bravo')
        bravo_program = self.ok(bravo.request('POST', '/programs', {'name': 'Answer', 'source': '99'}), 201)['program']
        backup = self.backup()
        self.database.close()
        restore_database(backup, self.path, self.backups)
        self.new_app()
        alice, bravo = self.user(register=False), self.user('bravo', register=False)
        self.assertEqual(len(alice.request('GET', '/programs').json['items']), 2)
        self.assertEqual(bravo.request('GET', '/programs').json['items'], [bravo_program])
        self.ok(bravo.request('GET', '/programs/' + alice_program['id']), 404)
        self.ok(alice.request('GET', '/programs/' + bravo_program['id']), 404)
        self.ok(bravo.request('POST', '/collections/' + collection['id'] + '/cases', CASE, 1), 404)
        self.ok(alice.request('GET', '/programs?cursor=' + cursor), 400)
        self.ok(alice.request('POST', '/programs', {'name': 'Answer', 'source': '3'}), 409)
        self.ok(alice.request('PUT', '/programs/' + alice_program['id'], {'name': 'Answer', 'source': '41 + 1'}, 1), 200)
        self.assertEqual(bravo.request('GET', '/programs/' + bravo_program['id']).json['program']['revision'], 1)

    def test_cli_commands_round_trip_and_safe_errors(self):
        self.seed()
        self.assertEqual(self.cli('check')['programs'], 1)
        output = self.backups / 'cli.sqlite3'
        self.assertEqual(self.cli('backup', '--output', output)['status'], 'ok')
        self.cli('backup', '--output', output, success=False)
        self.database.close()
        self.assertEqual(self.cli('restore', '--from', output)['status'], 'ok')
        self.assertEqual(self.cli('check')['accounts'], 1)
        missing = self.backups / 'missing.sqlite3'
        error = self.cli('restore', '--from', missing, success=False)
        self.assertNotIn(PASSWORD, json.dumps(error))
        self.assertFalse(missing.exists())

    def test_process_kill_before_during_and_after_commit_keeps_whole_collection(self):
        _, collection = self.seed()
        baseline = self.backup()
        self.database.close()
        for phase in ['before', 'during', 'after']:
            with self.subTest(phase=phase):
                restore_database(baseline, self.path, self.backups)
                process, _ = self.start_worker('mutate', collection['id'], phase)
                self.stop_worker(process)  # Actual TerminateProcess/SIGKILL, no cleanup handler.
                summary = check_database(self.path)
                self.new_app()
                browser = self.user(register=False)
                record = self.ok(browser.request('GET', '/collections/' + collection['id']), 200)['collection']
                old = record == collection
                complete_new = (record['revision'] == 2 and len(record['cases']) == 1
                                and record['created_at'] == collection['created_at']
                                and record['cases'][0]['name'] == 'Crash snapshot'
                                and record['cases'][0]['source'] == '41 + 1'
                                and record['cases'][0]['description'] == 'One complete case'
                                and record['cases'][0]['expected'] == {'kind': 'value', 'value': '42'})
                self.assertTrue(old or complete_new)
                if phase == 'before':
                    self.assertTrue(old)
                if phase == 'after':
                    self.assertTrue(complete_new)
                self.assertEqual(summary['cases'], len(record['cases']))
                self.database.close()

    def test_interrupted_restore_blocks_startup_and_can_be_completed(self):
        self.seed()
        backup = self.backup()
        self.database.close()
        for phase in ['before', 'after']:
            with self.subTest(phase=phase):
                process, _ = self.start_worker('restore', backup, self.backups, phase)
                self.stop_worker(process)
                self.assertTrue(companion(self.path, '.restore-pending').exists())
                with self.assertRaises(StorageError):
                    SQLiteDatabase(self.path)
                restore_database(backup, self.path, self.backups)
                self.assertFalse(companion(self.path, '.restore-pending').exists())
                self.assertEqual(check_database(self.path)['programs'], 1)
        self.new_app()
        self.ok(self.user(register=False).request('GET', '/programs'), 200)

    def test_actual_http_clean_process_restart_retains_accounts_and_data(self):
        self.database.close()
        process, state = self.start_worker('serve')
        browser = NetworkBrowser(state['origin'])
        self.assertEqual(browser.request('GET', '/auth/csrf')[0], 200)
        self.assertEqual(browser.request('POST', '/auth/login', {'username': 'alice', 'password': PASSWORD})[0], 200)
        status, body = browser.request('POST', '/programs', {'name': 'Network save', 'source': '40 + 2'})
        self.assertEqual(status, 201)
        program = body['program']
        status, body = browser.request('POST', '/collections', {'name': 'Network collection'})
        self.assertEqual(status, 201)
        collection = body['collection']
        status, body = browser.request('POST', '/collections/' + collection['id'] + '/cases', CASE, 1)
        self.assertEqual(status, 201)
        saved_collection = body['collection']
        process.communicate(input='stop\n', timeout=10)
        self.assertEqual(process.returncode, 0)
        process, state = self.start_worker('serve')
        browser.origin = state['origin']
        self.assertEqual(browser.request('GET', '/auth/me')[0], 401)
        self.assertEqual(browser.request('GET', '/auth/csrf')[0], 200)
        self.assertEqual(browser.request('POST', '/auth/login', {'username': 'alice', 'password': PASSWORD})[0], 200)
        self.assertEqual(browser.request('GET', '/programs/' + program['id'])[1]['program'], program)
        self.assertEqual(browser.request('GET', '/collections/' + collection['id'])[1]['collection'], saved_collection)
        process.communicate(input='stop\n', timeout=10)
        self.assertEqual(process.returncode, 0)

    def test_commit_failure_is_an_http_error_and_rolls_back(self):
        program, collection = self.seed()
        original_connect = self.database.connect
        class FailedCommit:
            def __init__(self, connection):
                self.connection = connection
            def __getattr__(self, name):
                return getattr(self.connection, name)
            def commit(self):
                if self.connection.total_changes:
                    raise sqlite3.OperationalError('injected commit failure')
                return self.connection.commit()
        with patch.object(self.database, 'connect', side_effect=lambda: FailedCommit(original_connect())):
            with self.assertLogs(self.app.logger, 'ERROR'):
                self.ok(self.browser.request('POST', '/programs', {'name': 'Not committed', 'source': '1'}), 500)
                self.ok(self.browser.request('POST', '/collections/' + collection['id'] + '/cases', CASE, 1), 500)
        self.assertEqual(self.browser.request('GET', '/programs').json['items'], [program])
        self.assertEqual(self.browser.request('GET', '/collections/' + collection['id']).json['collection'], collection)

    def test_source_and_sql_like_names_are_stored_without_execution(self):
        name = "'; DROP TABLE accounts; --"
        source = 'not a valid LAMBDA expression; store this exact text'
        result = self.ok(self.browser.request('POST', '/programs', {'name': name, 'source': source}), 201)['program']
        self.assertEqual(result['name'], name)
        self.assertEqual(result['source'], source)
        self.assertEqual(check_database(self.path)['accounts'], 1)
        backup = self.backup()
        self.assertEqual(check_database(backup)['programs'], 1)


if __name__ == '__main__':
    unittest.main()
