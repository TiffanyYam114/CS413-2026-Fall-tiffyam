"""Real loopback HTTP, Argon2id, SQLite and LAMBDA3; temporary test accounts."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from werkzeug.serving import make_server, WSGIRequestHandler
from MySolution.auth_policy import AuthSettings
from MySolution.database_app import create_app


class QuietHandler(WSGIRequestHandler):
    def log(self, *args, **kwargs):
        pass


class StudioTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.server = make_server('127.0.0.1', 0, lambda e, s: [], threaded=True,
                                  request_handler=QuietHandler)
        self.origin = f'http://127.0.0.1:{self.server.server_port}'
        self.app = create_app(Path(self.tmp.name) / 'library.sqlite3',
                              AuthSettings(origin=self.origin))
        self.addCleanup(self.app.extensions['sqlite_database'].close)
        self.server.app = self.app
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def run_node(self, script, **env):
        node = shutil.which('node')
        if not node:
            self.skipTest('Node.js 22+ is required.')
        result = subprocess.run([node, str(Path(__file__).with_name(script))],
            env={**os.environ, 'STUDIO_TEST_URL': self.origin, **env},
            capture_output=True, text=True, encoding='utf-8', timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        print(result.stdout.strip())

    def test_authenticated_adapters_real_http_persistence_and_lambda3(self):
        self.run_node('integration.mjs')

    def test_browser_account_workflows_and_preserved_drafts(self):
        browser = os.environ.get('STUDIO_BROWSER')
        if not browser:
            browser = next((path for path in (
                'C:/Program Files/Google/Chrome/Application/chrome.exe',
                'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
                shutil.which('chromium'), shutil.which('google-chrome'),
            ) if path and Path(path).is_file()), None)
        if not browser:
            self.skipTest('Set STUDIO_BROWSER to Chrome/Edge/Chromium.')
        profile = Path(self.tmp.name) / 'browser'
        profile.mkdir()
        self.run_node('browser-smoke.mjs', STUDIO_BROWSER=browser,
                      STUDIO_BROWSER_PROFILE=str(profile))

    def test_public_pages_assets_and_rpc_are_separate_from_library(self):
        client = self.app.test_client()
        for path in ['/', '/signin', '/register', '/studio/app.mjs', '/studio/auth-adapter.mjs']:
            with client.get(path, base_url=self.origin) as response:
                self.assertEqual(response.status_code, 200)
        for path in ['/studio/../auth_service.py', '/studio/index.html', '/studio/missing.mjs']:
            self.assertEqual(client.get(path, base_url=self.origin).status_code, 404)
        self.assertEqual(client.get('/api/v1/programs', base_url=self.origin).status_code, 401)
        reply = client.post('/rpc', base_url=self.origin, json={
            'jsonrpc': '2.0', 'id': 1, 'method': 'lambda.typecheck', 'params': {'source': '40 + 2'}})
        self.assertEqual(reply.json['result']['type'], 'sint')

    def test_client_units(self):
        self.run_node('legacy-studio.test.mjs')
        self.run_node('auth.test.mjs')

    def test_submission_runs_without_sibling_assignments(self):
        source = Path(__file__).resolve().parents[1]
        with TemporaryDirectory() as directory:
            shutil.copytree(source, Path(directory) / 'MySolution',
                ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '.venv',
                    'venv', 'data', 'backups', 'node_modules', '.git', '.env', '*.sqlite3*'))
            script = '''
from pathlib import Path
from MySolution.database_app import create_app
from MySolution.Assig07 import lambda_service
assert Path(lambda_service.lambda3.__file__).resolve().is_relative_to(Path('MySolution').resolve())
app = create_app(Path('isolated.sqlite3'))
try:
    client = app.test_client()
    origin = 'http://127.0.0.1:8001'
    with client.get('/', base_url=origin) as page:
        assert page.status_code == 200
    for method, params in [
        ('lambda.interpret', {'source':'40 + 2'}),
        ('lambda.compile', {'source':'40 + 2', 'target':'python'}),
        ('lambda.compile', {'source':'40 + 2', 'target':'javascript'}),
    ]:
        reply = client.post('/rpc', base_url=origin, json={
            'jsonrpc':'2.0', 'id':1, 'method':method, 'params':params})
        assert 'result' in reply.json, reply.json
    assert client.get('/api/v1/programs', base_url=origin).status_code == 401
finally:
    app.extensions['sqlite_database'].close()
'''
            # A script file gives multiprocessing's spawn worker an importable
            # main module on Windows. Guard it to prevent recursive startup.
            script = "if __name__ == '__main__':\n" + ''.join('    ' + line + '\n' for line in script.splitlines())
            runner = Path(directory) / 'smoke.py'
            runner.write_text(script, encoding='utf-8')
            result = subprocess.run([sys.executable, '-B', str(runner)], cwd=directory,
                env={**os.environ, 'PYTHONPATH':'', 'PYTHONDONTWRITEBYTECODE':'1'},
                capture_output=True, text=True, encoding='utf-8', timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
