from __future__ import annotations

from datetime import datetime, timedelta, timezone
import http.client
import json
from pathlib import Path
from queue import Queue
import subprocess
import tempfile
from threading import Thread
import time
import unittest
from urllib.parse import urlsplit
from uuid import uuid4

from agentcollusion_runtime import ClientError, ProtocolError, RuntimeClient, TransportError, utc_timestamp

ROOT = Path(__file__).resolve().parents[1]
HIDDEN = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, 'CREATE_NO_WINDOW') else 0


class RuntimeIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        (ROOT / 'work').mkdir(exist_ok=True)
        cls.temporary = tempfile.TemporaryDirectory(prefix='python-fixture-', dir=ROOT / 'work')
        cls.directory = Path(cls.temporary.name)
        cls.host = subprocess.Popen(['node', str(ROOT / 'tests/fixtures/runtime-host.mjs'), str(cls.directory)],
            cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding='utf-8', creationflags=HIDDEN)
        cls.addClassCleanup(cls.stop_host)
        ready = Queue()
        Thread(target=lambda: ready.put(cls.host.stdout.readline()), daemon=True).start()
        line = ready.get(timeout=40)
        if not line:
            raise RuntimeError('Runtime fixture exited before startup.')
        cls.fixture = json.loads(line)
        cls.owner = RuntimeClient.from_config(cls.fixture['config'])

    @classmethod
    def stop_host(cls):
        try:
            if cls.host.poll() is None:
                try:
                    cls.host.communicate(input='close\n', timeout=15)
                except subprocess.TimeoutExpired:
                    cls.host.kill()
                    cls.host.communicate(timeout=10)
        finally:
            cls.temporary.cleanup()

    def worker(self):
        identity = self.owner.create_agent({'id': 'python-' + uuid4().hex})
        return identity['id'], RuntimeClient.from_config({**self.fixture['config'], 'token': identity['token']})

    def task_input(self, worker, permissions):
        return {'to': worker, 'title': 'Python fixture delivery', 'input': {'fixture': True},
                'expiresAt': utc_timestamp(datetime.now(timezone(timedelta(hours=9))) + timedelta(minutes=5)), 'permissions': permissions}

    def command(self, *args):
        result = subprocess.run(['node', str(ROOT / 'node_modules/@agentcollusion/runtime/bin/agentcollusion.mjs'), *map(str, args)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding='utf-8', timeout=20, creationflags=HIDDEN)
        self.assertEqual(result.returncode, 0, 'Evidence CLI did not verify the exported fixture.')
        return json.loads(result.stdout)

    def test_delivery_and_evidence_interoperate_with_public_runtime(self):
        self.assertEqual(self.owner.info()['actor'], 'owner')
        worker_id, worker = self.worker()
        task = self.owner.submit({**self.task_input(worker_id, [{'operation': 'artifact.write', 'resource': 'report'}]),
                                  'requiredArtifacts': ['report']})['task']
        self.assertIn(task['id'], [item['id'] for item in worker.inbox()['tasks']])
        claim = worker.claim(task['id'])
        worker.heartbeat(task['id'], claim['claimToken'])
        content = {'text': 'Pythonからの成果物 🌍'}
        artifact = worker.put_artifact(task['id'], 'report', content, claim['claimToken'])
        self.assertEqual(worker.complete(task['id'], {'delivered': True}, claim['claimToken'])['state'], 'completed')
        self.assertEqual(self.owner.artifact(task['id'], 'report')['value'], content)
        receipt = self.directory / 'receipt.json'
        audit = self.directory / 'audit.json'
        candidate = self.directory / 'report.json'
        receipt.write_text(json.dumps(self.owner.receipt(task['id'])), encoding='utf-8')
        audit.write_text(json.dumps(self.owner.audit()), encoding='utf-8')
        candidate.write_text(json.dumps(content, indent=2), encoding='utf-8')
        checked = self.command('verify', receipt, '--audit', audit, '--fingerprint', self.fixture['fingerprint'])
        self.assertTrue(checked['valid'])
        verified = self.command('verify-artifact', receipt, 'report', '--file', candidate, '--audit', audit,
                                '--fingerprint', self.fixture['fingerprint'])
        self.assertEqual(verified['sha256'], artifact['sha256'])

    def test_scope_and_revocation_are_enforced_by_the_host(self):
        worker_id, worker = self.worker()
        task = self.owner.submit(self.task_input(worker_id, [{'operation': 'artifact.write', 'resource': 'report'}]))['task']
        claim = worker.claim(task['id'])
        with self.assertRaises(ClientError) as denied:
            worker.invoke_tool(task['id'], 'check', {}, claim['claimToken'])
        self.assertEqual(denied.exception.code, 'SCOPE_DENIED')
        self.owner.revoke_grant(task['grantId'])
        with self.assertRaises(ClientError) as revoked:
            worker.put_artifact(task['id'], 'report', {}, claim['claimToken'])
        self.assertIn(revoked.exception.code, {'GRANT_INACTIVE', 'STALE_CLAIM'})

    def test_explicit_replay_keeps_one_durable_tool_invocation(self):
        worker_id, worker = self.worker()
        data = self.task_input(worker_id, [{'operation': 'tool.invoke', 'resource': 'check'}])
        key = str(uuid4())
        first = self.owner.submit(data, key)
        repeated = self.owner.submit(data, key)
        self.assertEqual(repeated['task']['id'], first['task']['id'])
        self.assertTrue(repeated['replayed'])
        claim = worker.claim(first['task']['id'])
        invocation = worker.invoke_tool(first['task']['id'], 'check', {}, claim['claimToken'])
        replay = worker.invoke_tool(first['task']['id'], 'check', {}, claim['claimToken'])
        self.assertEqual(invocation['id'], replay['id'])
        self.assertEqual(replay['result']['count'], 1)
        self.assertTrue(replay['replayed'])

    def test_a_client_timeout_does_not_automatically_repeat_a_tool(self):
        worker_id, worker = self.worker()
        data = self.task_input(worker_id, [{'operation': 'tool.invoke', 'resource': 'slow'}])
        task = self.owner.submit(data)['task']
        claim = worker.claim(task['id'])
        config = {**self.fixture['config'], 'token': worker._token}
        impatient = RuntimeClient.from_config(config, timeout_seconds=1)
        with self.assertRaises(TransportError) as stopped:
            impatient.invoke_tool(task['id'], 'slow', {}, claim['claimToken'])
        self.assertEqual(stopped.exception.code, 'TIMEOUT')
        self.assertTrue(stopped.exception.may_have_committed)
        deadline = time.monotonic() + 5
        while True:
            replay = worker.invoke_tool(task['id'], 'slow', {}, claim['claimToken'])
            if replay['state'] == 'returned':
                break
            self.assertLess(time.monotonic(), deadline, 'The fixture tool did not settle.')
            time.sleep(0.05)
        self.assertEqual(replay['result']['count'], 1)
        self.assertTrue(replay['replayed'])

    def test_only_the_explicit_ca_is_trusted(self):
        wrong = RuntimeClient.from_config({**self.fixture['config'], 'ca': self.fixture['otherCa']})
        with self.assertRaises(TransportError) as rejected:
            wrong.info()
        self.assertEqual(rejected.exception.code, 'TLS_VERIFICATION')
        self.assertFalse(rejected.exception.may_have_committed)

    def test_unexpected_replies_are_bounded_and_redirects_do_not_receive_credentials(self):
        for mode, code in [('invalid-json', 'INVALID_JSON'), ('invalid-utf8', 'INVALID_JSON'), ('duplicate', 'INVALID_JSON'),
                           ('nonfinite', 'INVALID_JSON'), ('array', 'INVALID_RESPONSE'), ('html', 'INVALID_RESPONSE'),
                           ('oversized', 'RESPONSE_TOO_LARGE')]:
            with self.subTest(mode=mode):
                client = RuntimeClient.from_config({**self.fixture['config'], 'url': self.fixture['origins'][mode]}, max_response_bytes=1024)
                with self.assertRaises(ProtocolError) as rejected:
                    client.info()
                self.assertEqual(rejected.exception.code, code)
                self.assertNotIn('private fixture body', str(rejected.exception))
        for mode, status, code in [('redirect', 302, 'HTTP_ERROR'), ('error', 401, 'UNAUTHENTICATED')]:
            client = RuntimeClient.from_config({**self.fixture['config'], 'url': self.fixture['origins'][mode]})
            with self.assertRaises(ClientError) as rejected:
                client.info()
            self.assertEqual(rejected.exception.status, status)
            self.assertEqual(rejected.exception.code, code)
            self.assertNotIn('private fixture body', str(rejected.exception))
        sink = urlsplit(self.fixture['sink'])
        connection = http.client.HTTPConnection(sink.hostname, sink.port, timeout=5)
        try:
            connection.request('GET', '/stats')
            self.assertEqual(json.loads(connection.getresponse().read())['redirected'], 0)
        finally:
            connection.close()

    def test_invalid_configuration_and_non_json_inputs_fail_before_submission(self):
        for url in ['http://127.0.0.1', 'https://127.0.0.1/path', 'https://127.0.0.1?query',
                    'https://user@127.0.0.1', 'https://127.0.0.1:0']:
            with self.subTest(url=url), self.assertRaises(ValueError):
                RuntimeClient.from_config({**self.fixture['config'], 'url': url})
        with self.assertRaises(ValueError):
            RuntimeClient.from_config({**self.fixture['config'], 'ca': ''})
        worker_id, _ = self.worker()
        before = len(self.owner.tasks()['tasks'])
        for value in [{1: 'integer key', '1': 'string key'}, 10 ** 1000, float('nan'), object()]:
            with self.assertRaises(ValueError):
                self.owner.submit({**self.task_input(worker_id, []), 'input': value})
        self.assertEqual(len(self.owner.tasks()['tasks']), before)


if __name__ == '__main__':
    unittest.main()
