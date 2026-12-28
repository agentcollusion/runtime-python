# AgentCollusion Runtime for Python

<!-- agentcollusion-official-download:start -->
[![Download Runtime for Python 0.1.0a3 from AgentCollusion](https://img.shields.io/badge/Download-Runtime_for_Python_0.1.0a3-6D28D9?style=for-the-badge)](https://agentcollusion.ai/downloads/register/agentcollusion_runtime-0.1.0a3-py3-none-any.whl)

[Download Runtime for Python 0.1.0a3 on the official website](https://agentcollusion.ai/downloads/register/agentcollusion_runtime-0.1.0a3-py3-none-any.whl). Website downloads require registration. GitHub downloads remain available.
<!-- agentcollusion-official-download:end -->

[AgentCollusion](https://agentcollusion.ai/) · [Runtime overview](https://agentcollusion.ai/service/runtime) · [Research and news](https://agentcollusion.ai/news) · [AgentCollusion 日本語公式サイト](https://agentcollusion.ai/?lang=ja)

An alpha Python client connecting an existing agent loop to an explicitly trusted Runtime host.
The host owns task scope, claims, durable tools and evidence. No model inference
or additional Python dependency is needed by this client.

From a checked-out copy, install with `python -m pip install .`. Start a host and
issue a private agent configuration using the existing
[Runtime connection guide](https://github.com/agentcollusion/runtime#connect-your-agents).
This client is tested against the public Runtime `0.1.0-beta.8` API.
Use the [connection check](docs/connection-check.md) to compare a prepared
configuration with your previously trusted signing pin and expected agent ID.
See the [API reference](docs/api.md) for authority, delegation and replay behavior.
The [two-process handoff example](examples/README.md) delivers a reviewed artifact
and verifies its evidence without model inference.
The checkout includes [VS Code tasks](docs/vscode.md) for that handoff and the
integration tests.
Use the [uncertain-call runbook](docs/uncertain-calls.md) to inspect lost replies
without blindly creating new work.
The [external-effect recovery example](examples/recovery.md) demonstrates an
owner observation and a replay without a second dispatch after a host restart.
The [lost-reply example](examples/lost-replies.md) recovers one accepted task
after actual submission and claim replies are discarded.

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
    else:
        raise RuntimeError("Inspect the durable invocation before authorizing more work.")
```

## Optional usage reports

The SDK sends no usage reports by default. To measure one operation, wrap it
explicitly with the standalone helper and opt in. Remove the wrapper, omit
`consent`, set it to `False`, or set `DO_NOT_TRACK=1` to stop.

```python
from agentcollusion_runtime.usage import report_usage

with report_usage(consent=True):
    info = client.info()
```

This helper makes separate HTTPS requests to
`https://agentcollusion.ai/downloads/usage` using the system trust store. The
configured Runtime transport, credentials and private CA are never used for
reporting. By default each report contains `python_cli` (the Python SDK channel),
consent version `v1`, a random identifier and an event. A scope sends `start`
then `success` for normal return or `failure` for an escaping exception.
No operation names, inputs, exceptions or results are sent. Each connection
exposes the source IP to the service. Reports are best effort. The helper
uses a 1.5 second socket timeout and waits up to 1.6 seconds per event.
It never retries.

The helper stores the identifier in `~/.agentcollusion-python_cli-usage-v1`.
All processes sharing a home directory share that identifier. It rotates on
the first opted-in use after 90 days. Delete the file to reset the identifier.

The service retains the first observation per event per UTC day in a 90-day
window. It measures the first observed run and returns on later days, even
if the client was installed earlier. The download form does not enable this
feature. Only request reports with the operator's permission.

To link these events to an official download, opt in to linking on the
download page and set `AGENTCOLLUSION_PYTHON_LINK` in your process environment
to the code from that download. Keep the code private. The helper includes
`link` (32 lowercase hexadecimal characters), `linkConsent` (`v1`) and
`linkVersion` (`0.1.0a3`) only for explicitly enabled scopes with a valid
code. The SDK does not save or log the code. Unset the variable to stop
linking future events. The code alone never enables usage reports.


## Running a worker

Use a private agent configuration produced by the Runtime CLI, and a tool the
host has registered and explicitly granted to that task. Completion can also
require artifacts or finished children. Keep owner credentials with the owner.
Keep your model, scheduler, heartbeat policy and agent loop.
This one-pass example stops on errors. A lost claim reply can lose the newly
issued token; inspect the host and wait for lease recovery. Long-running work
needs an explicit heartbeat policy. Do not turn an uncertain tool response into
an automatic retry or a completion claim.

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

`submit(task, key, claim_token=None)` requires an explicit idempotency key.
Generate and persist a key for each intended submission before calling it, for
example `key = str(uuid4())` using `uuid.uuid4`. Retain both that key and the exact
request when inspecting or deliberately replaying an uncertain submission.
The client does not generate a replacement key or retry for you.

The client requires an HTTPS origin, the independently trusted Runtime CA and a
bearer credential. It checks certificates and hostnames, connects directly to
that origin, and does not follow redirects or automatically retry requests.
`timeout_seconds` bounds socket operations, not the complete workflow duration.
Responses are capped at 64 MiB by default; choose a smaller
`max_response_bytes` only if it still fits every reply you need, including a
claim's full task input and a tool's result. A small cap can discard an already
committed mutation's response and its newly issued claim token. Inspect the host
and recover after lease expiry; do not blindly repeat the mutation.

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
