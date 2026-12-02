# Runtime Python client

This is a new, isolated Python transport client for AgentCollusion Runtime.
Use the existing host API; keep changes to this client and its own fixtures.

Use only the configured HTTPS origin and explicitly supplied trusted CA.
Keep hostname and certificate verification enabled. Do not follow redirects,
load proxy settings, retry mutations, log credentials, or infer that a failed
transport proves an operation did not happen. The host enforces authority.

The SDK does not implement A2A/MCP itself, verify legal identity, settle payments,
or verify Ed25519 evidence. Runtime's existing evidence CLI verifies exports.
Use the public beta.8 archive for baseline API integration tests; test newer
features separately when a released host is available.

The selected publication candidate is this Python client and its own fixtures
under MIT, preserving the existing Runtime license notice where reused. This
does not select private Office, console, website or brand code for publication.
Do not publish to a package registry without authority for that account.

Keep disposable fixtures in work/, builds in dist/, and virtual environments in
.venv/. Tests must use private IPC for temporary credentials, no token in argv.
Do not edit user configuration or global Python installations.

Tests: npm ci --ignore-scripts, then PYTHONPATH=src python -m unittest discover -s tests -v.
Use the shell's native environment assignment. Test Python 3.12 and 3.14 locally.
