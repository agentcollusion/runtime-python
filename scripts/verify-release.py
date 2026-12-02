"""Check that the attached wheel is the exact tested artifact for this tag/source."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tomllib

ROOT = Path(__file__).resolve().parents[1]
project = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['project']
tag = 'v' + project['version']
if os.environ.get('GITHUB_REF_TYPE') != 'tag' or os.environ.get('GITHUB_REF_NAME') != tag:
    raise SystemExit('Release ref must exactly match the package version tag.')
if (ROOT / 'RELEASE_NOTES.md').read_text(encoding='utf-8').splitlines()[0] != '# Python client ' + project['version']:
    raise SystemExit('Release notes version differs from the package.')

source = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
record = json.loads((ROOT / 'dist/provenance.json').read_text(encoding='utf-8'))
if (record.get('format') != 'agentcollusion-python-package-provenance/v1' or
        record.get('name') != project['name'] or record.get('version') != project['version'] or
        record.get('sourceCommit') != source or record.get('tag') != tag):
    raise SystemExit('Tested artifact metadata does not match this source and tag.')

filename = f'agentcollusion_runtime-{project["version"]}-py3-none-any.whl'
wheel = ROOT / 'dist' / filename
data = wheel.read_bytes()
checksum = hashlib.sha256(data).hexdigest()
if record.get('artifacts') != [{'filename': filename, 'bytes': len(data), 'sha256': checksum}]:
    raise SystemExit('Tested wheel differs from its recorded artifact identity.')
if (ROOT / 'dist/SHA256SUMS').read_text(encoding='utf-8') != f'{checksum}  {filename}\n':
    raise SystemExit('Release checksum file differs from the tested wheel.')
if {file.name for file in (ROOT / 'dist').iterdir()} != {filename, 'SHA256SUMS', 'provenance.json'}:
    raise SystemExit('Unexpected release attachment.')
subprocess.run([sys.executable, str(ROOT / 'scripts/check-package.py'), str(wheel)], check=True)
print('Verified the exact tested wheel, checksum, source, tag and package allowlist.')
