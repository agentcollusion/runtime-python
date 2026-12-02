"""Drop real committed replies; altered retained requests cannot trigger a replay."""

import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load_example():
    sys.path.insert(0, str(ROOT / 'examples'))
    try:
        spec = importlib.util.spec_from_file_location('lost_reply_example', ROOT / 'examples/lost-replies.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.pop(0)


class LostReplyExampleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        (ROOT / 'work').mkdir(exist_ok=True)

    def test_one_task_and_verified_delivery_after_two_real_lost_replies(self):
        module = load_example()
        with tempfile.TemporaryDirectory(prefix='lost-reply-', dir=ROOT / 'work') as directory:
            out = Path(directory) / 'delivery'
            module.run_example(out)
            report = json.loads((out / 'report.json').read_text(encoding='utf-8'))
            self.assertEqual(report['taskCount'], 1)
            self.assertEqual(report['lostReplyCount'], 2)
            self.assertEqual(report['claimGenerations'], [1, 2])
            self.assertTrue(report['ownedProcessesStopped'])
            faults = [json.loads(line) for line in (out / 'private/lost-replies.jsonl').read_text().splitlines()]
            self.assertEqual(faults, [{'phase': 'submission', 'status': 201}, {'phase': 'claim', 'status': 200}])

    def test_modified_retained_request_or_key_prevents_another_submission_and_stops_host(self):
        for mode in ['request', 'key']:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory(prefix='lost-reply-tamper-', dir=ROOT / 'work') as directory:
                module = load_example()
                original = module.retained_submission
                start = module.start_process
                submit = module.RuntimeClient.submit
                started, attempts = [], []

                def track(*args, **options):
                    process = start(*args, **options)
                    started.append(process)
                    return process

                def count(client, *args, **options):
                    attempts.append(True)
                    return submit(client, *args, **options)

                def tamper(file, expected_sha256):
                    record = json.loads(file.read_text(encoding='utf-8'))
                    if mode == 'request':
                        record['task']['title'] = 'A different intended request'
                    else:
                        record['key'] = 'a-different-key'
                    file.write_text(json.dumps(record), encoding='utf-8')
                    return original(file, expected_sha256)

                out = Path(directory) / 'delivery'
                with patch.object(module, 'retained_submission', tamper), patch.object(module, 'start_process', track):
                    with patch.object(module.RuntimeClient, 'submit', count):
                        with self.assertRaisesRegex(RuntimeError, 'retained submission changed'):
                            module.run_example(out)
                self.assertEqual(len(attempts), 1, 'A second submission was attempted after retained data changed.')
                self.assertFalse((out / 'report.json').exists())
                self.assertFalse((out / 'accepted-task.json').exists())
                self.assertEqual(len(started), 1)
                self.assertEqual(started[0].poll(), 0)
                faults = [json.loads(line) for line in (out / 'private/lost-replies.jsonl').read_text().splitlines()]
                self.assertEqual(faults, [{'phase': 'submission', 'status': 201}])
