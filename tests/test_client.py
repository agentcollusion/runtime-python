from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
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
                                  'requiredArtifacts': ['report']}, str(uuid4()))['task']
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
        task = self.owner.submit(self.task_input(worker_id, [{'operation': 'artifact.write', 'resource': 'report'}]), str(uuid4()))['task']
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
        task = self.owner.submit(data, str(uuid4()))['task']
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

    def test_a_new_claim_does_not_create_a_second_tool_dispatch(self):
        worker_id, worker = self.worker()
        task = self.owner.submit(self.task_input(worker_id,
            [{'operation': 'tool.invoke', 'resource': 'check'}]), str(uuid4()))['task']
        claim = worker.claim(task['id'], lease_ms=2000)
        invocation = worker.invoke_tool(task['id'], 'check', {}, claim['claimToken'])
        deadline = time.monotonic() + 6
        while not any(item['id'] == task['id'] and item['claimable'] for item in worker.inbox()['tasks']):
            self.assertLess(time.monotonic(), deadline, 'The fixture claim did not become recoverable.')
            time.sleep(0.05)
        next_claim = worker.claim(task['id'])
        self.assertEqual(next_claim['task']['generation'], claim['task']['generation'] + 1)
        with self.assertRaises(ClientError) as stale:
            worker.invoke_tool(task['id'], 'check', {}, claim['claimToken'])
        self.assertEqual(stale.exception.code, 'STALE_CLAIM')
        replay = worker.invoke_tool(task['id'], 'check', {}, next_claim['claimToken'])
        self.assertEqual(replay['id'], invocation['id'])
        self.assertTrue(replay['replayed'])
        self.assertEqual(replay['result']['count'], 1)
        self.assertEqual(self.owner.inspect_tool(invocation['id'])['generation'], claim['task']['generation'])
        with self.assertRaises(ClientError) as conflict:
            worker.invoke_tool(task['id'], 'check', {'different': True}, next_claim['claimToken'])
        self.assertEqual(conflict.exception.code, 'TOOL_INPUT_CONFLICT')
        worker.complete(task['id'], {'recoveredInvocationId': invocation['id']}, next_claim['claimToken'])

    def test_delegation_requires_the_parent_claim_and_blocks_early_completion(self):
        parent_id, parent = self.worker()
        child_id, child = self.worker()
        scope = [{'operation': 'artifact.write', 'resource': 'report'}]
        task = self.owner.submit({**self.task_input(parent_id, [*scope,
            {'operation': 'task.submit', 'resource': child_id}]), 'delegable': True}, str(uuid4()))['task']
        claim = parent.claim(task['id'])
        delegated = {**self.task_input(child_id, scope), 'authorityId': task['grantId'],
                     'expiresAt': task['expiresAt']}
        with self.assertRaises(ClientError) as denied:
            parent.submit(delegated, str(uuid4()))
        self.assertEqual(denied.exception.code, 'STALE_CLAIM')
        submitted = parent.submit(delegated, str(uuid4()), claim_token=claim['claimToken'])['task']
        self.assertEqual(submitted['parentTaskId'], task['id'])
        self.assertEqual(submitted['parentGeneration'], claim['task']['generation'])
        with self.assertRaises(ClientError) as pending:
            parent.complete(task['id'], {}, claim['claimToken'])
        self.assertEqual(pending.exception.code, 'CHILDREN_PENDING')
        child_claim = child.claim(submitted['id'])
        self.assertEqual(child.fail(submitted['id'], {'reason': 'fixture decline'}, child_claim['claimToken'])['state'], 'failed')
        self.assertEqual(parent.complete(task['id'], {'childDeclined': True}, claim['claimToken'])['state'], 'completed')

    def test_root_revocation_blocks_delegation_and_revoked_identity_cannot_connect(self):
        sender_id, sender = self.worker()
        recipient_id, recipient = self.worker()
        scope = [{'operation': 'artifact.write', 'resource': 'report'}]
        authority = self.owner.grant({'to': sender_id, 'permissions': [*scope,
            {'operation': 'task.submit', 'resource': recipient_id}], 'delegable': True,
            'expiresAt': self.task_input(sender_id, scope)['expiresAt']})
        request = {**self.task_input(recipient_id, scope), 'expiresAt': authority['expiresAt'],
                   'authorityId': authority['id']}
        task = sender.submit(request, str(uuid4()))['task']
        claim = recipient.claim(task['id'])
        self.owner.revoke_grant(authority['id'])
        with self.assertRaises(ClientError) as denied:
            recipient.put_artifact(task['id'], 'report', {}, claim['claimToken'])
        self.assertEqual(denied.exception.code, 'STALE_CLAIM')
        self.assertEqual(self.owner.task(task['id'])['state'], 'cancelled')
        with self.assertRaises(ClientError) as denied:
            sender.submit(request, str(uuid4()))
        self.assertEqual(denied.exception.code, 'GRANT_INACTIVE')
        other = self.owner.submit(self.task_input(recipient_id, scope), str(uuid4()))['task']
        self.assertEqual(self.owner.cancel(other['id'])['state'], 'cancelled')
        self.owner.revoke_agent(sender_id)
        with self.assertRaises(ClientError) as denied:
            sender.info()
        self.assertEqual(denied.exception.status, 401)
        self.assertIn(recipient_id, [item['id'] for item in self.owner.agents()['agents']])

    def test_only_the_owner_can_record_an_uncertain_tool_observation(self):
        worker_id, worker = self.worker()
        task = self.owner.submit(self.task_input(worker_id,
            [{'operation': 'tool.invoke', 'resource': 'uncertain'}]), str(uuid4()))['task']
        claim = worker.claim(task['id'])
        invocation = worker.invoke_tool(task['id'], 'uncertain', {}, claim['claimToken'])
        self.assertEqual(invocation['state'], 'uncertain')
        self.assertEqual(self.owner.inspect_tool(invocation['id'])['reason'], 'handler_error')
        observation = {'disposition': 'effect_not_observed',
                       'evidenceSha256': sha256(b'synthetic local fixture observation').hexdigest()}
        with self.assertRaises(ClientError) as denied:
            worker.reconcile_tool(invocation['id'], observation)
        self.assertEqual(denied.exception.code, 'OWNER_REQUIRED')
        recorded = self.owner.reconcile_tool(invocation['id'], observation)
        self.assertEqual(recorded['reconciliation']['evidenceSha256'], observation['evidenceSha256'])
        self.assertTrue(self.owner.reconcile_tool(invocation['id'], observation)['replayed'])
        replay = worker.invoke_tool(task['id'], 'uncertain', {}, claim['claimToken'])
        self.assertEqual(replay['id'], invocation['id'])
        self.assertEqual(replay['state'], 'uncertain')
        self.assertTrue(replay['replayed'])

    def test_a_lost_submission_reply_can_be_explicitly_replayed_with_the_retained_key(self):
        worker_id, _ = self.worker()
        request = self.task_input(worker_id, [{'operation': 'artifact.write', 'resource': 'report'}])
        key = str(uuid4())
        lost = RuntimeClient.from_config({**self.fixture['config'], 'url': self.fixture['origins']['lost-submission']})
        before = len(self.owner.tasks()['tasks'])
        with self.assertRaises(TransportError) as failed:
            lost.submit(request, key)
        self.assertTrue(failed.exception.may_have_committed)
        self.assertEqual(len(self.owner.tasks()['tasks']), before + 1)
        replay = self.owner.submit(request, key)
        self.assertTrue(replay['replayed'])
        self.assertEqual(len(self.owner.tasks()['tasks']), before + 1)

    def test_only_the_explicit_ca_is_trusted(self):
        wrong = RuntimeClient.from_config({**self.fixture['config'], 'ca': self.fixture['otherCa']})
        with self.assertRaises(TransportError) as rejected:
            wrong.info()
        self.assertEqual(rejected.exception.code, 'TLS_VERIFICATION')
        self.assertFalse(rejected.exception.may_have_committed)

    def test_host_rejects_unsafe_tool_numbers_without_poisoning_audit_exports(self):
        worker_id, worker = self.worker()
        task = self.owner.submit(self.task_input(worker_id,
            [{'operation': 'tool.invoke', 'resource': 'unsafe-number'}]), str(uuid4()))['task']
        claim = worker.claim(task['id'])
        reply = worker.invoke_tool(task['id'], 'unsafe-number', {}, claim['claimToken'])
        self.assertEqual(reply['state'], 'uncertain')
        self.assertEqual(reply['reason'], 'invalid_result')
        self.assertEqual(self.owner.inspect_tool(reply['id'])['state'], 'uncertain')
        self.assertGreater(len(self.owner.audit()['payload']['events']), 0)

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
        with self.assertRaises(TypeError):
            self.owner.submit(self.task_input(worker_id, []))
        for resource in ['.', '..']:
            with self.assertRaises(ValueError):
                self.owner.task(resource)
        for value in [{1: 'integer key', '1': 'string key'}, 10 ** 1000, float('nan'), object()]:
            with self.assertRaises(ValueError):
                self.owner.submit({**self.task_input(worker_id, []), 'input': value}, str(uuid4()))
        self.assertEqual(len(self.owner.tasks()['tasks']), before)


if __name__ == '__main__':
    unittest.main()
