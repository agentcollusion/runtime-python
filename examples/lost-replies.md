# Recover an accepted request after its reply disappears

After the [source checkout setup](README.md), run:

```text
python examples/lost-replies.py --out work/python-lost-replies
```

The public Python alpha connects to a real local Runtime beta.8. Two temporary
HTTPS fault proxies forward only narrowly allowed POST requests to that fixed
local host. One discards the first successful submission reply **after the
host has committed it**; the other discards a successful claim reply. They use
the same local fixture CA and do not forward to arbitrary destinations.

The controller holds owner and recipient clients in one Python process. This
is a synthetic network-loss fixture under one operator, with no model inference,
external service, commercial transaction or process-isolation claim.

1. Before submission, retain the exact request, caller-generated key, sender
   and Runtime identity. Retain an initial verified audit head and signing pin.
2. Lose the submission reply. `TransportError.may_have_committed` is true; that
   flag alone proves neither success nor failure. Inspect the authoritative
   host, which has exactly one accepted matching task in this fixture.
3. Deliberately replay the retained request/key **as the same sender at the
   same Runtime**. It returns the original task. The fixture verifies the
   retained file against its original in-memory digest before this step;
   changing its key or body stops the run before another submission is sent.
4. Lose the claim reply. The recipient has no claim token from that response.
   Inspect the task and wait for `inbox()` to report the task as claimable after
   the short fixture lease expires. Then claim generation two. There is no
   immediate claim retry and no invented token.
5. Write and complete a synthetic result under that current claim, revoke the
   worker, and verify the receipt and actual artifact against the signed audit,
   original pin and retained head. Require one submission and claim generations
   one and two in the verified audit. Stop the host and its two proxies before
   writing `report.json`.

The two successful backend status codes are also recorded by the fault fixture
before it drops each response. The report requires both deliberate losses,
one task and the verified delivered artifact; a simulated error string alone
cannot satisfy it.

The command is a bounded demonstration of deliberate recovery, not an automatic
retry service. A different sender, new key or separate task can create new
work. Production recovery must inspect its actual host and external systems
before authorizing further effects. A lost tool response has a different path:
use the [owner-observation example](recovery.md) and
[uncertain-call runbook](../docs/uncertain-calls.md).

Use a fresh output directory under an existing parent. Keep `private/` private:
it contains keys, owner credentials, Runtime state, fault records and logs.
Other outputs are synthetic submission data, its digest, accepted task,
before/after evidence, pins, receipt and result. Credentials and claim tokens
are never placed in argv or public report files.

The original digest is held by this running controller. This example does not
test a controller crash, power loss, durable journal recovery, cryptographic
authentication of local journal files, or independently operated owners.
Retained fingerprints/heads need verifier-controlled storage in a real system.
