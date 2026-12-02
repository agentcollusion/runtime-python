"""One bounded, private local Runtime fixture, shared by API and CLI tests."""

import json
from pathlib import Path
from queue import Queue
import subprocess
import tempfile
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]
HIDDEN = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, 'CREATE_NO_WINDOW') else 0


class RuntimeFixture:
    def __enter__(self):
        (ROOT / 'work').mkdir(exist_ok=True)
        self.temporary = tempfile.TemporaryDirectory(prefix='python-fixture-', dir=ROOT / 'work')
        self.directory = Path(self.temporary.name)
        self.host = None
        try:
            self.host = subprocess.Popen(['node', str(ROOT / 'tests/fixtures/runtime-host.mjs'), str(self.directory)],
                cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding='utf-8', creationflags=HIDDEN)
            ready = Queue()
            Thread(target=lambda: ready.put(self.host.stdout.readline(1024 * 1024 + 1)), daemon=True).start()
            line = ready.get(timeout=40)
            if not line or len(line) > 1024 * 1024:
                raise RuntimeError('Runtime fixture did not return bounded startup information.')
            self.config = json.loads(line)
            return self
        except BaseException:
            try:
                self.close()
            except Exception:
                pass
            raise

    def close(self):
        try:
            if self.host is not None:
                try:
                    self.host.communicate(input='close\n' if self.host.poll() is None else None, timeout=15)
                except subprocess.TimeoutExpired:
                    self.host.kill()  # Only this fixture's owned child.
                    self.host.communicate(timeout=10)
        finally:
            self.temporary.cleanup()

    def __exit__(self, *_):
        self.close()
