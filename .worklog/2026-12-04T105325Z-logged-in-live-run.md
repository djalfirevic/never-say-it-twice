**Their words:**
- logovan sam

**What I did:**
I read their Terminal tab and saw that the login succeeded. I started five live scenarios with real Claude in the background, on a separate copy of the demo project, with only the plugin loaded: a decision in passing, recall in a new session for a scoped file, a forbidden command, a failed command, and the next session after the failure.
An automated security review flagged one more `bash -c` parsing gap. I fixed it by parsing every word after `-c` as a possible script (fail closed). 42 tests pass and ./check says "All good". This is not committed yet.

**Files changed:** solution/scripts/nsit/shell.py, solution/tests/test_nsit.py, .worklog/2026-12-04T105325Z-logged-in-live-run.md

**Where it stands:** not finished: the live scenarios are still running, and the small parser fix waits for their go-ahead to push.
