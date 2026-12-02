"""Prove the example does not strand its other worker/host after a worker dies."""

import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class HandoffFailureTests(unittest.TestCase):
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
            with patch.object(module, 'start_process', start), self.assertRaises((RuntimeError, BrokenPipeError)):
                module.run_example(out)
            self.assertEqual({label for label, _ in started}, {'host', 'writer', 'reviewer'})
            self.assertFalse((out / 'report.json').exists())
            for label, process in started:
                self.assertIsNotNone(process.poll(), label + ' remained alive after the failed delivery')
            self.assertEqual(dict(started)['host'].returncode, 0)
