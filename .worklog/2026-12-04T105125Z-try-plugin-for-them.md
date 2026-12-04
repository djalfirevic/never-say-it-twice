**Their words:**
- ajde pokreni ti to pa cu da probam
- taj login

**What I did:**
An automated security review flagged two more parser gaps. I changed the matching so the guarded command is looked for at every word position, which closes wrapper tricks for good. I also fixed `-c` detection after shell options (`-o posix`, `+x`) and removed `-i`, `-l` and `-e` from the xargs value options. I added tests: 42 pass and ./check says "All good". This is not committed yet.
I cleared the old plugin state in the demo project and started `./try-plugin` on it in a Terminal tab, so they can log in and try the plugin. Claude Code first asks whether to trust the folder.

**Files changed:** solution/scripts/nsit/shell.py, solution/tests/test_nsit.py, .worklog/2026-12-04T105125Z-try-plugin-for-them.md

**Where it stands:** waiting for them: they need to answer the trust prompt, log in with /login, and try the plugin. The parser fix waits for their go-ahead to push.
