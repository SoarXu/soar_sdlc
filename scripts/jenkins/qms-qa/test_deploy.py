"""Windows integration tests. All listeners and deployment files are temporary."""
import hashlib
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from render_pipeline import render


APP = """
import argparse
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
args = argparse.ArgumentParser()
args.add_argument('--serve', action='store_true')
args.add_argument('--port', type=int)
args.add_argument('--version')
opt = args.parse_args()
if not opt.serve:
    print('Hello, QMS!')
    raise SystemExit(0)
class App(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == '/health':
            body = json.dumps(dict(status='ok', version=opt.version))
        else:
            body = 'QMS ' + opt.version
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body.encode())
HTTPServer(('127.0.0.1', opt.port), App).serve_forever()
"""


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


class PipelineTests(unittest.TestCase):
    def test_job_runs_preflight_then_activation_using_the_embedded_source(self):
        script = render()
        self.assertIn("node('built-in')", script)
        self.assertLess(script.index('qa.py check'), script.index('qa.py activate'))
        self.assertIn(Path(__file__).with_name('deploy.py').read_text(encoding='utf8'), script)
        self.assertNotIn('returnStatus', script)


@unittest.skipUnless(sys.platform == 'win32', 'Windows Jenkins agent')
class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.qa = self.base / 'QMS-QA'
        self.port = free_port()
        children = []
        spawn = subprocess.Popen

        def remember(*args, **kwargs):
            child = spawn(*args, **kwargs)
            children.append(child)
            return child

        # The test runner outlives all test services, unlike a Jenkins build step.
        self.enterContext(patch.object(subprocess, 'Popen', side_effect=remember))
        self.addCleanup(self.check_children, children)
        self.addCleanup(self.cleanup_service)

    def check_children(self, children):
        leaked = []
        for child in children:
            if child.poll() is None:
                leaked.append(child.pid)
                child.terminate()
                child.wait(timeout=5)
        self.assertEqual(leaked, [])

    def cleanup_service(self):
        if (self.qa / 'current.txt').exists():
            deploy.stop_current(self.qa, self.port)

    def package(self, number=1, source=APP, action='deploy', version=None):
        sha = hashlib.sha1(source.encode()).hexdigest()
        filename = f'QMS-{number}-{sha[:8]}.zip'
        archive = self.base / 'Jenkins/.jenkins/jobs/QMS-CI-Package/builds' / str(number) / 'archive' / filename
        archive.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(archive, 'w') as z:
            z.writestr('main.py', source)
            z.writestr('README.md', 'QMS')
            z.comment = sha.encode()
        return dict(LOCALAPPDATA=str(self.base), SDLC_DEPLOYMENT_ID=str(number), SDLC_ENVIRONMENT='QMS-QA',
                    SDLC_VERSION=version or f'V1.0.{number}', COMMIT_SHA=sha, SDLC_ACTION=action,
                    ARTIFACT_URL=f'http://127.0.0.1:8081/job/QMS-CI-Package/{number}/artifact/{filename}',
                    ARTIFACT_SHA256=hashlib.sha256(archive.read_bytes()).hexdigest())

    def healthy(self, deployment, version):
        self.assertEqual((self.qa / 'current.txt').read_text(encoding='utf8'), str(self.qa / 'releases' / str(deployment)))
        http = HTTPConnection('127.0.0.1', self.port, timeout=2)
        try:
            http.request('GET', '/health')
            info = json.loads(http.getresponse().read())
            self.assertEqual((info['status'], info['version']), ('ok', version))
        finally:
            http.close()
        return deploy.listener(self.port)

    def test_deploy_retry_rollback_and_stale_build(self):
        first = self.package()
        deploy.run(first, self.port)
        first_pid = self.healthy(1, 'V1.0.1')
        deploy.run(first, self.port)
        self.assertEqual(first_pid, self.healthy(1, 'V1.0.1'))
        deploy.run(self.package(2), self.port)
        self.assertNotEqual(first_pid, self.healthy(2, 'V1.0.2'))
        with self.assertRaisesRegex(RuntimeError, 'stale'):
            deploy.run(first, self.port)
        deploy.run({**first, 'SDLC_DEPLOYMENT_ID': '3', 'SDLC_ACTION': 'rollback'}, self.port)
        self.healthy(3, 'V1.0.1')

    def test_short_lived_wrong_version_and_bad_home_leave_previous_process_untouched(self):
        deploy.run(self.package(), self.port)
        before = self.healthy(1, 'V1.0.1')
        for number, faulty in enumerate((
            "print('Hello, QMS!')",
            APP.replace('version=opt.version', 'version="wrong"'),
            APP.replace("body = 'QMS ' + opt.version", "body = 'wrong'"),
        ), 2):
            with self.subTest(number=number):
                with self.assertRaises(RuntimeError):
                    deploy.run(self.package(number, faulty), self.port)
                self.assertEqual(before, self.healthy(1, 'V1.0.1'))

    def test_real_port_failure_restores_previous_release_and_reports_failure(self):
        deploy.run(self.package(), self.port)
        faulty = APP.replace('class App', f'if opt.port == {self.port}: raise SystemExit(2)\nclass App')
        with self.assertRaisesRegex(RuntimeError, 'restored'):
            deploy.run(self.package(2, faulty), self.port)
        self.healthy(1, 'V1.0.1')

    def test_preflight_and_activation_are_independent_and_detect_tampering(self):
        env = self.package()
        deploy.run(env, self.port, 'check')
        self.assertIsNone(deploy.listener(self.port))
        self.assertFalse((self.qa / 'current.txt').exists())
        deploy.run(env, self.port, 'activate')
        before = self.healthy(1, 'V1.0.1')
        other = self.package(2)
        deploy.run(other, self.port, 'check')
        (self.qa / 'releases/2/main.py').write_text('print(1)', encoding='utf8')
        with self.assertRaisesRegex(RuntimeError, 'different files'):
            deploy.run(other, self.port, 'activate')
        self.assertEqual(before, self.healthy(1, 'V1.0.1'))

    def test_process_identity_mismatch_prevents_shutdown(self):
        first = self.package()
        deploy.run(first, self.port)
        before = self.healthy(1, 'V1.0.1')
        state = self.qa / 'run-1.json'
        original = state.read_text(encoding='utf8')
        try:
            state.write_text(json.dumps({**json.loads(original), 'created': 'not-this-process'}), encoding='utf8')
            with self.assertRaisesRegex(RuntimeError, 'identity'):
                deploy.run(first, self.port, 'activate')
            with self.assertRaisesRegex(RuntimeError, 'identity'):
                deploy.run(self.package(2), self.port)
            self.assertEqual(before, self.healthy(1, 'V1.0.1'))
        finally:
            state.write_text(original, encoding='utf8')

    def test_refuses_foreign_listener_without_stopping_it(self):
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', self.port))
            sock.listen()
            with self.assertRaisesRegex(RuntimeError, 'unmanaged'):
                deploy.run(self.package(), self.port)
            self.assertEqual(deploy.listener(self.port), os.getpid())
            self.assertFalse((self.qa / 'current.txt').exists())

    def test_invalid_package_parameters_fail_before_switch(self):
        env = self.package()
        for field, value in [('ARTIFACT_URL', 'https://example.org/other.zip'), ('ARTIFACT_SHA256', '0' * 64),
                             ('COMMIT_SHA', '0' * 40), ('SDLC_VERSION', 'bad\nvalue'), ('SDLC_DEPLOYMENT_ID', '../1'),
                             ('SDLC_ENVIRONMENT', 'production'), ('SDLC_ACTION', 'unknown')]:
            with self.subTest(field=field):
                with self.assertRaises(RuntimeError):
                    deploy.run({**env, field: value}, self.port)
        self.assertFalse((self.qa / 'current.txt').exists())


if sys.platform == 'win32':
    import deploy

if __name__ == '__main__':
    unittest.main()
