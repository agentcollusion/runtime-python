"""Inspect an actual wheel before distribution; include no fixture state or credentials."""

import ast
from email.parser import BytesParser
from pathlib import Path
import sys
import tomllib
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
project = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['project']
version = project['version']
module = ast.parse((ROOT / 'src/agentcollusion_runtime/__init__.py').read_text(encoding='utf-8'))
declared = [statement.value.value for statement in module.body
            if isinstance(statement, ast.Assign) and isinstance(statement.value, ast.Constant)
            and any(isinstance(target, ast.Name) and target.id == '__version__' for target in statement.targets)]
if declared != [version]:
    raise SystemExit('Python module version differs from package metadata.')
prefix = f'agentcollusion_runtime-{version}.dist-info/'
expected = {
    'agentcollusion_runtime/__init__.py', 'agentcollusion_runtime/client.py', 'agentcollusion_runtime/usage.py', 'agentcollusion_runtime/py.typed',
    *(prefix + name for name in ['METADATA', 'WHEEL', 'top_level.txt', 'RECORD', 'licenses/LICENSE']),
}
wheel = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / 'dist' / f'agentcollusion_runtime-{version}-py3-none-any.whl'
with ZipFile(wheel) as archive:
    if set(archive.namelist()) != expected or len(archive.namelist()) != len(expected):
        raise SystemExit('Wheel file allowlist mismatch.')
    metadata = BytesParser().parsebytes(archive.read(prefix + 'METADATA'))
    if metadata['Name'] != project['name'] or metadata['Version'] != version or metadata.get_all('Requires-Dist'):
        raise SystemExit('Unexpected wheel identity or runtime dependencies.')
    if metadata['Requires-Python'] != project['requires-python'] or metadata['License-Expression'] != 'MIT':
        raise SystemExit('Unexpected wheel Python requirement or license.')
    for file in ['__init__.py', 'client.py', 'usage.py', 'py.typed']:
        if archive.read('agentcollusion_runtime/' + file) != (ROOT / 'src/agentcollusion_runtime' / file).read_bytes():
            raise SystemExit('Wheel code does not match the checked source.')
    if archive.read(prefix + 'licenses/LICENSE') != (ROOT / 'LICENSE').read_bytes():
        raise SystemExit('Wheel license differs from the checked notice.')
print(f'Wheel allowlist verified: {len(expected)} files, zero runtime dependencies, exact source bytes.')
