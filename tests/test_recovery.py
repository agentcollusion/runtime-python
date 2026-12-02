"""Use a real external fixture record, and refuse mismatched recovery evidence."""

import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load_example():
    # The executable example imports its sibling handoff helpers.
    sys.path.insert(0, str(ROOT / 'examples'))
    try:
        spec = importlib.util.spec_from_file_location('recovery_example', ROOT / 'examples/recover-effect.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.pop(0)


class RecoveryExampleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        (ROOT / 'work').mkdir(exist_ok=True)

    def test_external_effect_survives_restart_and_replay_without_a_second_dispatch(self):
        module = load_example()
        with tempfile.TemporaryDirectory(prefix='effect-recovery-', dir=ROOT / 'work') as directory:
            out = Path(directory) / 'recovery'
            module.run_example(out)
            report = json.loads((out / 'report.json').read_text(encoding='utf-8'))
            self.assertEqual(report['dispatchCount'], 1)
            self.assertEqual(report['originalState'], 'uncertain')
            self.assertEqual(report['replayedState'], 'uncertain')
            self.assertEqual(report['verifiedOwnerObservationCount'], 1)
            self.assertTrue(report['ownedProcessesStopped'])
            self.assertEqual(len(set(report['stoppedHostPids'])), 2)
            self.assertEqual(module.sha256((out / 'external-evidence.json').read_bytes()).hexdigest(), report['evidenceSha256'])
            self.assertEqual(len((out / 'private/dispatches.jsonl').read_text().splitlines()), 1)

    def test_mismatched_external_records_never_become_owner_observations_or_success(self):
        for mode in ['task', 'invocation', 'input', 'duplicate-dispatch']:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory(prefix='effect-mismatch-', dir=ROOT / 'work') as directory:
                module = load_example()
                original = module.read_external_evidence
                started = []
                start = module.start_process

                def track(*args, **options):
                    process = start(*args, **options)
                    started.append(process)
                    return process

                def tamper(private, task_id, invocation_id, value):
                    file = private / 'external-effect.json'
                    record = json.loads(file.read_text(encoding='utf-8'))
                    if mode == 'task':
                        record['taskId'] = 'unrelated-task'
                    elif mode == 'invocation':
                        record['invocationId'] = 'unrelated-invocation'
                    elif mode == 'input':
                        record['input']['quantity'] = 2
                    else:
                        dispatch = private / 'dispatches.jsonl'
                        with dispatch.open('a', encoding='utf-8') as stream:
                            stream.write(dispatch.read_text(encoding='utf-8'))
                    file.write_text(json.dumps(record), encoding='utf-8')
                    return original(private, task_id, invocation_id, value)

                out = Path(directory) / 'recovery'
                with patch.object(module, 'read_external_evidence', tamper), patch.object(module, 'start_process', track):
                    with self.assertRaisesRegex(RuntimeError, 'external record does not match|more than one dispatch'):
                        module.run_example(out)
                self.assertFalse((out / 'owner-observation.json').exists())
                self.assertFalse((out / 'report.json').exists())
                self.assertEqual(len(started), 2)
                self.assertTrue(all(process.poll() == 0 for process in started))

    def test_evidence_verification_failure_prevents_the_success_report_and_stops_hosts(self):
        module = load_example()
        original = module.verify
        started = []
        start = module.start_process

        def track(*args, **options):
            process = start(*args, **options)
            started.append(process)
            return process

        def reject_receipt(*args):
            if Path(args[1]).name == 'receipt.json':
                raise RuntimeError('Injected evidence verifier rejection.')
            return original(*args)

        with tempfile.TemporaryDirectory(prefix='effect-verifier-', dir=ROOT / 'work') as directory:
            out = Path(directory) / 'recovery'
            with patch.object(module, 'verify', reject_receipt), patch.object(module, 'start_process', track):
                with self.assertRaisesRegex(RuntimeError, 'verifier rejection'):
                    module.run_example(out)
            self.assertFalse((out / 'report.json').exists())
            self.assertEqual(len(started), 2)
            self.assertTrue(all(process.poll() == 0 for process in started))
