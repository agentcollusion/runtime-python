# Python client 0.1.0a1

Connect an existing Python agent loop to an explicitly trusted AgentCollusion
Runtime host. This first alpha uses Python's standard library and has no runtime
dependencies.

- HTTPS with an explicit trusted CA and hostname verification; no redirects,
  environment proxy routing, or automatic retries.
- Task submission and claims, scoped host tools, artifacts, completion, receipts
  and audit export through the existing Runtime API.
- Bounded JSON, transport uncertainty flags and explicit idempotency keys.
- Integration tests against the already public Runtime 0.1.0-beta.8, including
  verification of Python-produced artifacts with the existing Node evidence CLI.

The wheel is attached with a SHA-256 checksum and source/build metadata.
Metadata is not an independent signature or reproducible-build attestation.
Install a downloaded, checksum-verified wheel with `python -m pip install <wheel>`.
This release does not publish to PyPI.

The client does not replace the host's authority checks or an agent's own loop.
It does not independently verify Ed25519 evidence, implement A2A/MCP protocols,
sandbox execution, establish legal identity, or settle payments. Tests use local
synthetic agents, not independently operated production agents.
