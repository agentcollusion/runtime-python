"""Prove the example does not strand its other worker/host after a worker dies."""

import importlib.util
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class HandoffFailureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        (ROOT / 'work').mkdir(exist_ok=True)

    def test_valid_signatures_do_not_accept_an_unreviewed_or_rejected_delivery(self):
        spec = importlib.util.spec_from_file_location('handoff_example', ROOT / 'examples/handoff.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        original = module.start_process
        for mode in ['mismatch', 'reject']:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory(prefix='handoff-inconsistent-', dir=ROOT / 'work') as directory:
                started = []

                def start(argv, private, label, **options):
                    if label == 'writer':
                        argv = [sys.executable, str(ROOT / 'tests/fixtures/inconsistent-writer.py'), mode]
                    process = original(argv, private, label, **options)
                    started.append(process)
                    return process

                out = Path(directory) / 'delivery'
                expected = ('differs from the draft submitted for review' if mode == 'mismatch'
                            else 'did not accept the delivered draft')
                with patch.object(module, 'start_process', start), self.assertRaisesRegex(RuntimeError, expected):
                    module.run_example(out)
                self.assertFalse((out / 'report.json').exists())
                self.assertTrue(all(process.poll() is not None for process in started))
                self.assertTrue(all(process.returncode == 0 for process in started))

    def test_writer_process_failure_stops_the_reviewer_and_host_without_a_success_report(self):
        spec = importlib.util.spec_from_file_location('handoff_example', ROOT / 'examples/handoff.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        started = []
        original = module.start_process

        def start(argv, private, label, **options):
            if label == 'writer':
                argv = [sys.executable, '-c', 'raise SystemExit(23)']
            process = original(argv, private, label, **options)
            started.append((label, process))
            return process

        (ROOT / 'work').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='handoff-failure-', dir=ROOT / 'work') as directory:
            out = Path(directory) / 'delivery'
            with patch.object(module, 'start_process', start), self.assertRaisesRegex(
                    RuntimeError, 'worker failed|worker exited before receiving'):
                module.run_example(out)
            self.assertEqual({label for label, _ in started}, {'host', 'writer', 'reviewer'})
            self.assertFalse((out / 'report.json').exists())
            for label, process in started:
                self.assertIsNotNone(process.poll(), label + ' remained alive after the failed delivery')
            self.assertEqual(dict(started)['host'].returncode, 0)
            self.assertEqual(dict(started)['writer'].returncode, 23)
            if os.name == 'posix':
                self.assertEqual(stat.S_IMODE((out / 'private').stat().st_mode), 0o700)
                for file in (out / 'private').glob('*.stderr.log'):
                    self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)
