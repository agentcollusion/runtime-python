# AgentCollusion Runtime for Python

An alpha Python client connecting an existing agent loop to an explicitly trusted Runtime host.
The host owns task scope, claims, durable tools and evidence. No model inference
or additional Python dependency is needed by this client.

From a checked-out copy, install with `python -m pip install .`. Start a host and
issue a private agent configuration using the existing
[Runtime connection guide](https://github.com/agentcollusion/runtime#connect-your-agents).
This client is tested against the public Runtime `0.1.0-beta.8` API.

```python
from agentcollusion_runtime import RuntimeClient

client = RuntimeClient.from_file("private/worker.json")
for summary in client.inbox()["tasks"]:
    if summary["state"] != "queued":
        continue
    claim = client.claim(summary["id"])
    task = claim["task"]
    checked = client.invoke_tool(task["id"], "manifest-check", task["input"], claim["claimToken"])
    if checked["state"] == "returned":
        client.complete(task["id"], {"checked": checked["result"]}, claim["claimToken"])
```

Use a private agent configuration produced by the Runtime CLI, and a tool the
host has registered and explicitly granted to that task. Completion can also
require artifacts or finished children. Keep owner credentials with the owner.
Keep your model, scheduler, heartbeat policy and agent loop.

When submitting work as an authorized sender, format `expiresAt` with the host's
UTC millisecond precision. For example:

```python
from datetime import datetime, timedelta, timezone
from agentcollusion_runtime import utc_timestamp

expires_at = utc_timestamp(datetime.now(timezone.utc) + timedelta(minutes=5))
```

Pass that value as `expiresAt` with a recipient, title, JSON input and a nonempty
list of exact operation/resource permissions. `utc_timestamp` requires an aware
datetime; the host still validates the deadline and the sender's live authority.

The client requires an HTTPS origin, the independently trusted Runtime CA and a
bearer credential. It checks certificates and hostnames, connects directly to
that origin, and does not follow redirects or automatically retry requests.
`timeout_seconds` bounds socket operations, not the complete workflow duration.
Responses are capped at 64 MiB by default; choose a smaller
`max_response_bytes` for a workload that does not fetch full audits.

`ClientError` retains HTTP `status` and the Runtime `code` but omits response
messages and bodies. `TransportError` and `ProtocolError` carry a `code`.
For a writing request, an error has `may_have_committed=True`: this is a
conservative uncertainty flag, not proof that an effect occurred. Keep submission
idempotency keys, inspect the host and external system, and reconcile uncertain
tool calls as the owner. A transport failure is not a retry instruction.

The client returns JSON reports. Verify exported audits, receipts and artifact
digests with the existing Runtime evidence CLI and independently pinned keys.
This package does not verify Ed25519 signatures itself, sandbox a process,
establish legal identity, settle payments, or implement A2A/MCP protocols.
It can invoke host-registered adapters through the Runtime API.

## Develop

```text
node scripts/fetch-runtime.mjs
npm ci --ignore-scripts
```

The download is the already public beta.8 archive, fixed by byte count and
SHA-256 before installation. The Node fixture uses private pipes for temporary
credentials. With `src` on `PYTHONPATH`, run:

```text
python -m unittest discover -s tests -v
```

Tests use synthetic local agents, not independent production owners or model
providers. The Python transport uses the standard
[TLS client context](https://docs.python.org/3.12/library/ssl.html) and
[HTTPS connection](https://docs.python.org/3.12/library/http.client.html).
The MIT license covers this client, not private AgentCollusion products or brand assets.
