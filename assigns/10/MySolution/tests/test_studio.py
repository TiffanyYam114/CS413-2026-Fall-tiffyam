"""Real loopback HTTP, Argon2id, SQLite and LAMBDA3; temporary test accounts."""
import os
from pathlib import Path
import shutil
import subprocess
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


if __name__ == '__main__':
    unittest.main()
