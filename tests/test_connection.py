"""Exercise the diagnostic CLI against real TLS and authenticated Runtime API."""

import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from uuid import uuid4

from agentcollusion_runtime import RuntimeClient
from support import HIDDEN, ROOT, RuntimeFixture


class ConnectionCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scope = cls.enterClassContext(RuntimeFixture())
        cls.owner = RuntimeClient.from_config(cls.scope.config['config'])

    def config_file(self, config):
        file = self.scope.directory / (uuid4().hex + '.json')
        descriptor = os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
            json.dump(config, stream)
        return file

    def command(self, config, *, fingerprint=None, actor='connection-worker'):
        process = subprocess.run([sys.executable, str(ROOT / 'examples/check-connection.py'),
            '--config', str(config), '--fingerprint', fingerprint or self.scope.config['fingerprint'], '--actor', actor],
            cwd=ROOT, capture_output=True, timeout=12, encoding='utf-8', creationflags=HIDDEN)
        output = process.stdout + process.stderr
        self.assertNotIn(self.scope.config['config']['token'], output)
        self.assertNotIn('BEGIN CERTIFICATE', output)
        self.assertNotIn(self.scope.config['config']['url'], output)
        self.assertEqual(process.stderr, '')
        value = json.loads(process.stdout)
        self.assertFalse(value['taskOrToolRequestSent'])
        return process.returncode, value

    def test_correct_connection_is_read_only_and_requires_preexisting_pin_and_actor(self):
        identity = self.owner.create_agent({'id': 'connection-worker'})
        config = {**self.scope.config['config'], 'token': identity['token']}
        file = self.config_file(config)
        before = self.owner.audit()['payload']['events']
        code, report = self.command(file)
        self.assertEqual(code, 0)
        self.assertTrue(report['tlsVerified'])
        self.assertTrue(report['hostReportedSigningPinMatched'])
        self.assertTrue(report['authenticatedActorMatched'])
        self.assertEqual(self.owner.audit()['payload']['events'], before)
        self.assertEqual(self.owner.tasks()['tasks'], [])
        for expected, options in [('SIGNING_PIN_MISMATCH', {'fingerprint': '0' * 64}),
                                  ('ACTOR_MISMATCH', {'actor': 'some-other-agent'}),
                                  ('INVALID_EXPECTATION', {'fingerprint': 'bad-pin'})]:
            with self.subTest(expected=expected):
                code, report = self.command(file, **options)
                self.assertEqual(code, 1)
                self.assertFalse(report['valid'])
                self.assertEqual(report['code'], expected)
                self.assertNotIn(identity['token'], json.dumps(report))

    def test_wrong_ca_revocation_and_bad_config_fail_without_credentials_in_diagnostics(self):
        identity = self.owner.create_agent({'id': 'connection-' + uuid4().hex})
        config = {**self.scope.config['config'], 'token': identity['token']}
        wrong_ca = self.config_file({**config, 'ca': self.scope.config['otherCa']})
        code, report = self.command(wrong_ca, actor=identity['id'])
        self.assertEqual((code, report['code']), (1, 'TLS_VERIFICATION'))
        self.assertNotIn(identity['token'], json.dumps(report))
        file = self.config_file(config)
        self.owner.revoke_agent(identity['id'])
        code, report = self.command(file, actor=identity['id'])
        self.assertEqual((code, report['code']), (1, 'UNAUTHENTICATED'))
        self.assertNotIn(identity['token'], json.dumps(report))
        broken = self.config_file({'url': config['url'], 'token': identity['token'], 'ca': 'private fixture marker'})
        code, report = self.command(broken, actor=identity['id'])
        self.assertEqual((code, report['code']), (1, 'CONFIG_INVALID'))
        self.assertNotIn('private fixture marker', json.dumps(report))
        self.assertEqual(self.owner.tasks()['tasks'], [])
