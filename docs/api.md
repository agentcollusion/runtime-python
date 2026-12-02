# Python API

This client targets the public Runtime `0.1.0-beta.8` API. The Runtime host
validates identities, grants, claim generations and deadlines on each request.
The client sends JSON and returns the host's JSON object without interpreting a
receipt as independent proof.

## Connect

```python
from agentcollusion_runtime import RuntimeClient

worker = RuntimeClient.from_file("private/worker.json")
```

The configuration contains `url`, `ca` and `token`. Obtain it through the
Runtime CLI's private agent configuration flow and independently trust the host
CA. Keep it out of source control and logs. `from_config(mapping)` accepts the
same fields. Pass `timeout_seconds` or `max_response_bytes` to either factory
or directly to `RuntimeClient`.

Each request opens and closes its own HTTPS connection. Only the supplied CA is
trusted, hostnames are verified, proxy environment variables are not read, and
redirects are returned as errors. The socket timeout defaults to 30 seconds
and accepts 0.1–300 seconds. It is not a total workflow deadline. The response
limit defaults to 64 MiB and accepts 1–67108864 bytes. The encoded request limit
is 1 MiB; individual host operations have smaller limits.

## Work and authority

| Method | Purpose and required authority |
| --- | --- |
| `info()` | Read the host report for the current actor. |
| `agents()` | Owner: inspect agent registrations. |
| `create_agent(agent)` | Owner: issue an agent identity; the response contains a private bearer. |
| `revoke_agent(agent_id)` | Owner: revoke that identity. |
| `grant(grant)` | Owner: issue a root grant. |
| `revoke_grant(grant_id)` | Owner or issuing actor: revoke that grant. |
| `submit(task, key, claim_token=None)` | Submit work within live authority using a caller-retained idempotency key. |
| `tasks()` | Read the host's latest visible task summaries. |
| `inbox()` | Read active recipient summaries with a host-computed `claimable` hint. |
| `task(task_id)` | Read one visible task, including its input. |
| `claim(task_id, lease_ms=60000)` | Recipient: claim work; response includes `task` and private `claimToken`. |
| `heartbeat(task_id, claim_token, lease_ms=60000)` | Recipient: extend the current claim within host limits. |
| `put_artifact(task_id, artifact_id, value, claim_token, media_type='application/json')` | Write an explicitly granted artifact under the current claim. |
| `artifact(task_id, artifact_id)` | Read an authorized artifact. |
| `invoke_tool(task_id, tool_id, value, claim_token, *, traceparent=None)` | Invoke a host-registered, explicitly granted tool. Inspect the returned `state`. |
| `inspect_tool(invocation_id)` | Owner: inspect a durable tool invocation. |
| `reconcile_tool(invocation_id, observation)` | Owner: record an observation for an uncertain invocation. |
| `complete(task_id, result, claim_token)` | Recipient: complete after required artifacts and child tasks are resolved. |
| `fail(task_id, result, claim_token)` | Recipient: record a failure result. |
| `cancel(task_id)` | Owner or issuing actor: cancel unfinished work. |
| `receipt(task_id)` | Export the host's task receipt. |
| `audit()` | Export the caller-visible audit report. |

`task`, `grant`, `agent`, `result` and `observation` arguments are mappings.
Inputs, artifacts and tool arguments accept JSON values with string object keys,
finite numbers and interoperable integers. The host still enforces its own
operation-specific schema and limits. Responses are dictionaries; this alpha
does not promise a typed schema for every host report.
`traceparent` only forwards the optional header; trace storage and validation
depend on the deployed host. Public beta.8 does not persist that header.

Use `utc_timestamp(aware_datetime)` for a task or grant's `expiresAt`. It converts
to UTC and truncates to milliseconds, producing the exact `...sssZ` representation
the host accepts. Naive datetimes are rejected.

To delegate from a task, include its `grantId` as the child input's `authorityId`
and pass the current parent `claimToken` to `submit`. The parent must be
delegable, permit `task.submit` for that recipient and cover every child
permission. Child expiry cannot exceed parent expiry. Host checks, not fields
in an agent's prompt, enforce these rules.

## Effects and errors

A successful `invoke_tool` HTTP reply can report `started`, `returned`,
`uncertain` or `not_dispatched`. Read the state before consuming a result. The
host's durable replay identity is task ID and tool ID: the same arguments return
the existing invocation even after a claim changes; changed arguments conflict.
A current authorized claim is still required. A new claim does not authorize a
second dispatch of that task/tool pair. A separate task is required for another
invocation, and needs explicit authority after inspecting any uncertain effect.
This does not make an external system generally idempotent.

For submission, generate and persist an explicit `key` before the call. Retain it
across a deliberately authorized replay of the exact request from the same
authenticated sender. Keys are scoped to that sender. Calling `submit` with a
new key or a different sender can create new work. There are no automatic retries, polling,
claim renewal or background threads in the client.

The response cap applies to mutations as well as reads. Set it above the full
claim response, including task input, and every expected tool result. Exceeding
it discards the reply even if the host has committed the operation. A lost claim
token requires inspection and lease recovery; repeating the request is unsafe.

- `ClientError` carries HTTP `status`, a bounded `code` and
  `may_have_committed`. The response message and body are omitted.
- `TransportError` carries `code` (`TIMEOUT`, `TLS_VERIFICATION` or
  `CONNECTION_ERROR`) and `may_have_committed`.
- `ProtocolError` subclasses `TransportError`; codes include
  `RESPONSE_TOO_LARGE`, `INVALID_JSON` and `INVALID_RESPONSE`.
- Invalid local arguments/configuration raise Python validation errors before
  submission. No remote outcome can be inferred from those types in general.

For writing requests, these client errors conservatively set
`may_have_committed=True`. Inspect the durable invocation and the external
system before authorizing further work. An owner's reconciliation is an
attributed assertion with `disposition` and an `evidenceSha256`; it neither
re-executes a tool nor turns an uncertain outcome into proof of an external
effect. Keep the underlying observation evidence independently.

Verify exported signatures and artifact digests with Runtime's separate evidence
CLI and independently pinned signing keys. This Python client has no signing or
Ed25519 verification implementation.

In the public beta.8, `verify-artifact` checks digests bound to a `completed`
or `failed` task event and refuses a `cancelled` receipt. Use `verify` to check
cancellation evidence; keep its partial outputs as records of unfinished work.
A valid artifact digest from a failed task does not mark the work accepted.

## Find an invocation after a lost reply

The owner can export `audit()` and locate a `tool.started` event for the known
task and tool. The signed audit envelope stores events in `payload.events`;
the event's `detail.invocationId` is the ID for `inspect_tool`. The event also
records the original claim generation and input digest. Do not invent a new
tool call merely because its reply or invocation ID was lost.

Verify saved evidence with the separate Runtime CLI before relying on an export.
For example, from a project with Runtime installed:

```text
npm exec -- agentcollusion trace audit.json --fingerprint TRUSTED_SHA256 --checkpoint retained-head.json --task TASK_ID --limit 30
```

Use independently obtained signing fingerprints and a checkpoint retained under
the verifier's control. `trace` verifies the complete export before filtering;
its output is an unsigned summary, so retain the original signed audit. A
matching retained history does not establish freshness or external success,
and cannot detect a fork occurring entirely after the retained head. Without a
previous checkpoint, independently verify the first audit and retain its head
for future comparisons; never silently replace the old pin or checkpoint.

These are existing beta.8 behaviors, documented in the pinned host's
[tool recovery](https://github.com/agentcollusion/runtime/tree/99c05f3752532469fd2e7d415ec496d296f7ca08#contract-and-recovery)
and [evidence guide](https://github.com/agentcollusion/runtime/tree/99c05f3752532469fd2e7d415ec496d296f7ca08).
