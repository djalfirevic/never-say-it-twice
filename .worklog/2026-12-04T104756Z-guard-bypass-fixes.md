**Their words:**
- none (an automated security review of the second pushed commit flagged three more guard issues)

**What I did:**
I agreed with the findings and fixed them.
1. The regex check is back as a second check: a guard is hit when the parsed match OR the regex hits, so the parser can only widen a guard.
2. Existing written guards are now matched by their source and command, so a memory added through the tools cannot stand in for one and switch it off.
3. `remember` calls that carry `enforce` are no longer approved without a prompt.
4. The shell parser now skips wrapper options that take a value (sudo -u, nice -n, timeout -s and others). It also unwraps `-lc`/`-ec` clusters, `eval`, `env -S`, `xargs` and `echo ... | sh`, and accepts long-option prefixes such as `--forc`.
I added tests for each bypass. 42 tests pass and ./check says "All good". I did not commit or push this yet.

**Files changed:** solution/scripts/hook.py, solution/scripts/nsit/shell.py, solution/tests/test_nsit.py, .worklog/2026-12-04T104756Z-guard-bypass-fixes.md

**Where it stands:** waiting for them: they need to give the go-ahead to commit and push, and to log in to the Claude CLI for live tests.
