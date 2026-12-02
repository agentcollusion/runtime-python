"""Build a clean-source wheel and write checksum/source metadata, not an attestation."""

import hashlib
from importlib.metadata import version as installed_version
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tomllib

ROOT = Path(__file__).resolve().parents[1]


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT, encoding='utf-8').strip()


project = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['project']
if git('status', '--porcelain=v1', '--untracked-files=all'):
    raise SystemExit('Release metadata requires clean, committed source.')
tag = os.environ.get('GITHUB_REF_NAME') if os.environ.get('GITHUB_REF_TYPE') == 'tag' else None
if tag and tag != 'v' + project['version']:
    raise SystemExit('Release tag must match the Python project version.')
subprocess.run([sys.executable, '-m', 'pip', 'wheel', '--no-deps', '--no-build-isolation', '.', '--wheel-dir', 'dist'], cwd=ROOT, check=True)
wheel = ROOT / 'dist' / f'agentcollusion_runtime-{project["version"]}-py3-none-any.whl'
subprocess.run([sys.executable, str(ROOT / 'scripts/check-package.py'), str(wheel)], check=True)
data = wheel.read_bytes()
checksum = hashlib.sha256(data).hexdigest()
record = {'format': 'agentcollusion-python-package-provenance/v1', 'name': project['name'],
          'version': project['version'], 'sourceCommit': git('rev-parse', 'HEAD'), 'tag': tag,
          'python': platform.python_version(), 'setuptools': installed_version('setuptools'),
          'artifacts': [{'filename': wheel.name, 'bytes': len(data), 'sha256': checksum}],
          'note': 'Build metadata and checksum, not an independent signature or reproducible-build attestation.'}
(ROOT / 'dist/provenance.json').write_text(json.dumps(record, indent=2) + '\n', encoding='utf-8')
(ROOT / 'dist/SHA256SUMS').write_text(f'{checksum}  {wheel.name}\n', encoding='utf-8')
print(json.dumps(record))
