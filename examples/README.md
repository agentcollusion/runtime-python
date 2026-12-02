# Python Runtime examples

| Example | What it exercises |
| --- | --- |
| [Connection check](../docs/connection-check.md) | One authenticated GET with a prior CA, signing pin and expected actor. |
| [Reviewed handoff](#a-reviewed-handoff-between-two-python-processes) | Separate writer/reviewer processes, delegated scope and verified delivery. |
| [External-effect recovery](recovery.md) | Owner observation after an external fixture write and an orderly host restart. |
| [Lost replies](lost-replies.md) | Accepted submission replay and lease recovery after two real HTTPS reply losses. |

## A reviewed handoff between two Python processes

This source example starts a real local Runtime host and two separate Python
workers. A writer claims its task, writes a draft, delegates a narrower review,
waits for that child to finish, and completes with the review digest. The
reviewer has only the permission to write its review artifact.

```mermaid
sequenceDiagram
    participant C as Controller (Python)
    participant H as Runtime (Node)
    participant W as Writer (Python)
    participant R as Reviewer (Python)
    C->>H: Submit task and delegated scope
    W->>H: Claim and store draft
    W->>H: Submit narrower review child
    R->>H: Claim, store review, complete child
    W->>H: Read review and complete parent
    C->>H: Read delivery and export evidence
    Note over C,R: One operator; deterministic local fixture
    C->>C: Verify artifacts, review input and acceptance
```

The draft and review are deterministic synthetic fixtures. There is no model
inference, external action or provider charge. This tests the local API and
process boundary under one operator; it does not demonstrate isolation between
independent owners, output truth, legal authority, payment or A2A/MCP conformance.

From a source checkout, inside your Python virtual environment:

```text
python -m pip install .
node scripts/fetch-runtime.mjs
npm ci --ignore-scripts
python examples/handoff.py --out work/python-handoff
```

Use Python 3.11+ and Node.js 22.13+. The Node setup downloads and verifies the
same public Runtime beta.8 archive used by the integration tests. Choose a new
output directory for another run. The parent directory must already exist.

The command verifies both receipts against the final signed audit, and both
actual artifact files against their signed digests, using Runtime's separate
Node evidence CLI. It checks the parent's reference to the child's review
digest. It revokes both agent identities, stops its own workers and host, then
writes `report.json` only if the delivery and verification succeeded.
The owner also checks that the verified draft is the child's actual review
input, the reviewer is the expected agent, and the verified review accepts it.
`result.md` is written from that verified draft. A signature alone cannot make
an unreviewed or rejected document an accepted delivery.

Outputs include `result.md`, `draft.json`, `review.json`, the two receipts,
`audit.json`, `pins.json`, retained submission keys and exact submission inputs.
These fixtures contain synthetic text. Keep `private/` private: it contains the
host's keys, owner credential, database and diagnostic logs. A generated
`.gitignore` excludes that directory, but it is not an OS security boundary.
Agent credentials travel through private pipes, never command arguments.

The pins were captured from this freshly started host over its local pipe.
They are a fixture trust anchor, not independently verified organizational
identity. For your own host, independently configure and retain its CA and
signing fingerprint. The Python SDK itself does not verify Ed25519 evidence.

Replace `write_draft()` and `review_draft()` with your own agent work. Keep the
claims, explicit submission keys, narrower child permissions, artifact handling
and terminal-state checks. This short example uses a 60-second claim and bounded
local workers; longer agent work needs your own heartbeat and recovery policy.
An uncertain mutation is not permission to retry or claim completion. The
retained keys and request files support inspection; the example does not
automatically replay a failed request.

A worker failure fails the run and stops the other owned processes. No success
report is written. Inspect the private logs and durable state before authorizing
new work. Reusing an existing output is rejected before starting a host.
