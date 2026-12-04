**Their words:**
- none (an automated security review of the pushed commit flagged three issues)

**What I did:**
I agreed with all three findings and fixed them.
1. The hook no longer approves every memory tool. Only calls that add or read (remember without replaces, recall, check_instructions) skip the prompt. retire, enforce and remember with replaces now go through the person's permission settings.
2. File guards now also cover shell writes: redirects, sed -i, cp, mv, rm, tee and similar.
3. Command guards now match the parsed command line (new solution/scripts/nsit/shell.py), so sudo, env, bash -c, $(...), flag order and -f/--force no longer get around them.
I added tests for each one and updated the README. 40 tests pass and ./check says "All good". I did not commit or push this yet.

**Files changed:** solution/scripts/nsit/shell.py, solution/scripts/hook.py, solution/scripts/nsit/store.py, solution/scripts/mcp_server.py, solution/tests/test_nsit.py, README.md, .worklog/2026-12-04T104248Z-guard-hardening.md

**Where it stands:** waiting for them: the fix is ready locally and needs their go-ahead to commit and push.
