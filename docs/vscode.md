# Run from VS Code

Open this source checkout as a workspace and use the Microsoft Python extension
to select your prepared virtual environment with **Python: Select Interpreter**.
Install this client into that environment and prepare the pinned Node fixture
as described in the [handoff guide](../examples/README.md). Node.js 22.13+ must
be available on the task process's PATH.

Choose **Terminal → Run Task → AgentCollusion: Python handoff**. Enter a fresh
simple folder name such as `handoff-002`. The task runs the source example with
the selected Python interpreter and places the result in `work/` for that name.
An existing destination is refused before a host starts. Open its `report.json`
and `result.md`; keep `private/` private.

**AgentCollusion: Python effect recovery** runs the separate
[external-effect recovery example](../examples/recovery.md). Use a fresh
recovery folder and inspect `report.json`, the retained external evidence and
owner observation. This fixture deliberately leaves the tool outcome uncertain;
its report confirms observation and one dispatch, not a successful tool return.

**AgentCollusion: Python integration tests** runs the same unittest command as
CI, with that interpreter. Prepare the client and Node fixture before these
tasks. These tasks do not install providers or perform model inference, and
none runs automatically when the workspace opens.

The task configuration uses VS Code's
[Python interpreter command variable](https://code.visualstudio.com/docs/debugtest/tasks)
and [input variables](https://code.visualstudio.com/docs/reference/variables-reference).
Arguments are separate array entries in a process task. If the Python extension
is unavailable, run the same commands in your virtual environment's terminal.
