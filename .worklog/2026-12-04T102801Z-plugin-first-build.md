**Their words:**
- Odobravam, kreni
- @"[removed]/Proxify Hackathon 2026 - kick-off 🚀.mp4"
  takodje proveri video koji je kao prezentacija, frame po frame, pa da vidis da li smo nesto propustili

**What I did:**
A helper agent read the Claude Code docs (hooks, plugins, MCP, memory) for me. It told me that PreToolUse takes additionalContext, that PostToolUseFailure exists, that CLAUDE_PROJECT_DIR reaches MCP servers, and that Stop gets stop_hook_active. It could not confirm that a hook "allow" approves MCP tools without a prompt.
I built the plugin in solution/: a Python standard-library memory store with a secret guard, end conditions checked with git, scope matching, and checks for stale, duplicate and contradicting CLAUDE.md lines. I also built an MCP server with five tools (remember, retire, enforce, recall, check_instructions), one hook script for SessionStart, UserPromptSubmit, PreToolUse, PostToolUse, PostToolUseFailure and Stop, and three slash commands.
I wrote 34 tests (unit tests, plus end-to-end tests of the hooks and the MCP server on temporary git repos). All pass.
I took one frame every 3 seconds from the kick-off video and looked at all 65. Nothing in them is missing from the starter README. The demo goes on a project of their own. I could not hear the audio.
I ran the plugin with try-plugin on a demo project I made in a scratch folder. The SessionStart hook worked: it guarded `git push --force` from CLAUDE.md and reported a stale `npm run test:all`. Claude itself could not start, because the CLI login failed with "OAuth session expired". That happened without try-plugin too.
I replaced README.md, set the marketplace owner, added .gitignore, and fixed a ./check FAIL (a fake token in the tests). ./check now passes with no FAIL. I did not commit or push.

**Files changed:** solution/.claude-plugin/plugin.json, solution/hooks/hooks.json, solution/scripts/hook.py, solution/scripts/mcp_server.py, solution/scripts/nsit/__init__.py, solution/scripts/nsit/secrets.py, solution/scripts/nsit/gitutil.py, solution/scripts/nsit/scope.py, solution/scripts/nsit/store.py, solution/scripts/nsit/instructions.py, solution/scripts/nsit/state.py, solution/commands/memory.md, solution/commands/tidy.md, solution/commands/forget.md, solution/tests/test_nsit.py, README.md, .claude-plugin/marketplace.json, .gitignore, .worklog/2026-12-04T102801Z-plugin-first-build.md

**Where it stands:** not finished. The first version is built and tested offline. The live runs with Claude are blocked until they log in to the Claude CLI again. Committing and pushing to their public repo waits for their go-ahead.
