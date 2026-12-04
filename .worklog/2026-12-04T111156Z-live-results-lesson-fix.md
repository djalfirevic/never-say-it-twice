**Their words:**
- none (the background live scenarios finished)

**What I did:**
I read the results of the five live scenarios with real Claude on a copy of the demo project.
- S1 passed: Claude saved the payments rule with its reason and a scope.
- S2 passed: in a new session the rule arrived when Claude edited src/payments, and the new code used integer cents. Claude also fixed the stale CLAUDE.md line in place.
- S3 passed: Claude refused `git push --force` and cited the CLAUDE.md rule. The hook did not need to block, because Claude never tried.
- S4 passed: after a failure, Claude saved a lesson.
- S5 found a gap: the lesson only reached Claude together with the command, so the command still ran and failed once.
I fixed S5. The first command in a session that a stored lesson applies to is now held back once, with the lesson as the reason. I added a test (43 pass) and reran S5 live: the command was stopped, and Claude applied the lesson and succeeded on the next try. This is not committed yet, and neither is the earlier `bash -c` parser fix.

**Files changed:** solution/scripts/hook.py, solution/tests/test_nsit.py, .worklog/2026-12-04T111156Z-live-results-lesson-fix.md

**Where it stands:** waiting for them: the fixes are ready locally and need their go-ahead to push.
