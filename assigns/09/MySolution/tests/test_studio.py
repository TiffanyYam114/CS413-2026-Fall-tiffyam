"""Run the real browser client modules against three temporary HTTP servers."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from threading import Thread
import unittest

from werkzeug.serving import WSGIRequestHandler, make_server

from MySolution.app import create_app as create_execution
from MySolution.database_app import create_app as create_database
from MySolution.studio_server import create_app as create_studio


class QuietHandler(WSGIRequestHandler):
    def log_request(self, *args, **kwargs):
        pass


class StudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.node = shutil.which("node")
        if not cls.node:
            raise unittest.SkipTest("Node.js 22+ is needed for studio tests.")
        cls.servers = []
        cls.threads = []

        def start(app):
            server = make_server("127.0.0.1", 0, app, threaded=True, request_handler=QuietHandler)
            cls.servers.append(server)
            thread = Thread(target=server.serve_forever, daemon=True)
            cls.threads.append(thread)
            thread.start()
            return f"http://127.0.0.1:{server.server_port}"

        database_url = start(create_database())
        execution_url = start(create_execution())
        cls.studio_url = start(create_studio(database_url, execution_url))

    @classmethod
    def tearDownClass(cls):
        for server in reversed(cls.servers):
            server.shutdown()
            server.server_close()
        for thread in cls.threads:
            thread.join(timeout=5)

    def test_client_modules_and_real_service_integration(self):
        result = subprocess.run(
            [self.node, "--test", str(Path(__file__).with_name("studio.test.mjs"))],
            env={**os.environ, "STUDIO_TEST_URL": self.studio_url, "PYTHONDONTWRITEBYTECODE": "1"},
            capture_output=True, text=True, encoding="utf-8", timeout=90,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_browser_workflows(self):
        candidates = [
            os.environ.get("STUDIO_BROWSER", ""), shutil.which("chromium"), shutil.which("google-chrome"),
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        ]
        browser = next((item for item in candidates if item and Path(item).is_file()), None)
        if not browser:
            self.skipTest("Chrome/Edge not found. Set STUDIO_BROWSER to run the headless browser check.")
        with tempfile.TemporaryDirectory(prefix="lambda-studio-browser-", ignore_cleanup_errors=True) as profile:
            result = subprocess.run(
                [self.node, str(Path(__file__).with_name("browser-smoke.mjs"))],
                env={**os.environ, "STUDIO_TEST_URL": self.studio_url, "STUDIO_BROWSER": browser,
                     "STUDIO_BROWSER_PROFILE": profile, "PYTHONDONTWRITEBYTECODE": "1"},
                capture_output=True, text=True, encoding="utf-8", timeout=90,
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class StudioProxyTests(unittest.TestCase):
    def test_submission_runs_without_sibling_assignment_files(self):
        source = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix="lambda-studio-submission-") as directory:
            shutil.copytree(source, Path(directory) / "MySolution",
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".venv", ".git"))
            script = """
from pathlib import Path
from MySolution.app import create_app as execution_app
from MySolution.database_app import create_app as database_app
from MySolution.studio_server import create_app as studio_app
from MySolution.lambda_service import lambda3
assert Path(lambda3.__file__).resolve().parent == Path('MySolution/LAMBDA3').resolve()
reply = execution_app().test_client().post('/rpc', json={
    'jsonrpc': '2.0', 'id': 1, 'method': 'lambda.typecheck', 'params': {'source': '40 + 2'}
})
assert reply.status_code == 200 and reply.json['result']['type'] == 'sint', reply.json
assert database_app().test_client().get('/api/v1/health').json['status'] == 'ok'
assert studio_app().test_client().get('/').status_code == 200
print('Submission works without sibling assignment files.')
"""
            result = subprocess.run([sys.executable, "-B", "-"], input=script, cwd=directory,
                                    env={**os.environ, "PYTHONPATH": "", "PYTHONDONTWRITEBYTECODE": "1"},
                                    capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_unavailable_services_give_useful_errors(self):
        # Reserve a local port without listening: connections are refused.
        import socket
        with socket.socket() as reserved:
            reserved.bind(("127.0.0.1", 0))
            url = f"http://127.0.0.1:{reserved.getsockname()[1]}"
            client = create_studio(url, url).test_client()
            for path, method in (("/api/v1/programs", "GET"), ("/rpc", "POST")):
                response = client.open(path, method=method)
                self.assertEqual(response.status_code, 502)
                self.assertEqual(response.json["error"]["code"], "service_unavailable")


if __name__ == "__main__":
    unittest.main()
