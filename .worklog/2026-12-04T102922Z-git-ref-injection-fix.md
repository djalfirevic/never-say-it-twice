**Their words:**
- none (an automated security review flagged argument injection in solution/scripts/nsit/gitutil.py)

**What I did:**
I agreed with the finding. memory.json is committed, so a planted value like `--output=...` in a branch or tag condition could reach git as an option. I added a check that every branch, ref and tag pattern must look like a plain name with no leading "-" before it is passed to git. The check runs both when a memory is saved and when a stored condition is evaluated. I added a test that a planted option is refused and writes no file. 35 tests pass and ./check has no FAIL.

**Files changed:** solution/scripts/nsit/gitutil.py, solution/scripts/nsit/store.py, solution/tests/test_nsit.py, .worklog/2026-12-04T102922Z-git-ref-injection-fix.md

**Where it stands:** done. The plugin still waits for their CLI login for live tests, and for their go-ahead to commit and push.
