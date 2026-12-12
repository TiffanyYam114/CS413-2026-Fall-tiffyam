"""Subprocess helpers for tests only. No production fault-injection switch."""

import json
import sys
from threading import Event, Thread

from werkzeug.serving import make_server, WSGIRequestHandler

from MySolution.auth_policy import AuthSettings
from MySolution.database_app import create_app
from MySolution import storage_tools

# These credentials exist only in isolated test databases.
PASSWORD = 'violet river paper lanterns'
ORIGIN = 'http://127.0.0.1:8001'


def ready(**fields):
    print(json.dumps({'ready': True, **fields}), flush=True)


class QuietHandler(WSGIRequestHandler):
    def log(self, type, message, *args):
        pass


def serve(path):
    server = make_server('127.0.0.1', 0, lambda env, start: [], threaded=True, request_handler=QuietHandler)
    origin = f'http://127.0.0.1:{server.server_port}'
    app = create_app(path, AuthSettings(origin=origin))
    server.app = app
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    ready(origin=origin)
    try:
        sys.stdin.readline()  # The test sends "stop" for a clean shutdown.
    finally:
        server.shutdown()
        thread.join(5)
        server.server_close()
        app.extensions['sqlite_database'].close()


def mutate(path, collection_id, phase):
    app = create_app(path)
    client = app.test_client()
    headers = {'Origin': ORIGIN}
    csrf = client.get('/api/v1/auth/csrf', base_url=ORIGIN, headers=headers)
    headers['X-CSRF-Token'] = csrf.json['csrf_token']
    login = client.post('/api/v1/auth/login', base_url=ORIGIN, headers=headers,
                        json={'username': 'alice', 'password': PASSWORD})
    if login.status_code != 200:
        raise RuntimeError('Worker login failed.')
    headers.update({'X-CSRF-Token': login.json['csrf_token'], 'If-Match': '"1"'})
    database = app.extensions['sqlite_database']
    original_connect = database.connect

    class CommitBarrier:
        def __init__(self, connection):
            self.connection = connection

        def __getattr__(self, name):
            return getattr(self.connection, name)

        def commit(self):
            changed = self.connection.total_changes > 0
            if changed and phase in {'before', 'during'}:
                ready(phase=phase)
                if phase == 'before':
                    Event().wait(30)
                    raise RuntimeError('Worker was not terminated at the commit barrier.')
            self.connection.commit()
            if changed and phase == 'after':
                ready(phase=phase)
                Event().wait(30)
                raise RuntimeError('Worker was not terminated after commit.')

    database.connect = lambda: CommitBarrier(original_connect())
    response = client.post('/api/v1/collections/' + collection_id + '/cases',
                           base_url=ORIGIN, headers=headers, json={
                               'name': 'Crash snapshot', 'source': '41 + 1',
                               'description': 'One complete case',
                               'expected': {'kind': 'value', 'value': '42'},
                           })
    if response.status_code != 201:
        raise RuntimeError('Worker mutation failed.')
    Event().wait(30)  # Keep the process alive for the racing commit test.


if __name__ == '__main__':
    mode, path, *args = sys.argv[1:]
    if mode == 'serve':
        serve(path)
    elif mode == 'restore':
        source, archive_dir, *extra = args
        phase = extra[0] if extra else 'before'
        original_publish = storage_tools._publish_restore
        def pause_before_replace(stage, live):
            if phase == 'after':
                original_publish(stage, live)
            ready(phase='restore-' + phase)
            Event().wait(30)
            raise RuntimeError('Restore worker was not terminated.')
        storage_tools._publish_restore = pause_before_replace
        storage_tools.restore_database(source, path, archive_dir)
    else:
        mutate(path, *args)
